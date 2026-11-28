// OKX native adapter (references/recipients.md#okx, references/exchanges.md).
//
// Network data: the raw currency rows of GET /api/v5/asset/currencies?ccy=USDT, one per chain
// (`USDT-TRC20`, `USDT-BSC`, `USDT-ERC20`, `USDT-TON`). Not fetchDepositWithdrawFee: its `info`
// keeps only the last chain's row. Recipient: the gated fetchDepositAddress (one GET
// /api/v5/asset/deposit-address?ccy=USDT) and the same endpoint raw, which lists every chain of the
// currency; rows for the chain with `selected: true`, exactly one, equal in both reads.

import { describeMinimum, resolveMinimum } from './minimum.mjs';
import { hold } from './hold.mjs';
import {
  COIN,
  checkAddress,
  checkContract,
  checkContractSuffix,
  exact,
  flagTrue,
  freeUsdt,
  memoValue,
  only,
  optionalExact,
  requireFlaggedMemo,
  stepOf,
} from './common.mjs';

const VENUE = 'OKX';
const MIN_FIELD = 'OKX asset/currencies minDep';
const MEMO_FIELDS = ['tag', 'memo', 'pmtId'];
const LANDS = { 6: 'Funding (OKX to: 6)', 18: 'Trading (OKX to: 18)' };

/** The one memo field an OKX address row carries (tag, memo, pmtId or addrEx.comment), or none. */
function okxMemo(row) {
  const present = MEMO_FIELDS.filter((field) => Object.hasOwn(row, field));
  if (row.addrEx !== undefined) {
    if (row.addrEx === null || typeof row.addrEx !== 'object' || Array.isArray(row.addrEx)) {
      throw hold('MEMO_FIELD_INVALID', 'OKX addrEx is not an object');
    }
    if (Object.hasOwn(row.addrEx, 'comment')) present.push('addrEx.comment');
  }
  const values = present.map((field) =>
    memoValue(field === 'addrEx.comment' ? row.addrEx.comment : row[field], { field, venue: VENUE }),
  );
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
    const data = await read('call_implicit_get', {
      exchange: 'okx',
      account: alias,
      method: 'privateGetAccountConfig',
    });
    const config = data?.code === '0' && Array.isArray(data.data) ? data.data[0] : undefined;
    const perm = typeof config?.perm === 'string' ? config.perm.split(',').map((item) => item.trim()) : [];
    if (!perm.includes('read_only')) {
      throw hold('KEY_CANNOT_READ', 'the OKX key check shows no read_only permission');
    }
    return {
      method: 'privateGetAccountConfig',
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
    const other = data.data.find((row) => row?.ccy !== COIN);
    if (other) {
      throw hold(
        'BAD_RESPONSE',
        `the OKX currency list has a row for ${other?.ccy ?? 'no currency'}, not USDT`,
      );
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
    if (row.depQuotaFixed !== undefined && row.depQuotaFixed !== null && row.depQuotaFixed !== '') {
      throw hold(
        'INBOUND_CAP',
        `OKX caps USDT deposits on ${id} (depQuotaFixed ${JSON.stringify(row.depQuotaFixed)} USD); ` +
          'only an empty quota (no limit) qualifies, so nothing is planned',
      );
    }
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
    const wrongAsset = raw.data.find((entry) => entry?.ccy !== COIN);
    if (wrongAsset) {
      throw hold('WRONG_COIN', `an OKX address row is for ${wrongAsset?.ccy ?? 'no currency'}, not USDT`);
    }
    const entry = only(
      raw.data.filter((item) => item?.chain === id && item?.selected === true),
      `selected OKX USDT address on ${id}`,
    );
    checkContractSuffix(network, entry.ctAddr, VENUE, 'ctAddr');
    const memo = okxMemo(entry);
    requireFlaggedMemo(flagTrue(row.needTag), memo, { venue: VENUE, network });
    checkAddress(network, entry.addr, VENUE);
    const info = gated.info ?? {};
    if (
      entry.addr !== info.addr ||
      entry.addr !== gated.address ||
      entry.chain !== info.chain ||
      memo !== okxMemo(info)
    ) {
      throw hold('READS_DISAGREE', 'OKX gated and raw address reads disagree');
    }
    return {
      address: entry.addr,
      memo,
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
  async destination(read, alias, network) {
    const row = await this.currencyRow(read, alias, network);
    if (!flagTrue(row.canDep)) {
      throw hold('DEPOSIT_DISABLED', `OKX has USDT deposits on ${network.ids.okx} disabled now (canDep)`);
    }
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
    const burning = optionalExact(row.burningFeeRate, { venue: VENUE, field: 'burningFeeRate' });
    if (burning !== null && burning !== 0n) {
      throw hold('FEE_NOT_EXACT', `OKX charges a burning fee rate on ${id}, so the fee is not exact`);
    }
    const fee = exact(row.fee, { venue: VENUE, field: 'fee' });
    const min = exact(row.minWd, { venue: VENUE, field: 'minWd' });
    let max = optionalExact(row.maxWd, { venue: VENUE, field: 'maxWd' });
    const step = stepOf(row.wdTickSz, { venue: VENUE, field: 'wdTickSz' });
    const quota = optionalExact(row.wdQuota, { venue: VENUE, field: 'wdQuota' });
    const used = optionalExact(row.usedWdQuota, { venue: VENUE, field: 'usedWdQuota' });
    if (quota !== null && used !== null) {
      // The 24 h quota is in USD; the remaining quota bounds the withdrawal as if 1 USDT were 1 USD.
      const remaining = quota > used ? quota - used : 0n;
      max = max === null || remaining < max ? remaining : max;
    }
    const free = await freeUsdt(read, { exchange: 'okx', account: alias, params: { type: 'funding' } });
    return {
      fee,
      feeAsset: COIN,
      feeModel: 'unconfirmed',
      min,
      max,
      step,
      wallets: [{ wallet: 'funding', free }],
      fields: 'asset/currencies canWd, fee, burningFeeRate, minWd, maxWd, wdTickSz, wdQuota, usedWdQuota',
    };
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
