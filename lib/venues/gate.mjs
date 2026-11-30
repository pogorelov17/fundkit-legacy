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

import { formatDecimal, parseDecimal, stepFromDecimals } from './decimal.mjs';
import { describeMinimum, resolveMinimum } from './minimum.mjs';
import { hold } from './hold.mjs';
import { bindConditions, keyRight } from './evidence.mjs';
import {
  COIN,
  checkAddress,
  checkContract,
  exact,
  freeUsdt,
  flagRecord,
  memoFlag,
  memoValue,
  only,
  optionalExact,
  requireFlaggedMemo,
  sameMemoFlag,
} from './common.mjs';

const VENUE = 'Gate';
// is_tag: 0 or 1 on Gate's currency_chains rows (live 2026-11-29: 1 on TON).
const IS_TAG = { true: [1], false: [0] };

// ccxt 4.5.85 parseDepositAddress reads `address` with safeString (missing, null and "" are undefined)
// and checkAddress (base Exchange, minFundingAddressLength 1) rejects an undefined address, one of a
// single repeated character, a shorter one or one with a space, with InvalidAddress.
const CCXT_MIN_ADDRESS_LENGTH = 1;

const ccxtUndefined = (address) => address === undefined || address === null || address === '';

function ccxtRejects(address) {
  if (ccxtUndefined(address)) return true;
  return new Set(address).size === 1 || address.length < CCXT_MIN_ADDRESS_LENGTH || address.includes(' ');
}

/**
 * Whether a failed gated read is exactly the pinned parser's rejection of another entry Gate marked as not
 * obtained, and nothing else. ccxt 4.5.85 parses every `multichain_addresses` entry with checkAddress in
 * list order; the first one it rejects ends the read with InvalidAddress, which ccxt-mcp 0.1.3 answers as
 * code EXCHANGE_ERROR, type InvalidAddress and ccxt's own message for that address. That entry must be
 * another row than the one chosen, marked explicitly `obtain_failed` 1 (or "1"). A timeout, an
 * unavailable venue, an authentication failure, any other code, type or message, an entry that is not an
 * object or whose address is not a string, and a missing or other marker are never this.
 */
export function gateFailedRowRejection(error, all, entry) {
  if (error?.code !== 'EXCHANGE_ERROR' || error.type !== 'InvalidAddress') return false;
  if (!all.every((item) => item !== null && typeof item === 'object' && !Array.isArray(item))) return false;
  if (
    !all.every(
      (item) => item.address === undefined || item.address === null || typeof item.address === 'string',
    )
  ) {
    return false;
  }
  const rejected = all.find((item) => ccxtRejects(item.address));
  if (!rejected || rejected === entry) return false;
  if (rejected.obtain_failed !== 1 && rejected.obtain_failed !== '1') return false;
  const message = ccxtUndefined(rejected.address)
    ? 'gate address is undefined'
    : `gate address is invalid or has less than ${CCXT_MIN_ADDRESS_LENGTH} characters: "${rejected.address}"`;
  return error.venueMessage === message;
}

const isZeroFlag = (value) => value === 0 || value === '0';

/** ccxt's safeString reading of the unified tag: missing, null and "" are unset (no memo claimed). */
function unifiedTagUnset(value) {
  return value === undefined || value === null || value === '';
}

/**
 * The gated read (ccxt fetchDepositAddress, a second read of the same endpoint) answered: it must name a
 * nonempty, valid recipient on the requested network that equals the raw row, and its own row (ccxt's
 * `info`, from the latest raw data) must be the chain's row, obtained (`obtain_failed` 0 or "0"), with the
 * same address and memo. A row Gate marks as not obtained is never evidence of a recipient.
 */
function gatedAgrees(gated, { entry, memo, network }) {
  const id = network.ids.gate;
  const disagree = (detail) => hold('READS_DISAGREE', `Gate gated and raw address reads disagree: ${detail}`);
  if (gated === null || typeof gated !== 'object' || Array.isArray(gated)) {
    throw hold('BAD_RESPONSE', 'the gated Gate address read answered without an address object');
  }
  // ccxt 4.5.85 leaves the unified currency unset on Gate (null over ccxt-mcp): no claim; any value is USDT.
  if (gated.currency !== undefined && gated.currency !== null && gated.currency !== COIN) {
    throw disagree(`the gated read is for ${JSON.stringify(gated.currency)}, not USDT`);
  }
  if (typeof gated.address !== 'string' || gated.address === '' || gated.address !== entry.address) {
    throw disagree(`the gated address is ${JSON.stringify(gated.address ?? null)}, not the raw row's`);
  }
  checkAddress(network, gated.address, VENUE);
  if (gated.network !== network.code) {
    throw disagree(
      `the gated read is for network ${JSON.stringify(gated.network ?? null)}, not ${network.code}`,
    );
  }
  const info = gated.info;
  if (info === null || typeof info !== 'object' || Array.isArray(info) || info.chain !== id) {
    throw disagree(`the gated read's own row is not the ${id} row`);
  }
  if (!isZeroFlag(info.obtain_failed)) {
    throw disagree(
      `the gated read's own ${id} row is marked obtain_failed ${JSON.stringify(info.obtain_failed ?? null)}, ` +
        'not 0: Gate did not obtain that address, so it is no recipient',
    );
  }
  if (info.address !== entry.address) throw disagree(`the gated read's own ${id} row names another address`);
  // Its own row is raw data too: payment_id is read with the raw row's validator (a string, "" for none;
  // missing, null, another type or whitespace holds) and must be the raw row's memo exactly.
  let own;
  try {
    own = memoValue(info.payment_id, { field: 'payment_id', venue: VENUE });
  } catch (error) {
    if (!error.hold) throw error;
    throw disagree(
      `the gated read's own ${id} row has payment_id ${Object.hasOwn(info, 'payment_id') ? JSON.stringify(info.payment_id) : 'missing'} ` +
        `(${error.message})`,
    );
  }
  if (own !== memo) {
    throw disagree(
      `the gated read's own ${id} row has payment_id ${JSON.stringify(info.payment_id)}, not the raw row's ` +
        `memo ${JSON.stringify(memo)}`,
    );
  }
  // The unified tag (ccxt's safeString of payment_id) may be unset only for a raw "", else the memo exactly.
  if (memo === null ? !unifiedTagUnset(gated.tag) : gated.tag !== memo) {
    throw disagree(
      `the gated read's memo (unified tag ${JSON.stringify(gated.tag ?? null)}) is not the raw row's ` +
        `${JSON.stringify(memo)}`,
    );
  }
}

const MIN_FIELD = 'Gate deposit_address min_deposit_amount';
const GATE_STEP = parseDecimal('0.0001'); // ccxt 4.5.85 rounds Gate withdrawals to 0.0001 (nearest)
// GET /wallet/saved_address pages: `limit` "Maximum number returned, up to 100", `page` from 1.
const SAVED_PAGE_SIZE = 100;
const SAVED_MAX_PAGES = 50;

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
    // is_tag: 0 or 1 on Gate's currency_chains rows (live 2026-11-29: 1 on TON); missing or another
    // value shows nothing (MEMO_FLAG_UNKNOWN), never "no memo".
    const isTag = memoFlag(chain, 'is_tag', { venue: VENUE, network, forms: IS_TAG });
    requireFlaggedMemo(isTag, memo, { venue: VENUE, network });
    checkAddress(network, entry.address, VENUE);
    const reads = ['publicWalletGetCurrencyChains', 'privateWalletGetDepositAddress'];
    let answered = false;
    let gated;
    try {
      gated = await read('call_read_method', {
        exchange: 'gate',
        account: alias,
        method: 'fetchDepositAddress',
        args: [COIN],
        params: { network: network.code },
        includeInfo: true,
      });
      answered = true;
    } catch (error) {
      // ccxt validates every entry of the response; one Gate marks obtain_failed 1 makes it fail for every
      // chain. Only that exact rejection lets the raw row stand alone; every other failure holds.
      if (!gateFailedRowRejection(error, all, entry)) throw error;
    }
    // A read that answers is evidence only as a whole recipient that agrees: never skipped as "no answer".
    if (answered) {
      gatedAgrees(gated, { entry, memo, network });
      reads.push('fetchDepositAddress');
    }
    // Gate's minimum is currency-level; it is this chain's only when the list has exactly one row,
    // for this chain, eligible.
    const single = all.length === 1;
    const published = Object.hasOwn(raw, 'min_deposit_amount');
    return {
      address: entry.address,
      memo,
      memoFlag: flagRecord(VENUE, 'is_tag', isTag),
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
    sameMemoFlag(recipient, chain, 'is_tag', { venue: VENUE, network, forms: IS_TAG });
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
      exact(status.withdraw_eachtime_limit, { venue: VENUE, field: 'withdraw_eachtime_limit' }),
      exact(status.withdraw_day_limit_remain, { venue: VENUE, field: 'withdraw_day_limit_remain' }),
    ];
    const max = limits.length ? limits.reduce((a, b) => (a < b ? a : b)) : null;
    const chainStep = stepFromDecimals(chain.decimal);
    if (chainStep === null) {
      throw hold(
        'SOURCE_FIELDS',
        `Gate decimal for ${id} is ${JSON.stringify(chain.decimal ?? null)}, not a decimal-places count`,
      );
    }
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
   * Gate's withdrawal address book (GET /wallet/saved_address?currency=USDT&chain=<id>&limit=100&page=<n>,
   * pinned ccxt `privateWalletGetSavedAddress`; references/exchanges.md, withdrawal whitelist evidence),
   * read page by page: Gate answers at most `limit` ("Maximum number returned, up to 100") rows per page
   * and names no total, so the book is complete only at a page shorter than the limit (an empty page
   * included). Across all pages exactly one row must have currency USDT, that chain, the recipient's
   * address character for character (letter case included) and `tag` equal to the memo ("" for none),
   * and it must be `verified` "1"; the same entry on two pages (the book changed while it was read) holds
   * like two entries. A failed or off-schema page, or a book longer than SAVED_MAX_PAGES pages, holds.
   */
  async savedAddress(read, alias, { address, memo, id }) {
    const rows = [];
    for (let page = 1; ; page += 1) {
      if (page > SAVED_MAX_PAGES) {
        throw hold(
          'WHITELIST_UNREADABLE',
          `Gate's saved withdrawal addresses on ${id} did not end within ${SAVED_MAX_PAGES} pages of ` +
            `${SAVED_PAGE_SIZE}, so the book is not shown complete`,
        );
      }
      let answer;
      try {
        answer = await read('call_implicit_get', {
          exchange: 'gate',
          account: alias,
          method: 'privateWalletGetSavedAddress',
          params: { currency: COIN, chain: id, limit: String(SAVED_PAGE_SIZE), page: String(page) },
        });
      } catch (error) {
        throw hold(
          'WHITELIST_UNREADABLE',
          `page ${page} of Gate's saved withdrawal addresses could not be read (${error.code ?? 'READ_FAILED'}); ` +
            'without the whole book the withdrawal is not planned',
        );
      }
      if (!Array.isArray(answer) || answer.length > SAVED_PAGE_SIZE) {
        throw hold(
          'WHITELIST_UNREADABLE',
          `page ${page} of Gate saved_address did not answer the documented list of at most ${SAVED_PAGE_SIZE} addresses`,
        );
      }
      rows.push(...answer);
      if (answer.length < SAVED_PAGE_SIZE) break;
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

  /**
   * On the chosen recipient: the verified saved address must be there (no operator evidence). Prepare and
   * every recheck before the withdrawal (lib/broker/native.mjs) read it the same way.
   */
  async routeCheck({ read, alias, recipient, network }) {
    await this.savedAddress(read, alias, {
      address: recipient.address,
      memo: recipient.memo,
      id: network.ids.gate,
    });
    return [];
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
