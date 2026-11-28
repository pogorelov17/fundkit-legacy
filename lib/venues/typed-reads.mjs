// Typed reads: the few signed venue reads that fundkit needs and pinned ccxt 4.5.85 does not define.
//
// Each read is one fixed request (path, API section, HTTP method and parameters are constants
// here). The session's profile host (lib/session/ccxt-host.mjs) sends it on the profile's own
// authenticated ccxt instance, inside the profile process that holds the key, so ccxt's own signer,
// host, rate limiter and nonce counter are the ones every other call of that account uses. The tool
// takes an account and the name of one read, nothing else: no path, no method and no parameters
// come from the caller, so it can never sign anything other than these requests.

export const TYPED_READ_TOOL = 'fundkit_typed_read';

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
