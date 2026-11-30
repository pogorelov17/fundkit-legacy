// Bitget (unified trading account, UTA) native adapter (references/recipients.md#bitget).
//
// Bitget's UTA reference (https://www.bitget.com/docs/catalog/account/..., read 2026-11-29) is the
// only source of each fact:
//   - key: GET /api/v3/account/info ("No permission required"): `permType` read-only or read-and-write,
//     `permissions` uta_mgt, uta_trade, withdraw, ...;
//   - mode: GET /api/v3/account/settings (UTA mgt. read) answers `accountMode` unified, hybrid,
//     upgrading ("Unified Account Upgrading") or switching ("Classic Account Switching"). Only a
//     successful answer of unified or hybrid qualifies; a transition holds ACCOUNT_MODE_UNSUPPORTED.
//     A failed read shows no mode, whatever its wording, and holds ACCOUNT_MODE_UNREADABLE: Bitget
//     documents no positive answer for a classic account, so classic accounts never plan;
//   - network data: fetchDepositWithdrawFee ["USDT"] with includeInfo, whose `info` is the raw coin row
//     of the public GET /api/v2/spot/public/coins (the same row fields as UTA GET /api/v3/market/coins,
//     which pinned ccxt 4.5.85 does not define);
//   - recipient: GET /api/v3/account/deposit-address?coin=USDT&chain=<coin-row chain>;
//   - source funds: GET /api/v3/account/funding-assets?coin=USDT `available`; the withdrawal
//     (POST /api/v3/account/withdrawal, "Permission: UTA withdrawal") names accountType funding, so
//     only that account is debited.

import { describeMinimum, resolveMinimum } from './minimum.mjs';
import { hold } from './hold.mjs';
import { isMultiple, parseDecimal } from './decimal.mjs';
import {
  COIN,
  checkAddress,
  checkContract,
  documentedExact,
  exact,
  flagTrue,
  flagRecord,
  memoFlag,
  memoValue,
  only,
  requireFlaggedMemo,
  sameMemoFlag,
  stepOf,
} from './common.mjs';

const VENUE = 'Bitget';
// The coin row's needTag: "true"/"false" on the live public row; a JSON boolean is the same flag.
const NEED_TAG = { true: ['true', true], false: ['false', false] };
const MIN_FIELD = 'Bitget chains[].minDepositAmount';
// accountMode values of GET /api/v3/account/settings.
const PLANNED_MODES = new Set(['unified', 'hybrid']);
const TRANSITION_MODES = new Set(['upgrading', 'switching']);
const OK = '00000';

/** A successful Bitget envelope ({code: "00000", data}); otherwise null. */
function answered(data) {
  return data && typeof data === 'object' && data.code === OK ? data : null;
}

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
      method: 'privateUtaGetV3AccountInfo',
    });
    const info = answered(data)?.data;
    if (!info || typeof info !== 'object' || Array.isArray(info)) {
      throw hold(
        'KEY_CHECK_FAILED',
        `Bitget account info answered code ${JSON.stringify(data?.code ?? null)}`,
      );
    }
    const permissions = Array.isArray(info.permissions) ? info.permissions : null;
    // The settings, deposit-address and asset reads need "UTA mgt. (read)".
    if (permissions && !permissions.includes('uta_mgt')) {
      throw hold(
        'KEY_CANNOT_READ',
        'the Bitget key has no uta_mgt permission (UTA management), which its settings, deposit-address ' +
          'and asset reads need',
      );
    }
    return {
      method: 'privateUtaGetV3AccountInfo',
      rights: { permType: info.permType ?? null, permissions, ips: info.ips ?? null },
    };
  },

  /**
   * Resolves with the account mode (unified or hybrid) from Bitget's own successful answer; holds
   * otherwise. Read with the recipient and source facts, never in the key check: a plan profile
   * forwards only the key check and the withdrawal.
   */
  async accountMode(read, alias) {
    let answer;
    try {
      answer = await read('call_implicit_get', {
        exchange: 'bitget',
        account: alias,
        method: 'privateUtaGetV3AccountSettings',
      });
    } catch (error) {
      throw hold(
        'ACCOUNT_MODE_UNREADABLE',
        `the Bitget account mode is not shown: GET /api/v3/account/settings failed (${error.code ?? 'READ_FAILED'}). ` +
          'A failed read is never taken as any mode; fundkit plans only on a unified (UTA) account that ' +
          'answers accountMode unified or hybrid',
      );
    }
    const mode = answered(answer)?.data?.accountMode;
    if (PLANNED_MODES.has(mode)) return mode;
    if (TRANSITION_MODES.has(mode)) {
      throw hold(
        'ACCOUNT_MODE_UNSUPPORTED',
        `Bitget says this account is ${mode === 'upgrading' ? 'upgrading to the unified account' : 'switching to the classic account'} ` +
          `(accountMode ${mode}); nothing is planned until it answers unified or hybrid`,
      );
    }
    throw hold(
      'ACCOUNT_MODE_UNREADABLE',
      `GET /api/v3/account/settings answered code ${JSON.stringify(answer?.code ?? null)} with accountMode ` +
        `${JSON.stringify(mode ?? null)}, not one of unified, hybrid, upgrading or switching`,
    );
  },

  /**
   * `withdraw` in the key's `permissions` on a read-and-write key grants withdrawals; a list without it
   * denies them; no list, or `withdraw` on a key Bitget calls read-only, is unknown and never authorizes.
   */
  withdrawRight(keyFacts) {
    const permissions = keyFacts?.rights?.permissions;
    if (!Array.isArray(permissions)) return 'unknown';
    if (!permissions.includes('withdraw')) return 'denied';
    return keyFacts.rights.permType === 'read-and-write' ? 'granted' : 'unknown';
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
    await this.accountMode(read, alias);
    const id = network.ids.bitget;
    const row = await this.chainRow(read, alias, network);
    if (!flagTrue(row.rechargeable)) {
      throw hold('DEPOSIT_DISABLED', `Bitget has USDT deposits on ${id} disabled now (rechargeable)`);
    }
    const raw = await read('call_implicit_get', {
      exchange: 'bitget',
      account: alias,
      method: 'privateUtaGetV3AccountDepositAddress',
      params: { coin: COIN, chain: id },
    });
    const entry = answered(raw)?.data;
    if (!entry || typeof entry !== 'object' || Array.isArray(entry)) {
      throw hold('BAD_RESPONSE', `Bitget deposit-address answered code ${JSON.stringify(raw?.code ?? null)}`);
    }
    if (entry.coin !== COIN) {
      throw hold('WRONG_COIN', `Bitget answered for ${entry.coin ?? 'no coin'}, not USDT`);
    }
    // Bitget writes one chain name in two cases: its coin rows say ERC20, its UTA deposit-address example
    // answers "erc20" and its withdrawal parameter reads "erc20, trc20" ("obtained using the Get Coin
    // Info API"). Only the same name in another case is the same chain; BSC is not BEP20.
    if (typeof entry.chain !== 'string' || entry.chain.toUpperCase() !== id.toUpperCase()) {
      throw hold('WRONG_CHAIN', `Bitget answered for chain ${entry.chain ?? 'none'}, not ${id}`);
    }
    // Bitget's example answers `"tag": null` on a chain without a tag; a required tag must be there.
    // The coin row's needTag ("true"/"false" on the live public row) decides; missing or another value
    // shows nothing (MEMO_FLAG_UNKNOWN), never "no tag".
    const memo = entry.tag === null ? null : memoValue(entry.tag, { field: 'tag', venue: VENUE });
    const needTag = memoFlag(row, 'needTag', { venue: VENUE, network, forms: NEED_TAG });
    requireFlaggedMemo(needTag, memo, { venue: VENUE, network });
    checkAddress(network, entry.address, VENUE);
    return {
      address: entry.address,
      memo,
      memoFlag: flagRecord(VENUE, 'needTag', needTag),
      venueNetwork: id,
      reads: [
        'privateUtaGetV3AccountSettings',
        'fetchDepositWithdrawFee',
        'privateUtaGetV3AccountDepositAddress',
      ],
      lands:
        'Funding (Bitget UTA default; a per-coin deposit-account setting can send it to the unified or OTC ' +
        'account, and no Bitget read shows that setting)',
      depositMinimum: describeMinimum({
        exchange: 'bitget',
        coin: COIN,
        networkLabel: network.label,
        published: { present: Object.hasOwn(row, 'minDepositAmount'), value: row.minDepositAmount },
        field: MIN_FIELD,
      }),
    };
  },

  async destination(read, alias, network, recipient) {
    const row = await this.chainRow(read, alias, network);
    if (!flagTrue(row.rechargeable)) {
      throw hold(
        'DEPOSIT_DISABLED',
        `Bitget has USDT deposits on ${network.ids.bitget} disabled now (rechargeable)`,
      );
    }
    sameMemoFlag(recipient, row, 'needTag', { venue: VENUE, network, forms: NEED_TAG });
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
    await this.accountMode(read, alias);
    const id = network.ids.bitget;
    const row = await this.chainRow(read, alias, network);
    if (!flagTrue(row.withdrawable)) {
      throw hold('WITHDRAW_DISABLED', `Bitget has USDT withdrawals on ${id} disabled now (withdrawable)`);
    }
    // extraWithdrawFee and withdrawStep are coin-row fields Bitget answers on every chain (live
    // 2026-11-29: "0" on each USDT chain). A row without one does not show it to be zero.
    const extra = documentedExact(row, 'extraWithdrawFee', { venue: VENUE, field: `${id} extraWithdrawFee` });
    if (extra !== 0n) {
      throw hold('FEE_NOT_EXACT', `Bitget adds an extra withdrawal fee on ${id}, so the fee is not exact`);
    }
    const fee = exact(row.withdrawFee, { venue: VENUE, field: 'withdrawFee' });
    const min = exact(row.minWithdrawAmount, { venue: VENUE, field: 'minWithdrawAmount' });
    const scaleStep = stepOf(row.withdrawMinScale, { venue: VENUE, field: 'withdrawMinScale' });
    // Bitget: "If the value is not 0, ... the withdrawal size should be multiple of the value".
    const countStep = documentedExact(row, 'withdrawStep', { venue: VENUE, field: `${id} withdrawStep` });
    if (countStep !== 0n && !isMultiple(countStep, scaleStep)) {
      throw hold('SOURCE_FIELDS', `Bitget withdrawStep on ${id} is finer than its withdrawMinScale`);
    }
    const step = countStep === 0n ? scaleStep : countStep;
    const free = await this.fundingUsdt(read, alias);
    return {
      fee,
      feeAsset: COIN,
      feeModel: 'unconfirmed',
      min,
      max: null,
      step,
      wallets: [{ wallet: 'funding', free }],
      fields:
        'coin row chains[] withdrawable, withdrawFee, extraWithdrawFee, minWithdrawAmount, withdrawMinScale, ' +
        'withdrawStep; UTA funding-assets USDT available',
    };
  },

  /**
   * The funding account's available USDT (GET /api/v3/account/funding-assets?coin=USDT, which returns
   * "only the coins with assets": no USDT row is none). An unreadable answer is null, never chosen.
   */
  async fundingUsdt(read, alias) {
    let data;
    try {
      data = await read('call_implicit_get', {
        exchange: 'bitget',
        account: alias,
        method: 'privateUtaGetV3AccountFundingAssets',
        params: { coin: COIN },
      });
    } catch {
      return null;
    }
    const rows = answered(data)?.data;
    if (!Array.isArray(rows)) return null;
    const usdt = rows.filter((item) => item?.coin === COIN);
    if (usdt.length === 0) return 0n;
    if (usdt.length > 1 || typeof usdt[0].available !== 'string') return null;
    return parseDecimal(usdt[0].available);
  },

  withdrawArgs({ alias, amount, recipient, network }) {
    return {
      account: alias,
      code: COIN,
      amount,
      address: recipient.address,
      ...(recipient.memo ? { tag: recipient.memo } : {}),
      network: network.code,
      // ccxt 4.5.85 then builds POST /api/v3/account/withdrawal; accountType names the account debited.
      params: { uta: true, accountType: 'funding' },
    };
  },
};
