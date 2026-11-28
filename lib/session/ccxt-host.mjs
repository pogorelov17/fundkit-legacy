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
// a later nonce never reaches WhiteBIT before an earlier one. The key never leaves this process,
// as before; the session redacts everything it prints.
//
// The tool takes `account` and `read` (a read name) only. It refuses any read that is not listed
// for the account's exchange, and it refuses every read unless the loaded ccxt-mcp, ccxt and MCP
// SDK are the pinned versions (lib/constants.mjs PINS), whose signing fundkit has verified.

import fs from 'node:fs';
import path from 'node:path';
import { pathToFileURL } from 'node:url';
import { PINS } from '../constants.mjs';
import { TYPED_READ_TOOL, TYPED_READS, typedRead } from '../venues/typed-reads.mjs';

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

/** Send the signed (private) requests of one exchange instance one at a time, in order. */
export function serializeSigned(exchange) {
  if (exchange.__fundkitSerialized) return exchange;
  const original = exchange.fetch2.bind(exchange);
  let tail = Promise.resolve();
  exchange.fetch2 = (requestPath, api, ...rest) => {
    if (!Array.isArray(api) || api[1] !== 'private') return original(requestPath, api, ...rest);
    const next = tail.then(() => original(requestPath, api, ...rest));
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
  const pools = ctx.pools;
  const build = pools.buildAuthenticated.bind(pools);
  pools.buildAuthenticated = (account) => {
    const exchange = build(account);
    return TYPED_READS[exchange.id] ? serializeSigned(exchange) : exchange;
  };

  server.registerTool(
    TYPED_READ_TOOL,
    {
      title: 'fundkit typed read',
      description:
        "One fixed signed read that pinned ccxt does not define, on the account's own authenticated instance " +
        '(WhiteBIT: withdrawableBalance, mainBalance). No path, method or parameters are taken.',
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
        const data = await exchange.request(spec.path, [...spec.api], spec.method, { ...spec.params });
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
  await server.connect(new StdioServerTransport());
  log('info', `ccxt-mcp ${version} (ccxt ${loader.ccxtVersion()}) in the fundkit profile host`);
  pools.prewarm();
}
