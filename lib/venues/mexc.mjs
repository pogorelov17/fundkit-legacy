// MEXC native adapter (references/recipients.md#mexc).
//
// Network data: fetchDepositWithdrawFee ["USDT"] with includeInfo, whose `info` is the raw USDT row
// of GET /api/v3/capital/config/getall (`networkList[]`: netWork, network, depositEnable,
// withdrawEnable, withdrawFee, withdrawMin, withdrawMax, withdrawIntegerMultiple, contract).
// Recipient: the raw, funds-gated GET /api/v3/capital/deposit/address alone, asked for the config
// row's `network` string; ccxt maps that response by `netWork`, which its rows lack.

import { describeMinimum, resolveMinimum } from './minimum.mjs';
import { hold } from './hold.mjs';
import {
  COIN,
  checkAddress,
  checkContract,
  exact,
  flagFalse,
  flagTrue,
  freeUsdt,
  memoValue,
  only,
  optionalExact,
  WITHDRAW_RIGHT_NOT_SHOWN,
} from './common.mjs';

const VENUE = 'MEXC';
const MIN_FIELD = 'MEXC capital/config/getall (no deposit minimum field)';
// MEXC's reference and ccxt's parser show `"memo": null` on address rows; on these chains, which
// carry no memo, that null means none. TON has no such exception.
const NULL_MEMO_CHAINS = new Set(['TRC20', 'BEP20', 'ERC20']);

export const mexc = {
  exchange: 'mexc',
  label: VENUE,
  supportedNetworks: ['TRC20', 'BEP20', 'ERC20', 'TON'],
  depositFee: {
    value: '0',
    source:
      'https://www.mexc.com/learn/article/mexc-fees-explained-complete-trading-futures-withdrawal-fees-guide/1 ' +
      '("MEXC does not charge to receive crypto deposits"; a venue article, read 2026-10-20)',
  },

  /** GET /api/v3/account proves only that the key signs; its flags describe the account. */
  async keyCheck(read, alias) {
    const data = await read('call_implicit_get', {
      exchange: 'mexc',
      account: alias,
      method: 'spotPrivateGetAccount',
    });
    if (!data || typeof data !== 'object' || Array.isArray(data) || !Array.isArray(data.balances)) {
      throw hold('KEY_CHECK_FAILED', 'the MEXC key check returned no account');
    }
    return {
      method: 'spotPrivateGetAccount',
      rights: {
        accountCanWithdraw: data.canWithdraw ?? null,
        accountCanDeposit: data.canDeposit ?? null,
        permissions: data.permissions ?? null,
      },
      withdrawRight: WITHDRAW_RIGHT_NOT_SHOWN,
    };
  },

  /** The account flag `canWithdraw: false` stops a withdrawal; the key's own right is not shown. */
  canWithdraw(keyFacts) {
    return !flagFalse(keyFacts?.rights?.accountCanWithdraw);
  },

  async networkRow(read, alias, network) {
    const data = await read('call_read_method', {
      exchange: 'mexc',
      account: alias,
      method: 'fetchDepositWithdrawFee',
      args: [COIN],
      includeInfo: true,
    });
    const info = data?.info;
    if (info?.coin !== COIN) {
      throw hold('BAD_RESPONSE', `the MEXC network list is for ${info?.coin ?? 'no coin'}, not USDT`);
    }
    const id = network.ids.mexc;
    const row = only(
      (info.networkList ?? []).filter((entry) => entry?.netWork === id),
      `MEXC USDT network with netWork ${id}`,
    );
    if (row.coin !== undefined && row.coin !== COIN) {
      throw hold('BAD_RESPONSE', `the MEXC ${id} row is for ${row.coin}, not USDT`);
    }
    if (typeof row.network !== 'string' || row.network.length === 0) {
      throw hold('BAD_RESPONSE', `the MEXC ${id} row has no network string`);
    }
    checkContract(network, row.contract, VENUE, `${id} contract`);
    return row;
  },

  async recipient(read, alias, network) {
    const id = network.ids.mexc;
    const row = await this.networkRow(read, alias, network);
    if (!flagTrue(row.depositEnable)) {
      throw hold('DEPOSIT_DISABLED', `MEXC has USDT deposits on ${id} disabled now (depositEnable)`);
    }
    const raw = await read('call_implicit_get', {
      exchange: 'mexc',
      account: alias,
      method: 'spotPrivateGetCapitalDepositAddress',
      params: { coin: COIN, network: row.network },
    });
    if (!Array.isArray(raw)) throw hold('BAD_RESPONSE', 'MEXC deposit/address is not a list');
    const foreign = raw.find((entry) => entry?.coin !== COIN || entry?.network !== row.network);
    if (foreign) {
      throw hold(
        foreign?.coin !== COIN ? 'WRONG_COIN' : 'WRONG_CHAIN',
        `a MEXC address row is for ${foreign?.coin ?? 'no coin'} on ${JSON.stringify(foreign?.network ?? null)}, ` +
          `not USDT on ${JSON.stringify(row.network)}`,
      );
    }
    const entry = only(raw, `MEXC USDT address on ${JSON.stringify(row.network)}`);
    let memo;
    if (NULL_MEMO_CHAINS.has(network.code) && (entry.memo === null || entry.memo === undefined)) {
      memo = null;
    } else {
      memo = memoValue(entry.memo === null ? undefined : entry.memo, { field: 'memo', venue: VENUE });
      if (network.code === 'TON' && memo === null) {
        throw hold(
          'MEMO_REQUIRED_MISSING',
          'the MEXC TON address row has no memo, and MEXC publishes no memo flag',
        );
      }
    }
    checkAddress(network, entry.address, VENUE);
    return {
      address: entry.address,
      memo,
      venueNetwork: id,
      reads: ['fetchDepositWithdrawFee', 'spotPrivateGetCapitalDepositAddress'],
      lands: 'Spot (MEXC typical; the response names no wallet)',
      depositMinimum: describeMinimum({
        exchange: 'mexc',
        coin: COIN,
        networkLabel: network.label,
        published: { present: false },
        field: MIN_FIELD,
      }),
    };
  },

  /** MEXC documents no deposit minimum field (`depositTips` is free text): unknown. */
  async destination(read, alias, network) {
    const row = await this.networkRow(read, alias, network);
    if (!flagTrue(row.depositEnable)) {
      throw hold(
        'DEPOSIT_DISABLED',
        `MEXC has USDT deposits on ${network.ids.mexc} disabled now (depositEnable)`,
      );
    }
    const { depositMin, minimum } = resolveMinimum({
      exchange: 'mexc',
      coin: COIN,
      networkLabel: network.label,
      published: { present: false },
      field: MIN_FIELD,
    });
    return { depositEnabled: true, depositFee: this.depositFee, inboundCap: null, depositMin, minimum };
  },

  async source(read, alias, network) {
    const id = network.ids.mexc;
    const row = await this.networkRow(read, alias, network);
    if (!flagTrue(row.withdrawEnable)) {
      throw hold('WITHDRAW_DISABLED', `MEXC has USDT withdrawals on ${id} disabled now (withdrawEnable)`);
    }
    const fee = exact(row.withdrawFee, { venue: VENUE, field: 'withdrawFee' });
    const min = exact(row.withdrawMin, { venue: VENUE, field: 'withdrawMin' });
    const max = optionalExact(row.withdrawMax, { venue: VENUE, field: 'withdrawMax' });
    // ccxt sends the MEXC amount unrounded, so the step must be MEXC's own; null holds this network.
    const step = exact(row.withdrawIntegerMultiple, { venue: VENUE, field: 'withdrawIntegerMultiple' });
    if (step === 0n) throw hold('SOURCE_FIELDS', `MEXC withdrawIntegerMultiple on ${id} is 0`);
    const free = await freeUsdt(read, { exchange: 'mexc', account: alias, params: {} });
    return {
      fee,
      feeAsset: COIN,
      feeModel: 'unconfirmed',
      min,
      max,
      step,
      wallets: [{ wallet: 'spot', free }],
      fields:
        'capital/config/getall networkList withdrawEnable, withdrawFee, withdrawMin, withdrawMax, withdrawIntegerMultiple',
    };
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
