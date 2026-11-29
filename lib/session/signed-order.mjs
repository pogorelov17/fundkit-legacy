// The order of one API key's signed requests across the session's profile processes.
//
// WhiteBIT: "Ensure each nonce is larger than previous requests" (docs.whitebit.com, authentication).
// ccxt 4.5.85 keeps its nonce counter per exchange instance ("it narrows the duplicate-nonce race but
// does not remove it across instances or processes", Exchange.incrementingNonce), and one key may
// serve several profiles of a session at once (source, deposit-only, a plan's single-use profile),
// each its own process with its own instance. So the profile host (lib/session/ccxt-host.mjs) asks the
// session daemon for a turn before each signed request of such a key, and reports the nonce it used
// when the answer is back. The daemon grants one turn per key at a time, in request order, and hands
// the next holder the highest nonce used so far, which the host makes its instance's floor. A turn is
// held only while one signed request is signed, sent and answered (never while a human answers a
// native form: ccxt-mcp asks first and signs after), and is released when its process exits.
//
// Wire (JSON-RPC on the profile's stdio, never forwarded to a host):
//   profile -> daemon  {id, method: 'fundkit/signed-turn'}            ask for the key's next turn
//   daemon -> profile  {id, result: {floor}}                           granted; floor = last nonce used
//   profile -> daemon  {method: 'fundkit/signed-done', params: {nonce}} the request is answered

export const SIGNED_TURN = 'fundkit/signed-turn';
export const SIGNED_DONE = 'fundkit/signed-done';
/** The id prefix of a turn request; only the daemon answers one (it drops a client's response). */
export const TURN_ID = 'fundkit-turn-';

/** Exchanges whose signed requests need strictly increasing nonces per key across processes. */
export const ORDERED_EXCHANGES = Object.freeze(new Set(['whitebit']));

/** The daemon's side: one queue per key. `send(entry, message)` answers a profile. */
export class SignedTurns {
  #keys = new Map();
  #send;

  constructor(send) {
    this.#send = send;
  }

  #state(key) {
    let state = this.#keys.get(key);
    if (!state) {
      state = { holder: null, waiting: [], lastNonce: 0 };
      this.#keys.set(key, state);
    }
    return state;
  }

  /** A profile asks for a turn on `key` (exchange and key fingerprint). */
  request(key, entry, id) {
    const state = this.#state(key);
    state.waiting.push({ entry, id });
    this.#grant(state);
  }

  /** The holder's request is answered; `nonce` is the highest nonce its instance has used. */
  done(key, entry, nonce) {
    const state = this.#keys.get(key);
    if (!state || state.holder?.entry !== entry) return;
    if (Number.isSafeInteger(nonce) && nonce > state.lastNonce) state.lastNonce = nonce;
    state.holder = null;
    this.#grant(state);
  }

  /** A profile exited: its turn and its place in every queue are gone. */
  release(entry) {
    for (const state of this.#keys.values()) {
      state.waiting = state.waiting.filter((item) => item.entry !== entry);
      if (state.holder?.entry === entry) {
        state.holder = null;
        this.#grant(state);
      }
    }
  }

  #grant(state) {
    if (state.holder || state.waiting.length === 0) return;
    state.holder = state.waiting.shift();
    this.#send(state.holder.entry, {
      jsonrpc: '2.0',
      id: state.holder.id,
      result: { floor: state.lastNonce },
    });
  }
}
