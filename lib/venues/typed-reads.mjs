// Typed reads: the few venue reads that fundkit needs in a form pinned ccxt 4.5.85 or ccxt-mcp 0.1.3
// cannot give it.
//
// Each read is one fixed request (path, API section, HTTP method and parameters are constants
// here). The session's profile host (lib/session/ccxt-host.mjs) sends it on the profile's own
// authenticated ccxt instance, inside the profile process that holds the key, so ccxt's own signer,
// host, rate limiter and nonce counter are the ones every other call of that account uses. The tool
// takes an account and the name of one read, nothing else: no path, no method and no parameters
// come from the caller, so it can never sign anything other than these requests.
//
// A read with `select` is narrowed in that process, before ccxt-mcp serializes the result: ccxt-mcp
// replaces any result above 80000 characters with a truncation marker (its js/format.js toContent), and
// WhiteBIT's public assets and fee lists name every currency, so the USDT rows would be lost on a long
// list. `select` keeps exactly the USDT rows, unchanged; everything else is dropped. `public` reads
// are unsigned and may run on a deposit-only profile too.

export const TYPED_READ_TOOL = 'fundkit_typed_read';

const isObject = (value) => Boolean(value) && typeof value === 'object' && !Array.isArray(value);

/** WhiteBIT GET /api/v4/public/assets: only the `USDT` entry (absent stays absent). */
export function selectWhitebitUsdtAsset(data) {
  if (!isObject(data)) return { notAnObject: true };
  return Object.hasOwn(data, 'USDT') ? { USDT: data.USDT } : {};
}

/** WhiteBIT GET /api/v4/public/fee: only the rows keyed `USDT (<network>)`, unchanged. */
export function selectWhitebitUsdtFees(data) {
  if (!isObject(data)) return { notAnObject: true };
  return Object.fromEntries(Object.entries(data).filter(([key]) => key.startsWith('USDT (')));
}

/** exchange -> read name -> the fixed request. */
export const TYPED_READS = Object.freeze({
  whitebit: Object.freeze({
    // docs.whitebit.com/api-reference/account-wallet/withdrawable-balance: totalBalanceStable,
    // lockedBalanceStable, availableBalanceStable (stable-coin equivalent) and assets (per currency).
    withdrawableBalance: Object.freeze({
      path: 'main-account/withdrawable-balance',
      api: Object.freeze(['v4', 'private']),
      method: 'POST',
      params: Object.freeze({}),
    }),
    // docs.whitebit.com/api-reference/account-wallet/main-balance, raw and without `ticker` (the
    // documented per-currency object: {"USDT": {main_balance, pending_deposit_amount}}; with a ticker
    // the page describes a flat answer for an unknown one). ccxt 4.5.85 defines this endpoint, but its
    // fetchBalance drops pending_deposit_amount (parseBalance reads only main_balance, with no info).
    mainBalance: Object.freeze({
      path: 'main-account/balance',
      api: Object.freeze(['v4', 'private']),
      method: 'POST',
      params: Object.freeze({}),
    }),
    // docs.whitebit.com/api-reference/market-data/asset-status-list (ccxt 4.5.85 v4PublicGetAssets),
    // narrowed to USDT before serialization.
    usdtAsset: Object.freeze({
      path: 'assets',
      api: Object.freeze(['v4', 'public']),
      method: 'GET',
      params: Object.freeze({}),
      public: true,
      select: selectWhitebitUsdtAsset,
    }),
    // docs.whitebit.com/api-reference/market-data/fee (ccxt 4.5.85 v4PublicGetFee), narrowed to the
    // `USDT (<network>)` rows before serialization.
    usdtFees: Object.freeze({
      path: 'fee',
      api: Object.freeze(['v4', 'public']),
      method: 'GET',
      params: Object.freeze({}),
      public: true,
      select: selectWhitebitUsdtFees,
    }),
  }),
});

/** The fixed request for one read, or null when the exchange has no such read. */
export function typedRead(exchange, name) {
  const reads = TYPED_READS[exchange];
  return reads && Object.hasOwn(reads, name) ? reads[name] : null;
}

/** Whether a tools/call is one of the typed reads of this exchange (exact arguments only). */
export function isTypedReadCall(exchange, tool, args) {
  if (tool !== TYPED_READ_TOOL || !args || typeof args !== 'object' || Array.isArray(args)) return false;
  const keys = Object.keys(args).sort();
  return (
    JSON.stringify(keys) === JSON.stringify(['account', 'read']) &&
    typeof args.read === 'string' &&
    typedRead(exchange, args.read) !== null
  );
}
