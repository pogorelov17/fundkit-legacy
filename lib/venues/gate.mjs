// Gate native adapter (references/recipients.md#gate, references/exchanges.md#gate-as-recipient).
//
// Network data: GET /wallet/currency_chains?currency=USDT (public) per chain, and the account's
// GET /wallet/withdraw_status?currency=USDT for the currency-level `deposit` fee and the per-chain
// withdrawal fees and minimum. Recipient: GET /wallet/deposit_address?currency=USDT, which Gate
// titles "Generate currency deposit address": a provisioning read, forwarded only when the operator
// started the session with --allow-provisioning gate. Its `multichain_addresses` list every chain:
// exactly one eligible row (obtain_failed 0) for the chain. ccxt's fetchDepositAddress (the same
// request) must agree when it answers; one failed entry makes it fail for every chain, and the raw
// row then stands alone.

import { formatDecimal, parseDecimal } from './decimal.mjs';
import { describeMinimum, resolveMinimum } from './minimum.mjs';
import { hold } from './hold.mjs';
import { bindConditions, keyRight } from './evidence.mjs';
import {
  COIN,
  checkAddress,
  checkContract,
  exact,
  freeUsdt,
  memoValue,
  only,
  optionalExact,
  requireFlaggedMemo,
} from './common.mjs';

const VENUE = 'Gate';
const MIN_FIELD = 'Gate deposit_address min_deposit_amount';
const GATE_STEP = parseDecimal('0.0001'); // ccxt 4.5.85 rounds Gate withdrawals to 0.0001 (nearest)

const isZeroFlag = (value) => value === 0 || value === '0';
const isOneFlag = (value) => value === 1 || value === '1';

export const gate = {
  exchange: 'gate',
  label: VENUE,
  supportedNetworks: ['TRC20', 'BEP20', 'ERC20', 'TON'],

  async keyCheck(read, alias) {
    const data = await read('call_implicit_get', {
      exchange: 'gate',
      account: alias,
      method: 'privateAccountGetDetail',
    });
    if (!data || typeof data !== 'object' || Array.isArray(data)) {
      throw hold('KEY_CHECK_FAILED', 'the Gate key check returned no account detail');
    }
    // Gate's key read has no permission fields, so the withdrawal right is operator evidence: the
    // record bound to this key and role whose account ID is the user_id this key check showed (the
    // session compares them). Read again on every key check (`volatile`); without it, unknown.
    let evidence;
    try {
      const answer = await read.evidence();
      evidence = keyRight(answer.record, { venue: 'gate', label: VENUE, now: Date.now() });
      if (evidence.condition) [evidence.condition] = bindConditions(answer, [evidence.condition]);
    } catch (error) {
      if (!error.hold) throw error;
      evidence = { right: 'unknown', reason: error.message, evidence: error.code };
    }
    return {
      method: 'privateAccountGetDetail',
      rights: { ipWhitelist: data.ip_whitelist ?? null, keyMode: data.key?.mode ?? null },
      withdrawRight: evidence.right,
      ...(evidence.reason ? { withdrawRightReason: evidence.reason } : {}),
      ...(evidence.evidence ? { withdrawRightEvidence: evidence.evidence } : {}),
      ...(evidence.condition ? { condition: evidence.condition } : {}),
      volatile: true,
    };
  },

  withdrawRight(keyFacts) {
    const right = keyFacts?.withdrawRight;
    return right === 'granted' || right === 'denied' ? right : 'unknown';
  },

  canWithdraw(keyFacts) {
    return this.withdrawRight(keyFacts) === 'granted';
  },

  async chainRow(read, alias, network) {
    const rows = await read('call_implicit_get', {
      exchange: 'gate',
      account: alias,
      method: 'publicWalletGetCurrencyChains',
      params: { currency: COIN },
    });
    if (!Array.isArray(rows)) throw hold('BAD_RESPONSE', 'Gate currency_chains is not a list');
    const id = network.ids.gate;
    const row = only(
      rows.filter((entry) => entry?.chain === id),
      `Gate USDT chain ${id} in currency_chains`,
    );
    checkContract(network, row.contract_address, VENUE, `${id} contract_address`);
    return row;
  },

  async withdrawStatus(read, alias) {
    const rows = await read('call_implicit_get', {
      exchange: 'gate',
      account: alias,
      method: 'privateWalletGetWithdrawStatus',
      params: { currency: COIN },
    });
    if (!Array.isArray(rows)) throw hold('BAD_RESPONSE', 'Gate withdraw_status is not a list');
    return only(
      rows.filter((row) => row?.currency === COIN),
      'Gate USDT row in withdraw_status',
    );
  },

  async recipient(read, alias, network) {
    const id = network.ids.gate;
    const chain = await this.chainRow(read, alias, network);
    if (!isZeroFlag(chain.is_disabled) || !isZeroFlag(chain.is_deposit_disabled)) {
      throw hold('DEPOSIT_DISABLED', `Gate has USDT deposits on ${id} disabled now`);
    }
    const raw = await read('call_implicit_get', {
      exchange: 'gate',
      account: alias,
      method: 'privateWalletGetDepositAddress',
      params: { currency: COIN },
    });
    if (raw?.currency !== COIN) {
      throw hold(
        'WRONG_COIN',
        `Gate answered the address read for ${raw?.currency ?? 'no currency'}, not USDT`,
      );
    }
    if (!Array.isArray(raw.multichain_addresses)) {
      throw hold('BAD_RESPONSE', 'Gate deposit_address has no multichain_addresses list');
    }
    const all = raw.multichain_addresses;
    const forChain = all.filter((entry) => entry?.chain === id);
    const entry = only(
      forChain.filter((item) => isZeroFlag(item.obtain_failed)),
      `eligible Gate USDT address on ${id} (obtain_failed 0)`,
    );
    if (forChain.length > 1) {
      throw hold('AMBIGUOUS_ROWS', `${forChain.length} Gate rows for ${id}; exactly one is required`);
    }
    const memo = memoValue(entry.payment_id, { field: 'payment_id', venue: VENUE });
    requireFlaggedMemo(isOneFlag(chain.is_tag), memo, { venue: VENUE, network });
    checkAddress(network, entry.address, VENUE);
    const reads = ['publicWalletGetCurrencyChains', 'privateWalletGetDepositAddress'];
    let gated = null;
    try {
      gated = await read('call_read_method', {
        exchange: 'gate',
        account: alias,
        method: 'fetchDepositAddress',
        args: [COIN],
        params: { network: network.code },
        includeInfo: true,
      });
    } catch (error) {
      // ccxt validates every entry of the response; one with obtain_failed 1 makes it fail for every
      // chain. Only then does the raw row stand alone.
      if (!all.some((item) => !isZeroFlag(item?.obtain_failed))) throw error;
    }
    if (gated) {
      reads.push('fetchDepositAddress');
      if (gated.address !== entry.address || (gated.tag || null) !== memo || gated.info?.chain !== id) {
        throw hold('READS_DISAGREE', 'Gate gated and raw address reads disagree');
      }
    }
    // Gate's minimum is currency-level; it is this chain's only when the list has exactly one row,
    // for this chain, eligible.
    const single = all.length === 1;
    const published = Object.hasOwn(raw, 'min_deposit_amount');
    return {
      address: entry.address,
      memo,
      venueNetwork: id,
      reads,
      lands: 'Spot (Gate has no separate funding wallet)',
      gateMinimum: { single, published, value: raw.min_deposit_amount },
      depositMinimum: describeMinimum({
        exchange: 'gate',
        coin: COIN,
        networkLabel: network.label,
        published: { present: single && published, value: raw.min_deposit_amount },
        field: MIN_FIELD,
      }),
    };
  },

  async destination(read, alias, network, recipient) {
    const chain = await this.chainRow(read, alias, network);
    if (!isZeroFlag(chain.is_disabled) || !isZeroFlag(chain.is_deposit_disabled)) {
      throw hold('DEPOSIT_DISABLED', `Gate has USDT deposits on ${network.ids.gate} disabled now`);
    }
    const status = await this.withdrawStatus(read, alias);
    if (!Object.hasOwn(status, 'deposit')) {
      throw hold(
        'DEPOSIT_FEE_UNKNOWN',
        'Gate withdraw_status has no deposit fee field, so the deposit fee is unknown',
      );
    }
    const depositFee = exact(status.deposit, {
      code: 'DEPOSIT_FEE_UNKNOWN',
      venue: VENUE,
      field: 'withdraw_status.deposit',
    });
    const fact = recipient?.gateMinimum ?? { single: false, published: false };
    let contrary = null;
    let uninterpreted;
    if (!fact.single && fact.published) {
      const units = parseDecimal(fact.value);
      if (units === null) {
        throw hold(
          'DESTINATION_FIELD_UNREADABLE',
          `Gate min_deposit_amount is not an exact decimal (${JSON.stringify(fact.value ?? null)})`,
        );
      }
      contrary = { units, field: MIN_FIELD, raw: fact.value };
      uninterpreted = { [MIN_FIELD]: fact.value };
    }
    const { depositMin, minimum } = resolveMinimum({
      exchange: 'gate',
      coin: COIN,
      networkLabel: network.label,
      published: { present: fact.single && fact.published, value: fact.value },
      field: MIN_FIELD,
      uninterpreted,
    });
    return {
      depositEnabled: true,
      depositFee: {
        value: formatDecimal(depositFee),
        source: 'Gate withdraw_status.deposit ("Deposit fee", currency-level)',
      },
      inboundCap: null,
      depositMin,
      minimum,
      contrary,
    };
  },

  async source(read, alias, network) {
    const id = network.ids.gate;
    const chain = await this.chainRow(read, alias, network);
    if (!isZeroFlag(chain.is_disabled) || !isZeroFlag(chain.is_withdraw_disabled)) {
      throw hold('WITHDRAW_DISABLED', `Gate has USDT withdrawals on ${id} disabled now`);
    }
    const status = await this.withdrawStatus(read, alias);
    const fee = exact(status.withdraw_fix_on_chains?.[id], {
      venue: VENUE,
      field: `withdraw_fix_on_chains.${id}`,
    });
    const percent = String(status.withdraw_percent_on_chains?.[id] ?? '').replace(/%$/, '');
    if (parseDecimal(percent) !== 0n) {
      throw hold(
        'FEE_NOT_EXACT',
        `Gate charges a percentage withdrawal fee on ${id}, so the fee is not exact`,
      );
    }
    const currencyMin = exact(status.withdraw_amount_mini, { venue: VENUE, field: 'withdraw_amount_mini' });
    const chainMin = optionalExact(chain.withdraw_amount_min, { venue: VENUE, field: 'withdraw_amount_min' });
    const min = chainMin !== null && chainMin > currencyMin ? chainMin : currencyMin;
    const limits = [
      optionalExact(status.withdraw_eachtime_limit, { venue: VENUE, field: 'withdraw_eachtime_limit' }),
      optionalExact(status.withdraw_day_limit_remain, { venue: VENUE, field: 'withdraw_day_limit_remain' }),
    ].filter((value) => value !== null);
    const max = limits.length ? limits.reduce((a, b) => (a < b ? a : b)) : null;
    const places = Number(chain.decimal);
    if (!Number.isInteger(places) || places < 0 || places > 12) {
      throw hold('SOURCE_FIELDS', `Gate decimal for ${id} is not a decimal-places count`);
    }
    const chainStep = 10n ** BigInt(12 - places);
    const step = chainStep > GATE_STEP ? chainStep : GATE_STEP;
    const free = await freeUsdt(read, { exchange: 'gate', account: alias, params: {} });
    return {
      fee,
      feeAsset: COIN,
      feeModel: 'unconfirmed',
      min,
      max,
      step,
      wallets: [{ wallet: 'spot', free }],
      fields:
        'currency_chains is_withdraw_disabled, withdraw_amount_min, decimal; withdraw_status withdraw_fix_on_chains, ' +
        'withdraw_percent_on_chains, withdraw_amount_mini, withdraw_eachtime_limit, withdraw_day_limit_remain',
    };
  },

  /**
   * Gate's withdrawal address book (GET /wallet/saved_address?currency=USDT&chain=<id>, pinned ccxt
   * `privateWalletGetSavedAddress`; references/exchanges.md, withdrawal whitelist evidence): exactly one
   * row with currency USDT, that chain, the recipient's address character for character (letter case
   * included), `tag` equal to the memo ("" for none) and `verified` "1". Throws a hold otherwise.
   */
  async savedAddress(read, alias, { address, memo, id }) {
    let rows;
    try {
      rows = await read('call_implicit_get', {
        exchange: 'gate',
        account: alias,
        method: 'privateWalletGetSavedAddress',
        params: { currency: COIN, chain: id },
      });
    } catch (error) {
      throw hold(
        'WHITELIST_UNREADABLE',
        `Gate's saved withdrawal addresses could not be read (${error.code ?? 'READ_FAILED'}); without the verified ` +
          'entry the withdrawal is not planned',
      );
    }
    if (!Array.isArray(rows)) {
      throw hold(
        'WHITELIST_UNREADABLE',
        'Gate saved_address did not answer the documented list of addresses',
      );
    }
    const matches = rows.filter(
      (row) =>
        row?.currency === COIN &&
        row?.chain === id &&
        row?.address === address &&
        (row?.tag ?? '') === (memo ?? ''),
    );
    if (matches.length === 0) {
      throw hold(
        'RECIPIENT_NOT_WHITELISTED',
        `Gate's saved withdrawal addresses have no USDT entry on ${id} for ${address}` +
          `${memo ? ` with memo ${memo}` : ' without a memo'} (character for character, letter case included). ` +
          'The operator saves and verifies it once on Gate (Withdrawal address management)',
      );
    }
    if (matches.length > 1) {
      throw hold(
        'AMBIGUOUS_ROWS',
        `${matches.length} Gate saved addresses match the recipient on ${id}; exactly one is required`,
      );
    }
    if (!isOneFlag(matches[0].verified)) {
      throw hold(
        'RECIPIENT_NOT_VERIFIED',
        `Gate's saved address for ${address} on ${id} is not verified (verified ${JSON.stringify(matches[0].verified ?? null)}, not "1")`,
      );
    }
    return { fact: `Gate saved_address ${id} ${address}${memo ? ` tag ${memo}` : ''} verified "1"` };
  },

  /** On the chosen recipient: the verified saved address must be there (no operator evidence). */
  async routeCheck({ read, alias, recipient, network }) {
    await this.savedAddress(read, alias, {
      address: recipient.address,
      memo: recipient.memo,
      id: network.ids.gate,
    });
    return [];
  },

  /** Before the card and after the approval: the verified saved address is read again. */
  async sourceRecheck(read, alias, plan) {
    try {
      await this.savedAddress(read, alias, {
        address: plan.recipient?.address,
        memo: plan.recipient?.memo,
        id: plan.network?.sourceId,
      });
      return null;
    } catch (error) {
      if (!error.hold) throw error;
      return { reason: 'SOURCE_RECHECK_FAILED', detail: `${error.code}: ${error.message}` };
    }
  },

  withdrawArgs({ alias, amount, recipient, network }) {
    return {
      account: alias,
      code: COIN,
      amount,
      address: recipient.address,
      ...(recipient.memo ? { tag: recipient.memo } : {}),
      network: network.code,
      params: {},
    };
  },
};
