// What a session profile may forward, decided by its local role, not by the exchange key.
//
// One Doppler config gives one key per exchange, and that key may be able to withdraw. The role
// is enforced here, in the session daemon that owns the credentials, on every `tools/call`:
//   * an allowlist of ccxt-mcp tools per role, and for the generic surfaces
//     (`call_read_method`, `call_implicit_get`) an allowlist of methods per venue and purpose;
//   * `call_write_method`, `call_implicit_write`, `get_deposit_address` and the trading tier are
//     never forwarded, on any role;
//   * recipient and provisioning reads and money moves need a successful key check (the venue's
//     key-permission read) on this profile first, where the venue has one;
//   * account-mode reads (Bitget, KuCoin: classic or unified) are forwarded on every role; a plan
//     profile still forwards only its key check, the source's typed reads, its source recheck reads
//     (isPlanRecheckCall: the source evaluation prepare ran, never a recipient read) and the plan
//     withdrawal;
//   * typed reads (`fundkit_typed_read`, lib/venues/typed-reads.mjs: fixed requests pinned ccxt does
//     not define, such as WhiteBIT's withdrawable balance, or public lists narrowed to USDT in the
//     profile) are forwarded with exactly {account, read} and a listed read name: a signed one on a
//     source profile of that venue only, a public one also on its deposit-only profile.
//
// fundkit does not bind a profile to an account UID: it never reads a UID for that purpose, never
// stores or compares one, and never asks the caller for one. The operator's mapping of the selected
// exchange and profile to the two Doppler names (one account per exchange) is trusted. A key check
// result may include a UID among its metadata; fundkit ignores it.

import { exchangeLabel } from './exchanges.mjs';
import { TYPED_READ_TOOL, isTypedReadCall, typedRead } from './venues/typed-reads.mjs';

/** Raw endpoints (`call_implicit_get`) per venue, grouped by what they are for. */
const IMPLICIT_ENDPOINTS = Object.freeze({
  binance: {
    keyCheck: ['sapiGetAccountApiRestrictions'],
    recipient: ['sapiGetCapitalDepositAddressList'],
    whitelist: ['sapiGetCapitalWithdrawAddressList'],
  },
  bybit: {
    keyCheck: ['privateGetV5UserQueryApi'],
    recipient: ['privateGetV5AssetDepositQueryAddress'],
  },
  okx: {
    keyCheck: ['privateGetAccountConfig'],
    network: ['privateGetAssetCurrencies'],
    recipient: ['privateGetAssetDepositAddress'],
    // The USD valuation that bounds the 24 h quota in USDT (lib/venues/okx.mjs quotaBound).
    sourceFunds: ['privateGetAssetBalances', 'privateGetAssetAssetValuation', 'privateGetAccountBalance'],
  },
  // Bitget: the classic (v2) key check and deposit address of the low-level guide
  // (references/recipients.md#bitget-classic-low-level-guide), kept from before the native tools, and
  // the unified trading account (UTA, v3) endpoints the native tools use (lib/venues/bitget.mjs). The
  // native tools never call the v2 endpoints and never take a v3 failure as a classic account.
  bitget: {
    keyCheck: ['privateSpotGetV2SpotAccountInfo', 'privateUtaGetV3AccountInfo'],
    accountMode: ['privateUtaGetV3AccountSettings'],
    recipient: ['privateSpotGetV2SpotWalletDepositAddress', 'privateUtaGetV3AccountDepositAddress'],
    sourceFunds: ['privateUtaGetV3AccountFundingAssets'],
  },
  mexc: {
    keyCheck: ['spotPrivateGetAccount'],
    // The key's own permissions; the session adds this profile's accessKey (keyInfoParams).
    keyInfo: ['spotPrivateGetApiKeyInfo'],
    recipient: ['spotPrivateGetCapitalDepositAddress'],
  },
  kucoin: {
    keyCheck: ['privateGetUserApiKey'],
    accountMode: ['utaPrivateGetAccountMode'],
    network: ['publicGetCurrenciesCurrency'],
    recipient: ['privateGetDepositAddresses'],
    // The account's own withdrawal state per asset and chain (lib/venues/kucoin.mjs withdrawalQuota).
    sourceFunds: ['privateGetWithdrawalsQuotas'],
  },
  gate: {
    keyCheck: ['privateAccountGetDetail'],
    network: ['publicWalletGetCurrencyChains', 'privateWalletGetWithdrawStatus'],
    provisioning: ['privateWalletGetDepositAddress'],
    transferProof: ['privateWalletGetTransfers'],
    whitelist: ['privateWalletGetSavedAddress'],
  },
  whitebit: {
    network: ['v4PublicGetAssets', 'v4PublicGetFee'],
  },
});

/** Unified methods (`call_read_method`), grouped the same way. */
const READ_METHODS = Object.freeze({
  common: ['fetchBalance', 'fetchDepositWithdrawFee', 'fetchAccounts', 'fetchDeposits'],
  recipient: ['fetchDepositAddress', 'fetchDepositAddressesByNetwork'],
  history: ['fetchWithdrawals', 'fetchTransfers', 'fetchTransfer', 'fetchLedger'],
  settlementHistory: ['fetchTransfers', 'fetchTransfer', 'fetchLedger'],
});

/** Address reads that the venue documents as able to create an address. */
const PROVISIONING_READ_METHODS = Object.freeze({
  gate: ['fetchDepositAddress'],
  whitebit: ['fetchDepositAddress'],
});

/**
 * Reads whose only purpose is the account UID. Older instructions used them to bind a profile to
 * an account; fundkit no longer does that, so they are not forwarded.
 */
const UID_ONLY_METHODS = Object.freeze({
  binance: ['privateGetAccount'],
  mexc: ['spotPrivateGetUid'],
});

const STATE_TOOLS = new Set(['get_safety_status', 'list_accounts', 'get_balance']);
const METADATA_TOOLS = new Set(['list_exchanges', 'describe_exchange', 'describe_method']);
const GENERIC_READ_TOOLS = new Set(['call_read_method', 'call_implicit_get']);
export const MONEY_TOOLS = Object.freeze(['withdraw', 'transfer']);

/** Never forwarded on any role (SKILL.md rule 2: no create fallback, no trading, no generic writes). */
export const NEVER_FORWARDED = new Set([
  'get_deposit_address',
  'call_implicit_write',
  'call_write_method',
  'create_order',
  'edit_order',
  'cancel_order',
  'cancel_all_orders',
  'set_leverage',
  'set_margin_mode',
]);

/** What each local role may do. Purposes name the groups above. */
const ROLE_POLICIES = Object.freeze({
  'deposit-only': {
    moneyTools: [],
    readMethodGroups: ['common', 'recipient'],
    implicitPurposes: ['keyCheck', 'keyInfo', 'accountMode', 'network', 'recipient', 'provisioning'],
    summary: "Step 0, key check, network data, B's own recipient read and deposit history; no money move",
  },
  settlement: {
    moneyTools: ['transfer'],
    readMethodGroups: ['common', 'settlementHistory'],
    implicitPurposes: ['keyCheck', 'keyInfo', 'accountMode', 'network', 'transferProof'],
    summary: 'reads plus internal transfer on this account after approval; no withdrawal, no recipient read',
  },
  source: {
    moneyTools: ['withdraw', 'transfer'],
    readMethodGroups: ['common', 'history'],
    implicitPurposes: [
      'keyCheck',
      'keyInfo',
      'accountMode',
      'network',
      'transferProof',
      'whitelist',
      'sourceFunds',
    ],
    summary: 'reads plus withdraw and internal transfer on this account after approval; no recipient read',
  },
});

const allow = (purpose, extra = {}) => ({ allowed: true, purpose, ...extra });
const deny = (code, message) => ({ allowed: false, code, message });

function implicitPurpose(exchange, method) {
  const endpoints = IMPLICIT_ENDPOINTS[exchange] ?? {};
  return Object.keys(endpoints).find((purpose) => endpoints[purpose].includes(method)) ?? null;
}

function readMethodPurpose(exchange, role, method) {
  if (PROVISIONING_READ_METHODS[exchange]?.includes(method)) return 'provisioning';
  const groups = ROLE_POLICIES[role].readMethodGroups;
  const group = groups.find((name) => READ_METHODS[name].includes(method));
  if (group) return group === 'recipient' ? 'recipient' : 'read';
  return null;
}

function roleDenied(profile, what) {
  const { alias, role } = profile;
  return deny(
    'ROLE_DENIED',
    `${alias} is a ${role} profile: fundkit does not forward ${what} on it (${ROLE_POLICIES[role].summary}). ` +
      'The exchange key itself may allow more; the local role decides what is forwarded.',
  );
}

function checkTarget(profile, args) {
  if (args.account !== undefined && args.account !== profile.alias) {
    return deny('WRONG_ACCOUNT', `arguments.account must be "${profile.alias}" on this profile`);
  }
  if (args.exchange !== undefined && args.exchange !== profile.exchange) {
    return deny('WRONG_EXCHANGE', `arguments.exchange must be "${profile.exchange}" on this profile`);
  }
  return null;
}

/** Whether the venue has a key-permission read that recipient reads and money moves wait for. */
export function hasKeyCheck(exchange) {
  return Boolean(IMPLICIT_ENDPOINTS[exchange]?.keyCheck?.length);
}

/**
 * Decide one `tools/call` on a session profile.
 *
 * @param {object} request
 * @param {{alias: string, exchange: string, role: string}} request.profile
 * @param {'read'|'write'} request.channel     fundkit_read or fundkit_write
 * @param {string} request.tool                ccxt-mcp tool name
 * @param {object} request.args                ccxt-mcp arguments
 * @param {boolean} request.keyChecked         a key check on this profile has succeeded
 * @param {Set<string>} request.provisioning   exchanges the operator allowed provisioning reads for
 * @returns {{allowed: true, purpose: string}|{allowed: false, code: string, message: string}}
 */
export function authorizeCall({ profile, channel, tool, args, keyChecked, provisioning }) {
  if (args === null || typeof args !== 'object' || Array.isArray(args)) {
    return deny('BAD_ARGUMENTS', 'arguments must be an object');
  }
  if (NEVER_FORWARDED.has(tool)) return deny('NOT_FORWARDED', `${tool} is never called by fundkit`);

  const isMoneyTool = MONEY_TOOLS.includes(tool);
  if (channel === 'write' && !isMoneyTool) {
    return deny('NOT_FORWARDED', 'fundkit_write forwards only withdraw and transfer');
  }
  if (channel === 'read' && isMoneyTool) {
    return deny('NOT_FORWARDED', `${tool} is a money move: use fundkit_write after approval`);
  }

  const targetProblem = checkTarget(profile, args);
  if (targetProblem) return targetProblem;

  if (isMoneyTool) return authorizeMoneyMove(profile, tool, args, keyChecked);
  if (tool === TYPED_READ_TOOL) return authorizeTypedRead(profile, args);
  if (STATE_TOOLS.has(tool)) return allow('state');
  if (METADATA_TOOLS.has(tool)) return allow('metadata');
  if (!GENERIC_READ_TOOLS.has(tool)) return roleDenied(profile, `the tool ${tool}`);
  return authorizeGenericRead(profile, tool, args, keyChecked, provisioning);
}

function authorizeMoneyMove(profile, tool, args, keyChecked) {
  const { alias, role } = profile;
  if (!ROLE_POLICIES[role].moneyTools.includes(tool)) return roleDenied(profile, tool);
  if (args.account !== alias) return deny('WRONG_ACCOUNT', `arguments.account must be "${alias}"`);
  return checkKeyCheck(profile, keyChecked) ?? allow('money');
}

/** A typed read: a source profile of a venue that lists it, with exactly {account, read}. */
function authorizeTypedRead(profile, args) {
  if (!isTypedReadCall(profile.exchange, TYPED_READ_TOOL, args) || args.account !== profile.alias) {
    return deny(
      'NOT_FORWARDED',
      `${TYPED_READ_TOOL} takes exactly {"account":"${profile.alias}","read":<a typed read of ` +
        `${exchangeLabel(profile.exchange)}>}; nothing else is forwarded`,
    );
  }
  // A public (unsigned) read serves both ends; a signed one only the source.
  const roles = typedRead(profile.exchange, args.read).public ? ['source', 'deposit-only'] : ['source'];
  if (!roles.includes(profile.role)) return roleDenied(profile, `${TYPED_READ_TOOL} ${args.read}`);
  return allow('typedRead');
}

/** null when the venue has no key read or this profile's key check succeeded. */
function checkKeyCheck({ alias, exchange }, keyChecked) {
  if (keyChecked || !hasKeyCheck(exchange)) return null;
  const [method, ...others] = IMPLICIT_ENDPOINTS[exchange].keyCheck;
  return deny(
    'KEY_CHECK_REQUIRED',
    `run the ${exchangeLabel(exchange)} key check on ${alias} first and report the key's rights: ` +
      `call_implicit_get {"exchange":"${exchange}","account":"${alias}","method":"${method}"}` +
      (others.length
        ? ` (or method ${others.map((item) => `"${item}"`).join(', ')}, as the guide says)`
        : ''),
  );
}

function authorizeGenericRead(profile, tool, args, keyChecked, provisioning) {
  const { exchange, role } = profile;
  const method = String(args.method ?? '');
  if (!method) return deny('BAD_ARGUMENTS', `${tool} needs arguments.method`);
  if (args.exchange === undefined) return deny('BAD_ARGUMENTS', `${tool} needs arguments.exchange`);
  if (tool === 'call_implicit_get' && UID_ONLY_METHODS[exchange]?.includes(method)) {
    return deny(
      'NOT_FORWARDED',
      `${method} only reads the account UID. fundkit does not bind profiles to UIDs: the operator's ` +
        `mapping of ${profile.alias} to its Doppler key is trusted. Skip this call; the key check is ` +
        `${IMPLICIT_ENDPOINTS[exchange].keyCheck[0]}.`,
    );
  }

  const purpose =
    tool === 'call_implicit_get'
      ? implicitPurpose(exchange, method)
      : readMethodPurpose(exchange, role, method);
  if (!purpose) return roleDenied(profile, `${tool} ${method}`);

  const allowedPurposes =
    tool === 'call_implicit_get'
      ? ROLE_POLICIES[role].implicitPurposes
      : ['read', 'recipient', 'provisioning'];
  if (!allowedPurposes.includes(purpose)) return roleDenied(profile, `${tool} ${method}`);
  if (purpose === 'provisioning' && role !== 'deposit-only') return roleDenied(profile, `${tool} ${method}`);

  if (purpose === 'provisioning' && !provisioning.has(exchange)) {
    return deny(
      'PROVISIONING_NOT_AUTHORIZED',
      `${exchangeLabel(exchange)}'s address read may create an address. The operator allows it for this ` +
        `session only by starting it with --allow-provisioning ${exchange} (and the setup record line)`,
    );
  }
  if (purpose === 'recipient' || purpose === 'provisioning') {
    const keyCheckProblem = checkKeyCheck(profile, keyChecked);
    if (keyCheckProblem) return keyCheckProblem;
  }
  return allow(purpose);
}

/** Whether a forwarded call is the venue's key check; its successful result opens the key-check gate. */
export function isKeyCheckCall(exchange, tool, args) {
  return (
    tool === 'call_implicit_get' &&
    Boolean(IMPLICIT_ENDPOINTS[exchange]?.keyCheck?.includes(String(args?.method ?? '')))
  );
}

/**
 * Whether a call reads the key's own permissions (MEXC apiKeyInfo). A plan profile forwards it with
 * its key check, so the right is read again before the withdrawal.
 */
export function isKeyInfoCall(exchange, tool, args) {
  return (
    tool === 'call_implicit_get' &&
    Boolean(IMPLICIT_ENDPOINTS[exchange]?.keyInfo?.includes(String(args?.method ?? '')))
  );
}

/**
 * The source reads a plan profile repeats before the card and after the approval (lib/broker/native.mjs,
 * the shared recheck): the same source evaluation prepare ran, on the plan's own key. That is the key's
 * account mode, the network data, the source's funds and quotas, and Gate's saved (verified) withdrawal
 * address; the key check and key info are forwarded by the daemon separately. Never a recipient or
 * provisioning read, a history read, a transfer proof or anything that writes.
 */
const PLAN_RECHECK_PURPOSES = Object.freeze(['accountMode', 'network', 'sourceFunds', 'whitelist']);
const PLAN_RECHECK_METHODS = Object.freeze(['fetchDepositWithdrawFee', 'fetchBalance']);

/** Whether a call is one of the source reads a plan profile forwards for its recheck. */
export function isPlanRecheckCall(exchange, tool, args) {
  if (args?.exchange !== exchange) return false;
  const method = String(args?.method ?? '');
  if (tool === 'call_implicit_get') {
    const purpose = implicitPurpose(exchange, method);
    return Boolean(purpose && PLAN_RECHECK_PURPOSES.includes(purpose));
  }
  if (tool === 'call_read_method') {
    return PLAN_RECHECK_METHODS.includes(method) && !PROVISIONING_READ_METHODS[exchange]?.includes(method);
  }
  return false;
}

/**
 * The arguments the session forwards for a key-info read: this profile's own access key replaces any
 * `accessKey` the caller sent, so the answer is always about this key and never about another one.
 */
export function keyInfoArgs(args, accessKey) {
  return { ...args, params: { ...(args.params ?? {}), accessKey } };
}

/** A plain-language summary of a role, returned when a profile connects. */
export function describeRole(role) {
  const policy = ROLE_POLICIES[role];
  return { forwards: policy.summary, moneyTools: [...policy.moneyTools] };
}

/** Venue restrictions the agent must surface to the user (references/recipients.md). */
export function venueScopeNotes(exchange) {
  const notes = [];
  if (!hasKeyCheck(exchange)) {
    notes.push(
      `${exchangeLabel(exchange)} has no key read: its key's withdrawal right, its entity and its contract ` +
        "pins are one-time enrollment facts from the operator's local evidence file " +
        '(references/recipients.md#operator-evidence), in a record bound to this key and imported by the ' +
        'operator into this session (fundkit evidence import, in a terminal); without them its routes hold. ' +
        'Its withdrawable USDT is read live (fundkit_typed_read), never from the file.',
    );
  }
  if (exchange === 'gate') {
    notes.push(
      "Gate's key read shows no key permissions: as a source, its withdrawal right comes from the operator's " +
        'local evidence file, in a record bound to this key and to the user ID its key check shows, imported ' +
        'by the operator into this session; without it the route holds.',
    );
  }
  if (exchange === 'mexc') {
    notes.push(
      "MEXC's withdrawal right is read from apiKeyInfo for this profile's own key (SPOT_WITHDRAW_WRITE).",
    );
  }
  if (PROVISIONING_READ_METHODS[exchange]) {
    notes.push(
      `The ${exchangeLabel(exchange)} address read may create an address: forwarded only with ` +
        `--allow-provisioning ${exchange} on the session.`,
    );
  }
  if (exchange === 'bitget') {
    notes.push(
      'Native tools (fundkit_deposit_address, fundkit_transfer_prepare): unified trading accounts (UTA) ' +
        'only. Bitget must answer accountMode unified or hybrid; a classic account, a failed mode read ' +
        '(never taken as classic) and the upgrading or switching transitions hold. A classic account is ' +
        'served by the low-level guide (references/recipients.md#bitget-classic-low-level-guide): v2 key ' +
        'check (authorities), v2 deposit address on a deposit-only profile, and a withdrawal with params ' +
        '{"uta": false} through fundkit_write after the native form.',
    );
  }
  if (exchange === 'kucoin') notes.push('Classic accounts only; UTA holds.');
  return notes;
}
