// KuCoin (classic account) native adapter (references/recipients.md#kucoin).
//
// Network data: GET /api/v3/currencies/USDT (public, `data.chains[]`). Account mode: KuCoin's
// GET /api/ua/v1/account/mode (`selfAccountMode`; its reference example shows "CLASSIC"), which
// ccxt itself reads to choose between the classic and unified endpoints; only CLASSIC qualifies.
// Recipient: the raw, funds-gated GET /api/v3/deposit-addresses?currency=USDT&chain=<chainId>
// alone (ccxt's fetchDepositAddress uses the abandoned v1 endpoint).

import { describeMinimum, resolveMinimum } from './minimum.mjs';
import { formatDecimal, parseDecimal, stepFromDecimals } from './decimal.mjs';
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
  documentedExact,
  optionalExact,
  requireFlaggedMemo,
  flagRecord,
  sameMemoFlag,
  stepOf,
} from './common.mjs';

const VENUE = 'KuCoin';
const MIN_FIELD = 'KuCoin chains[].depositMinSize';
const OK = '200000';
// needTag: a required boolean of KuCoin's currency schema ("Need for memo/tag or not").
const NEED_TAG = { true: [true], false: [false] };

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
    // KuCoin's v3 memo: "Address remark. If there's no remark, it is empty" (always present, "" for
    // none). Whether one is needed is the chain's `needTag`, a required boolean of KuCoin's currency
    // schema ("Need for memo/tag or not"; live 2026-11-29: true on TON, false elsewhere): a missing or
    // non-boolean flag shows neither, and is never read as false.
    const memo = memoValue(entry.memo, { field: 'memo', venue: VENUE });
    if (typeof row.needTag !== 'boolean') {
      throw hold(
        'MEMO_FLAG_UNKNOWN',
        `KuCoin's currency schema requires needTag on every chain, but on ${id} it is ` +
          `${JSON.stringify(row.needTag ?? null)}, so whether a memo is needed is not shown`,
      );
    }
    requireFlaggedMemo(row.needTag, memo, { venue: VENUE, network });
    checkAddress(network, entry.address, VENUE);
    return {
      address: entry.address,
      memo,
      memoFlag: flagRecord(VENUE, 'needTag', row.needTag),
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
   * B's deposit facts. KuCoin's deposit fee is `depositFeeRate` (optional, "Deposit fee rate (some
   * currencies have this param; the default is empty)") times the amount, only when the rate is a
   * decimal and `depositTierFee` (undocumented) is empty. A rate that is not set (absent, `null` or `""`,
   * as on the live public rows) leaves the fee unknown: the answer says so (`depositFee.status:
   * "unknown"`, no value, never zero) and the broker plans such a route only from an explicit source
   * debit, with the credit unknown. A rate that is set but not an exact decimal, or a tier fee, holds.
   *
   * KuCoin's `depositMinSize` ("Minimum deposit amount") and `maxDeposit` ("Maximum amount of single
   * deposit") are thresholds on the deposit amount, which KuCoin's deposit records keep apart from the
   * "Fees charged for deposit" (GET /api/v1/deposits `amount`, `fee`): `thresholdsOn: 'deposit'`.
   */
  async destination(read, alias, network, recipient) {
    const id = network.ids.kucoin;
    const row = await this.chainRow(read, alias, network);
    if (!flagTrue(row.isDepositEnabled)) {
      throw hold('DEPOSIT_DISABLED', `KuCoin has USDT deposits on ${id} disabled now (isDepositEnabled)`);
    }
    // One boundary reads this chain row twice (the recipient, then these facts); both must show the memo
    // flag the recipient was verified with, or the boundary has no coherent snapshot of it.
    sameMemoFlag(recipient, row, 'needTag', { venue: VENUE, network, forms: NEED_TAG });
    if (!empty(row.depositTierFee)) {
      throw hold(
        'DEPOSIT_FEE_UNKNOWN',
        `KuCoin returns a depositTierFee on ${id} (${JSON.stringify(row.depositTierFee)}) whose meaning its reference ` +
          'does not document, so the deposit fee is unknown',
      );
    }
    const unset =
      row.depositFeeRate === undefined || row.depositFeeRate === null || row.depositFeeRate === '';
    const rate = unset
      ? null
      : exact(typeof row.depositFeeRate === 'string' ? row.depositFeeRate : undefined, {
          code: 'DEPOSIT_FEE_UNKNOWN',
          venue: VENUE,
          field: `${id} depositFeeRate ${JSON.stringify(row.depositFeeRate)}`,
        });
    const present = row.depositMinSize !== undefined && row.depositMinSize !== null;
    const { depositMin, minimum } = resolveMinimum({
      exchange: 'kucoin',
      coin: COIN,
      networkLabel: network.label,
      published: { present, value: row.depositMinSize },
      field: MIN_FIELD,
    });
    // `maxDeposit`: "Maximum amount of single deposit (only applicable to Lightning Network, can be
    // null)", an optional field of KuCoin's currency schema (absent, null or "": none on these chains).
    // Whatever the note says, a cap KuCoin does name on this chain bounds every possible deposit.
    const depositMax = optionalExact(row.maxDeposit, {
      code: 'DESTINATION_FIELD_UNREADABLE',
      venue: VENUE,
      field: `${id} maxDeposit`,
    });
    const shown = row.depositFeeRate === undefined ? 'absent' : JSON.stringify(row.depositFeeRate);
    return {
      depositEnabled: true,
      depositFee: unset
        ? {
            status: 'unknown',
            value: null,
            rate: null,
            source: `KuCoin currencies/USDT chains[${id}].depositFeeRate ${shown}, depositTierFee empty`,
            detail:
              `KuCoin's public currency read (GET /api/v3/currencies/USDT) carries no depositFeeRate on ${id} ` +
              `(${shown}), and no KuCoin read fundkit makes returns this account's deposit fee, so the fee ` +
              'is unknown; a missing rate is not zero',
          }
        : {
            status: 'known',
            value: '0',
            rate: formatDecimal(rate),
            source: `KuCoin currencies/USDT chains[${id}].depositFeeRate (× amount), depositTierFee empty`,
          },
      thresholdsOn: 'deposit',
      inboundCap: depositMax === null ? null : `${formatDecimal(depositMax)} USDT per deposit (maxDeposit)`,
      depositMax,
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
    const rate = documentedExact(row, 'withdrawFeeRate', { venue: VENUE });
    if (rate !== 0n) {
      throw hold('FEE_NOT_EXACT', `KuCoin charges a withdrawal fee rate on ${id}, so the fee is not exact`);
    }
    const fee = exact(row.withdrawalMinFee, { venue: VENUE, field: 'withdrawalMinFee' });
    const chainMin = exact(row.withdrawalMinSize, { venue: VENUE, field: 'withdrawalMinSize' });
    // `maxWithdraw` ("Maximum amount of single withdrawal (can be null)") is optional in KuCoin's
    // currency schema: absent or null is no chain maximum. The account's own daily remainAmount
    // (withdrawals/quotas, required) bounds the amount either way.
    const chainMax = optionalExact(row.maxWithdraw, { venue: VENUE, field: `${id} maxWithdraw` });
    const chainStep = stepOf(row.withdrawPrecision, { venue: VENUE, field: 'withdrawPrecision' });
    const quota = await this.withdrawalQuota(read, alias, row);
    if (quota.fee !== fee) {
      throw hold(
        'FEE_NOT_EXACT',
        `KuCoin names two withdrawal fees on ${id}: withdrawalMinFee ${row.withdrawalMinFee} (currencies) and ` +
          `withdrawMinFee ${quota.facts.withdrawMinFee} (withdrawals/quotas), so the fee is not exact`,
      );
    }
    const min = quota.min > chainMin ? quota.min : chainMin;
    const max = chainMax === null || quota.remain < chainMax ? quota.remain : chainMax;
    const step = quota.step > chainStep ? quota.step : chainStep;
    const main = await freeUsdt(read, { exchange: 'kucoin', account: alias, params: { type: 'main' } });
    // The main balance and KuCoin's own "current available withdrawal amount": the smaller decides.
    const free = main === null ? null : main < quota.available ? main : quota.available;
    return {
      fee,
      feeAsset: COIN,
      feeModel: 'unconfirmed',
      min,
      max,
      step,
      wallets: [{ wallet: 'main', free }],
      facts: { withdrawalQuota: quota.facts },
      fields:
        'currencies/USDT chains[] isWithdrawEnabled, withdrawalMinFee, withdrawFeeRate, withdrawalMinSize, maxWithdraw, ' +
        'withdrawPrecision; withdrawals/quotas isWithdrawEnabled, availableAmount, remainAmount, withdrawMinFee, ' +
        'withdrawMinSize, precision',
    };
  },

  /**
   * The signed GET /api/v1/withdrawals/quotas?currency=USDT&chain=<chainId> (pinned ccxt
   * `privateGetWithdrawalsQuotas`): this account's own withdrawal state for the asset on the chain.
   * `isWithdrawEnabled` must be true, `availableAmount` ("Current available withdrawal amount") bounds
   * the debit, `remainAmount` ("Remaining amount available to withdraw the current day") the amount,
   * `withdrawMinFee` must equal the coin row's fee, `withdrawMinSize` and `precision` tighten the minimum
   * and step. Any failed read or off-schema field holds; nothing is assumed from the public coin row.
   */
  async withdrawalQuota(read, alias, row) {
    const id = row.chainId;
    const fields = (detail) => hold('SOURCE_FIELDS', `KuCoin withdrawals/quotas on ${id}: ${detail}`);
    let data;
    try {
      data = await read('call_implicit_get', {
        exchange: 'kucoin',
        account: alias,
        method: 'privateGetWithdrawalsQuotas',
        params: { currency: COIN, chain: id },
      });
    } catch (error) {
      throw fields(
        `the read failed (${error.code ?? 'READ_FAILED'}); the account's withdrawal state is unknown`,
      );
    }
    const quota = data?.code === OK ? data.data : undefined;
    if (!quota || typeof quota !== 'object' || Array.isArray(quota)) {
      throw fields(`answered code ${JSON.stringify(data?.code ?? null)} with no quota object`);
    }
    if (quota.currency !== COIN) {
      throw hold(
        'WRONG_COIN',
        `KuCoin's withdrawal quota is for ${quota.currency ?? 'no currency'}, not USDT`,
      );
    }
    // The quota's `chain` and the selected public row's `chainName` name the same chain only as two nonblank
    // strings that are exactly equal; a missing, null, blank or non-string name on either side shows nothing.
    const named = (value) => typeof value === 'string' && value.trim().length > 0;
    if (!named(quota.chain) || !named(row.chainName)) {
      throw fields(
        `the quota's chain ${JSON.stringify(quota.chain ?? null)} and currencies/USDT chainName ` +
          `${JSON.stringify(row.chainName ?? null)} must both be nonblank strings, so the quota's chain is not shown`,
      );
    }
    if (quota.chain !== row.chainName) {
      throw hold(
        'WRONG_CHAIN',
        `KuCoin's withdrawal quota is for chain ${JSON.stringify(quota.chain)}, not ${JSON.stringify(row.chainName)} (${id})`,
      );
    }
    if (quota.isWithdrawEnabled !== true) {
      throw hold(
        'WITHDRAW_DISABLED',
        `KuCoin has USDT withdrawals on ${id} disabled for this account (withdrawals/quotas isWithdrawEnabled ` +
          `${JSON.stringify(quota.isWithdrawEnabled ?? null)}${quota.reason ? `, reason ${JSON.stringify(quota.reason)}` : ''})`,
      );
    }
    const decimal = (field) => {
      const value = quota[field];
      const units = typeof value === 'string' ? parseDecimal(value) : null;
      if (units === null) throw fields(`${field} is ${JSON.stringify(value ?? null)}, not a decimal string`);
      return units;
    };
    const step = stepFromDecimals(quota.precision);
    if (step === null) {
      throw fields(`precision ${JSON.stringify(quota.precision ?? null)} is not a decimal-places count`);
    }
    return {
      available: decimal('availableAmount'),
      remain: decimal('remainAmount'),
      fee: decimal('withdrawMinFee'),
      min: decimal('withdrawMinSize'),
      step,
      facts: {
        source: `KuCoin GET /api/v1/withdrawals/quotas?currency=USDT&chain=${id}`,
        availableAmount: quota.availableAmount,
        remainAmount: quota.remainAmount,
        withdrawMinFee: quota.withdrawMinFee,
        withdrawMinSize: quota.withdrawMinSize,
        lockedAmount: quota.lockedAmount ?? null,
      },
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
