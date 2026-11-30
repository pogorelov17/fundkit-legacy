// WhiteBIT native adapter (references/recipients.md#whitebit), as destination and as source, for
// eligible accounts. Every amount and every venue state is read live, automatically; the route is
// `conditional` only on the account's one-time enrollment facts that no WhiteBIT API shows (the
// entity, the USDT contract pins, and as source the key's withdrawal right and the account's
// withdrawal allowlist setting; lib/venues/evidence.mjs).
// No route takes a per-transfer value from the operator.
//
// Live reads (pinned ccxt 4.5.85, nothing else; signed reads on the account's own ccxt instance):
// - network data: public GET /api/v4/public/assets (`v4PublicGetAssets`: USDT `networks.deposits`,
//   `networks.withdraws`, `currency_precision`, `is_memo`, `can_deposit`, `can_withdraw`) and GET
//   /api/v4/public/fee (`v4PublicGetFee`: the `"USDT (<NET>)"` row with `is_depositable`,
//   `is_withdrawal`, `is_api_withdrawal`, `withdraw.fixed`, `withdraw.flex`, `withdraw.min_amount`,
//   `withdraw.max_amount`, `deposit.min_amount`). Neither publishes a token contract. Both are read
//   through the typed reads `usdtAsset` and `usdtFees`, which narrow the lists to USDT inside the
//   profile process before ccxt-mcp serializes them (its 80000-character budget would otherwise cut a
//   long list as a whole).
// - recipient: the signed POST /api/v4/main-account/address through `fetchDepositAddress` with
//   `network` (WhiteBIT: it creates the address when none exists, so the session forwards it only
//   with `--allow-provisioning whitebit`). `info.account.address`, `info.account.memo` and
//   `info.required` (`fixedFee`, `flexFee`, `minAmount`, `maxAmount`). The response names no chain;
//   the request's `network` is the chain evidence.
// - source amount: the typed reads (lib/venues/typed-reads.mjs, sent by the profile host inside the
//   profile process, lib/session/ccxt-host.mjs) POST /api/v4/main-account/balance, POST
//   /api/v4/main-account/withdrawable-balance, and the main balance again; the withdrawable USDT is
//   bounded without any valuation (lib/venues/whitebit-withdrawable.mjs). ccxt's own fetchBalance is
//   not used for it: ccxt 4.5.85 reports main_balance, held deposits included, as free.
// - withdrawal: ccxt's `withdraw` sends POST /api/v4/main-account/withdraw (gross: WhiteBIT's
//   reference says the fee is taken from the amount; `/withdraw-pay` adds it on top and ccxt does not
//   use it) with fundkit's `uniqueId`, which WhiteBIT's history can be filtered by afterwards. Before
//   the card and after the approval, the whole source (the amount included) is read again the same
//   way (lib/broker/native.mjs, the shared recheck).

import { describeMinimum, resolveMinimum } from './minimum.mjs';
import { hold } from './hold.mjs';
import {
  COIN,
  checkAddress,
  documentedExact,
  exact,
  flagRecord,
  memoFlag,
  memoValue,
  optionalExact,
  sameMemoFlag,
  stepOf,
} from './common.mjs';
import {
  EEA,
  allowlistCondition,
  bindConditions,
  contractCondition,
  entityCondition,
  keyRight,
  readEvidenceFile,
} from './evidence.mjs';
import { formatDecimal, isMultiple } from './decimal.mjs';
import { TYPED_READ_TOOL } from './typed-reads.mjs';
import { capUnproven, mainUsdt, sameMain, withdrawableUsdt } from './whitebit-withdrawable.mjs';

const VENUE = 'WhiteBIT';
// is_memo: the asset's flag, a JSON boolean in WhiteBIT's answer.
const IS_MEMO = { true: [true], false: [false] };
const EXCHANGE = 'whitebit';
const PLATFORM = 'WhiteBIT.com';
// WhiteBIT's compliance page: EEA accounts cannot deposit or withdraw USDT; EEA and Turkey deposits
// can be frozen for the travel rule. Both directions hold for both.
const EXCLUDED = new Set([...EEA, 'TR']);
const MIN_FIELD = 'WhiteBIT main-account/address required.minAmount';
const PUBLIC_MIN_FIELD = 'WhiteBIT public fee deposit.min_amount';
const FEE_SOURCE =
  'WhiteBIT public fee deposit.fixed and deposit.flex, equal to main-account/address required.fixedFee and required.flexFee';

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

/** One typed read on this profile; a failed read is a hold (the amount is unknown), never a guess. */
async function typed(read, alias, name) {
  try {
    return await read(TYPED_READ_TOOL, { account: alias, read: name });
  } catch (error) {
    if (error.hold) throw error;
    throw hold(
      'WITHDRAWABLE_UNREADABLE',
      `WhiteBIT's withdrawable amount cannot be shown: the ${name} read failed (${error.code ?? 'READ_FAILED'}: ` +
        `${error.message})`,
    );
  }
}

/**
 * The withdrawable USDT now: the main balance, the withdrawable-balance answer and the main balance
 * again (they must agree), bounded by lib/venues/whitebit-withdrawable.mjs.
 */
export async function readWithdrawable(read, alias) {
  const before = mainUsdt(await typed(read, alias, 'mainBalance'));
  const response = await typed(read, alias, 'withdrawableBalance');
  const after = mainUsdt(await typed(read, alias, 'mainBalance'));
  if (!sameMain(before, after)) {
    throw hold(
      'READS_DISAGREE',
      `the WhiteBIT USDT main balance changed while the withdrawable amount was read (main_balance ` +
        `${before.balance.text} → ${after.balance.text}, pending_deposit_amount ${before.pending.text} → ` +
        `${after.pending.text}); prepare again`,
    );
  }
  return withdrawableUsdt(before, response);
}

// WhiteBIT's references (docs.whitebit.com, read 2026-11-29):
// - public assets (asset-status-list): `limits` "Currency limits by each network. May be absent";
//   `limits.deposit.<net>` {min, max} ("`min` is the minimum applied to a crypto deposit on that
//   network"), `limits.withdraw.<net>` {min, max}; `min_deposit` "Currency-level minimum deposit amount.
//   When the response includes `limits`, a crypto deposit is checked against the network minimum in
//   `limits.deposit`, not against `min_deposit`"; `max_deposit` "Max deposit amount; 0 if unlimited";
//   `min_withdraw`, `max_withdraw` for the asset;
// - public fee (fee): crypto `deposit` / `withdraw` {max_amount ("May be absent ...; absence typically
//   indicates no upper limit applies"), min_amount ("May be absent"), fixed ("`null` if no fixed fee
//   applies"), flex ("`null` if no flexible fee applies"; {percent, min_fee, max_fee})};
// - signed address (get-cryptocurrency-deposit-address): `required` {fixedFee, flexFee {maxFee, minFee,
//   percent}, maxAmount ("Maximum deposit amount. Crediting a crypto deposit does not check this
//   maximum"), minAmount}.
// A maximum of "0" is WhiteBIT's value for none ("0 if unlimited"). Every other field that is present
// must be exact; a fee or a flex object that is missing or malformed is never zero.

const ZERO = 0n;

/** An optional maximum: absent, null, "" or "0" (WhiteBIT's none) is none; otherwise exact. */
function optionalMax(value, { code, field }) {
  const units = optionalExact(value, { code, venue: VENUE, field });
  return units === ZERO ? null : units;
}

/** The smallest of the named maxima (each {field, units|null}), or null when none binds. */
function smallest(maxima) {
  const binding = maxima.filter((item) => item.units !== null);
  if (binding.length === 0) return null;
  return binding.reduce((a, b) => (b.units < a.units ? b : a));
}

/** The asset's per-network limits for one direction, or null when `limits` (or the network) is absent. */
function networkLimits(asset, direction, id, code) {
  if (asset.limits === undefined) return null;
  const limits = asset.limits;
  if (!limits || typeof limits !== 'object' || Array.isArray(limits)) {
    throw hold(code, `WhiteBIT assets USDT limits is not an object of per-network limits`);
  }
  const forDirection = limits[direction];
  if (forDirection === undefined) return null;
  if (!forDirection || typeof forDirection !== 'object' || Array.isArray(forDirection)) {
    throw hold(code, `WhiteBIT assets USDT limits.${direction} is not an object of per-network limits`);
  }
  const entry = forDirection[id];
  if (entry === undefined) return null;
  if (!entry || typeof entry !== 'object' || Array.isArray(entry)) {
    throw hold(code, `WhiteBIT assets USDT limits.${direction}.${id} is not a {min, max} object`);
  }
  return entry;
}

/**
 * One flex (percentage) fee: `null` (the public rows' "no flexible fee") or an object with an exact
 * percent and minimum fee and an optional maximum fee. Returns whether it charges nothing.
 */
function flexIsZero(flex, { names, code, label, nullable }) {
  if (flex === null && nullable) return true;
  if (!flex || typeof flex !== 'object' || Array.isArray(flex)) {
    throw hold(
      code,
      `WhiteBIT ${label} is ${JSON.stringify(flex ?? null)}, not ${nullable ? 'null or ' : ''}a flex fee object`,
    );
  }
  const percent = documentedExact(flex, names.percent, {
    code,
    venue: VENUE,
    field: `${label}.${names.percent}`,
  });
  const min = documentedExact(flex, names.min, { code, venue: VENUE, field: `${label}.${names.min}` });
  const max = optionalExact(flex[names.max], { code, venue: VENUE, field: `${label}.${names.max}` });
  return percent === ZERO && min === ZERO && (max === null || max === ZERO);
}

const PUBLIC_FLEX = { percent: 'percent', min: 'min_fee', max: 'max_fee' };
const PRIVATE_FLEX = { percent: 'percent', min: 'minFee', max: 'maxFee' };

/** A public fee-row side (`deposit` or `withdraw`) as an object, or a hold. */
function feeSide(row, side, key, code) {
  const value = row[side];
  if (!value || typeof value !== 'object' || Array.isArray(value)) {
    throw hold(code, `the WhiteBIT fee row ${key} has no ${side} object`);
  }
  return value;
}

/** A public fixed fee: present, `null` (none) or exact. */
function publicFixed(sideRow, { code, label }) {
  if (!Object.hasOwn(sideRow, 'fixed')) {
    throw hold(code, `WhiteBIT ${label}.fixed is missing, so the fee is not shown (null would mean none)`);
  }
  return sideRow.fixed === null
    ? ZERO
    : exact(sideRow.fixed, { code, venue: VENUE, field: `${label}.fixed` });
}

/**
 * WhiteBIT's deposit fee on one network from both places it publishes it: the public fee row's `deposit`
 * (`fixed`, `flex`) and the signed address answer's `required` (`fixedFee`, `flexFee`). Both must be
 * present and well formed, both flex fees zero, and both fixed fees equal (`READS_DISAGREE`
 * otherwise). Returns the fixed fee in units.
 */
function depositFee(row, required, id) {
  const code = 'DEPOSIT_FEE_UNKNOWN';
  const key = `${COIN} (${id})`;
  const deposit = feeSide(row, 'deposit', key, code);
  const label = `fee row ${key} deposit`;
  const listed = publicFixed(deposit, { code, label });
  if (!Object.hasOwn(deposit, 'flex')) {
    throw hold(
      code,
      `WhiteBIT ${label}.flex is missing, so the percentage fee is not shown (null would mean none)`,
    );
  }
  const publicZero = flexIsZero(deposit.flex, {
    names: PUBLIC_FLEX,
    code,
    label: `${label}.flex`,
    nullable: true,
  });
  if (!required || typeof required !== 'object' || Array.isArray(required)) {
    throw hold(code, 'the WhiteBIT address answer has no required object (fees and minimum)');
  }
  const charged = documentedExact(required, 'fixedFee', { code, venue: VENUE, field: 'required.fixedFee' });
  if (!Object.hasOwn(required, 'flexFee')) {
    throw hold(code, 'WhiteBIT required.flexFee is missing, so the percentage fee is not shown');
  }
  const privateZero = flexIsZero(required.flexFee, {
    names: PRIVATE_FLEX,
    code,
    label: 'required.flexFee',
    nullable: false,
  });
  if (!publicZero || !privateZero) {
    throw hold(
      code,
      `WhiteBIT charges a percentage deposit fee on ${id} (${publicZero ? 'required.flexFee' : `${label}.flex`}), ` +
        'so the deposit fee is not exact',
    );
  }
  if (listed !== charged) {
    throw hold(
      'READS_DISAGREE',
      `WhiteBIT names two fixed deposit fees on ${id}: ${label}.fixed ${JSON.stringify(deposit.fixed)} and ` +
        `required.fixedFee ${JSON.stringify(required.fixedFee)}`,
    );
  }
  return charged;
}

/**
 * WhiteBIT's deposit minimum on one network, from every place it publishes one: the public network
 * limit `limits.deposit.<net>.min` (or, without one, the currency-level `min_deposit`), the public fee
 * row's `deposit.min_amount` and the signed answer's `required.minAmount`. Each present one binds; all
 * must agree (`READS_DISAGREE` otherwise); none means none is published. Returns {present, value, field}.
 */
function depositMinimum(asset, required, row, id) {
  const code = 'DESTINATION_FIELD_UNREADABLE';
  const limit = networkLimits(asset, 'deposit', id, code);
  const sources = [
    limit
      ? { field: `WhiteBIT public assets limits.deposit.${id}.min`, value: limit.min }
      : { field: 'WhiteBIT public assets min_deposit', value: asset.min_deposit },
    { field: PUBLIC_MIN_FIELD, value: row?.deposit?.min_amount },
    { field: MIN_FIELD, value: required?.minAmount },
  ]
    .map((item) => ({ ...item, units: optionalExact(item.value, { code, venue: VENUE, field: item.field }) }))
    .filter((item) => item.units !== null);
  if (sources.length === 0) {
    return { present: false, value: undefined, field: sourcesField([MIN_FIELD, PUBLIC_MIN_FIELD]) };
  }
  const [first] = sources;
  const other = sources.find((item) => item.units !== first.units);
  if (other) {
    throw hold(
      'READS_DISAGREE',
      `WhiteBIT names different deposit minimums on ${id}: ` +
        sources.map((item) => `${item.field} ${JSON.stringify(item.value)}`).join(', '),
    );
  }
  return { present: true, value: first.value, field: sourcesField(sources.map((item) => item.field)) };
}

/**
 * The public deposit minimum on one network (`limits.deposit.<net>.min`, or without it `min_deposit`, and
 * the fee row's `deposit.min_amount`): the largest one present, as {units, field}, or null. It binds the
 * incoming deposit; the reconciled minimum (with the signed `required.minAmount`) still binds the credit.
 */
function publicDepositMinimum(asset, row, id) {
  const code = 'DESTINATION_FIELD_UNREADABLE';
  const limit = networkLimits(asset, 'deposit', id, code);
  const present = [
    limit
      ? { field: `public assets limits.deposit.${id}.min`, value: limit.min }
      : { field: 'public assets min_deposit', value: asset.min_deposit },
    { field: 'public fee deposit.min_amount', value: row?.deposit?.min_amount },
  ]
    .map((item) => ({ ...item, units: optionalExact(item.value, { code, venue: VENUE, field: item.field }) }))
    .filter((item) => item.units !== null);
  if (present.length === 0) return null;
  return present.reduce((a, b) => (b.units > a.units ? b : a));
}

function sourcesField(fields) {
  return fields.length === 1 ? fields[0] : `${fields.join(' and ')} (equal)`;
}

/**
 * The public per-deposit maxima on one network (`limits.deposit.<net>.max`, the fee row's
 * `deposit.max_amount`, the asset's `max_deposit`): the smallest one that binds, or null. The signed
 * `required.maxAmount` is not among them: WhiteBIT says crediting a crypto deposit does not check it.
 */
function depositCap(asset, row, id) {
  const code = 'DESTINATION_FIELD_UNREADABLE';
  const limit = networkLimits(asset, 'deposit', id, code);
  return smallest(
    [
      { field: `limits.deposit.${id}.max`, value: limit?.max },
      { field: `fee row deposit.max_amount`, value: row?.deposit?.max_amount },
      { field: 'max_deposit', value: asset.max_deposit },
    ].map((item) => ({ ...item, units: optionalMax(item.value, { code, field: item.field }) })),
  );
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
   * WhiteBIT documents no read of a key's own permissions (its API reference lists none for a main
   * account key; ccxt 4.5.85 has none either). The key's withdrawal right is a one-time enrollment
   * fact: the operator evidence bound to this key and role, read again on every call (`volatile`): a
   * stale, missing, unimported or unbound line is "unknown", never a right.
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
      note: 'WhiteBIT has no key-permission read; the withdrawal right is a one-time enrollment fact',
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

  /**
   * The public USDT asset entry and USDT fee rows, through the typed reads that narrow WhiteBIT's full
   * lists to USDT inside the profile process (lib/venues/typed-reads.mjs): a list of every currency is
   * larger than ccxt-mcp returns, and it would cut it as a whole.
   */
  async networkData(read, alias, network) {
    const assets = await read(TYPED_READ_TOOL, { account: alias, read: 'usdtAsset' });
    const fees = await read(TYPED_READ_TOOL, { account: alias, read: 'usdtFees' });
    if (!fees || typeof fees !== 'object' || Array.isArray(fees) || fees.notAnObject) {
      throw hold('BAD_RESPONSE', 'the WhiteBIT fee list is not the documented object of fee rows');
    }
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
    // ccxt 4.5.85 sets no unified network for WhiteBIT (the response names no chain; the request's
    // `network` is the chain evidence): unset is no claim, and an explicit other network holds.
    if (gated?.network !== undefined && gated.network !== null && gated.network !== network.code) {
      throw hold(
        'WRONG_CHAIN',
        `WhiteBIT answered the address read for network ${JSON.stringify(gated.network)}, not ${network.code}`,
      );
    }
    const info = gated?.info;
    const account = info?.account;
    if (!account || typeof account !== 'object' || Array.isArray(account)) {
      throw hold('BAD_RESPONSE', 'the WhiteBIT address response has no account object');
    }
    if (!info.required || typeof info.required !== 'object') {
      throw hold('BAD_RESPONSE', 'the WhiteBIT address response has no required object (fees and minimum)');
    }
    // WhiteBIT adds `memo` only when the currency needs one. `is_memo` is the asset's flag, a JSON
    // boolean in WhiteBIT's answer: missing, null, a string or a number shows neither, false included
    // (MEMO_FLAG_UNKNOWN). TON deposits on WhiteBIT need a memo whatever the flag says, so a TON address
    // without one holds, as does any chain while is_memo is true.
    const isMemo = memoFlag(asset, 'is_memo', { venue: VENUE, network, forms: IS_MEMO });
    // A returned memo is a required one, so an empty memo is a missing memo, whatever the unified tag
    // says (the pinned parser reads "" as unset; an explicit unified "" is no memo either).
    if (account.memo === '') {
      throw hold(
        'MEMO_REQUIRED_MISSING',
        `WhiteBIT adds memo only when the currency needs one, and it is empty on this ${network.label} address response`,
      );
    }
    const memo = account.memo === undefined ? null : memoValue(account.memo, { field: 'memo', venue: VENUE });
    if ((network.code === 'TON' || isMemo) && memo === null) {
      throw hold(
        'MEMO_REQUIRED_MISSING',
        `a WhiteBIT USDT deposit on ${network.label} needs a memo, and the address response has none`,
      );
    }
    checkAddress(network, account.address, VENUE);
    if (gated.address !== account.address) {
      throw hold('READS_DISAGREE', 'the WhiteBIT unified address differs from its raw account.address');
    }
    if ((gated.tag ?? null) !== (account.memo ?? null)) {
      throw hold('READS_DISAGREE', 'the WhiteBIT unified tag differs from its raw account.memo');
    }
    const minimum = depositMinimum(asset, info.required, row, id);
    return {
      address: account.address,
      memo,
      memoFlag: flagRecord(VENUE, 'is_memo', isMemo),
      venueNetwork: id,
      required: info.required,
      conditions,
      reads: [
        'usdtAsset (GET /api/v4/public/assets)',
        'usdtFees (GET /api/v4/public/fee)',
        'fetchDepositAddress',
      ],
      lands: 'Main (WhiteBIT; deposits credit the main balance)',
      depositMinimum: describeMinimum({
        exchange: EXCHANGE,
        coin: COIN,
        networkLabel: network.label,
        published: { present: minimum.present, value: minimum.value },
        field: minimum.field,
      }),
    };
  },

  /**
   * B's deposit facts: the fixed fee both answers publish (no percentage fee), the minimum every answer
   * that names one agrees on (on the conservative credit), and the public limits on the incoming deposit
   * itself (`incoming`): the smallest public per-deposit maximum and the public minimum, both applied to
   * every amount that could reach the address before WhiteBIT's fee, never to the credit after it.
   */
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
    sameMemoFlag(recipient, asset, 'is_memo', { venue: VENUE, network, forms: IS_MEMO });
    const required = recipient?.required;
    const fixed = depositFee(row, required, id);
    const cap = depositCap(asset, row, id);
    const publicMin = publicDepositMinimum(asset, row, id);
    const source = depositMinimum(asset, required, row, id);
    const { depositMin, minimum } = resolveMinimum({
      exchange: EXCHANGE,
      coin: COIN,
      networkLabel: network.label,
      published: { present: source.present, value: source.value },
      field: source.field,
    });
    return {
      depositEnabled: true,
      depositFee: { value: formatDecimal(fixed), source: FEE_SOURCE },
      inboundCap:
        cap === null
          ? 'none (public limits, deposit.max_amount and max_deposit name no maximum)'
          : `${formatDecimal(cap.units)} USDT per deposit reaching the address (public ${cap.field})`,
      // WhiteBIT's public limits bind the incoming deposit (lib/broker/native.mjs incomingLimits).
      depositMax: null,
      incoming: {
        min: publicMin === null ? null : { units: publicMin.units, field: `WhiteBIT ${publicMin.field}` },
        max: cap === null ? null : { units: cap.units, field: `WhiteBIT public ${cap.field}` },
      },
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
    const key = `${COIN} (${id})`;
    const code = 'SOURCE_FIELDS';
    const withdraw = feeSide(row, 'withdraw', key, code);
    const label = `fee row ${key} withdraw`;
    const fee = publicFixed(withdraw, { code, label });
    if (!Object.hasOwn(withdraw, 'flex')) {
      throw hold(
        code,
        `WhiteBIT ${label}.flex is missing, so the percentage fee is not shown (null would mean none)`,
      );
    }
    if (!flexIsZero(withdraw.flex, { names: PUBLIC_FLEX, code, label: `${label}.flex`, nullable: true })) {
      throw hold(
        'FEE_NOT_EXACT',
        `WhiteBIT charges a percentage withdrawal fee on ${id}, so the fee is not exact`,
      );
    }
    // Every published minimum binds (the largest decides); at least one must be published.
    const limit = networkLimits(asset, 'withdraw', id, code);
    const minima = [
      { field: `${label}.min_amount`, value: withdraw.min_amount },
      { field: `assets limits.withdraw.${id}.min`, value: limit?.min },
      { field: 'assets min_withdraw', value: asset.min_withdraw },
    ]
      .map((item) => ({
        ...item,
        units: optionalExact(item.value, { code, venue: VENUE, field: item.field }),
      }))
      .filter((item) => item.units !== null);
    if (minima.length === 0) {
      throw hold(code, `WhiteBIT publishes no withdrawal minimum for USDT on ${id}`);
    }
    const min = minima.reduce((a, b) => (b.units > a.units ? b : a)).units;
    // Every published maximum binds (the smallest decides); absent or "0" is none.
    const cap = smallest(
      [
        { field: `${label}.max_amount`, value: withdraw.max_amount },
        { field: `assets limits.withdraw.${id}.max`, value: limit?.max },
        { field: 'assets max_withdraw', value: asset.max_withdraw },
      ].map((item) => ({ ...item, units: optionalMax(item.value, { code, field: item.field }) })),
    );
    const max = cap === null ? null : cap.units;
    const step = stepOf(asset.currency_precision, { venue: VENUE, field: 'USDT currency_precision' });
    if (!isMultiple(fee, step)) {
      throw hold('SOURCE_FIELDS', `WhiteBIT withdraw.fixed is finer than its precision`);
    }
    const bound = await readWithdrawable(read, alias);
    return {
      fee,
      feeAsset: COIN,
      // WhiteBIT: "If you want fee to be added to the specified amount, you need to use" withdraw-pay;
      // ccxt sends /main-account/withdraw, so the fee comes out of the amount.
      feeModel: 'included',
      min,
      max,
      step,
      // Above `free` a withdrawal is short; above the proven account bound it is not planned (routeCheck).
      wallets: [{ wallet: 'main', free: bound.free }],
      withdrawable: bound,
      facts: { withdrawable: bound.facts },
      conditions: bindConditions(answer, conditions),
      evidence: answer,
      fields:
        'public assets networks.withdraws, can_withdraw, currency_precision, limits.withdraw, min_withdraw, ' +
        'max_withdraw; fee row is_withdrawal, is_api_withdrawal, withdraw.fixed, withdraw.flex, withdraw.min_amount, ' +
        'withdraw.max_amount; main-account/balance main_balance ' +
        'and pending_deposit_amount; main-account/withdrawable-balance',
    };
  },

  /**
   * On the chosen recipient and amount: the account's allowlist must let the withdrawal through (off,
   * or on with this recipient listed), and the debit must be inside the proven account-limit bound.
   */
  routeCheck({ recipient, network, amount, src }) {
    const allowlist = allowlistCondition(src.evidence.record, {
      venue: EXCHANGE,
      label: VENUE,
      recipient,
      network,
      now: Date.now(),
    });
    if (amount > src.withdrawable.cap) throw capUnproven(amount, src.withdrawable);
    return bindConditions(src.evidence, [allowlist]);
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
