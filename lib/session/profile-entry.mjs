// The entry point of a session profile process: `node profile-entry.mjs <ccxt-mcp server path>`.
// For the installed pinned ccxt-mcp it starts the profile host (ccxt-host.mjs: the same server, plus
// fundkit's typed reads); any other path (a test stand-in) is loaded unchanged.

import { pathToFileURL } from 'node:url';
import { isCcxtMcpServer, startHost } from './ccxt-host.mjs';

const target = process.argv[2];
if (!target) {
  process.stderr.write('profile-entry: no ccxt-mcp server path\n');
  process.exit(2);
}
if (isCcxtMcpServer(target)) await startHost(target);
else await import(pathToFileURL(target).href);
