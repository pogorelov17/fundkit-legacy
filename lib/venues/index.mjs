// Native venue adapters: the exact reads behind fundkit_deposit_address and the transfer tools.
//
// Each adapter works through `read(tool, args)`, which calls one ccxt-mcp tool on a session
// profile (the session daemon still decides every call by the profile's role) and returns the
// envelope's `data`. Every check that fails throws a hold: an error with `hold: true`, a code
// and the exact reason. Nothing here guesses a field, derives one from another, or asks the
// user to look anything up. Rules and field meanings: references/recipients.md and
// references/exchanges.md.
//
// fundkit supports USDT only: every read below asks for USDT, and an answer for another coin
// holds. The native tools refuse any other coin before a session or a read.

import { NETWORKS, sameContract, contractSuffixMatches } from './networks.mjs';
import { parseDecimal, stepFromDecimals } from './decimal.mjs';
import { hold } from './hold.mjs';
import { describeMinimum, resolveMinimum } from './minimum.mjs';
import { COIN, checkAddress, documentedExact, exact, memoValue, only } from './common.mjs';
import { okx } from './okx.mjs';
import { bitget } from './bitget.mjs';
import { gate } from './gate.mjs';
import { kucoin } from './kucoin.mjs';
import { mexc } from './mexc.mjs';
import { whitebit } from './whitebit.mjs';

export { hold };

const BINANCE_MIN_FIELD = 'Binance networkList depositMin';
const BYBIT_MIN_FIELD = 'Bybit chains[].depositMin';

// ---------------------------------------------------------------------------------- Binance

// The address-space values Binance documents for the response `coin` of
// GET /sapi/v1/capital/deposit/address/list: "coin here means network address space, ETH for all
// EVM-like network". Rows that name the asset (USDT), as fundkit accepted before, also pass.
// Binance documents no value for any other network, so TRC20 and TON rows are not compared (a
// live USDT row said TRX and TONMAIN there), and nothing is mapped from this field to a chain.
// The single-address response (GET /sapi/v1/capital/deposit/address) has no documented response
// `coin`; its sentence "coin refers to the parent network address format that the address is
// using" describes the `coin` query parameter. That response's `coin` is not compared either.
const BINANCE_EVM_LIST_SPACES = new Set(['ETH', COIN]);

function binanceListAddressSpace(row, network) {
  if (!network.evm || row.coin === undefined) return;
  if (!BINANCE_EVM_LIST_SPACES.has(row.coin)) {
    throw hold(
      'WRONG_CHAIN',
      `the Binance ${network.ids.binance} address list row is in address space ` +
        `${JSON.stringify(row.coin)}; Binance documents ETH for EVM networks`,
    );
  }
}

/** The exact origin of an http(s) URL, or null. Paths, queries and fragments are never read. */
function urlOrigin(value) {
  if (typeof value !== 'string' || value.length === 0) return null;
  let url;
  try {
    url = new URL(value);
  } catch {
    return null;
  }
  return url.protocol === 'https:' || url.protocol === 'http:' ? url.origin : null;
}

// ccxt 4.5.85 derives the unified network of a Binance deposit address from its explorer `url`:
// the last USDT network whose `contractAddressUrl` scheme and host start that url wins. So the
// unified network alone cannot show that one network has that explorer. The full USDT networkList
// must have exactly one network with a contractAddressUrl of the url's exact origin, and it must
// be the requested one. A missing or unusable url, or no such network, is no evidence: hold.
function binanceExplorerNetwork(networkList, depositUrl, network) {
  const origin = urlOrigin(depositUrl);
  if (origin === null) {
    throw hold('BAD_RESPONSE', 'Binance returned no usable explorer url for the deposit address');
  }
  const matches = networkList.filter((entry) => urlOrigin(entry?.contractAddressUrl) === origin);
  const what = `Binance USDT network whose contractAddressUrl has the origin ${origin}`;
  const match = only(matches, what);
  if (match.network !== network.ids.binance) {
    throw hold(
      'WRONG_CHAIN',
      `the Binance explorer url ${origin} belongs to network ${match.network}, not ${network.ids.binance}`,
    );
  }
}

// `busy: true` holds the address, the prepare and both rechecks, whatever else the row publishes (a
// `depositMin` included): a busy network is never shown as a verified recipient. Binance documents
// `busy` only through its getall response example, as a JSON boolean on every network row
// (`"busy": false`), so only `false` shows a network that is not busy; a missing field or any other
// value ("true", "false", 0, 1, null, an object) shows nothing and holds as well.
function binanceNotBusy(row, network) {
  if (row.busy === true) {
    throw hold(
      'DESTINATION_BUSY',
      `Binance marks USDT deposits on ${network.ids.binance} busy now, so the route is not planned`,
    );
  }
  if (row.busy !== false) {
    const shown = Object.hasOwn(row, 'busy') ? JSON.stringify(row.busy) : 'missing';
    throw hold(
      'DESTINATION_FIELD_UNREADABLE',
      `Binance busy for USDT on ${network.ids.binance} is ${shown}, not the JSON boolean its reference ` +
        'shows, so whether deposits there are busy is not shown',
    );
  }
}

// Binance's withdraw `walletType` per wallet the plan names (0 spot, 1 funding).
const BINANCE_WALLETS = Object.freeze([
  ['spot', 0],
  ['funding', 1],
]);

const binance = {
  exchange: 'binance',
  label: 'Binance',
  supportedNetworks: ['TRC20', 'BEP20', 'ERC20', 'TON'],
  depositFee: {
    value: '0',
    source: 'https://www.binance.com/en/fee/cryptoFee ("Binance does not charge deposit fees.")',
  },

  async keyCheck(read, alias) {
    const data = await read('call_implicit_get', {
      exchange: 'binance',
      account: alias,
      method: 'sapiGetAccountApiRestrictions',
    });
    if (data?.enableReading !== true) {
      throw hold('KEY_CANNOT_READ', 'the Binance key check shows enableReading is not true');
    }
    return {
      method: 'sapiGetAccountApiRestrictions',
      rights: {
        enableReading: data.enableReading,
        enableWithdrawals: data.enableWithdrawals ?? null,
        enableInternalTransfer: data.enableInternalTransfer ?? null,
        ipRestrict: data.ipRestrict ?? null,
      },
    };
  },

  /** Whether the key check shows the right a withdrawal needs (the exchange refuses it otherwise). */
  canWithdraw(keyFacts) {
    return keyFacts?.rights?.enableWithdrawals === true;
  },

  async networkRow(read, alias, network) {
    const data = await read('call_read_method', {
      exchange: 'binance',
      account: alias,
      method: 'fetchDepositWithdrawFee',
      args: [COIN],
      includeInfo: true,
    });
    if (data?.info?.coin !== COIN) {
      throw hold(
        'BAD_RESPONSE',
        `the Binance network list is for ${data?.info?.coin ?? 'no coin'}, not USDT`,
      );
    }
    const rows = (data?.info?.networkList ?? []).filter((row) => row?.network === network.ids.binance);
    const row = only(rows, `Binance USDT network ${network.ids.binance} in networkList`);
    if (row.coin !== undefined && row.coin !== COIN) {
      throw hold('BAD_RESPONSE', `the Binance ${network.ids.binance} row is for ${row.coin}, not USDT`);
    }
    if (!sameContract(network, row.contractAddress)) {
      throw hold(
        'CONTRACT_MISMATCH',
        `Binance ${network.ids.binance} contract is not the USDT ${network.label} contract`,
      );
    }
    return { row, networkList: data.info.networkList };
  },

  async recipient(read, alias, network) {
    const { row, networkList } = await this.networkRow(read, alias, network);
    if (row.depositEnable !== true) {
      throw hold('DEPOSIT_DISABLED', `Binance has USDT deposits on ${network.ids.binance} disabled now`);
    }
    binanceNotBusy(row, network);
    const gated = await read('call_read_method', {
      exchange: 'binance',
      account: alias,
      method: 'fetchDepositAddress',
      args: [COIN],
      params: { network: network.code },
      includeInfo: true,
    });
    if (gated?.network !== network.code) {
      throw hold(
        'WRONG_CHAIN',
        `Binance answered for network ${gated?.network ?? 'none'}, not ${network.code}`,
      );
    }
    if (gated?.currency !== undefined && gated.currency !== COIN) {
      throw hold('WRONG_COIN', `Binance answered for ${gated.currency}, not USDT`);
    }
    binanceExplorerNetwork(networkList, gated.info?.url, network);
    const raw = await read('call_implicit_get', {
      exchange: 'binance',
      account: alias,
      method: 'sapiGetCapitalDepositAddressList',
      params: { coin: COIN, network: network.ids.binance },
    });
    if (!Array.isArray(raw)) throw hold('BAD_RESPONSE', 'Binance address list is not a list');
    const current = only(
      raw.filter((entry) => entry?.isDefault === 1),
      'default Binance deposit address (isDefault: 1)',
    );
    // USDT rests on the USDT network row above (coin, contract, deposits on) and the coin=USDT
    // requests; the chain on the network-scoped requests, ccxt's unified network and the explorer
    // origin; ownership on the account's single default row with the same address and tag in both
    // reads. The list row's address space is checked only where Binance documents it (EVM: ETH).
    binanceListAddressSpace(current, network);
    const memo = memoValue(current.tag, { field: 'tag', venue: 'Binance' });
    checkAddress(network, current.address, 'Binance');
    // Field by field, so a disagreement names the field: the single-address answer's own address and tag,
    // and ccxt's unified address (which must be the validated raw recipient, not only parsed from it).
    const disagree = (what) => hold('READS_DISAGREE', `Binance gated and raw reads disagree on ${what}`);
    if (current.address !== gated.info?.address) throw disagree('the address (info.address)');
    if (current.address !== gated.address) throw disagree('the unified address');
    if ((current.tag ?? null) !== (gated.info?.tag ?? null)) throw disagree('the tag (info.tag)');
    return {
      address: current.address,
      memo,
      venueNetwork: network.ids.binance,
      reads: ['fetchDepositWithdrawFee', 'fetchDepositAddress', 'sapiGetCapitalDepositAddressList'],
      lands: 'Spot (Binance typical; the response names no wallet)',
      depositMinimum: describeMinimum({
        exchange: 'binance',
        coin: COIN,
        networkLabel: network.label,
        published: { present: Object.hasOwn(row, 'depositMin'), value: row.depositMin },
        field: BINANCE_MIN_FIELD,
      }),
    };
  },

  /**
   * B's deposit facts. Binance's reference names no deposit minimum on the network row, so:
   * - a `depositMin` on the row, if Binance ever supplies one, is the venue's minimum and is
   *   enforced whatever its value (0 included); an unreadable one holds;
   * - otherwise the minimum is unknown on every chain and Fundkit sets none of its own, only
   *   when the row is healthy: `busy` holds. `depositDust` has only an example value in the
   *   reference and no documented meaning, so it is never the minimum: an unreadable value
   *   holds (the row is not healthy), a readable one is bound into the plan and a credit at or
   *   below it holds as contrary evidence (checkDestinationMinimum).
   * The recipient has been read and verified before this is called.
   */
  async destination(read, alias, network) {
    const { row } = await this.networkRow(read, alias, network);
    if (row.depositEnable !== true) {
      throw hold('DEPOSIT_DISABLED', `Binance has USDT deposits on ${network.ids.binance} disabled now`);
    }
    binanceNotBusy(row, network);
    const present = Object.hasOwn(row, 'depositMin');
    let contrary = null;
    if (!present) {
      if (row.depositDust !== undefined && row.depositDust !== null) {
        const units = parseDecimal(row.depositDust);
        if (units === null) {
          throw hold(
            'DESTINATION_FIELD_UNREADABLE',
            `Binance depositDust for USDT on ${network.ids.binance} is not an exact decimal ` +
              `(${JSON.stringify(row.depositDust)}), so the network row is not healthy`,
          );
        }
        contrary = { units, field: 'Binance networkList depositDust', raw: row.depositDust };
      }
    }
    const { depositMin, minimum } = resolveMinimum({
      exchange: 'binance',
      coin: COIN,
      networkLabel: network.label,
      published: { present, value: row.depositMin },
      field: BINANCE_MIN_FIELD,
      uninterpreted: contrary ? { 'Binance networkList depositDust': row.depositDust } : undefined,
    });
    return {
      depositEnabled: true,
      depositFee: this.depositFee,
      inboundCap: null,
      depositMin,
      minimum,
      contrary,
    };
  },

  async source(read, alias, network) {
    const { row } = await this.networkRow(read, alias, network);
    if (row.withdrawEnable !== true) {
      throw hold('WITHDRAW_DISABLED', `Binance has USDT withdrawals on ${network.ids.binance} disabled now`);
    }
    const fee = parseDecimal(row.withdrawFee);
    const min = parseDecimal(row.withdrawMin);
    // Binance always answers withdrawMax; a row without it is not a row without a maximum.
    const max = exact(row.withdrawMax, { venue: 'Binance', field: `${network.ids.binance} withdrawMax` });
    const step = parseDecimal(row.withdrawIntegerMultiple);
    if (fee === null || min === null || step === null || step === 0n) {
      throw hold(
        'SOURCE_FIELDS',
        'Binance withdrawFee, withdrawMin or withdrawIntegerMultiple is missing or not exact',
      );
    }
    const wallets = [];
    for (const [wallet, walletType] of BINANCE_WALLETS) {
      let free = null;
      try {
        const balance = await read('call_read_method', {
          exchange: 'binance',
          account: alias,
          method: 'fetchBalance',
          params: { type: wallet },
        });
        free = parseDecimal(balance?.USDT?.free ?? 0);
      } catch {
        // An unreadable wallet is reported as such and never chosen.
      }
      wallets.push({ wallet, walletType, free });
    }
    return {
      fee,
      feeAsset: COIN,
      feeModel: 'unconfirmed',
      min,
      max,
      step,
      wallets,
      fields: 'networkList withdrawEnable, withdrawFee, withdrawMin, withdrawMax, withdrawIntegerMultiple',
    };
  },

  withdrawArgs({ alias, amount, recipient, network, wallet }) {
    return {
      account: alias,
      code: COIN,
      amount,
      address: recipient.address,
      ...(recipient.memo ? { tag: recipient.memo } : {}),
      network: network.code,
      params: { walletType: wallet.walletType },
    };
  },

  /** The wallet a plan names, with the venue argument withdrawArgs takes from it; null if none. */
  walletOf(name) {
    const found = BINANCE_WALLETS.find(([wallet]) => wallet === name);
    return found ? { wallet: found[0], walletType: found[1] } : null;
  },
};

// ---------------------------------------------------------------------------------- Bybit

const bybit = {
  exchange: 'bybit',
  label: 'Bybit',
  supportedNetworks: ['TRC20', 'BEP20', 'ERC20', 'TON'],
  depositFee: {
    value: '0',
    source:
      'https://www.bybit.com/en/help-center/article/Bybit-Fees-You-Need-to-Know (no fee on on-chain deposits)',
  },

  async keyCheck(read, alias) {
    const data = await read('call_implicit_get', {
      exchange: 'bybit',
      account: alias,
      method: 'privateGetV5UserQueryApi',
    });
    if (data?.retCode !== 0 || !data.result) {
      throw hold('KEY_CHECK_FAILED', `Bybit key check answered retCode ${data?.retCode}`);
    }
    const { readOnly, permissions, isMaster, ips } = data.result;
    return { method: 'privateGetV5UserQueryApi', rights: { readOnly, permissions, isMaster, ips } };
  },

  canWithdraw(keyFacts) {
    const wallet = keyFacts?.rights?.permissions?.Wallet;
    return keyFacts?.rights?.readOnly === 0 && Array.isArray(wallet) && wallet.includes('Withdraw');
  },

  async coinInfo(read, alias, network) {
    const data = await read('call_read_method', {
      exchange: 'bybit',
      account: alias,
      method: 'fetchDepositWithdrawFee',
      args: [COIN],
      includeInfo: true,
    });
    const info = data?.info;
    if (info?.coin !== COIN) {
      throw hold('BAD_RESPONSE', `the Bybit coin info is for ${info?.coin ?? 'no coin'}, not USDT`);
    }
    const row = only(
      (info?.chains ?? []).filter((chain) => chain?.chain === network.ids.bybit),
      `Bybit USDT chain ${network.ids.bybit} in coin info`,
    );
    if (!sameContract(network, row.contractAddress)) {
      throw hold(
        'CONTRACT_MISMATCH',
        `Bybit ${network.ids.bybit} contract is not the USDT ${network.label} contract`,
      );
    }
    return { info, row };
  },

  async recipient(read, alias, network, keyFacts) {
    if (keyFacts?.rights?.isMaster !== true) {
      throw hold(
        'KEY_NOT_MAIN_ACCOUNT',
        'Bybit gives deposit addresses only to main-account keys (isMaster is not true)',
      );
    }
    const { row } = await this.coinInfo(read, alias, network);
    if (String(row.chainDeposit) !== '1') {
      throw hold('DEPOSIT_DISABLED', `Bybit has USDT deposits on ${network.ids.bybit} suspended now`);
    }
    const depositMinimum = describeMinimum({
      exchange: 'bybit',
      coin: COIN,
      networkLabel: network.label,
      published: { present: Object.hasOwn(row, 'depositMin'), value: row.depositMin },
      field: BYBIT_MIN_FIELD,
    });
    const gated = await read('call_read_method', {
      exchange: 'bybit',
      account: alias,
      method: 'fetchDepositAddressesByNetwork',
      args: [COIN],
      params: { network: network.code },
      includeInfo: true,
    });
    const keys = Object.keys(gated ?? {});
    if (keys.length !== 1 || keys[0] !== network.code) {
      throw hold('WRONG_CHAIN', `Bybit answered for ${keys.join(', ') || 'no network'}, not ${network.code}`);
    }
    const gatedCurrency = gated[network.code].currency;
    if (gatedCurrency !== undefined && gatedCurrency !== COIN) {
      throw hold('WRONG_COIN', `Bybit answered for ${gatedCurrency}, not USDT`);
    }
    const info = gated[network.code].info ?? {};
    const raw = await read('call_implicit_get', {
      exchange: 'bybit',
      account: alias,
      method: 'privateGetV5AssetDepositQueryAddress',
      params: { coin: COIN, chainType: info.chain },
    });
    if (raw?.retCode !== 0 || raw.result?.coin !== COIN) {
      throw hold('BAD_RESPONSE', `Bybit address response is not USDT or retCode is not 0`);
    }
    const entry = only(raw.result.chains ?? [], `Bybit USDT address on ${network.ids.bybit}`);
    if (entry.chain !== network.ids.bybit) {
      throw hold('WRONG_CHAIN', `Bybit raw row is for ${entry.chain}, not ${network.ids.bybit}`);
    }
    for (const field of ['chain', 'addressDeposit', 'tagDeposit', 'contractAddress']) {
      if (entry[field] !== info[field]) {
        throw hold('READS_DISAGREE', `Bybit gated and raw reads disagree on ${field}`);
      }
    }
    if (!contractSuffixMatches(network, entry.contractAddress)) {
      throw hold(
        'CONTRACT_MISMATCH',
        `Bybit address row contract suffix does not end the USDT ${network.label} contract`,
      );
    }
    const memo = memoValue(entry.tagDeposit, { field: 'tagDeposit', venue: 'Bybit' });
    checkAddress(network, entry.addressDeposit, 'Bybit');
    // ccxt's unified address must be the validated raw recipient too, not only its own info row's.
    if (gated[network.code].address !== entry.addressDeposit) {
      throw hold('READS_DISAGREE', 'Bybit gated and raw reads disagree on the unified address');
    }
    return {
      address: entry.addressDeposit,
      memo,
      venueNetwork: network.ids.bybit,
      batchReleaseLimit: entry.batchReleaseLimit,
      reads: [
        'fetchDepositWithdrawFee',
        'fetchDepositAddressesByNetwork',
        'privateGetV5AssetDepositQueryAddress',
      ],
      lands: 'Funding (Bybit)',
      depositMinimum,
    };
  },

  /**
   * B's deposit facts. Bybit publishes `depositMin` per chain: present, it is enforced whatever its
   * value (0 included) and an unreadable one holds; absent from an otherwise healthy row, the
   * minimum is unknown, Fundkit sets none and the plan is read again before submission.
   */
  async destination(read, alias, network, recipient) {
    const { row } = await this.coinInfo(read, alias, network);
    if (String(row.chainDeposit) !== '1') {
      throw hold('DEPOSIT_DISABLED', `Bybit has USDT deposits on ${network.ids.bybit} suspended now`);
    }
    if (recipient?.batchReleaseLimit !== '-1') {
      throw hold(
        'INBOUND_CAP',
        `Bybit caps credited deposits on ${network.ids.bybit} (batchReleaseLimit ${JSON.stringify(recipient?.batchReleaseLimit)}); ` +
          'the remaining allowance is not readable, so no transfer is planned',
      );
    }
    const { depositMin, minimum } = resolveMinimum({
      exchange: 'bybit',
      coin: COIN,
      networkLabel: network.label,
      published: { present: Object.hasOwn(row, 'depositMin'), value: row.depositMin },
      field: BYBIT_MIN_FIELD,
    });
    return {
      depositEnabled: true,
      depositFee: this.depositFee,
      depositMin,
      minimum,
      inboundCap: 'unlimited (-1)',
    };
  },

  async source(read, alias, network) {
    const { row } = await this.coinInfo(read, alias, network);
    if (String(row.chainWithdraw) !== '1') {
      throw hold('WITHDRAW_DISABLED', `Bybit has USDT withdrawals on ${network.ids.bybit} suspended now`);
    }
    // A missing percentage fee is not a zero one.
    const percentage = documentedExact(row, 'withdrawPercentageFee', { venue: 'Bybit' });
    if (percentage !== 0n) {
      throw hold(
        'FEE_NOT_EXACT',
        'Bybit charges a percentage withdrawal fee on this chain, so the fee is not exact',
      );
    }
    const fee = parseDecimal(row.withdrawFee);
    const min = parseDecimal(row.withdrawMin);
    // Bybit's coin-info reference: chains[].withdrawMax "The maximum amount that can be withdrawn per
    // transaction on this chain; -1 indicates no limit", and remainAmount "Deprecated field, please
    // ignore". A missing withdrawMax is not "no limit"; only "-1" is.
    const max = documentedExact(row, 'withdrawMax', {
      venue: 'Bybit',
      field: `${network.ids.bybit} withdrawMax`,
      none: ['-1'],
    });
    const step = stepFromDecimals(row.minAccuracy);
    if (fee === null || min === null || step === null) {
      throw hold('SOURCE_FIELDS', 'Bybit withdrawFee, withdrawMin or minAccuracy is missing or not exact');
    }
    const balance = await read('call_read_method', {
      exchange: 'bybit',
      account: alias,
      method: 'fetchBalance',
      params: { type: 'funding' },
    });
    return {
      fee,
      feeAsset: COIN,
      feeModel: 'on top',
      min,
      max,
      step,
      wallets: [{ ...this.walletOf('funding'), free: parseDecimal(balance?.USDT?.free ?? 0) }],
      fields:
        'coin info chains[] chainWithdraw, withdrawFee, withdrawPercentageFee, withdrawMin, minAccuracy, withdrawMax',
    };
  },

  withdrawArgs({ alias, amount, recipient, network, wallet }) {
    return {
      account: alias,
      code: COIN,
      amount,
      address: recipient.address,
      ...(recipient.memo ? { tag: recipient.memo } : {}),
      network: network.code,
      params: { accountType: wallet.accountType },
    };
  },

  /** The wallet a plan names, with the venue argument withdrawArgs takes from it; null if none. */
  walletOf(name) {
    return name === 'funding' ? { wallet: 'funding', accountType: 'FUND' } : null;
  },
};

export const NATIVE_VENUES = Object.freeze({ binance, bybit, okx, bitget, gate, kucoin, mexc, whitebit });

export function nativeVenue(exchange) {
  return NATIVE_VENUES[exchange] ?? null;
}

export { NETWORKS };
