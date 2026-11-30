// OKX native adapter (references/recipients.md#okx, references/exchanges.md).
//
// Network data: the raw currency rows of GET /api/v5/asset/currencies?ccy=USDT, one per chain
// (`USDT-TRC20`, `USDT-BSC`, `USDT-ERC20`, `USDT-TON`). Not fetchDepositWithdrawFee: its `info`
// keeps only the last chain's row. Recipient: the gated fetchDepositAddress (one GET
// /api/v5/asset/deposit-address?ccy=USDT) and the same endpoint raw, which lists every chain of the
// currency; rows for the chain with `selected: true`, exactly one, equal in both reads.

import { describeMinimum, resolveMinimum } from './minimum.mjs';
import { hold } from './hold.mjs';
import { codedError } from '../util.mjs';
import { decimalText, formatDecimal, ulpOf } from './decimal.mjs';
import { contractSuffixMatches } from './networks.mjs';
import {
  COIN,
  checkAddress,
  checkContract,
  checkContractSuffix,
  exact,
  flagTrue,
  flagRecord,
  memoFlag,
  memoValue,
  only,
  documentedExact,
  requireFlaggedMemo,
  sameMemoFlag,
  stepOf,
} from './common.mjs';

const VENUE = 'OKX';
// needTag: Boolean, "Whether tag/memo information is required for withdrawal" (v5 "Get currencies").
const NEED_TAG = { true: [true], false: [false] };

function quotaUnreadable(detail) {
  return hold('WITHDRAW_QUOTA_UNREADABLE', `OKX's 24 h withdrawal quota cannot be applied: ${detail}`);
}

/** A printed figure: its value and the text its margin is counted on, from one trimmed string. */
function decimalField(container, field, where) {
  const value = container?.[field];
  const figure = decimalText(value);
  if (figure === null) {
    throw quotaUnreadable(`${where} ${field} is ${JSON.stringify(value ?? null)}, not a decimal string`);
  }
  return figure;
}
const MIN_FIELD = 'OKX asset/currencies minDep';

/**
 * OKX `depQuotaFixed`: "The fixed deposit limit, unit in USD. Return empty string if there is no deposit
 * limit". Only that documented empty string qualifies; a limit holds `INBOUND_CAP`, and a missing field or
 * a value of another type holds `INBOUND_CAP_UNREADABLE` (it is not "no limit").
 */
function checkNoDepositQuota(row, id) {
  const value = row.depQuotaFixed;
  if (value === '') return;
  if (typeof value !== 'string') {
    throw hold(
      'INBOUND_CAP_UNREADABLE',
      `OKX asset/currencies ${id} depQuotaFixed is ${value === undefined ? 'missing' : JSON.stringify(value)}, ` +
        'not the documented string ("" for no deposit limit), so the deposit limit is unknown and nothing is planned',
    );
  }
  throw hold(
    'INBOUND_CAP',
    `OKX caps USDT deposits on ${id} (depQuotaFixed ${JSON.stringify(value)} USD); ` +
      'only an empty quota (no limit) qualifies, so nothing is planned',
  );
}
/**
 * The first member of a USDT-scoped list (asset/currencies, the raw asset/deposit-address) that is not an
 * object whose `ccy` is exactly the string "USDT", described for a hold; null when every member is one.
 * The whole list is checked before any chain or selected row is looked up, so no member is skipped,
 * whatever its place or truthiness.
 */
function notUsdtMember(rows) {
  const isObject = (row) => row !== null && typeof row === 'object' && !Array.isArray(row);
  const index = rows.findIndex((row) => !isObject(row) || row.ccy !== COIN);
  if (index === -1) return null;
  const row = rows[index];
  // Described by place, field and kind, never echoed: a member, its ccy included, may carry an address or
  // any other text.
  const kind = (value) => {
    if (value === null) return 'null';
    if (Array.isArray(value)) return 'a list';
    return typeof value === 'object' ? 'an object' : `a ${typeof value}`;
  };
  const where = `member ${index + 1} of ${rows.length}`;
  if (!isObject(row)) return `${where} is ${kind(row)}, not an object`;
  if (!Object.hasOwn(row, 'ccy')) return `${where} has no ccy`;
  if (typeof row.ccy === 'string') return `${where} has a ccy string that is not exactly USDT`;
  return `${where} has ccy ${kind(row.ccy)}, not a string`;
}

const ACCOUNT_CONFIG = 'privateGetAccountConfig';

/**
 * ccxt-mcp's INTERNAL_ERROR is an exception that is not ccxt's (its errors.js), so not an answer from OKX,
 * and its message is that exception's own text. On a fresh profile ccxt loads OKX's currencies
 * (asset/currencies) inside the first call, the account config read, and its parser can fail there with
 * text that quotes the member it failed on. The code stays; the text is fundkit's own. Every other error,
 * and its text, passes unchanged.
 */
function localInternalError(error) {
  if (error?.code !== 'INTERNAL_ERROR') return error;
  return codedError(
    'INTERNAL_ERROR',
    `OKX account config read (${ACCOUNT_CONFIG}) failed inside ccxt-mcp or ccxt (INTERNAL_ERROR), not with an ` +
      'answer from OKX. Its own text is not shown: it can quote untrusted data. On a fresh profile ccxt first ' +
      'loads the OKX currency list (asset/currencies), and a failure there stays with that profile until its ' +
      'host restarts. Nothing is sent.',
  );
}

const MEMO_FIELDS = ['tag', 'memo', 'pmtId'];
const LANDS = { 6: 'Funding (OKX to: 6)', 18: 'Trading (OKX to: 18)' };

// OKX addrEx: "Deposit address attachment", for example TON's {"comment": "..."}. Only `comment` is a
// memo fundkit can pass on a withdrawal (as its tag); any other attachment is never dropped: it holds.
const ADDR_EX_SUPPORTED = new Set(['comment']);

/** The one memo field an OKX address row carries (tag, memo, pmtId or addrEx.comment), or none. */
function okxMemo(row) {
  const present = MEMO_FIELDS.filter((field) => Object.hasOwn(row, field));
  if (row.addrEx !== undefined) {
    if (row.addrEx === null || typeof row.addrEx !== 'object' || Array.isArray(row.addrEx)) {
      throw hold('MEMO_FIELD_INVALID', 'OKX addrEx is not an object');
    }
    const keys = Object.keys(row.addrEx);
    // OKX returns addrEx only when the address needs an attachment, so an empty one is a missing memo.
    if (keys.length === 0) {
      throw hold(
        'MEMO_REQUIRED_MISSING',
        'OKX returns addrEx only when the address needs an attachment, and it is empty on this address row',
      );
    }
    const unsupported = keys.filter((key) => !ADDR_EX_SUPPORTED.has(key));
    if (unsupported.length > 0) {
      throw hold(
        'MEMO_ATTACHMENT_UNSUPPORTED',
        `OKX addrEx carries ${unsupported.map((key) => JSON.stringify(key)).join(', ')}, an attachment fundkit ` +
          'cannot pass on a withdrawal (only addrEx.comment); it is never dropped, so nothing is planned',
      );
    }
    present.push('addrEx.comment');
  }
  const values = present.map((field) =>
    memoValue(field === 'addrEx.comment' ? row.addrEx.comment : row[field], { field, venue: VENUE }),
  );
  // OKX: each of these fields "will not be returned if the currency does not require" it (v5 "Get
  // deposit address"). A field that is returned is required, so an empty one is a missing memo.
  const empty = present.filter((_, index) => values[index] === null);
  if (empty.length > 0) {
    throw hold(
      'MEMO_REQUIRED_MISSING',
      `OKX returns ${empty.join(', ')} only when a memo is required, and it is empty on this address row`,
    );
  }
  const nonEmpty = [...new Set(values.filter((value) => value !== null))];
  if (nonEmpty.length > 1) {
    throw hold('MEMO_FIELD_INVALID', `OKX address row carries different memos in ${present.join(', ')}`);
  }
  return nonEmpty[0] ?? null;
}

export const okx = {
  exchange: 'okx',
  label: VENUE,
  supportedNetworks: ['TRC20', 'BEP20', 'ERC20', 'TON'],
  depositFee: {
    value: '0',
    source:
      'https://www.okx.com/en-eu/help/do-i-need-to-pay-fees-for-deposit-and-withdrawal (no fee on deposits above the minimum)',
  },

  async keyCheck(read, alias) {
    let data;
    try {
      data = await read('call_implicit_get', { exchange: 'okx', account: alias, method: ACCOUNT_CONFIG });
    } catch (error) {
      throw localInternalError(error);
    }
    const config = data?.code === '0' && Array.isArray(data.data) ? data.data[0] : undefined;
    const perm = typeof config?.perm === 'string' ? config.perm.split(',').map((item) => item.trim()) : [];
    if (!perm.includes('read_only')) {
      throw hold('KEY_CANNOT_READ', 'the OKX key check shows no read_only permission');
    }
    return {
      method: ACCOUNT_CONFIG,
      rights: { perm: config.perm, label: config.label ?? null, ip: config.ip ?? null },
    };
  },

  canWithdraw(keyFacts) {
    return String(keyFacts?.rights?.perm ?? '')
      .split(',')
      .map((item) => item.trim())
      .includes('withdraw');
  },

  async currencyRow(read, alias, network) {
    const data = await read('call_implicit_get', {
      exchange: 'okx',
      account: alias,
      method: 'privateGetAssetCurrencies',
      params: { ccy: COIN },
    });
    if (data?.code !== '0' || !Array.isArray(data.data)) {
      throw hold('BAD_RESPONSE', `OKX asset/currencies answered code ${JSON.stringify(data?.code ?? null)}`);
    }
    const other = notUsdtMember(data.data);
    if (other !== null) {
      throw hold('BAD_RESPONSE', `the OKX currency list is not all USDT rows: ${other}`);
    }
    const id = network.ids.okx;
    const row = only(
      data.data.filter((entry) => entry?.chain === id),
      `OKX USDT chain ${id} in asset/currencies`,
    );
    checkContract(network, row.ctAddr, VENUE, `${id} ctAddr`);
    return row;
  },

  async recipient(read, alias, network) {
    const id = network.ids.okx;
    const row = await this.currencyRow(read, alias, network);
    if (!flagTrue(row.canDep)) {
      throw hold('DEPOSIT_DISABLED', `OKX has USDT deposits on ${id} disabled now (canDep)`);
    }
    checkNoDepositQuota(row, id);
    const gated = await read('call_read_method', {
      exchange: 'okx',
      account: alias,
      method: 'fetchDepositAddress',
      args: [COIN],
      params: { network: network.code },
      includeInfo: true,
    });
    if (gated?.network !== network.code) {
      throw hold('WRONG_CHAIN', `OKX answered for network ${gated?.network ?? 'none'}, not ${network.code}`);
    }
    if (gated?.currency !== undefined && gated.currency !== COIN) {
      throw hold('WRONG_COIN', `OKX answered for ${gated.currency}, not USDT`);
    }
    const raw = await read('call_implicit_get', {
      exchange: 'okx',
      account: alias,
      method: 'privateGetAssetDepositAddress',
      params: { ccy: COIN },
    });
    if (raw?.code !== '0' || !Array.isArray(raw.data)) {
      throw hold('BAD_RESPONSE', `OKX deposit-address answered code ${JSON.stringify(raw?.code ?? null)}`);
    }
    const wrongAsset = notUsdtMember(raw.data);
    if (wrongAsset !== null) {
      throw hold('WRONG_COIN', `an OKX address row is not a USDT row: ${wrongAsset}`);
    }
    const entry = only(
      raw.data.filter((item) => item?.chain === id && item?.selected === true),
      `selected OKX USDT address on ${id}`,
    );
    checkContractSuffix(network, entry.ctAddr, VENUE, 'ctAddr');
    const memo = okxMemo(entry);
    // needTag: Boolean, "Whether tag/memo information is required for withdrawal" (v5 "Get currencies");
    // missing or of another type, it shows nothing. True with no memo field on the row holds.
    const needTag = memoFlag(row, 'needTag', { venue: VENUE, network, forms: NEED_TAG });
    requireFlaggedMemo(needTag, memo, { venue: VENUE, network });
    checkAddress(network, entry.addr, VENUE);
    const info = gated.info ?? {};
    const disagree = (what) => hold('READS_DISAGREE', `OKX gated and raw reads disagree on ${what}`);
    if (entry.addr !== info.addr) throw disagree("the address of the gated read's own row (info.addr)");
    if (entry.addr !== gated.address) throw disagree('the unified address');
    if (entry.chain !== info.chain) throw disagree('the chain (info.chain)');
    if (memo !== okxMemo(info)) throw disagree("the memo of the gated read's own row");
    // ccxt's unified tag is the raw memo (safeStringN of tag, pmtId, memo, then addrEx.comment): unset
    // (missing or null) only where the raw row has none, otherwise exactly that string.
    const tag = gated.tag === undefined || gated.tag === null ? null : gated.tag;
    if (tag !== memo) {
      throw disagree(`the unified tag (${JSON.stringify(tag)}, the raw memo is ${JSON.stringify(memo)})`);
    }
    // The gated read is a second answer of the same endpoint: its own row must carry this network's
    // contract suffix too (BEP20 and ERC20 share one address, so the address alone shows no chain).
    if (!contractSuffixMatches(network, info.ctAddr)) {
      throw hold(
        'CONTRACT_MISMATCH',
        `OKX ctAddr ${JSON.stringify(info.ctAddr ?? null)} on the gated read's own ${id} row does not end ` +
          `the USDT ${network.label} contract`,
      );
    }
    return {
      address: entry.addr,
      memo,
      memoFlag: flagRecord(VENUE, 'needTag', needTag),
      venueNetwork: id,
      reads: ['privateGetAssetCurrencies', 'fetchDepositAddress', 'privateGetAssetDepositAddress'],
      lands: LANDS[entry.to] ?? `OKX account type ${JSON.stringify(entry.to ?? null)}`,
      depositMinimum: describeMinimum({
        exchange: 'okx',
        coin: COIN,
        networkLabel: network.label,
        published: { present: Object.hasOwn(row, 'minDep'), value: row.minDep },
        field: MIN_FIELD,
      }),
    };
  },

  /** OKX publishes `minDep` per chain: present, it is enforced; absent, the minimum is unknown. */
  async destination(read, alias, network, recipient) {
    const row = await this.currencyRow(read, alias, network);
    if (!flagTrue(row.canDep)) {
      throw hold('DEPOSIT_DISABLED', `OKX has USDT deposits on ${network.ids.okx} disabled now (canDep)`);
    }
    sameMemoFlag(recipient, row, 'needTag', { venue: VENUE, network, forms: NEED_TAG });
    checkNoDepositQuota(row, network.ids.okx);
    const { depositMin, minimum } = resolveMinimum({
      exchange: 'okx',
      coin: COIN,
      networkLabel: network.label,
      published: { present: Object.hasOwn(row, 'minDep'), value: row.minDep },
      field: MIN_FIELD,
    });
    return {
      depositEnabled: true,
      depositFee: this.depositFee,
      inboundCap: 'none (depQuotaFixed empty)',
      depositMin,
      minimum,
    };
  },

  async source(read, alias, network) {
    const id = network.ids.okx;
    const row = await this.currencyRow(read, alias, network);
    if (!flagTrue(row.canWd)) {
      throw hold('WITHDRAW_DISABLED', `OKX has USDT withdrawals on ${id} disabled now (canWd)`);
    }
    // OKX's example answers "" (no burning fee); a missing or null rate is not shown to be none.
    const burning = documentedExact(row, 'burningFeeRate', { venue: VENUE, none: [''] });
    if (burning !== null && burning !== 0n) {
      throw hold('FEE_NOT_EXACT', `OKX charges a burning fee rate on ${id}, so the fee is not exact`);
    }
    const fee = exact(row.fee, { venue: VENUE, field: 'fee' });
    const min = exact(row.minWd, { venue: VENUE, field: 'minWd' });
    // maxWd: "The maximum amount of currency on-chain withdrawal in a single transaction"; OKX documents
    // no empty value, so a missing, empty or null maximum holds instead of meaning no maximum.
    const max = exact(row.maxWd, { venue: VENUE, field: 'maxWd' });
    const step = stepOf(row.wdTickSz, { venue: VENUE, field: 'wdTickSz' });
    const quota = await this.quotaBound(read, alias, row);
    // The wallet's available USDT: a third fresh snapshot of the same scoped row, held to the same rules
    // (an empty list is 0; otherwise exactly one object with ccy exactly USDT, decimal strings, availBal
    // within bal). Never ccxt's unified fetchBalance, whose unscoped read of asset/balances no check covers.
    const wallet = await this.fundingUsdt(read, alias);
    return {
      fee,
      feeAsset: COIN,
      feeModel: 'unconfirmed',
      min,
      max,
      step,
      wallets: [{ wallet: 'funding', free: wallet.avail.units }],
      quota,
      facts: { withdrawQuota: quota.facts },
      fields:
        'asset/currencies canWd, fee, burningFeeRate, minWd, maxWd, wdTickSz, wdQuota, usedWdQuota; ' +
        'asset/balances USDT bal, availBal; asset/asset-valuation (USD) details.funding; account/balance USDT eq, eqUsd',
    };
  },

  /**
   * The raw funding USDT row (`GET /api/v5/asset/balances?ccy=USDT`), validated whole before any figure is
   * used (availability or valuation): code "0" and a data list; [] is none (0); otherwise exactly one object
   * whose `ccy` is exactly "USDT", with decimal-string `bal` and `availBal` and availBal ≤ bal (other fields
   * are ignored). Any other list (a second row in either order, whatever it is, or one row that is not an
   * exact USDT object) holds: no row is filtered away.
   */
  async fundingUsdt(read, alias) {
    const data = await read('call_implicit_get', {
      exchange: 'okx',
      account: alias,
      method: 'privateGetAssetBalances',
      params: { ccy: COIN },
    });
    if (data?.code !== '0' || !Array.isArray(data.data)) {
      throw quotaUnreadable(`asset/balances answered code ${JSON.stringify(data?.code ?? null)}`);
    }
    const rows = data.data;
    if (rows.length === 0) return { bal: { text: '0', units: 0n }, avail: { text: '0', units: 0n } };
    if (rows.length > 1) {
      throw quotaUnreadable(`asset/balances?ccy=USDT answered ${rows.length} rows, not exactly one USDT row`);
    }
    const [row] = rows;
    const isObject = row !== null && typeof row === 'object' && !Array.isArray(row);
    if (!isObject || row.ccy !== COIN) {
      const ccy = Object.hasOwn(row ?? {}, 'ccy') ? JSON.stringify(row.ccy) : 'missing';
      throw quotaUnreadable(
        `asset/balances?ccy=USDT answered a row that is not a USDT row ` +
          `(${isObject ? `ccy ${ccy}` : `${JSON.stringify(row)}, not an object`})`,
      );
    }
    const bal = decimalField(row, 'bal', 'asset/balances USDT');
    const avail = decimalField(row, 'availBal', 'asset/balances USDT');
    // availBal ("Available balance") is part of bal ("Balance"): a snapshot where it is larger contradicts
    // itself, so it proves neither the available USDT nor the unit value, whatever else is read.
    if (avail.units > bal.units) {
      throw quotaUnreadable(
        `asset/balances USDT shows availBal ${avail.text} above bal ${bal.text}: the snapshot contradicts itself, ` +
          'so neither the available USDT nor its USD value is shown',
      );
    }
    return { bal, avail };
  },

  /**
   * The USDT amount that provably fits OKX's remaining 24 h withdrawal quota. OKX gives the quota in USD
   * (`wdQuota` "unit in USD", `usedWdQuota` "unit in USD"), so a USDT amount is never compared with it
   * directly. Instead OKX's own USD valuations bound the value of one USDT from above:
   *   - funding: GET /api/v5/asset/asset-valuation?ccy=USD `details.funding` F values every funding
   *     asset, the available USDT among them, and no asset has a negative value; so one USDT is worth at
   *     most (F + ulp) / (availBal − ulp), each in its own printed precision;
   *   - trading (when it holds USDT): GET /api/v5/account/balance?ccy=USDT `eqUsd` ("Equity in USD") of
   *     `eq` USDT; one USDT is worth at most eqUsd / eq.
   * With every printed figure moved by one unit of its last digit the unsafe way, and the smaller of the
   * two unit bounds: cap = ⌊(wdQuota − ulp − (usedWdQuota + ulp)) / unit bound⌋. A missing or unreadable
   * figure holds `WITHDRAW_QUOTA_UNREADABLE`; above the cap, `WITHDRAW_QUOTA_UNPROVEN` (routeCheck).
   * The valuation answer must hold exactly one aggregate: an empty list or a second row, in either order and
   * whatever it holds, is unreadable, and the trading bound never stands in for the funding valuation.
   */
  async quotaBound(read, alias, row) {
    const quota = decimalField(row, 'wdQuota', `asset/currencies ${row.chain}`);
    const used = decimalField(row, 'usedWdQuota', `asset/currencies ${row.chain}`);
    const quotaLow = quota.units > ulpOf(quota.text) ? quota.units - ulpOf(quota.text) : 0n;
    const usedHigh = used.units + ulpOf(used.text);
    const remaining = quotaLow > usedHigh ? quotaLow - usedHigh : 0n;
    const before = await this.fundingUsdt(read, alias);
    let valuation;
    try {
      valuation = await read('call_implicit_get', {
        exchange: 'okx',
        account: alias,
        method: 'privateGetAssetAssetValuation',
        params: { ccy: 'USD' },
      });
    } catch (error) {
      throw quotaUnreadable(`the asset-valuation read failed (${error.code ?? 'READ_FAILED'})`);
    }
    const after = await this.fundingUsdt(read, alias);
    if (before.bal.text !== after.bal.text || before.avail.text !== after.avail.text) {
      throw hold(
        'READS_DISAGREE',
        `the OKX funding USDT changed while its USD value was read (availBal ${before.avail.text} → ` +
          `${after.avail.text}); prepare again`,
      );
    }
    const answered = valuation?.code === '0' && Array.isArray(valuation.data);
    // The scoped valuation is one aggregate. Any other count (none, or a second row in either order,
    // identical, conflicting or malformed) proves no single funding value: no row is chosen or skipped.
    if (answered && valuation.data.length !== 1) {
      throw quotaUnreadable(
        `asset-valuation?ccy=USD answered ${valuation.data.length} aggregates, not exactly one`,
      );
    }
    const entry = answered ? valuation.data[0] : undefined;
    const funding = decimalField(entry?.details, 'funding', 'asset-valuation (USD) details');
    if (funding.units === 0n && before.avail.units > 0n) {
      throw quotaUnreadable(
        `asset-valuation values the funding account at ${funding.text} USD while it holds ${before.avail.text} ` +
          'USDT available: the figures contradict each other',
      );
    }
    // Upper bounds on the USD value of one USDT, as fractions num / den, each printed figure moved one unit
    // of its own last digit the unsafe way: the USD value up, the USDT amount down (funding "100.00" USD
    // over availBal "100" USDT: 100.01 / 99).
    const bounds = [];
    const availLow = before.avail.units - ulpOf(before.avail.text);
    if (availLow > 0n) {
      bounds.push({
        num: funding.units + ulpOf(funding.text),
        den: availLow,
        basis:
          `asset-valuation funding ${funding.text} (+${formatDecimal(ulpOf(funding.text))}) USD / ` +
          `availBal ${before.avail.text} (−${formatDecimal(ulpOf(before.avail.text))}) USDT`,
      });
    }
    const trading = await this.tradingUsdt(read, alias);
    if (trading) bounds.push(trading);
    let cap = 0n;
    let unit = null;
    if (bounds.length) {
      unit = bounds.reduce((best, item) => (item.num * best.den < best.num * item.den ? item : best));
      cap = (remaining * unit.den) / unit.num;
    }
    return {
      cap,
      // The funding USDT available as read with the valuation (asset/balances availBal).
      available: before.avail,
      facts: {
        source:
          'OKX asset/currencies wdQuota and usedWdQuota (USD), asset/balances, asset/asset-valuation ccy=USD, ' +
          'account/balance ccy=USDT',
        wdQuotaUsd: quota.text,
        usedWdQuotaUsd: used.text,
        remainingUsd: formatDecimal(remaining),
        unitBound: unit ? unit.basis : 'none (no USD valuation of USDT on this account)',
        quotaCapUsdt: formatDecimal(cap),
      },
    };
  },

  /** OKX's own USD value of the trading account's USDT (`eq`, `eqUsd`) as a unit bound, or null. */
  async tradingUsdt(read, alias) {
    let data;
    try {
      data = await read('call_implicit_get', {
        exchange: 'okx',
        account: alias,
        method: 'privateGetAccountBalance',
        params: { ccy: COIN },
      });
    } catch {
      return null;
    }
    const details = data?.code === '0' && Array.isArray(data.data) ? data.data[0]?.details : undefined;
    const rows = Array.isArray(details) ? details.filter((item) => item?.ccy === COIN) : [];
    if (rows.length !== 1) return null;
    const eq = decimalText(rows[0].eq);
    const eqUsd = decimalText(rows[0].eqUsd);
    if (eq === null || eqUsd === null || eq.units <= ulpOf(eq.text)) return null;
    // A positive USDT equity valued at 0 USD contradicts itself: it proves no unit value (and no quota) on
    // its own, so only the funding valuation, where it holds, bounds the unit.
    if (eqUsd.units === 0n) return null;
    return {
      num: eqUsd.units + ulpOf(eqUsd.text),
      den: eq.units - ulpOf(eq.text),
      basis: `account/balance USDT eqUsd ${eqUsd.text} USD / eq ${eq.text} USDT`,
    };
  },

  /**
   * The debit (amount plus fee) must be covered by the funding USDT available as read with the valuation
   * (asset/balances availBal), and fit the remaining 24 h quota as proven in USDT. Prepare and every
   * recheck (lib/broker/native.mjs) run the same check.
   */
  routeCheck({ amount, src }) {
    const debit = amount + src.fee;
    if (src.quota.available.units < debit) {
      throw hold(
        'INSUFFICIENT_BALANCE',
        `the OKX funding account has ${src.quota.available.text} USDT available (asset/balances availBal), ` +
          `below the debit ${formatDecimal(debit)}`,
      );
    }
    if (debit > src.quota.cap) {
      throw hold(
        'WITHDRAW_QUOTA_UNPROVEN',
        `OKX limits withdrawals by a 24 h quota in USD (wdQuota ${src.quota.facts.wdQuotaUsd}, used ` +
          `${src.quota.facts.usedWdQuotaUsd}). fundkit takes no USDT as one USD: with OKX's own valuation ` +
          `(${src.quota.facts.unitBound}) it proves at most ${src.quota.facts.quotaCapUsdt} USDT, and the debit ` +
          `${formatDecimal(debit)} USDT is above it, so it is not planned. A smaller amount can be planned.`,
      );
    }
    return [];
  },

  /**
   * On every recheck (lib/broker/native.mjs), after the whole source was read again: the quota figures
   * the card showed (wdQuota, usedWdQuota) must be unchanged, even where the debit would still fit.
   */
  sourceUnchanged(plan, src) {
    const shown = plan.sourceFacts?.withdrawQuota;
    if (!shown) throw hold('PLAN_FIELDS', 'the plan carries no OKX quota facts');
    const now = src.quota.facts;
    if (now.wdQuotaUsd !== shown.wdQuotaUsd || now.usedWdQuotaUsd !== shown.usedWdQuotaUsd) {
      throw hold(
        'WITHDRAW_QUOTA_CHANGED',
        `the OKX 24 h quota changed after the plan (wdQuota ${shown.wdQuotaUsd} → ${now.wdQuotaUsd}, ` +
          `used ${shown.usedWdQuotaUsd} → ${now.usedWdQuotaUsd} USD); prepare again`,
      );
    }
  },

  /** OKX takes the exact fee from `params.fee`; the memo goes out as `toAddr=<address>:<memo>`. */
  withdrawArgs({ alias, amount, recipient, network, fee }) {
    return {
      account: alias,
      code: COIN,
      amount,
      address: recipient.address,
      ...(recipient.memo ? { tag: recipient.memo } : {}),
      network: network.code,
      params: { fee },
    };
  },
};
