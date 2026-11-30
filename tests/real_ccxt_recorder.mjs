// Test-only launcher for the pinned ccxt-mcp (tests/test_real_ccxt_mcp.py). It replaces ccxt's
// transport with a recorder before the real server starts (in fundkit's profile host, as a session
// profile runs it): every request line and a sha256 of the
// API-key header go to $HOME/wire.jsonl, GETs are answered locally (key checks with metadata that
// also names a synthetic UID, which fundkit ignores), anything else throws, and nothing is sent.
// The test writes the two module paths to $HOME/real-ccxt-paths.json, because a profile process
// inherits no other variable. $HOME/recorder-overrides.json, when present, replaces answers by path
// for the requests after it is written (a venue changing between two reads). Each wire line also
// records the request's `coin` and `network` query parameters, so a test can show which coin and
// network a venue was asked for, plus every query parameter (signatures and timestamps dropped) and,
// for a refused non-GET request, the body or query ccxt built (never sent). $HOME/recorder-venues.json,
// when present, holds answers per exchange id and path ({"okx": {"/api/v5/...": answer}}), so a venue
// answers only its own paths; an answer {"__throw": "<ccxt error class>", "message": ...} throws that
// ccxt error, as an exchange error reply would. A venue answer keyed "POST <path>" answers that one
// signed read (WhiteBIT signs its private reads as POSTs); every other non-GET request still throws.
// An answer whose `apikey` is "__ACCESS_KEY__" echoes the request's `accessKey` (MEXC apiKeyInfo
// answers for the key it is asked about); the wire records that query value only as a hash.
// An answer {"__byQuery": "<name>", "answers": {"<value>": answer}} answers by that query parameter
// (Gate's saved_address pages by `page`); a value it does not list answers an empty list.
// An answer {"__sequence": [a, b, ...]} answers the n-th matching request of this process with item n,
// the last item repeating (counted per exchange id, answer key and sequence, so a new sequence starts
// again from its first item): two reads of one endpoint in one check can answer differently.
// $HOME/recorder-delays.json, when present, delays answers per exchange id and answer key
// ({"whitebit": {"POST /api/v4/main-account/balance": 300}}, in ms), and every signed request's
// start and end time, process, path and body nonce go to $HOME/wire-times.jsonl, so a test can show
// whether two processes' signed requests of one key overlapped.

import crypto from 'node:crypto';
import fs from 'node:fs';
import path from 'node:path';
import { pathToFileURL } from 'node:url';

const HOME = process.env.HOME;
const { ccxtEntry, serverEntry } = JSON.parse(
  fs.readFileSync(path.join(HOME, 'real-ccxt-paths.json'), 'utf8'),
);
const ccxt = await import(pathToFileURL(ccxtEntry).href);

const KEY_HEADERS = [
  'OK-ACCESS-KEY',
  'X-BAPI-API-KEY',
  'X-MBX-APIKEY',
  'ACCESS-KEY',
  'KEY',
  'KC-API-KEY',
  'X-MEXC-APIKEY',
  'X-TXC-APIKEY',
];
// Query parameters that only sign a request; they are not recorded.
const SIGNING_PARAMS = new Set(['signature', 'timestamp', 'recvWindow']);
// Requests answered so far per sequence answer (see __sequence above).
const SEQUENCE_READS = new Map();
const BINANCE_BSC = '0x1B6C0D8D0Af0A3a0B6f6E4e5BC6A7F2d3c4E5F60';
const KEY_CHECK_ANSWERS = {
  '/api/v5/account/config': { code: '0', data: [{ uid: 'UID-REAL-OKX', perm: 'read_only,withdraw' }] },
  '/v5/user/query-api': {
    retCode: 0,
    retMsg: 'OK',
    result: {
      userID: 'UID-REAL-BYBIT',
      readOnly: 0,
      permissions: { Wallet: ['AccountTransfer', 'Withdraw'] },
      isMaster: true,
      ips: ['*'],
    },
  },
  // Binance: key check, coin list and the two address reads of fundkit_deposit_address (BSC).
  '/sapi/v1/account/apiRestrictions': { ipRestrict: true, enableReading: true, enableWithdrawals: true },
  '/sapi/v1/capital/config/getall': [
    {
      coin: 'USDT',
      name: 'TetherUS',
      networkList: [
        {
          network: 'BSC',
          coin: 'USDT',
          name: 'BNB Smart Chain (BEP20)',
          contractAddress: '0x55d398326f99059ff775485246999027b3197955',
          contractAddressUrl: 'https://bscscan.com/token/',
          depositEnable: true,
          withdrawEnable: true,
          busy: false,
          withdrawFee: '0.29',
          withdrawMin: '10',
          withdrawMax: '9999999',
          withdrawIntegerMultiple: '0.00000001',
          isDefault: false,
        },
      ],
    },
  ],
  '/sapi/v1/capital/deposit/address': {
    address: BINANCE_BSC,
    coin: 'USDT',
    tag: '',
    url: `https://bscscan.com/address/${BINANCE_BSC}`,
  },
  '/sapi/v1/capital/deposit/address/list': [
    { coin: 'USDT', address: BINANCE_BSC, tag: '', isDefault: 1 },
    { coin: 'USDT', address: '0x9999999999999999999999999999999999999999', tag: '', isDefault: 0 },
  ],
  // Bybit's coin list, so ccxt can build a withdrawal (which the recorder then refuses to send),
  // with the real thread's BSC withdrawal fee (0.15 on top) and minimum (10).
  '/v5/asset/coin/query-info': {
    retCode: 0,
    retMsg: 'OK',
    result: {
      rows: [
        {
          name: 'USDT',
          coin: 'USDT',
          remainAmount: '1000000',
          chains: [
            {
              chainType: 'BSC (BEP20)',
              confirmation: '15',
              withdrawFee: '0.15',
              depositMin: '1',
              withdrawMin: '10',
              chain: 'BSC',
              chainDeposit: '1',
              chainWithdraw: '1',
              minAccuracy: '4',
              withdrawPercentageFee: '0',
              contractAddress: '0x55d398326f99059ff775485246999027b3197955',
              // Bybit's reference: "-1 indicates no limit"; remainAmount above is deprecated.
              withdrawMax: '-1',
            },
          ],
        },
      ],
    },
  },
};
KEY_CHECK_ANSWERS['/v5/asset/transfer/query-account-coins-balance'] = {
  retCode: 0,
  retMsg: 'OK',
  result: {
    memberId: 'UID-REAL-BYBIT',
    accountType: 'FUND',
    balance: [{ coin: 'USDT', transferBalance: '812.44', walletBalance: '812.44', bonus: '' }],
  },
};
const EMPTY_ANSWER = { retCode: 0, retMsg: 'OK', result: { list: [], rows: [] }, code: '0', data: [] };

const sha256 = (value) => crypto.createHash('sha256').update(String(value)).digest('hex');

function bodyNonce(body) {
  try {
    const nonce = Number(JSON.parse(body).nonce);
    return Number.isFinite(nonce) ? nonce : null;
  } catch {
    return null;
  }
}

ccxt.Exchange.prototype.fetch = async function recordInsteadOfSending(
  url,
  method = 'GET',
  headers = {},
  body = undefined,
) {
  const start = Date.now();
  try {
    return await answerOf.call(this, url, method, headers, body);
  } finally {
    const signed = KEY_HEADERS.some((name) =>
      Object.keys(headers ?? {}).some((header) => header.toUpperCase() === name),
    );
    const line = {
      id: this.id,
      pid: process.pid,
      method,
      path: new URL(url).pathname,
      signed,
      nonce: bodyNonce(body),
      start,
      end: Date.now(),
    };
    fs.appendFileSync(path.join(HOME, 'wire-times.jsonl'), `${JSON.stringify(line)}\n`);
  }
};

async function answerOf(url, method, headers, body) {
  const upper = Object.fromEntries(
    Object.entries(headers ?? {}).map(([name, value]) => [name.toUpperCase(), value]),
  );
  const key = KEY_HEADERS.map((name) => upper[name]).find(Boolean);
  const parsed = new URL(url);
  const requestPath = parsed.pathname;
  const coin = parsed.searchParams.get('coin');
  const network = parsed.searchParams.get('network');
  const query = Object.fromEntries(
    [...parsed.searchParams.entries()]
      .filter(([name]) => !SIGNING_PARAMS.has(name))
      .map(([name, value]) => [name, name === 'accessKey' ? `sha256:${sha256(value)}` : value]),
  );
  const accessKey = parsed.searchParams.get('accessKey');
  const line = {
    id: this.id,
    method,
    path: requestPath,
    coin,
    network,
    query,
    signed: Boolean(key),
    keyHash: key ? sha256(key) : null,
  };
  if (method !== 'GET') line.body = typeof body === 'string' && body.length ? body : null;
  fs.appendFileSync(path.join(HOME, 'wire.jsonl'), `${JSON.stringify(line)}\n`);
  // Binance's market and currency endpoints expect lists where the other venues expect objects.
  let overrides = {};
  try {
    overrides = JSON.parse(fs.readFileSync(path.join(HOME, 'recorder-overrides.json'), 'utf8'));
  } catch {
    // no overrides
  }
  let venues = {};
  try {
    venues = JSON.parse(fs.readFileSync(path.join(HOME, 'recorder-venues.json'), 'utf8'))[this.id] ?? {};
  } catch {
    // no per-venue answers
  }
  const answerKey = method === 'GET' ? requestPath : `POST ${requestPath}`;
  let delays = {};
  try {
    delays = JSON.parse(fs.readFileSync(path.join(HOME, 'recorder-delays.json'), 'utf8'))[this.id] ?? {};
  } catch {
    // no delays
  }
  if (Number(delays[answerKey]) > 0) {
    await new Promise((resolve) => setTimeout(resolve, Number(delays[answerKey])));
  }
  if (method !== 'GET' && !(method === 'POST' && Object.hasOwn(venues, answerKey))) {
    throw new ccxt.NetworkError('recorder: only GET and listed signed reads are answered, nothing is sent');
  }
  for (const answers of [overrides, venues, KEY_CHECK_ANSWERS]) {
    if (!Object.hasOwn(answers, answerKey)) continue;
    let answer = answers[answerKey];
    if (answer && typeof answer === 'object' && Array.isArray(answer.__sequence)) {
      const counter = `${this.id} ${answerKey} ${JSON.stringify(answer.__sequence)}`;
      const index = SEQUENCE_READS.get(counter) ?? 0;
      SEQUENCE_READS.set(counter, index + 1);
      answer = answer.__sequence[Math.min(index, answer.__sequence.length - 1)];
    }
    if (answer && typeof answer === 'object' && typeof answer.__byQuery === 'string') {
      const value = parsed.searchParams.get(answer.__byQuery);
      answer = Object.hasOwn(answer.answers ?? {}, value) ? answer.answers[value] : [];
    }
    if (answer && typeof answer === 'object' && answer.__throw) {
      throw new ccxt[answer.__throw](answer.message ?? 'recorder: exchange error');
    }
    if (answer && typeof answer === 'object' && answer.apikey === '__ACCESS_KEY__') {
      return { ...answer, apikey: accessKey };
    }
    return answer;
  }
  return this.id === 'binance' ? [] : EMPTY_ANSWER;
}

// The real server starts the way a session profile starts it: in fundkit's profile host
// (lib/session/ccxt-host.mjs: the pinned ccxt-mcp plus the typed reads), on the patched ccxt.
const { startHost } = await import(
  pathToFileURL(
    path.join(path.dirname(new URL(import.meta.url).pathname), '..', 'lib', 'session', 'ccxt-host.mjs'),
  ).href
);
await startHost(serverEntry);
