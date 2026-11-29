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
} from './common.mjs';
import { REDACTED } from '../redact.mjs';

const VENUE = 'MEXC';
// This profile's own API key as it arrives redacted: ccxt-mcp 0.1.3 replaces the credential it holds
// as `[redacted:apiKey]` (its label for ccxt's apiKey), and the session replaces any credential it
// holds as its own marker. Either one in `apikey` means the answer is about this key.
const OWN_KEY_MARKERS = new Set(['[redacted:apiKey]', REDACTED]);
// Where apiKeyInfo names the key it answers for: `apikey` (its example) or `accessKey` (the parameter).
const IDENTITY_FIELDS = ['apikey', 'accessKey', 'apiKey'];
// MEXC "Query APIKey Info" (GET /api/v3/apiKeyInfo, read 2026-11-29): "API Key status: VALID, DELETE,
// or FROZEN", and remainingValidity "Remaining validity in days: -999 for permanent, 0 if expired, greater
// than 0 if active". Only VALID is active; DELETE and FROZEN withdraw nothing; any other status (or a
// status in another case) is unknown and never qualifies.
const ACTIVE_STATUS = 'VALID';
const DENIED_STATUS = new Set(['DELETE', 'FROZEN']);
const PERMANENT = -999;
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

  /**
   * GET /api/v3/account proves that the key signs (its flags describe the account). GET
   * /api/v3/apiKeyInfo (SPOT_ACCOUNT_READ) answers for the `accessKey` it is asked about: the session
   * adds this profile's own key, and the answer comes back with that key redacted, so an `apikey` of
   * exactly a redaction marker (OWN_KEY_MARKERS) is this key. Its `permissions` then show the withdrawal right
   * (SPOT_WITHDRAW_WRITE). A failed or foreign answer leaves the right unknown.
   */
  async keyCheck(read, alias) {
    const data = await read('call_implicit_get', {
      exchange: 'mexc',
      account: alias,
      method: 'spotPrivateGetAccount',
    });
    if (!data || typeof data !== 'object' || Array.isArray(data) || !Array.isArray(data.balances)) {
      throw hold('KEY_CHECK_FAILED', 'the MEXC key check returned no account');
    }
    const keyInfo = await this.keyInfo(read, alias);
    return {
      method: 'spotPrivateGetAccount',
      rights: {
        accountCanWithdraw: data.canWithdraw ?? null,
        accountCanDeposit: data.canDeposit ?? null,
        accountPermissions: data.permissions ?? null,
        keyPermissions: keyInfo.permissions,
        keyInfo: keyInfo.status,
        ...(keyInfo.unusable ? { keyUnusable: keyInfo.unusable } : {}),
      },
      ...(keyInfo.reason ? { withdrawRightReason: keyInfo.reason } : {}),
      // The account flags and the key's own status change without the key changing: read again on
      // every address, prepare and final check, never reused from an earlier call in the same host.
      volatile: true,
    };
  },

  async keyInfo(read, alias) {
    let answer;
    try {
      answer = await read('call_implicit_get', {
        exchange: 'mexc',
        account: alias,
        method: 'spotPrivateGetApiKeyInfo',
      });
    } catch (error) {
      return {
        status: 'unreadable',
        permissions: null,
        reason: `MEXC apiKeyInfo failed (${error.code ?? 'READ_FAILED'})`,
      };
    }
    // The answer names the key it is about in `apikey` or `accessKey` (the request's parameter name);
    // either or both may be present. An entry is about this key only when every identity field it
    // carries is this key (redacted on the way in) and it carries at least one; exactly one such entry
    // decides, whatever other entries say. A foreign key is never repeated in any answer.
    const entries = (Array.isArray(answer) ? answer : [answer]).filter(
      (item) => item && typeof item === 'object' && !Array.isArray(item),
    );
    if (entries.length === 0) {
      return { status: 'unreadable', permissions: null, reason: 'MEXC apiKeyInfo returned no key entry' };
    }
    const identities = (item) => IDENTITY_FIELDS.filter((field) => item[field] !== undefined);
    const own = entries.filter(
      (item) =>
        identities(item).length > 0 && identities(item).every((field) => OWN_KEY_MARKERS.has(item[field])),
    );
    if (own.length === 0) {
      const named = entries.some((item) => identities(item).length > 0);
      return {
        status: named ? 'other key' : 'unreadable',
        permissions: null,
        reason: named
          ? 'MEXC apiKeyInfo answered for a key other than this one (or with two different keys in one entry)'
          : 'MEXC apiKeyInfo names no key (apikey or accessKey)',
      };
    }
    if (own.length > 1) {
      return {
        status: 'unreadable',
        permissions: null,
        reason: 'MEXC apiKeyInfo has several entries for this key',
      };
    }
    const [entry] = own;
    // Validity: the documented VALID status, and a documented remaining validity (-999 or above 0).
    if (DENIED_STATUS.has(entry.status)) {
      return {
        status: 'own key',
        permissions: null,
        unusable: `MEXC apiKeyInfo shows this key ${entry.status}`,
      };
    }
    if (entry.status !== ACTIVE_STATUS) {
      return {
        status: 'own key',
        permissions: null,
        reason: `MEXC apiKeyInfo shows status ${JSON.stringify(entry.status ?? null)}, not VALID`,
      };
    }
    // An integer number of days; the reference types it integer, so a decimal string of one is the same.
    const days =
      typeof entry.remainingValidity === 'number'
        ? entry.remainingValidity
        : typeof entry.remainingValidity === 'string' && /^-?\d+$/.test(entry.remainingValidity)
          ? Number(entry.remainingValidity)
          : null;
    if (days === 0) {
      return {
        status: 'own key',
        permissions: null,
        unusable: 'MEXC apiKeyInfo shows this key expired (remainingValidity 0)',
      };
    }
    if (days === null || !Number.isSafeInteger(days) || (days < 0 && days !== PERMANENT)) {
      return {
        status: 'own key',
        permissions: null,
        reason:
          `MEXC apiKeyInfo remainingValidity is ${JSON.stringify(entry.remainingValidity ?? null)}, not -999 ` +
          '(permanent) or a whole number of days above 0',
      };
    }
    const raw = entry.permissions;
    const permissions = Array.isArray(raw)
      ? raw
      : typeof raw === 'string' && raw.length
        ? raw.split(',').map((item) => item.trim())
        : null;
    if (!permissions || !permissions.every((item) => typeof item === 'string')) {
      return { status: 'own key', permissions: null, reason: 'MEXC apiKeyInfo shows no permission list' };
    }
    return { status: 'own key', permissions };
  },

  /**
   * Granted only by SPOT_WITHDRAW_WRITE on this key's own apiKeyInfo together with the account flag
   * canWithdraw: true; denied by the permission's absence there, a FROZEN/DELETE/expired key or
   * canWithdraw: false; otherwise unknown.
   */
  withdrawRight(keyFacts) {
    if (flagFalse(keyFacts?.rights?.accountCanWithdraw)) return 'denied';
    if (keyFacts?.rights?.keyUnusable) return 'denied';
    const permissions = keyFacts?.rights?.keyPermissions;
    if (!Array.isArray(permissions)) return 'unknown';
    if (!permissions.includes('SPOT_WITHDRAW_WRITE')) return 'denied';
    // Both must hold: the key's permission and the account's own flag (GET /api/v3/account canWithdraw).
    return keyFacts?.rights?.accountCanWithdraw === true ? 'granted' : 'unknown';
  },

  canWithdraw(keyFacts) {
    return this.withdrawRight(keyFacts) === 'granted';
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

  /**
   * The account's own deposit flag from the key check (GET /api/v3/account `canDeposit`): MEXC answers
   * it next to canTrade and canWithdraw. Both it and the network's depositEnable must be true; false
   * holds DEPOSIT_DISABLED, and a missing or non-boolean flag holds ACCOUNT_DEPOSIT_UNKNOWN.
   */
  accountCanDeposit(keyFacts) {
    const flag = keyFacts?.rights?.accountCanDeposit;
    if (flag === true) return;
    if (flag === false) {
      throw hold(
        'DEPOSIT_DISABLED',
        'the MEXC account cannot deposit now (GET /api/v3/account canDeposit false)',
      );
    }
    throw hold(
      'ACCOUNT_DEPOSIT_UNKNOWN',
      `the MEXC account's deposit flag (GET /api/v3/account canDeposit) is ${JSON.stringify(flag ?? null)}, not ` +
        'true or false, so the account is not shown able to receive',
    );
  },

  async recipient(read, alias, network, keyFacts) {
    const id = network.ids.mexc;
    this.accountCanDeposit(keyFacts);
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
    const max = exact(row.withdrawMax, { venue: VENUE, field: 'withdrawMax' });
    // ccxt sends the MEXC amount unrounded, so the amount must fit MEXC's own increment. MEXC's
    // capital/config/getall response table names `withdrawIntegerMultiple` "Withdraw amount increment"
    // (read 2026-11-29) but not its encoding: the increment itself, or a count of decimal places (its
    // examples show "18"). fundkit asserts neither encoding. It sends only an amount that is a whole
    // multiple of the value, which fits both (a whole multiple of a whole number has no decimals at all);
    // null, 0 or a value that is not an exact decimal holds this network.
    const step = exact(row.withdrawIntegerMultiple, { venue: VENUE, field: 'withdrawIntegerMultiple' });
    if (step === 0n) throw hold('SOURCE_FIELDS', `MEXC withdrawIntegerMultiple on ${id} is 0`);
    const stepRule =
      `is not a whole multiple of MEXC's withdrawIntegerMultiple ${row.withdrawIntegerMultiple} on ${id}. MEXC ` +
      'documents it as the withdraw amount increment but not its encoding, so only an amount that fits ' +
      'every encoding of it is sent';
    const free = await freeUsdt(read, { exchange: 'mexc', account: alias, params: {} });
    return {
      fee,
      feeAsset: COIN,
      feeModel: 'unconfirmed',
      min,
      max,
      step,
      stepRule,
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
