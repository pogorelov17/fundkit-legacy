// The profile host: runs the pinned ccxt-mcp server in this process, exactly as its own server.js
// does (its logging first, its config, its createServer, its stdio transport, its shutdown), and
// adds one tool, `fundkit_typed_read`, for the fixed signed reads of lib/venues/typed-reads.mjs.
//
// Why here. A signed WhiteBIT read must use the key, the host and the nonce of the account's own
// ccxt instance: WhiteBIT requires every nonce of a key to be larger than the previous one, and ccxt
// keeps that counter per instance ("it narrows the duplicate-nonce race but does not remove it
// across instances or processes", ccxt 4.5.85 Exchange.incrementingNonce). So the read runs in the
// profile process that holds the key, on the instance ccxt-mcp's pools built for the account, and
// the signed requests of each WhiteBIT instance are sent one at a time (sign and send in order), so
// a later nonce never reaches WhiteBIT before an earlier one. One key can serve several profile
// processes of a session at once, so each signed request also waits for the key's turn from the
// session daemon and signs above the highest nonce the key has used (lib/session/signed-order.mjs).
// The key never leaves this process, as before; the session redacts everything it prints.
//
// The tool takes `account` and `read` (a read name) only. It refuses any read that is not listed
// for the account's exchange, and it refuses every read unless the loaded ccxt-mcp, ccxt and MCP
// SDK are the pinned versions (lib/constants.mjs PINS), whose signing fundkit has verified.

import fs from 'node:fs';
import path from 'node:path';
import { pathToFileURL } from 'node:url';
import { PINS } from '../constants.mjs';
import { TYPED_READ_TOOL, typedRead } from '../venues/typed-reads.mjs';
import { ORDERED_EXCHANGES, SIGNED_DONE, SIGNED_TURN, TURN_ID } from './signed-order.mjs';

// A turn not granted within this time fails its request before anything is signed or sent.
const TURN_TIMEOUT_MS = 60_000;

function packageVersion(file) {
  try {
    return JSON.parse(fs.readFileSync(file, 'utf8')).version ?? null;
  } catch {
    return null;
  }
}

/** Whether `serverPath` is a ccxt-mcp server.js in an installed package (not a test stand-in). */
export function isCcxtMcpServer(serverPath) {
  const dir = path.dirname(path.resolve(serverPath));
  try {
    const manifest = JSON.parse(fs.readFileSync(path.join(dir, '..', 'package.json'), 'utf8'));
    return (
      manifest.name === 'ccxt-mcp' &&
      path.basename(serverPath) === 'server.js' &&
      fs.existsSync(path.join(dir, 'factory.js'))
    );
  } catch {
    return false;
  }
}

/**
 * The profile's side of the session's signed-request turns (lib/session/signed-order.mjs), over the
 * MCP stdio transport: `take()` resolves with the nonce floor once the turn is granted; `done(nonce)`
 * ends it. A turn the daemon does not grant within `timeoutMs` fails the request (nothing is signed or
 * sent); if it is granted later, it is given back at once.
 */
export function turnClient(transport, { timeoutMs = TURN_TIMEOUT_MS } = {}) {
  let next = 1;
  const pending = new Map();
  const abandoned = new Set();
  const done = (nonce) =>
    void transport.send({ jsonrpc: '2.0', method: SIGNED_DONE, params: { nonce } }).catch(() => {});
  return {
    /** Route the daemon's answers to turns here; everything else goes to `inner`. */
    intercept(inner) {
      return (message, ...rest) => {
        const id = message?.id;
        if (message && message.method === undefined && typeof id === 'string' && id.startsWith(TURN_ID)) {
          const waiter = pending.get(id);
          pending.delete(id);
          if (waiter) waiter(message);
          else if (abandoned.delete(id)) done(null);
          return;
        }
        inner?.(message, ...rest);
      };
    },
    take(lastNonce) {
      const id = `${TURN_ID}${next++}`;
      return new Promise((resolve, reject) => {
        const timer = setTimeout(() => {
          pending.delete(id);
          abandoned.add(id);
          reject(new Error('the session granted no turn for a signed request of this key'));
        }, timeoutMs);
        pending.set(id, (message) => {
          clearTimeout(timer);
          const floor = message.result?.floor;
          if (message.error || !Number.isSafeInteger(floor)) {
            done(lastNonce());
            reject(
              new Error(
                `the session refused a signed-request turn (${message.error?.message ?? 'no floor'})`,
              ),
            );
            return;
          }
          resolve(floor);
        });
        transport.send({ jsonrpc: '2.0', id, method: SIGNED_TURN }).catch((error) => {
          clearTimeout(timer);
          pending.delete(id);
          reject(error);
        });
      });
    },
    done,
  };
}

/**
 * Send the signed (private) requests of one exchange instance one at a time, in order; with `turns`,
 * each also waits for the key's turn across the session's processes and signs above the nonce floor.
 */
export function orderSigned(exchange, turns = null) {
  if (exchange.__fundkitSerialized) return exchange;
  const original = exchange.fetch2.bind(exchange);
  const lastNonce = () => {
    const value = exchange.options?.lastNonce;
    return Number.isSafeInteger(value) ? value : 0;
  };
  let tail = Promise.resolve();
  exchange.fetch2 = (requestPath, api, ...rest) => {
    if (!Array.isArray(api) || api[1] !== 'private') return original(requestPath, api, ...rest);
    const next = tail.then(async () => {
      if (!turns) return original(requestPath, api, ...rest);
      const floor = await turns.take(lastNonce);
      try {
        // ccxt's incrementingNonce signs above options.lastNonce: above every nonce of this key so far.
        if (floor > lastNonce()) exchange.options.lastNonce = floor;
        return await original(requestPath, api, ...rest);
      } finally {
        turns.done(lastNonce());
      }
    });
    tail = next.catch(() => {});
    return next;
  };
  Object.defineProperty(exchange, '__fundkitSerialized', { value: true });
  return exchange;
}

/** Start ccxt-mcp from `serverPath` (…/node_modules/ccxt-mcp/js/server.js) with the typed reads. */
export async function startHost(serverPath) {
  const dir = path.dirname(path.resolve(serverPath));
  const modules = path.resolve(dir, '..', '..');
  const load = (file) => import(pathToFileURL(file).href);
  // ccxt-mcp's logging must load first: it moves console output off stdout (the JSON-RPC channel).
  const { log, setLogRedactor } = await load(path.join(dir, 'logging.js'));
  const sdkRoot = path.join(modules, '@modelcontextprotocol', 'sdk');
  const { StdioServerTransport } = await load(path.join(sdkRoot, 'dist', 'esm', 'server', 'stdio.js'));
  const loader = await load(path.join(dir, 'ccxt-loader.js'));
  const { loadConfig } = await load(path.join(dir, 'config.js'));
  const { redact } = await load(path.join(dir, 'redact.js'));
  const { isBenignStreamClose } = await load(path.join(dir, 'errors.js'));
  const { createServer } = await load(path.join(dir, 'factory.js'));
  const { run, accountParam } = await load(path.join(dir, 'tools', 'common.js'));
  const { ok } = await load(path.join(dir, 'format.js'));
  const version = packageVersion(path.join(dir, '..', 'package.json'));
  const pinned =
    version === PINS['ccxt-mcp'] &&
    // The ccxt package ccxt-mcp loads (its own `version` constant says 4.5.84 in the 4.5.85 build).
    packageVersion(path.join(modules, 'ccxt', 'package.json')) === PINS.ccxt &&
    packageVersion(path.join(sdkRoot, 'package.json')) === PINS['@modelcontextprotocol/sdk'];

  setLogRedactor(redact);
  const config = loadConfig();
  const { server, ctx } = createServer({
    config,
    ccxtModule: loader.ccxt,
    poolsDeps: {
      exchangeClass: loader.exchangeClass,
      isKnownExchange: loader.isKnownExchange,
      allExchangeIds: loader.allExchangeIds,
      closestMatches: loader.closestMatches,
    },
    version,
  });
  const transport = new StdioServerTransport();
  const turns = turnClient(transport);
  const pools = ctx.pools;
  const build = pools.buildAuthenticated.bind(pools);
  pools.buildAuthenticated = (account) => {
    const exchange = build(account);
    return ORDERED_EXCHANGES.has(exchange.id) ? orderSigned(exchange, turns) : exchange;
  };

  server.registerTool(
    TYPED_READ_TOOL,
    {
      title: 'fundkit typed read',
      description:
        "One fixed read on the account's own authenticated instance (WhiteBIT: withdrawableBalance, " +
        'mainBalance, and the public usdtAsset and usdtFees narrowed to USDT before they are returned). ' +
        'No path, method or parameters are taken.',
      inputSchema: {
        account: accountParam,
        read: accountParam.describe('the name of one fixed read of this account’s exchange'),
      },
      annotations: { readOnlyHint: true, openWorldHint: true },
    },
    async ({ account, read }) =>
      run({ tool: TYPED_READ_TOOL, account }, async () => {
        const fail = (code, message) => ({ ok: false, error: { code, message, retryable: false, hint: '' } });
        if (!pinned) {
          return fail(
            'PIN_MISMATCH',
            'typed reads run only on the pinned ccxt-mcp, ccxt and MCP SDK versions',
          );
        }
        const { exchange } = await pools.getAuthenticated(account);
        const spec = typedRead(exchange.id, read);
        if (!spec) {
          return fail('UNKNOWN_READ', `${JSON.stringify(read)} is not a typed read of ${exchange.id}`);
        }
        const raw = await exchange.request(spec.path, [...spec.api], spec.method, { ...spec.params });
        // Narrowed here, in the process that read it, before ccxt-mcp's size budget can cut it.
        const data = spec.select ? spec.select(raw) : raw;
        return ok(data, {
          exchange: exchange.id,
          read,
          endpoint: `${spec.method} /api/${spec.api[0]}/${spec.path}`,
        });
      }),
  );

  let shuttingDown = false;
  const shutdown = async (reason, code = 0) => {
    if (shuttingDown) return;
    shuttingDown = true;
    log('info', `shutting down (${reason})`);
    try {
      await ctx.subscriptions.closeAll();
      await pools.closeAll();
    } catch {
      // nothing useful left to do on the way out
    }
    process.exit(code);
  };
  process.on('SIGINT', () => void shutdown('SIGINT'));
  process.on('SIGTERM', () => void shutdown('SIGTERM'));
  process.stdin.on('end', () => void shutdown('stdin closed'));
  process.stdin.on('close', () => void shutdown('stdin closed'));
  process.on('uncaughtException', (error) => {
    log('error', `uncaught exception: ${redact(String(error?.stack ?? error))}`);
    void shutdown('uncaught exception', 1);
  });
  process.on('unhandledRejection', (reason) => {
    if (isBenignStreamClose(reason)) return;
    log('error', `unhandled rejection: ${redact(String(reason?.stack ?? reason))}`);
  });
  await server.connect(transport);
  // The daemon's answers to turns arrive on the same stdio; they never reach the MCP server.
  transport.onmessage = turns.intercept(transport.onmessage);
  log('info', `ccxt-mcp ${version} (ccxt ${loader.ccxtVersion()}) in the fundkit profile host`);
  pools.prewarm();
}
