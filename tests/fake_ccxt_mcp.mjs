// Synthetic stand-in for ccxt-mcp 0.1.3, used by the Python tests. It speaks MCP over stdio and
// records what it saw into $HOME/fake-ccxt-events.jsonl: its environment as names plus a sha256
// of each value (never a value), every tool call, and every native form answer.
//
// Behavior the tests rely on:
//   * key checks (call_implicit_get on a venue's key-check method) answer with key metadata that,
//     like the real venues', also names an account UID, from $HOME/fake-uids.json ({"okx": "..."},
//     or {"okx:<sha256 of the API key>": "..."} for one key) or UID-<EXCHANGE>-1; exchanges listed in $HOME/fake-key-check-errors.json fail it (AUTH_FAILED);
//   * the UID-only reads older instructions used answer with just the UID;
//   * every other call_implicit_get echoes the credentials back, raw, JSON-escaped and
//     URL-encoded, the way a careless exchange error might;
//   * call_read_method sleeps for params.fakeDelayMs when given;
//   * withdraw and transfer ask for the native form like ccxt-mcp (elicitation/create with one
//     required boolean `confirm` and ccxt-mcp's exact message format), check maxTransferValue,
//     and record a dispatch only when not dryRun;
//   * every JSON-RPC response it receives (a native form answer) is recorded by id;
//   * fundkit_typed_read answers from fixtures "fundkit_typed_read:<read>" (a {"__sequence": [...]}
//     answers its items in turn; so does a call_implicit_get or call_read_method fixture, and a raw list a
//     typed read narrows, each new sequence from its start);
//   * $HOME/fake-ccxt-fixtures.json ({"<exchange>": {"<tool>:<method>[:<params JSON>]": data}})
//     answers call_implicit_get / call_read_method in ccxt-mcp's envelope {ok, data}; a value
//     {"__error": {code, message}} answers an error envelope. Fixtures are read on every call;
//   * a result larger than ccxt-mcp's 80000-character budget is cut the way ccxt-mcp cuts it.

import crypto from 'node:crypto';
import fs from 'node:fs';
import path from 'node:path';

import { typedRead } from '../lib/venues/typed-reads.mjs';

// The ccxt implicit method of the endpoint behind each narrowed public typed read.
const IMPLICIT_OF = { 'whitebit:usdtAsset': 'v4PublicGetAssets', 'whitebit:usdtFees': 'v4PublicGetFee' };

const HOME = process.env.HOME || '/nonexistent';
const EVENTS_PATH = path.join(HOME, 'fake-ccxt-events.jsonl');
const UID_OVERRIDES_PATH = path.join(HOME, 'fake-uids.json');
const KEY_CHECK_ERRORS_PATH = path.join(HOME, 'fake-key-check-errors.json');
const FIXTURES_PATH = path.join(HOME, 'fake-ccxt-fixtures.json');

/** exchange -> [key-check method, the UID field its metadata also carries] */
const KEY_CHECKS = {
  binance: ['sapiGetAccountApiRestrictions', 'uid'],
  bybit: ['privateGetV5UserQueryApi', 'userID'],
  okx: ['privateGetAccountConfig', 'uid'],
  bitget: ['privateUtaGetV3AccountInfo', 'userId'],
  mexc: ['spotPrivateGetAccount', 'uid'],
  kucoin: ['privateGetUserApiKey', 'uid'],
  gate: ['privateAccountGetDetail', 'user_id'],
};

const UID_ONLY_READS = new Set(['privateGetAccount', 'spotPrivateGetUid']);

const TOOL_NAMES = [
  'get_safety_status',
  'list_accounts',
  'get_balance',
  'call_read_method',
  'call_implicit_get',
  'call_implicit_write',
  'call_write_method',
  'create_order',
  'withdraw',
  'transfer',
  'get_deposit_address',
  'fundkit_typed_read',
];

const sha256 = (value) => crypto.createHash('sha256').update(String(value)).digest('hex');
const record = (event) =>
  fs.appendFileSync(EVENTS_PATH, `${JSON.stringify({ pid: process.pid, ...event })}\n`);
const write = (message) => process.stdout.write(`${JSON.stringify({ jsonrpc: '2.0', ...message })}\n`);
const textResult = (body, isError = false) => ({
  content: [{ type: 'text', text: JSON.stringify(body) }],
  isError,
});

const configPath = process.env.CCXT_MCP_CONFIG;
const config = JSON.parse(fs.readFileSync(configPath, 'utf8'));
const [alias, account] = Object.entries(config.accounts)[0];
const exchange = account.exchange;
const envPrefix = exchange.toUpperCase();
const credential = (field) => process.env[`${envPrefix}_${field}`];

record({
  type: 'start',
  alias,
  argv: process.argv.slice(1),
  configPath,
  configMode: (fs.statSync(configPath).mode & 0o777).toString(8),
  config,
  envNames: Object.keys(process.env).sort(),
  envHashes: Object.fromEntries(Object.entries(process.env).map(([name, value]) => [name, sha256(value)])),
});

/** The UID override for this key ("<exchange>:<sha256 of the API key>"), or null. */
function keyUid() {
  try {
    const overrides = JSON.parse(fs.readFileSync(UID_OVERRIDES_PATH, 'utf8'));
    return overrides[`${exchange}:${sha256(credential('APIKEY') ?? '')}`] ?? null;
  } catch {
    return null;
  }
}

function accountUid() {
  // A per-key override first: two keys of one exchange can be two accounts.
  const byKey = keyUid();
  if (byKey) return byKey;
  try {
    const overrides = JSON.parse(fs.readFileSync(UID_OVERRIDES_PATH, 'utf8'));
    if (overrides[exchange]) return overrides[exchange];
  } catch {
    // no overrides file: the default UID
  }
  return `UID-${envPrefix}-1`;
}

let hostCapabilities = {};
const sequenceCounts = new Map();
let nextRequestId = 1;
const pendingAnswers = new Map();

function askHost(params) {
  const id = `srv-${nextRequestId++}`;
  return new Promise((resolve) => {
    pendingAnswers.set(id, resolve);
    write({ id, method: 'elicitation/create', params });
  });
}

function keyCheckFails() {
  try {
    return JSON.parse(fs.readFileSync(KEY_CHECK_ERRORS_PATH, 'utf8')).includes(exchange);
  } catch {
    return false;
  }
}

/** The fixture for this exchange and call, or undefined. */
function fixture(tool, args) {
  let fixtures;
  try {
    fixtures = JSON.parse(fs.readFileSync(FIXTURES_PATH, 'utf8'))[exchange] ?? {};
  } catch {
    return undefined;
  }
  const base = `${tool}:${args.method}`;
  const specific = `${base}:${JSON.stringify(args.params ?? {})}`;
  return Object.hasOwn(fixtures, specific) ? fixtures[specific] : fixtures[base];
}

// A fixture value "__FUNDKIT_OWN_APIKEY__" stands for this profile's own API key (MEXC apiKeyInfo
// answers with the key it was asked about); the session redacts it on the way out.
const OWN_KEY = '"__FUNDKIT_OWN_APIKEY__"';

// ccxt-mcp 0.1.3's result budget (js/format.js MAX_RESULT_CHARS and toContent): a list is halved
// until it fits, anything else too large is replaced by a truncation marker. The fake does the same,
// so a payload the real server cannot return in full is lost here too.
const MAX_RESULT_CHARS = 80000;

function fitted(body) {
  if (JSON.stringify(body).length <= MAX_RESULT_CHARS) return body;
  if (Array.isArray(body.data)) {
    let items = body.data;
    while (items.length > 1) {
      items = items.slice(0, Math.max(1, Math.floor(items.length / 2)));
      const candidate = { ...body, data: items, meta: { ...body.meta, truncated: true } };
      if (JSON.stringify(candidate).length <= MAX_RESULT_CHARS) return candidate;
    }
  }
  return {
    ...body,
    data: {
      truncated: true,
      reason: 'the payload exceeds the host tool-result size limit and cannot be returned in full',
    },
    meta: { ...body.meta, truncated: true },
  };
}

function envelope(data) {
  if (data && typeof data === 'object' && data.__error) {
    return textResult({ ok: false, error: { retryable: false, ...data.__error } }, true);
  }
  const text = JSON.stringify(data ?? null).replaceAll(OWN_KEY, JSON.stringify(credential('APIKEY') ?? ''));
  return textResult(fitted({ ok: true, data: JSON.parse(text), meta: { exchange } }));
}

/** The call as recorded: a key the session adds to a request (MEXC accessKey) only as its hash. */
function recorded(args) {
  const accessKey = args?.params?.accessKey;
  if (typeof accessKey !== 'string') return args;
  return { ...args, params: { ...args.params, accessKey: `sha256:${sha256(accessKey)}` } };
}

function implicitGet(args) {
  const keyCheck = KEY_CHECKS[exchange];
  if (keyCheck && args.method === keyCheck[0]) {
    if (keyCheckFails()) return textResult({ error: 'AUTH_FAILED', message: 'invalid key' }, true);
    return textResult({
      data: { [keyCheck[1]]: accountUid(), method: args.method, permissions: ['read', 'withdraw'] },
    });
  }
  if (UID_ONLY_READS.has(args.method)) return textResult({ data: { uid: accountUid() } });
  const secret = credential('SECRET') ?? '';
  const passphrase = credential('PASSWORD') ?? '';
  return textResult({
    data: {
      method: args.method,
      echoed: credential('APIKEY'),
      nested: JSON.stringify({ secret, passphrase }),
      url: `https://x/?k=${encodeURIComponent(secret)}&p=${encodeURIComponent(passphrase)}`,
    },
  });
}

const failure = (code) => textResult({ ok: false, code, error: { code, message: code } }, true);

/** ccxt-mcp's form text: `Confirm: <action> on <exchange> (account "<alias>", LIVE)` + preview. */
function formMessage(name, args) {
  const preview =
    name === 'withdraw'
      ? {
          currency: args.code,
          amount: args.amount,
          estimatedValueUsd: args.amount,
          destinationAddress: args.address,
          tag: args.tag,
          network: args.network ?? '(exchange default)',
          environment: 'live',
          warning: 'withdrawals are IRREVERSIBLE — verify the address and network character by character',
        }
      : { currency: args.code, amount: args.amount, from: args.fromAccount, to: args.toAccount };
  const action = name === 'withdraw' ? 'withdrawal' : 'transfer';
  return `Confirm: ${action} on ${exchange} (account ${JSON.stringify(alias)}, LIVE)\n${JSON.stringify(preview, null, 2)}`;
}

async function moneyMove(name, args) {
  // The real server checks the cap on every account before its form; the older session tests
  // exercise form forwarding on dryRun profiles with the default cap, so only live ones check it here.
  if (
    !account.dryRun &&
    typeof account.maxTransferValue === 'number' &&
    args.amount > account.maxTransferValue
  ) {
    return failure('TRANSFER_VALUE_CAP');
  }
  if (!hostCapabilities.elicitation) {
    return textResult({ preview: true, meta: { confirmToken: `tok-${nextRequestId}` } });
  }
  const answer = await askHost({
    message: formMessage(name, args),
    requestedSchema: {
      type: 'object',
      properties: { confirm: { type: 'boolean', description: 'approve this action' } },
      required: ['confirm'],
    },
  });
  record({ type: 'form', name, answer: answer.result ?? answer.error ?? null });
  if (answer.error) return failure('CONFIRM_UNAVAILABLE');
  if (answer.result?.action !== 'accept' || answer.result?.content?.confirm !== true) {
    return failure(answer.result?.action === 'cancel' ? 'CONFIRM_CANCELED' : 'CONFIRM_DECLINED');
  }
  if (account.dryRun) {
    return textResult({ ok: true, dryRun: true, data: { dryRun: true }, wouldSend: { name, args } });
  }
  record({ type: 'dispatch', name, args });
  const id = name === 'withdraw' ? 'W-1' : 'T-1';
  return textResult({ ok: true, id, status: 'pending', data: { id, status: 'pending' } });
}

async function callTool(name, args) {
  record({ type: 'call', name, args: recorded(args) });
  switch (name) {
    case 'get_safety_status':
      return textResult({
        version: '0.1.3',
        ccxtVersion: '4.5.84',
        configProblems: [],
        elicitationSupported: Boolean(hostCapabilities.elicitation),
        configPath,
        journal: path.join(HOME, '.cache/ccxt-mcp/journal'),
        unresolvedIntents: [],
        accounts: [alias],
      });
    case 'list_accounts': {
      const credentials = ['APIKEY', 'SECRET', 'PASSWORD'].filter((field) => credential(field));
      const { funds, dryRun, confirm, maxTransferValue } = account;
      const entry = {
        alias,
        exchange,
        environment: 'live',
        funds,
        dryRun,
        confirm,
        maxTransferValue,
        credentials,
      };
      return textResult({ accounts: [entry] });
    }
    case 'get_balance':
      return textResult({ USDT: { free: 1000, used: 0, total: 1000 } });
    case 'call_implicit_get': {
      let data = fixture(name, args);
      if (data === undefined) return implicitGet(args);
      // {"__sequence": [...]} answers its items in turn, then the last; each new sequence starts over.
      if (data && typeof data === 'object' && Array.isArray(data.__sequence)) {
        const key = `implicit:${args.method}:${crypto.createHash('sha256').update(JSON.stringify(data)).digest('hex')}`;
        const count = sequenceCounts.get(key) ?? 0;
        sequenceCounts.set(key, count + 1);
        data = data.__sequence[Math.min(count, data.__sequence.length - 1)];
      }
      // A key-check fixture answers with another account's UID for a key that has its own override.
      const keyCheck = KEY_CHECKS[exchange];
      if (keyCheck && args.method === keyCheck[0] && keyUid() && data && typeof data === 'object') {
        return envelope({ ...data, [keyCheck[1]]: keyUid() });
      }
      return envelope(data);
    }
    case 'call_read_method': {
      let data = fixture(name, args);
      // {"__sequence": [...]} answers its items in turn, then the last; each new sequence starts over.
      if (data && typeof data === 'object' && Array.isArray(data.__sequence)) {
        const key = `method:${args.method}:${crypto.createHash('sha256').update(JSON.stringify(data)).digest('hex')}`;
        const count = sequenceCounts.get(key) ?? 0;
        sequenceCounts.set(key, count + 1);
        data = data.__sequence[Math.min(count, data.__sequence.length - 1)];
      }
      if (data !== undefined) return envelope(data);
      const delayMs = Number(args.params?.fakeDelayMs ?? 0);
      if (delayMs > 0) await new Promise((resolve) => setTimeout(resolve, delayMs));
      return textResult({ method: args.method, rows: [] });
    }
    case 'fundkit_typed_read': {
      // The profile host's typed reads (lib/session/ccxt-host.mjs), answered from fixtures keyed
      // "fundkit_typed_read:<read>"; {"__sequence": [...]} answers its items in turn, then the last.
      let data = fixture(name, { method: args.read });
      // A narrowed public read (`select`) answers from the raw list fixture of the same endpoint,
      // narrowed by fundkit's own selection, as the profile host does before serializing.
      const spec = typedRead(exchange, args.read);
      if (data === undefined && spec?.select) {
        let raw = fixture('call_implicit_get', { method: IMPLICIT_OF[`${exchange}:${args.read}`] });
        // A raw list given as {"__sequence": [...]} is answered item by item, each narrowed in turn.
        if (raw && typeof raw === 'object' && Array.isArray(raw.__sequence)) {
          const key = `raw:${args.read}:${crypto.createHash('sha256').update(JSON.stringify(raw)).digest('hex')}`;
          const count = sequenceCounts.get(key) ?? 0;
          sequenceCounts.set(key, count + 1);
          raw = raw.__sequence[Math.min(count, raw.__sequence.length - 1)];
        }
        if (raw !== undefined) data = raw?.__error ? raw : spec.select(raw);
      }
      if (data && typeof data === 'object' && Array.isArray(data.__sequence)) {
        const key = `typed:${args.read}`;
        const count = sequenceCounts.get(key) ?? 0;
        sequenceCounts.set(key, count + 1);
        data = data.__sequence[Math.min(count, data.__sequence.length - 1)];
      }
      if (data === undefined) return failure('UNKNOWN_READ');
      return envelope(data);
    }
    case 'withdraw':
    case 'transfer':
      return moneyMove(name, args);
    default:
      return textResult({ code: 'WOULD_HAVE_RUN', name }, true);
  }
}

function initialize(message) {
  hostCapabilities = message.params.capabilities ?? {};
  record({ type: 'init', caps: hostCapabilities, clientInfo: message.params.clientInfo });
  write({
    id: message.id,
    result: {
      protocolVersion: message.params.protocolVersion,
      capabilities: { tools: {} },
      serverInfo: { name: 'ccxt-mcp', version: '0.1.3-fake' },
    },
  });
}

function onMessage(message) {
  if (message.method === undefined) {
    record({ type: 'response', id: message.id ?? null });
    const resolve = pendingAnswers.get(message.id);
    pendingAnswers.delete(message.id);
    resolve?.(message);
    return;
  }
  switch (message.method) {
    case 'initialize':
      initialize(message);
      return;
    case 'notifications/initialized':
      return;
    case 'tools/list': {
      const tools = TOOL_NAMES.map((name) => ({ name, description: name, inputSchema: { type: 'object' } }));
      write({ id: message.id, result: { tools } });
      return;
    }
    case 'tools/call':
      callTool(message.params.name, message.params.arguments ?? {}).then((result) =>
        write({ id: message.id, result }),
      );
      return;
    case 'notifications/cancelled':
      record({ type: 'cancelled', params: message.params });
      return;
    default:
      record({ type: 'unexpected', method: message.method });
      if (message.id !== undefined) write({ id: message.id, error: { code: -32601, message: 'not found' } });
  }
}

let pending = '';
process.stdin.setEncoding('utf8');
process.stdin.on('data', (chunk) => {
  pending += chunk;
  let newline;
  while ((newline = pending.indexOf('\n')) >= 0) {
    const line = pending.slice(0, newline);
    pending = pending.slice(newline + 1);
    if (line.trim()) onMessage(JSON.parse(line));
  }
});
process.stdin.on('end', () => process.exit(0));
process.on('SIGTERM', () => {
  record({ type: 'sigterm' });
  process.exit(0);
});
