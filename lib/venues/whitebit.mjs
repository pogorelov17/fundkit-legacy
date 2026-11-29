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
//   the card and after the approval, the amount is read again the same way (`sourceRecheck`).

import { describeMinimum, resolveMinimum } from './minimum.mjs';
import { hold } from './hold.mjs';
import { COIN, checkAddress, exact, memoValue, optionalExact, stepOf } from './common.mjs';
import {
  EEA,
  allowlistCondition,
  bindConditions,
  contractCondition,
  entityCondition,
  keyRight,
  readEvidenceFile,
} from './evidence.mjs';
import { formatDecimal, isMultiple, parseDecimal } from './decimal.mjs';
import { TYPED_READ_TOOL } from './typed-reads.mjs';
import { capUnproven, mainUsdt, sameMain, withdrawableUsdt } from './whitebit-withdrawable.mjs';

const VENUE = 'WhiteBIT';
const EXCHANGE = 'whitebit';
const PLATFORM = 'WhiteBIT.com';
// WhiteBIT's compliance page: EEA accounts cannot deposit or withdraw USDT; EEA and Turkey deposits
// can be frozen for the travel rule. Both directions hold for both.
const EXCLUDED = new Set([...EEA, 'TR']);
const MIN_FIELD = 'WhiteBIT main-account/address required.minAmount';
const PUBLIC_MIN_FIELD = 'WhiteBIT public fee deposit.min_amount';
const FEE_SOURCE = 'WhiteBIT main-account/address required.fixedFee and required.flexFee';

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

/**
 * WhiteBIT's deposit minimum on one network, from both places it documents one: the address answer's
 * `required.minAmount` and the public fee row's `deposit.min_amount`. Either one alone binds; both must
 * agree (`READS_DISAGREE` otherwise); neither means none is published. Returns {present, value, field}.
 */
function depositMinimum(required, row, id) {
  const minAmount = required?.minAmount;
  const publicMin = row?.deposit?.min_amount;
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
  if (published !== null && listed !== null) {
    return { present: true, value: minAmount, field: `${MIN_FIELD} and ${PUBLIC_MIN_FIELD} (equal)` };
  }
  if (published !== null) return { present: true, value: minAmount, field: MIN_FIELD };
  if (listed !== null) return { present: true, value: publicMin, field: PUBLIC_MIN_FIELD };
  return { present: false, value: undefined, field: `${MIN_FIELD} or ${PUBLIC_MIN_FIELD}` };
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
    const minimum = depositMinimum(info.required, row, id);
    return {
      address: account.address,
      memo,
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
    const source = depositMinimum(required, row, id);
    const { depositMin, minimum } = resolveMinimum({
      exchange: EXCHANGE,
      coin: COIN,
      networkLabel: network.label,
      published: { present: source.present, value: source.value },
      field: source.field,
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
        'public assets networks.withdraws, can_withdraw, currency_precision; fee row is_withdrawal, is_api_withdrawal, ' +
        'withdraw.fixed, withdraw.flex, withdraw.min_amount, withdraw.max_amount; main-account/balance main_balance ' +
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

  /**
   * Before the card and after the approval, through the plan profile: the withdrawable USDT read again
   * must still cover the plan's debit, both the free USDT and the proven account bound. Resolves null,
   * or {reason, detail} (nothing is sent).
   */
  async sourceRecheck(read, alias, plan) {
    const fail = (detail) => ({ reason: 'SOURCE_RECHECK_FAILED', detail });
    const debit = parseDecimal(plan.debit?.max ?? '');
    if (debit === null) return fail('the plan has no exact debit');
    let bound;
    try {
      bound = await readWithdrawable(read, alias);
    } catch (error) {
      return fail(`${error.code ?? 'READ_FAILED'}: ${error.message}`);
    }
    if (debit > bound.free) {
      return fail(
        `WhiteBIT now shows ${formatDecimal(bound.free)} USDT free to withdraw (main ${bound.facts.mainBalance}, ` +
          `pending ${bound.facts.pendingDeposit}, assets.USDT ${bound.facts.assetsUsdt}), less than the ` +
          `debit ${plan.debit.max}`,
      );
    }
    if (debit > bound.cap) return fail(capUnproven(debit, bound).message);
    return null;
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
