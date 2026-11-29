// Bitget (classic account) native adapter (references/recipients.md#bitget).
//
// Network data: fetchDepositWithdrawFee ["USDT"] with includeInfo, whose `info` is the raw coin row
// of GET /api/v2/spot/public/coins (`chains[]`: chain, rechargeable, withdrawable, fees, minimums,
// withdrawMinScale, withdrawStep, contractAddress, needTag). Recipient: the raw, funds-gated
// GET /api/v2/spot/wallet/deposit-address alone, with the live chain id (`BEP20`, not ccxt's `BSC`).
// Account mode: GET /api/v3/account/settings answers only for a unified account (accountMode unified,
// hybrid, upgrading or switching), which holds; classic only on Bitget's own "Classic Account mode"
// statement in its error answer (requireClassic). A failed read alone holds ACCOUNT_MODE_UNREADABLE.

import { describeMinimum, resolveMinimum } from './minimum.mjs';
import { hold } from './hold.mjs';
import { isMultiple } from './decimal.mjs';
import {
  COIN,
  checkAddress,
  checkContract,
  exact,
  flagTrue,
  freeUsdt,
  memoValue,
  only,
  requireFlaggedMemo,
  stepOf,
} from './common.mjs';

const VENUE = 'Bitget';
const MIN_FIELD = 'Bitget chains[].minDepositAmount';
// ccxt-mcp error codes that come from the exchange's own answer (ccxt-mcp errors.js), as opposed to
// a transport failure, a rate limit or a fundkit refusal.
const EXCHANGE_ANSWER_CODES = new Set(['EXCHANGE_ERROR', 'BAD_REQUEST', 'AUTH_FAILED', 'NOT_SUPPORTED']);
// Bitget's own statement of the account mode in an error answer. Pinned ccxt 4.5.85 records the unified
// one (code 40085): "You are in Unified Account mode, and the Classic Account API is not supported at
// this time". A classic account is recognized only by the same statement for Classic Account mode;
// ccxt reads any failed v3 settings call as classic, fundkit does not.
const UNIFIED_STATEMENT = /\bin Unified Account mode\b/i;
const CLASSIC_STATEMENT = /\bin Classic Account mode\b/i;

export const bitget = {
  exchange: 'bitget',
  label: VENUE,
  supportedNetworks: ['TRC20', 'BEP20', 'ERC20', 'TON'],
  depositFee: {
    value: '0',
    source:
      'https://www.bitget.com/support/articles/12560603820706 ("Bitget does not charge any fees for deposits.")',
  },

  async keyCheck(read, alias) {
    const data = await read('call_implicit_get', {
      exchange: 'bitget',
      account: alias,
      method: 'privateSpotGetV2SpotAccountInfo',
    });
    if (data?.code !== '00000' || !data.data || typeof data.data !== 'object') {
      throw hold('KEY_CHECK_FAILED', `Bitget key check answered code ${JSON.stringify(data?.code ?? null)}`);
    }
    // A classic key's `authorities` lists its permission codes; `wwow` is the withdrawal right.
    return {
      method: 'privateSpotGetV2SpotAccountInfo',
      rights: { authorities: data.data.authorities ?? null, ips: data.data.ips ?? null },
    };
  },

  /**
   * Resolves when the account is classic; holds otherwise. Read with the recipient and source facts,
   * never in the key check: a plan profile forwards only the key check and the withdrawal.
   */
  async requireClassic(read, alias) {
    let answer;
    try {
      answer = await read('call_implicit_get', {
        exchange: 'bitget',
        account: alias,
        method: 'privateUtaGetV3AccountSettings',
      });
    } catch (error) {
      const message = String(error.message ?? '');
      // Only Bitget's own statement of the mode decides; any other failure (a rejected key, missing
      // permission, a bare code, a transport error) shows nothing about the mode.
      if (EXCHANGE_ANSWER_CODES.has(error.code) && UNIFIED_STATEMENT.test(message)) {
        throw hold(
          'ACCOUNT_MODE_UNSUPPORTED',
          'Bitget says this account is in Unified Account mode; fundkit reads and sends only on classic accounts',
        );
      }
      if (EXCHANGE_ANSWER_CODES.has(error.code) && CLASSIC_STATEMENT.test(message)) return;
      throw hold(
        'ACCOUNT_MODE_UNREADABLE',
        `the Bitget account mode is not shown: GET /api/v3/account/settings failed (${error.code ?? 'READ_FAILED'}) ` +
          'without Bitget stating the account is in Classic Account mode; a failed read is never taken as classic',
      );
    }
    const mode = answer?.data?.accountMode;
    throw hold(
      'ACCOUNT_MODE_UNSUPPORTED',
      `this Bitget account answered GET /api/v3/account/settings (accountMode ${JSON.stringify(mode ?? null)}: ` +
        'unified, hybrid, upgrading or switching, none of them classic); fundkit reads and sends only on classic accounts',
    );
  },

  /**
   * `wwow` in the classic key's `authorities` grants withdrawals; a list without it denies them; no
   * list is unknown, which never authorizes a withdrawal. (A unified account holds on its mode first.)
   */
  withdrawRight(keyFacts) {
    const authorities = keyFacts?.rights?.authorities;
    if (!Array.isArray(authorities)) return 'unknown';
    return authorities.includes('wwow') ? 'granted' : 'denied';
  },

  canWithdraw(keyFacts) {
    return this.withdrawRight(keyFacts) === 'granted';
  },

  async chainRow(read, alias, network) {
    const data = await read('call_read_method', {
      exchange: 'bitget',
      account: alias,
      method: 'fetchDepositWithdrawFee',
      args: [COIN],
      includeInfo: true,
    });
    const info = data?.info;
    if (info?.coin !== COIN) {
      throw hold('BAD_RESPONSE', `the Bitget coin row is for ${info?.coin ?? 'no coin'}, not USDT`);
    }
    const id = network.ids.bitget;
    const row = only(
      (info.chains ?? []).filter((chain) => chain?.chain === id),
      `Bitget USDT chain ${id} in the coin row`,
    );
    checkContract(network, row.contractAddress, VENUE, `${id} contractAddress`);
    return row;
  },

  async recipient(read, alias, network) {
    await this.requireClassic(read, alias);
    const id = network.ids.bitget;
    const row = await this.chainRow(read, alias, network);
    if (!flagTrue(row.rechargeable)) {
      throw hold('DEPOSIT_DISABLED', `Bitget has USDT deposits on ${id} disabled now (rechargeable)`);
    }
    const raw = await read('call_implicit_get', {
      exchange: 'bitget',
      account: alias,
      method: 'privateSpotGetV2SpotWalletDepositAddress',
      params: { coin: COIN, chain: id },
    });
    if (raw?.code !== '00000' || !raw.data || typeof raw.data !== 'object' || Array.isArray(raw.data)) {
      throw hold('BAD_RESPONSE', `Bitget deposit-address answered code ${JSON.stringify(raw?.code ?? null)}`);
    }
    const entry = raw.data;
    if (entry.coin !== COIN) {
      throw hold('WRONG_COIN', `Bitget answered for ${entry.coin ?? 'no coin'}, not USDT`);
    }
    if (entry.chain !== id) {
      throw hold('WRONG_CHAIN', `Bitget answered for chain ${entry.chain ?? 'none'}, not ${id}`);
    }
    const memo = memoValue(entry.tag, { field: 'tag', venue: VENUE });
    requireFlaggedMemo(flagTrue(row.needTag), memo, { venue: VENUE, network });
    checkAddress(network, entry.address, VENUE);
    return {
      address: entry.address,
      memo,
      venueNetwork: id,
      reads: ['fetchDepositWithdrawFee', 'privateSpotGetV2SpotWalletDepositAddress'],
      lands: 'Spot (Bitget typical; the response names no wallet)',
      depositMinimum: describeMinimum({
        exchange: 'bitget',
        coin: COIN,
        networkLabel: network.label,
        published: { present: Object.hasOwn(row, 'minDepositAmount'), value: row.minDepositAmount },
        field: MIN_FIELD,
      }),
    };
  },

  async destination(read, alias, network) {
    const row = await this.chainRow(read, alias, network);
    if (!flagTrue(row.rechargeable)) {
      throw hold(
        'DEPOSIT_DISABLED',
        `Bitget has USDT deposits on ${network.ids.bitget} disabled now (rechargeable)`,
      );
    }
    const { depositMin, minimum } = resolveMinimum({
      exchange: 'bitget',
      coin: COIN,
      networkLabel: network.label,
      published: { present: Object.hasOwn(row, 'minDepositAmount'), value: row.minDepositAmount },
      field: MIN_FIELD,
    });
    return { depositEnabled: true, depositFee: this.depositFee, inboundCap: null, depositMin, minimum };
  },

  async source(read, alias, network) {
    if (network.code === 'BEP20') {
      // ccxt 4.5.85 builds a Bitget withdrawal on BEP20 with chain=BSC, while Bitget names the chain
      // BEP20; overriding the chain in params would be invisible on the confirmation.
      throw hold(
        'OUTBOUND_CHAIN_UNVERIFIED',
        'a Bitget withdrawal on BEP20 would be sent with chain BSC (ccxt 4.5.85), and Bitget names the chain ' +
          'BEP20; no source shows that Bitget accepts BSC, so Bitget sends on TRC20, ERC20 or TON',
      );
    }
    await this.requireClassic(read, alias);
    const id = network.ids.bitget;
    const row = await this.chainRow(read, alias, network);
    if (!flagTrue(row.withdrawable)) {
      throw hold('WITHDRAW_DISABLED', `Bitget has USDT withdrawals on ${id} disabled now (withdrawable)`);
    }
    const extra = exact(row.extraWithdrawFee ?? '0', { venue: VENUE, field: 'extraWithdrawFee' });
    if (extra !== 0n) {
      throw hold('FEE_NOT_EXACT', `Bitget adds an extra withdrawal fee on ${id}, so the fee is not exact`);
    }
    const fee = exact(row.withdrawFee, { venue: VENUE, field: 'withdrawFee' });
    const min = exact(row.minWithdrawAmount, { venue: VENUE, field: 'minWithdrawAmount' });
    const scaleStep = stepOf(row.withdrawMinScale, { venue: VENUE, field: 'withdrawMinScale' });
    // Bitget: "If the value is not 0, ... the withdrawal size should be multiple of the value".
    const countStep = exact(row.withdrawStep ?? '0', { venue: VENUE, field: 'withdrawStep' });
    if (countStep !== 0n && !isMultiple(countStep, scaleStep)) {
      throw hold('SOURCE_FIELDS', `Bitget withdrawStep on ${id} is finer than its withdrawMinScale`);
    }
    const step = countStep === 0n ? scaleStep : countStep;
    const free = await freeUsdt(read, { exchange: 'bitget', account: alias, params: {} });
    return {
      fee,
      feeAsset: COIN,
      feeModel: 'unconfirmed',
      min,
      max: null,
      step,
      wallets: [{ wallet: 'spot', free }],
      fields:
        'coin row chains[] withdrawable, withdrawFee, extraWithdrawFee, minWithdrawAmount, withdrawMinScale, withdrawStep',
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
      params: { uta: false },
    };
  },
};
