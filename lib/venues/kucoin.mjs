// KuCoin (classic account) native adapter (references/recipients.md#kucoin).
//
// Network data: GET /api/v3/currencies/USDT (public, `data.chains[]`). Account mode: KuCoin's
// GET /api/ua/v1/account/mode (`selfAccountMode`; its reference example shows "CLASSIC"), which
// ccxt itself reads to choose between the classic and unified endpoints; only CLASSIC qualifies.
// Recipient: the raw, funds-gated GET /api/v3/deposit-addresses?currency=USDT&chain=<chainId>
// alone (ccxt's fetchDepositAddress uses the abandoned v1 endpoint).

import { describeMinimum, resolveMinimum } from './minimum.mjs';
import { formatDecimal } from './decimal.mjs';
import { hold } from './hold.mjs';
import {
  COIN,
  checkAddress,
  checkContract,
  exact,
  flagTrue,
  freeUsdt,
  memoValue,
  only,
  optionalExact,
  requireFlaggedMemo,
  stepOf,
} from './common.mjs';

const VENUE = 'KuCoin';
const MIN_FIELD = 'KuCoin chains[].depositMinSize';
const OK = '200000';

const empty = (value) =>
  value === undefined || value === null || value === '' || (Array.isArray(value) && value.length === 0);

export const kucoin = {
  exchange: 'kucoin',
  label: VENUE,
  supportedNetworks: ['TRC20', 'BEP20', 'ERC20', 'TON'],

  async keyCheck(read, alias) {
    const data = await read('call_implicit_get', {
      exchange: 'kucoin',
      account: alias,
      method: 'privateGetUserApiKey',
    });
    const key = data?.code === OK ? data.data : undefined;
    const permission =
      typeof key?.permission === 'string' ? key.permission.split(',').map((p) => p.trim()) : [];
    if (!permission.includes('General')) {
      throw hold('KEY_CANNOT_READ', 'the KuCoin key check shows no General permission');
    }
    return {
      method: 'privateGetUserApiKey',
      rights: {
        permission: key.permission,
        isMaster: key.isMaster ?? null,
        ipWhitelist: key.ipWhitelist ?? null,
        remark: key.remark ?? null,
      },
    };
  },

  /**
   * Resolves on a classic account; holds otherwise. Read with the recipient and source facts, never
   * in the key check: a plan profile forwards only the key check and the withdrawal.
   */
  async requireClassic(read, alias) {
    const mode = await read('call_implicit_get', {
      exchange: 'kucoin',
      account: alias,
      method: 'utaPrivateGetAccountMode',
    });
    const selfAccountMode = mode?.code === OK ? mode.data?.selfAccountMode : undefined;
    if (selfAccountMode !== 'CLASSIC') {
      throw hold(
        'ACCOUNT_MODE_UNSUPPORTED',
        `the KuCoin account mode is ${JSON.stringify(selfAccountMode ?? null)}; fundkit reads and sends only ` +
          'on classic accounts (selfAccountMode "CLASSIC")',
      );
    }
  },

  canWithdraw(keyFacts) {
    return String(keyFacts?.rights?.permission ?? '')
      .split(',')
      .map((item) => item.trim())
      .includes('Withdrawal');
  },

  async chainRow(read, alias, network) {
    const data = await read('call_implicit_get', {
      exchange: 'kucoin',
      account: alias,
      method: 'publicGetCurrenciesCurrency',
      params: { currency: COIN },
    });
    if (data?.code !== OK || data.data?.currency !== COIN) {
      throw hold(
        'BAD_RESPONSE',
        `the KuCoin currency read is for ${data?.data?.currency ?? 'no currency'}, not USDT`,
      );
    }
    const id = network.ids.kucoin;
    const row = only(
      (data.data.chains ?? []).filter((chain) => chain?.chainId === id),
      `KuCoin USDT chain ${id} in currencies/USDT`,
    );
    checkContract(network, row.contractAddress, VENUE, `${id} contractAddress`);
    return row;
  },

  async recipient(read, alias, network) {
    await this.requireClassic(read, alias);
    const id = network.ids.kucoin;
    const row = await this.chainRow(read, alias, network);
    if (!flagTrue(row.isDepositEnabled)) {
      throw hold('DEPOSIT_DISABLED', `KuCoin has USDT deposits on ${id} disabled now (isDepositEnabled)`);
    }
    const raw = await read('call_implicit_get', {
      exchange: 'kucoin',
      account: alias,
      method: 'privateGetDepositAddresses',
      params: { currency: COIN, chain: id, version: 'v3' },
    });
    if (raw?.code !== OK || !Array.isArray(raw.data)) {
      throw hold(
        'BAD_RESPONSE',
        `KuCoin deposit-addresses answered code ${JSON.stringify(raw?.code ?? null)}`,
      );
    }
    const entry = only(raw.data, `KuCoin USDT address on ${id}`);
    if (entry.chainId !== id) {
      throw hold('WRONG_CHAIN', `KuCoin answered for chain ${entry.chainId ?? 'none'}, not ${id}`);
    }
    if (entry.currency !== COIN) {
      throw hold('WRONG_COIN', `KuCoin answered for ${entry.currency ?? 'no currency'}, not USDT`);
    }
    checkContract(network, entry.contractAddress, VENUE, 'address row contractAddress');
    if (entry.expirationDate !== undefined && entry.expirationDate !== 0 && entry.expirationDate !== '0') {
      throw hold(
        'ADDRESS_EXPIRES',
        `KuCoin gives this ${id} address an expirationDate (${JSON.stringify(entry.expirationDate)}), which ` +
          'its reference explains only for the Lightning Network',
      );
    }
    const memo = memoValue(entry.memo, { field: 'memo', venue: VENUE });
    requireFlaggedMemo(flagTrue(row.needTag), memo, { venue: VENUE, network });
    checkAddress(network, entry.address, VENUE);
    return {
      address: entry.address,
      memo,
      venueNetwork: id,
      reads: ['publicGetCurrenciesCurrency', 'privateGetDepositAddresses'],
      lands:
        entry.to === 'MAIN'
          ? 'Funding (KuCoin MAIN)'
          : entry.to === 'TRADE'
            ? 'Trading (KuCoin TRADE)'
            : `KuCoin ${JSON.stringify(entry.to ?? null)}`,
      depositMinimum: describeMinimum({
        exchange: 'kucoin',
        coin: COIN,
        networkLabel: network.label,
        // `null` is KuCoin's unset value: no published minimum.
        published: {
          present: row.depositMinSize !== undefined && row.depositMinSize !== null,
          value: row.depositMinSize,
        },
        field: MIN_FIELD,
      }),
    };
  },

  /**
   * B's deposit facts. KuCoin's deposit fee is `depositFeeRate` (optional, "the default is empty")
   * times the amount, only when the rate is a decimal and `depositTierFee` (undocumented) is empty;
   * otherwise the deposit fee is unknown and no transfer is planned. An empty rate is not zero.
   */
  async destination(read, alias, network) {
    const id = network.ids.kucoin;
    const row = await this.chainRow(read, alias, network);
    if (!flagTrue(row.isDepositEnabled)) {
      throw hold('DEPOSIT_DISABLED', `KuCoin has USDT deposits on ${id} disabled now (isDepositEnabled)`);
    }
    if (!empty(row.depositTierFee)) {
      throw hold(
        'DEPOSIT_FEE_UNKNOWN',
        `KuCoin returns a depositTierFee on ${id} (${JSON.stringify(row.depositTierFee)}) whose meaning its reference ` +
          'does not document, so the deposit fee is unknown',
      );
    }
    if (empty(row.depositFeeRate)) {
      throw hold(
        'DEPOSIT_FEE_UNKNOWN',
        `KuCoin publishes no depositFeeRate on ${id} (the field is empty), so the deposit fee is unknown; an ` +
          "empty rate does not establish zero. The documented agent procedure lets the user supply KuCoin's " +
          'deposit fee for one plan (references/recipients.md#kucoin); the native tools hold',
      );
    }
    const rate = exact(row.depositFeeRate, {
      code: 'DEPOSIT_FEE_UNKNOWN',
      venue: VENUE,
      field: 'depositFeeRate',
    });
    const present = row.depositMinSize !== undefined && row.depositMinSize !== null;
    const { depositMin, minimum } = resolveMinimum({
      exchange: 'kucoin',
      coin: COIN,
      networkLabel: network.label,
      published: { present, value: row.depositMinSize },
      field: MIN_FIELD,
    });
    return {
      depositEnabled: true,
      depositFee: {
        value: '0',
        rate: formatDecimal(rate),
        source: `KuCoin currencies/USDT chains[${id}].depositFeeRate (× amount), depositTierFee empty`,
      },
      inboundCap: null,
      depositMin,
      minimum,
    };
  },

  async source(read, alias, network) {
    await this.requireClassic(read, alias);
    const id = network.ids.kucoin;
    const row = await this.chainRow(read, alias, network);
    if (!flagTrue(row.isWithdrawEnabled)) {
      throw hold(
        'WITHDRAW_DISABLED',
        `KuCoin has USDT withdrawals on ${id} disabled now (isWithdrawEnabled)`,
      );
    }
    const rate = exact(row.withdrawFeeRate ?? '0', { venue: VENUE, field: 'withdrawFeeRate' });
    if (rate !== 0n) {
      throw hold('FEE_NOT_EXACT', `KuCoin charges a withdrawal fee rate on ${id}, so the fee is not exact`);
    }
    const fee = exact(row.withdrawalMinFee, { venue: VENUE, field: 'withdrawalMinFee' });
    const min = exact(row.withdrawalMinSize, { venue: VENUE, field: 'withdrawalMinSize' });
    const max = optionalExact(row.maxWithdraw, { venue: VENUE, field: 'maxWithdraw' });
    const step = stepOf(row.withdrawPrecision, { venue: VENUE, field: 'withdrawPrecision' });
    const free = await freeUsdt(read, { exchange: 'kucoin', account: alias, params: { type: 'main' } });
    return {
      fee,
      feeAsset: COIN,
      feeModel: 'unconfirmed',
      min,
      max,
      step,
      wallets: [{ wallet: 'main', free }],
      fields:
        'currencies/USDT chains[] isWithdrawEnabled, withdrawalMinFee, withdrawFeeRate, withdrawalMinSize, maxWithdraw, withdrawPrecision',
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
