// WhiteBIT native adapter (references/recipients.md#whitebit), as destination and as source, for
// eligible accounts only, and always `conditional`: the route relies on operator evidence for facts
// that no WhiteBIT API or ccxt 4.5.85 read shows (lib/venues/evidence.mjs).
//
// Live reads (pinned ccxt 4.5.85 through ccxt-mcp, nothing else):
// - network data: public GET /api/v4/public/assets (`v4PublicGetAssets`: USDT `networks.deposits`,
//   `networks.withdraws`, `currency_precision`, `is_memo`, `can_deposit`, `can_withdraw`) and GET
//   /api/v4/public/fee (`v4PublicGetFee`: the `"USDT (<NET>)"` row with `is_depositable`,
//   `is_withdrawal`, `is_api_withdrawal`, `withdraw.fixed`, `withdraw.flex`, `withdraw.min_amount`,
//   `withdraw.max_amount`, `deposit.min_amount`). Neither publishes a token contract.
// - recipient: the signed POST /api/v4/main-account/address through `fetchDepositAddress` with
//   `network` (WhiteBIT: it creates the address when none exists, so the session forwards it only
//   with `--allow-provisioning whitebit`). `info.account.address`, `info.account.memo` and
//   `info.required` (`fixedFee`, `flexFee`, `minAmount`, `maxAmount`). The response names no chain;
//   the request's `network` is the chain evidence.
// - source balance: the signed POST /api/v4/main-account/balance through `fetchBalance
//   {account: main}` (ccxt: `main_balance`, which includes deposits still held back). Not `type: main`:
//   ccxt 4.5.85 strips `type` first and then reads the trade account (verified offline).
// - withdrawal: ccxt's `withdraw` sends POST /api/v4/main-account/withdraw (gross: WhiteBIT's
//   reference says the fee is taken from the amount; `/withdraw-pay` adds it on top and ccxt does not
//   use it) with fundkit's `uniqueId`, which WhiteBIT's history can be filtered by afterwards.
//
// Operator evidence (`~/.config/fundkit/evidence/whitebit.json`, version 2), each fact with source
// and time, in the record bound to the connected key and role (the session daemon picks it, and only
// from a file the operator imported): the entity line (both directions; EEA and Turkey hold), the
// USDT contract pin per network and direction, and, as source, the key's withdrawal right, its
// address allowlist and limit, and WhiteBIT's withdrawable-balance response (POST
// /api/v4/main-account/withdrawable-balance, which ccxt 4.5.85 lacks). That response's
// `availableBalanceStable` is a stable-coin equivalent, never USDT: a source holds with the manual
// route (WhiteBIT's own withdrawal form) unless nothing is held back.

import { describeMinimum, resolveMinimum } from './minimum.mjs';
import { hold } from './hold.mjs';
import { isMultiple } from './decimal.mjs';
import { COIN, checkAddress, exact, memoValue, optionalExact, stepOf } from './common.mjs';
import {
  EEA,
  allowlistAndLimit,
  bindConditions,
  contractCondition,
  entityCondition,
  keyRight,
  readEvidenceFile,
  withdrawable,
} from './evidence.mjs';

const VENUE = 'WhiteBIT';
const EXCHANGE = 'whitebit';
const PLATFORM = 'WhiteBIT.com';
// WhiteBIT's compliance page: EEA accounts cannot deposit or withdraw USDT; EEA and Turkey deposits
// can be frozen for the travel rule. Both directions hold for both.
const EXCLUDED = new Set([...EEA, 'TR']);
const MIN_FIELD = 'WhiteBIT main-account/address required.minAmount';
const FEE_SOURCE = 'WhiteBIT main-account/address required.fixedFee and required.flexFee';

const HELP_WITHDRAWAL =
  'https://help.whitebit.com/hc/en-gb/articles/14857492129821 (Cryptocurrency withdrawal on WhiteBIT, updated ' +
  '2026-11-13)';

/** The entity line and the contract pin of the bound record, for one direction and network. */
function evidence(record, direction, network, now) {
  return [
    entityCondition(record, {
      venue: EXCHANGE,
      label: VENUE,
      platform: PLATFORM,
      excluded: EXCLUDED,
      direction,
      now,
    }),
    contractCondition(record, { venue: EXCHANGE, label: VENUE, network, direction, now }),
  ];
}

/**
 * WhiteBIT's own withdrawal form, as its help article describes it, for a source fundkit cannot
 * plan. WhiteBIT checks the withdrawable amount itself when the operator continues; fundkit sends
 * nothing on this route.
 */
export function manualRoute(network) {
  return {
    route: "manual withdrawal in WhiteBIT's own interface; fundkit sends nothing and confirms nothing",
    source: HELP_WITHDRAWAL,
    steps: [
      `Read the recipient on the destination exchange first (fundkit_deposit_address, network ${network.label}), ` +
        'with its memo if it has one',
      'WhiteBIT: Balances > Wallet > Main; the USDT must be on the Main balance (Transfer from Trade or ' +
        'Collateral if not)',
      'Find the USDT ticker and click Withdraw',
      `Select the network ${network.label} (WhiteBIT ${network.ids.whitebit}), the fee currency, the address ` +
        '(and memo), and the amount; mind the minimum and the fee switch (deduct the fee or add it to the amount)',
      'Click Continue, then confirm with the code e-mailed to the account (valid 180 seconds) and 2FA, or ' +
        'the passkey',
      'Check the withdrawal in History > Withdrawals',
    ],
    note:
      'WhiteBIT decides there whether the amount is withdrawable (deposits still held back included); ' +
      'fundkit does not show that amount.',
  };
}

/** A flex fee that is absent or zero in every part; anything else is not an exact fee. */
function flexIsZero(flex) {
  if (flex === null || flex === undefined) return true;
  if (typeof flex !== 'object') return false;
  return ['percent', 'minFee', 'maxFee', 'min_fee', 'max_fee'].every((field) => {
    if (flex[field] === undefined || flex[field] === null) return true;
    const units = optionalExact(flex[field], { venue: VENUE, field: `flex ${field}` });
    return units === null || units === 0n;
  });
}

export const whitebit = {
  exchange: EXCHANGE,
  label: VENUE,
  supportedNetworks: ['TRC20', 'BEP20', 'ERC20', 'TON'],
  readiness: 'conditional',

  /**
   * Local only, before credentials, a session or a read: the evidence file (version 2, its envelope)
   * and the entity line of its records for this direction. When no record's entity qualifies, the
   * route holds whatever the live fields say; which record applies is decided later by the key.
   */
  precheck(direction) {
    const data = readEvidenceFile(EXCHANGE);
    let first = null;
    for (const record of data.accounts) {
      try {
        entityCondition(record, {
          venue: EXCHANGE,
          label: VENUE,
          platform: PLATFORM,
          excluded: EXCLUDED,
          direction,
          now: Date.now(),
        });
        return;
      } catch (error) {
        if (!error.hold) throw error;
        first ??= error;
      }
    }
    throw first;
  },

  /**
   * ccxt 4.5.85 has no WhiteBIT key read. The key's withdrawal right comes from the operator evidence
   * bound to this key and role, read again on every call (`volatile`): a stale, missing, unimported
   * or unbound line is "unknown", never a right.
   */
  async keyCheck(read) {
    let result;
    try {
      const answer = await read.evidence();
      result = keyRight(answer.record, { venue: EXCHANGE, label: VENUE, now: Date.now() });
      if (result.condition) [result.condition] = bindConditions(answer, [result.condition]);
    } catch (error) {
      if (!error.hold) throw error;
      result = { right: 'unknown', reason: error.message, evidence: error.code };
    }
    return {
      method: null,
      note: 'ccxt 4.5.85 has no WhiteBIT key read; the withdrawal right is operator evidence',
      rights: null,
      withdrawRight: result.right,
      ...(result.reason ? { withdrawRightReason: result.reason } : {}),
      ...(result.evidence ? { withdrawRightEvidence: result.evidence } : {}),
      ...(result.condition ? { condition: result.condition } : {}),
      volatile: true,
    };
  },

  withdrawRight(keyFacts) {
    return keyFacts?.withdrawRight === 'granted' ? 'granted' : (keyFacts?.withdrawRight ?? 'unknown');
  },

  canWithdraw(keyFacts) {
    return this.withdrawRight(keyFacts) === 'granted';
  },

  async networkData(read, alias, network) {
    const assets = await read('call_implicit_get', {
      exchange: EXCHANGE,
      account: alias,
      method: 'v4PublicGetAssets',
    });
    const fees = await read('call_implicit_get', {
      exchange: EXCHANGE,
      account: alias,
      method: 'v4PublicGetFee',
    });
    const asset = assets?.[COIN];
    if (!asset || typeof asset !== 'object' || Array.isArray(asset)) {
      throw hold('BAD_RESPONSE', 'the WhiteBIT assets list has no USDT entry');
    }
    const id = network.ids.whitebit;
    const key = `${COIN} (${id})`;
    const row = fees?.[key];
    if (!row || typeof row !== 'object') throw hold('NO_ROW', `no WhiteBIT fee row ${key}`);
    if (row.ticker !== undefined && row.ticker !== COIN) {
      throw hold('WRONG_COIN', `the WhiteBIT fee row ${key} is for ${row.ticker}, not USDT`);
    }
    return { asset, row, id };
  },

  async recipient(read, alias, network) {
    const now = Date.now();
    // Evidence first: no record bound to this key, an account outside the supported entity, or a
    // network without a pinned contract holds before the address read, which may create an address.
    const answer = await read.evidence();
    const conditions = bindConditions(answer, evidence(answer.record, 'deposit', network, now));
    const { asset, row, id } = await this.networkData(read, alias, network);
    const deposits = asset.networks?.deposits;
    if (
      asset.can_deposit !== true ||
      !Array.isArray(deposits) ||
      !deposits.includes(id) ||
      row.is_depositable !== true
    ) {
      throw hold('DEPOSIT_DISABLED', `WhiteBIT has USDT deposits on ${id} disabled now`);
    }
    const gated = await read('call_read_method', {
      exchange: EXCHANGE,
      account: alias,
      method: 'fetchDepositAddress',
      args: [COIN],
      params: { network: id },
      includeInfo: true,
    });
    if (gated?.currency !== undefined && gated.currency !== COIN) {
      throw hold('WRONG_COIN', `WhiteBIT answered for ${gated.currency}, not USDT`);
    }
    const info = gated?.info;
    const account = info?.account;
    if (!account || typeof account !== 'object' || Array.isArray(account)) {
      throw hold('BAD_RESPONSE', 'the WhiteBIT address response has no account object');
    }
    if (!info.required || typeof info.required !== 'object') {
      throw hold('BAD_RESPONSE', 'the WhiteBIT address response has no required object (fees and minimum)');
    }
    // WhiteBIT adds `memo` only when the currency needs one. TON deposits on WhiteBIT need a memo,
    // so a TON address without one holds, as does any chain while the asset says is_memo: true.
    const memo = account.memo === undefined ? null : memoValue(account.memo, { field: 'memo', venue: VENUE });
    if ((network.code === 'TON' || asset.is_memo === true) && memo === null) {
      throw hold(
        'MEMO_REQUIRED_MISSING',
        `a WhiteBIT USDT deposit on ${network.label} needs a memo, and the address response has none`,
      );
    }
    checkAddress(network, account.address, VENUE);
    if (gated.address !== account.address || (gated.tag ?? null) !== (account.memo ?? null)) {
      throw hold('READS_DISAGREE', 'the WhiteBIT unified address differs from its raw account object');
    }
    const minAmount = info.required.minAmount;
    const publicMin = row.deposit?.min_amount;
    const published = optionalExact(minAmount, {
      code: 'DESTINATION_FIELD_UNREADABLE',
      venue: VENUE,
      field: 'required.minAmount',
    });
    const listed = optionalExact(publicMin, {
      code: 'DESTINATION_FIELD_UNREADABLE',
      venue: VENUE,
      field: 'deposit.min_amount',
    });
    if (published !== null && listed !== null && published !== listed) {
      throw hold(
        'READS_DISAGREE',
        `WhiteBIT names two deposit minimums on ${id}: required.minAmount ${minAmount} and fee deposit.min_amount ${publicMin}`,
      );
    }
    return {
      address: account.address,
      memo,
      venueNetwork: id,
      required: info.required,
      conditions,
      reads: ['v4PublicGetAssets', 'v4PublicGetFee', 'fetchDepositAddress'],
      lands: 'Main (WhiteBIT; deposits credit the main balance)',
      depositMinimum: describeMinimum({
        exchange: EXCHANGE,
        coin: COIN,
        networkLabel: network.label,
        published: { present: minAmount !== undefined && minAmount !== null, value: minAmount },
        field: MIN_FIELD,
      }),
    };
  },

  /** B's deposit facts from the same address response: fixed fee (flex must be zero), minimum, cap. */
  async destination(read, alias, network, recipient) {
    const { asset, row, id } = await this.networkData(read, alias, network);
    const deposits = asset.networks?.deposits;
    if (
      asset.can_deposit !== true ||
      !Array.isArray(deposits) ||
      !deposits.includes(id) ||
      row.is_depositable !== true
    ) {
      throw hold('DEPOSIT_DISABLED', `WhiteBIT has USDT deposits on ${id} disabled now`);
    }
    const required = recipient?.required ?? {};
    if (!flexIsZero(required.flexFee)) {
      throw hold(
        'DEPOSIT_FEE_UNKNOWN',
        `WhiteBIT charges a percentage deposit fee on ${id} (required.flexFee), so the deposit fee is not exact`,
      );
    }
    const fixed = required.fixedFee === undefined || required.fixedFee === null ? '0' : required.fixedFee;
    exact(fixed, { code: 'DEPOSIT_FEE_UNKNOWN', venue: VENUE, field: 'required.fixedFee' });
    const cap = optionalExact(required.maxAmount, {
      code: 'DESTINATION_FIELD_UNREADABLE',
      venue: VENUE,
      field: 'required.maxAmount',
    });
    if (cap !== null && cap !== 0n) {
      throw hold(
        'INBOUND_CAP',
        `WhiteBIT caps a USDT deposit on ${id} at ${required.maxAmount} (required.maxAmount); only 0 (no cap) qualifies`,
      );
    }
    const { depositMin, minimum } = resolveMinimum({
      exchange: EXCHANGE,
      coin: COIN,
      networkLabel: network.label,
      published: {
        present: required.minAmount !== undefined && required.minAmount !== null,
        value: required.minAmount,
      },
      field: MIN_FIELD,
    });
    return {
      depositEnabled: true,
      depositFee: { value: String(fixed), source: FEE_SOURCE },
      inboundCap: 'none (required.maxAmount 0)',
      depositMin,
      minimum,
      conditions: [],
    };
  },

  async source(read, alias, network) {
    const now = Date.now();
    const answer = await read.evidence();
    const conditions = evidence(answer.record, 'withdraw', network, now);
    const { asset, row, id } = await this.networkData(read, alias, network);
    const withdraws = asset.networks?.withdraws;
    if (
      asset.can_withdraw !== true ||
      !Array.isArray(withdraws) ||
      !withdraws.includes(id) ||
      row.is_withdrawal !== true ||
      row.is_api_withdrawal !== true
    ) {
      throw hold('WITHDRAW_DISABLED', `WhiteBIT has USDT API withdrawals on ${id} disabled now`);
    }
    const withdraw = row.withdraw ?? {};
    if (!flexIsZero(withdraw.flex)) {
      throw hold(
        'FEE_NOT_EXACT',
        `WhiteBIT charges a percentage withdrawal fee on ${id}, so the fee is not exact`,
      );
    }
    const fee = exact(withdraw.fixed, {
      venue: VENUE,
      field: `${row.ticker ?? COIN} (${id}) withdraw.fixed`,
    });
    const min = exact(withdraw.min_amount, { venue: VENUE, field: 'withdraw.min_amount' });
    const maxRaw = optionalExact(withdraw.max_amount, { venue: VENUE, field: 'withdraw.max_amount' });
    const max = maxRaw === 0n ? null : maxRaw;
    const step = stepOf(asset.currency_precision, { venue: VENUE, field: 'USDT currency_precision' });
    if (!isMultiple(fee, step)) {
      throw hold('SOURCE_FIELDS', `WhiteBIT withdraw.fixed is finer than its precision`);
    }
    let mainUnits = null;
    try {
      const balance = await read('call_read_method', {
        exchange: EXCHANGE,
        account: alias,
        method: 'fetchBalance',
        params: { account: 'main' },
      });
      mainUnits = exact(balance?.USDT?.total ?? balance?.USDT?.free ?? '0', {
        venue: VENUE,
        field: 'main_balance',
      });
    } catch (error) {
      if (error.hold) throw error;
      mainUnits = null;
    }
    let available;
    try {
      available = withdrawable(answer.record, { venue: EXCHANGE, label: VENUE, mainUnits, now });
    } catch (error) {
      // No withdrawable USDT fundkit can show: WhiteBIT's own form is the route (it checks itself).
      if (['WITHDRAWABLE_ACCOUNT_CAP_UNRESOLVED', 'WITHDRAWABLE_NOT_VISIBLE'].includes(error.code)) {
        error.manual = manualRoute(network);
      }
      throw error;
    }
    return {
      fee,
      feeAsset: COIN,
      // WhiteBIT: "If you want fee to be added to the specified amount, you need to use" withdraw-pay;
      // ccxt sends /main-account/withdraw, so the fee comes out of the amount.
      feeModel: 'included',
      min,
      max,
      step,
      wallets: [{ wallet: 'main', free: available.units }],
      conditions: bindConditions(answer, [...conditions, available.condition]),
      evidence: answer,
      fields:
        'public assets networks.withdraws, can_withdraw, currency_precision; fee row is_withdrawal, is_api_withdrawal, ' +
        'withdraw.fixed, withdraw.flex, withdraw.min_amount, withdraw.max_amount; main balance; operator withdrawable line',
    };
  },

  /** On the chosen recipient and amount: the key's allowlist and withdrawal limit (bound record). */
  routeCheck({ recipient, network, amount, src }) {
    return bindConditions(
      src.evidence,
      allowlistAndLimit(src.evidence.record, {
        venue: EXCHANGE,
        label: VENUE,
        recipient,
        network,
        amountUnits: amount,
        now: Date.now(),
      }),
    );
  },

  /** A uniqueId from the plan id, so the withdrawal can be found in WhiteBIT's history afterwards. */
  uniqueId(planId) {
    return `fundkit${String(planId).replace(/[^A-Za-z0-9]/g, '')}`;
  },

  withdrawArgs({ alias, amount, recipient, network, planId }) {
    return {
      account: alias,
      code: COIN,
      amount,
      address: recipient.address,
      ...(recipient.memo ? { tag: recipient.memo } : {}),
      network: network.code,
      // ccxt-mcp adds `network` to the request params itself; WhiteBIT takes the string unchanged.
      params: { uniqueId: this.uniqueId(planId) },
    };
  },

  /** The read-only reconciliation for an unknown outcome: WhiteBIT's history by the plan's uniqueId. */
  reconcile(plan) {
    const uniqueId = plan.args?.params?.uniqueId;
    return {
      uniqueId,
      read: {
        tool: 'call_read_method',
        arguments: {
          exchange: EXCHANGE,
          account: plan.readsFrom?.source,
          method: 'fetchWithdrawals',
          args: [COIN],
          params: { uniqueId },
        },
      },
      match:
        'exactly one record whose id (WhiteBIT uniqueId) equals the plan uniqueId, with the plan amount and address',
    };
  },
};
