// Native flows of the `fundkit` MCP server: a verified deposit address with a verified QR, and an
// exchange A → exchange B transfer prepared from live reads on both ends and dispatched after
// exactly one human confirmation bound to the plan's fields.
//
// Every read goes through a session profile, so the session daemon still decides each call by
// the profile's role. Holds carry an exact reason and never ask the user to look anything up.

import fs from 'node:fs';
import { credentialsArg } from '../credentials.mjs';
import { normalizeExchange, exchangeLabel } from '../exchanges.mjs';
import {
  canonicalJson,
  dispatchClaimed,
  hashOf,
  isPlanId,
  loadPlan,
  loadResult,
  newPlanId,
  planAlias,
  savePlan,
  saveResult,
  transactionDigest,
} from '../plans.mjs';
import { writeVerifiedQr } from '../qr/index.mjs';
import { boundedEnv, codedError, nowIso } from '../util.mjs';
import { formatDecimal, isMultiple, jsonSafe, parseDecimal } from '../venues/decimal.mjs';
import { hold, nativeVenue, NATIVE_VENUES } from '../venues/index.mjs';
import {
  AMOUNT_TYPES,
  checkDestinationMinimum,
  feeUnknown,
  minimumText,
  minimumUnknown,
  unknownFeeNotice,
  UNPUBLISHED_BASIS,
  withdrawAmountFor,
} from '../venues/minimum.mjs';
import { calculate, calculationRecord, feeTerms } from '../venues/calculation.mjs';
import { NETWORKS, normalizeNetwork } from '../venues/networks.mjs';
import { ENROLLMENT_KINDS, recheckConditions } from '../venues/evidence.mjs';
import { AMOUNT_TYPE_MESSAGE, argsProblem } from './args.mjs';
import {
  confirmationSchema,
  confirmationText,
  destinationFeeText,
  previewMatchesPlan,
  requestedText,
} from './confirmation.mjs';

const READ_TIMEOUT_MS = 180_000;

const PLAN_TTL_MS = boundedEnv('FUNDKIT_PLAN_TTL_MS', 10 * 60_000, 1000, 10 * 60_000);
// Below ccxt-mcp's 300 s form wait. Tests may shorten both (never lengthen).
const FORM_TIMEOUT_MS = boundedEnv('FUNDKIT_FORM_TIMEOUT_MS', 280_000, 500, 280_000);
// Every plan reads both ends again after the approval and before passing it on (source, then
// destination, each bounded by RECHECK_DEADLINE_MS); the card waits that much less, so card and
// rechecks together stay inside the form wait.
const RECHECK_DEADLINE_MS = 15_000;
const NOT_SENT_CODES = new Set([
  'CONFIRM_DECLINED',
  'CONFIRM_CANCELED',
  'CONFIRM_UNAVAILABLE',
  'PLAN_ALREADY_DISPATCHED',
  'PLAN_ARGS_CHANGED',
  'PLAN_FIELDS',
  'PLAN_EXPIRED',
  'PLAN_PROFILE_ONLY',
  'KEY_CHECK_REQUIRED',
  'TRANSFER_VALUE_CAP',
  'DAILY_VALUE_CAP',
  'TIER_DISABLED',
]);

function text(body, isError = false) {
  return { content: [{ type: 'text', text: JSON.stringify(body, null, 2) }], isError };
}

const errorText = (body) => text(body, true);

/**
 * The withdrawal right a source key check shows: 'granted', 'denied' or 'unknown'. Only 'granted'
 * lets a plan be prepared or dispatched; a venue whose read shows nothing either way is 'unknown'.
 */
export function withdrawRightOf(venue, keyFacts) {
  if (typeof venue.withdrawRight === 'function') return venue.withdrawRight(keyFacts);
  return venue.canWithdraw(keyFacts) ? 'granted' : 'denied';
}

function rightHold(venue, keyFacts, right) {
  const label = venue.label;
  if (right === 'denied') {
    return {
      code: 'SOURCE_KEY_CANNOT_WITHDRAW',
      detail: `the ${label} key check shows no withdrawal right, so ${label} would refuse the withdrawal`,
    };
  }
  return {
    code: 'SOURCE_KEY_RIGHT_UNKNOWN',
    detail:
      `the ${label} key's withdrawal right is not established` +
      `${keyFacts?.withdrawRightReason ? ` (${keyFacts.withdrawRightReason})` : ''}; an unknown right never ` +
      'authorizes a withdrawal',
    // Why the operator evidence for the right was not usable (not imported, another key, ...).
    ...(keyFacts?.withdrawRightEvidence ? { evidence: keyFacts.withdrawRightEvidence } : {}),
  };
}

/** A venue's local evidence check before credentials (WhiteBIT): null, or the hold as a body. */
function precheck(venue, direction) {
  try {
    venue.precheck?.(direction);
    return null;
  } catch (error) {
    if (!error.hold) throw error;
    return holdBody(error);
  }
}

/** 'conditional' when any fact is operator evidence, else 'native'. */
function readinessOf(conditions) {
  return conditions.length > 0 ? 'conditional' : 'native';
}

/**
 * The operator facts an answer relies on, split by kind: one-time enrollment facts about the account
 * or key (entity, contract pins, key right), and per-transfer values typed by the operator. fundkit
 * reads no per-transfer operator value, so `perTransfer` lists any condition of another kind (none).
 */
function operatorInputs(conditions) {
  const label = (item) => `${exchangeLabel(item.venue)} ${item.fact}`;
  return {
    perTransfer: conditions.filter((item) => !ENROLLMENT_KINDS.has(item.kind)).map(label),
    enrollment: conditions.filter((item) => ENROLLMENT_KINDS.has(item.kind)).map(label),
  };
}

/** Parse a ccxt-mcp tool result into its envelope. */
function envelopeOf(result) {
  try {
    return JSON.parse(result?.content?.[0]?.text ?? 'null') ?? {};
  } catch {
    return {};
  }
}

function errorCode(envelope) {
  if (typeof envelope.error === 'string') return envelope.error;
  return envelope.error?.code ?? envelope.code ?? 'TOOL_ERROR';
}

/** A `read(tool, args)` bound to one profile: returns the envelope's data or throws its error. */
function readerFor(profile, timeoutMs = READ_TIMEOUT_MS) {
  return async (tool, args) => {
    const response = await profile.request(
      'tools/call',
      { name: tool, arguments: args },
      { timeoutMs, call: { channel: 'read' } },
    );
    if (response.error) throw codedError('PROFILE_ERROR', response.error.message);
    const envelope = envelopeOf(response.result);
    if (response.result?.isError || envelope.ok !== true) {
      const message = envelope.error?.message ?? envelope.message ?? 'the read failed';
      // The error's ccxt class and the venue's own message, kept apart for an exact match (Gate's parser).
      throw codedError(errorCode(envelope), `${tool} ${args.method ?? ''}: ${message}`.trim(), {
        type: typeof envelope.error?.type === 'string' ? envelope.error.type : null,
        venueMessage: typeof envelope.error?.message === 'string' ? envelope.error.message : null,
      });
    }
    return envelope.data;
  };
}

function holdBody(error, extra = {}) {
  return {
    error: error.code ?? 'READ_FAILED',
    message: error.message,
    hold: Boolean(error.hold),
    ...extra,
  };
}

function money(units) {
  return formatDecimal(units);
}

function networkFacts(network, exchange) {
  return {
    code: network.code,
    label: network.label,
    chainId: network.chainId,
    contract: network.contract,
    venueId: network.ids[exchange],
  };
}

/**
 * fundkit supports USDT only. A request without a coin is USDT; any other coin (USDC included)
 * is refused before a session, a read or a write, never read or sent as USDT.
 */
function coinError(value) {
  if (value === undefined) return null;
  if (typeof value === 'string' && value.trim().toUpperCase() === 'USDT') return null;
  return {
    error: 'UNSUPPORTED_COIN',
    field: 'coin',
    message:
      `only USDT is supported, named as a string; ${JSON.stringify(value)} is refused. ` +
      'Nothing was read or sent.',
  };
}

/**
 * Run `work` within RECHECK_DEADLINE_MS. Never rejects: resolves its value, {timedOut: true}, or
 * {thrown: error} when it threw (a failed read, a hold).
 */
async function withDeadline(work) {
  let timer;
  const deadline = new Promise((resolve) => {
    timer = setTimeout(() => resolve({ timedOut: true }), RECHECK_DEADLINE_MS);
  });
  const run = (async () => {
    try {
      return await work();
    } catch (error) {
      return { thrown: error };
    }
  })();
  try {
    return await Promise.race([run, deadline]);
  } finally {
    clearTimeout(timer);
  }
}

/** The source's per-withdrawal limits on the amount: step, minimum and maximum. Throws a hold. */
function sourceLimits(label, src, W) {
  if (!isMultiple(W, src.step)) {
    throw hold(
      'AMOUNT_STEP',
      src.stepRule
        ? `${money(W)} ${src.stepRule}`
        : `${money(W)} is not a multiple of ${label}'s step ${money(src.step)}`,
    );
  }
  if (W < src.min) throw hold('BELOW_WITHDRAW_MIN', `${label} minimum withdrawal is ${money(src.min)}`);
  if (src.max !== null && src.max !== undefined && W > src.max) {
    throw hold('ABOVE_WITHDRAW_MAX', `${label} allows at most ${money(src.max)} per withdrawal now`);
  }
}

/** The one source wallet that covers the largest debit (or the named one); throws a hold otherwise. */
function sourceWallet(label, src, debit, name = null) {
  const wallets = name === null ? src.wallets : src.wallets.filter((item) => item.wallet === name);
  const wallet = wallets.find((item) => item.free !== null && item.free >= debit.max);
  if (!wallet) {
    const available = src.wallets.map(
      (item) => `${item.wallet} ${item.free === null ? 'unreadable' : money(item.free)}`,
    );
    throw hold(
      'INSUFFICIENT_BALANCE',
      `needs ${money(debit.max)} USDT available in ${name === null ? 'one' : `the ${name}`} ${label} wallet; ` +
        `available: ${available.join(', ')}`,
    );
  }
  return wallet;
}

/**
 * The destination's minimum and per-deposit cap. A venue that applies them to the deposit reaching its
 * address before its own fee (`dst.thresholdsOn: 'deposit'`, KuCoin) has them checked on that amount
 * (`onChain`), whether its fee is known or not; the credit after a known fee must still be positive.
 * Any other venue has them checked on the conservative credit. `credit` is null when the fee is unknown.
 */
function destinationFigures(label, dst, { onChain, credit }, network) {
  if (dst.thresholdsOn === 'deposit' || credit === null) {
    depositAmountFigures(label, dst, onChain, network);
    if (credit !== null && credit.min <= 0n) {
      throw hold(
        'CREDIT_NOT_POSITIVE',
        `the expected credit after ${label}'s deposit fee is ${money(credit.min)} USDT, so nothing would arrive`,
      );
    }
    return;
  }
  // No possible scenario may leave a nonpositive deposit or credit (the credit is never above the deposit).
  checkDestinationMinimum(credit.min, dst, label, 'USDT');
  if (onChain.min <= 0n) {
    throw hold(
      'CREDIT_NOT_POSITIVE',
      `the deposit reaching ${label} could be ${money(onChain.min)} USDT, so nothing would arrive`,
    );
  }
  // A per-deposit cap the destination names bounds every credit the transfer could produce.
  if (dst.depositMax !== null && dst.depositMax !== undefined && credit.max > dst.depositMax) {
    throw hold(
      'ABOVE_DEPOSIT_MAX',
      `${label} accepts at most ${money(dst.depositMax)} USDT per deposit on ${network.label}, ` +
        `and this transfer could credit up to ${money(credit.max)} USDT`,
    );
  }
  incomingLimits(label, dst, onChain, network);
}

/**
 * Limits a destination publishes on the incoming deposit itself, before its own fee (WhiteBIT's public
 * per-deposit maxima and public minimums, `dst.incoming`): every possible incoming amount must be inside
 * them, whatever the credit after the fee.
 */
function incomingLimits(label, dst, onChain, network) {
  const limits = dst.incoming;
  if (!limits) return;
  if (limits.min && onChain.min < limits.min.units) {
    throw hold(
      'BELOW_DEPOSIT_MIN',
      `${label} credits deposits from ${money(limits.min.units)} USDT on ${network.label} (${limits.min.field}); ` +
        `the deposit reaching its address could be ${money(onChain.min)} USDT, before ${label}'s deposit fee`,
    );
  }
  if (limits.max && onChain.max > limits.max.units) {
    throw hold(
      'ABOVE_DEPOSIT_MAX',
      `${label} accepts at most ${money(limits.max.units)} USDT per deposit on ${network.label} ` +
        `(${limits.max.field}), and this transfer could deposit up to ${money(onChain.max)} USDT, before ` +
        `${label}'s deposit fee`,
    );
  }
}

/**
 * The destination's published thresholds on the amount the venue applies them to: the deposit that
 * reaches its address before its own fee, whether that fee is known or (KuCoin only, on a source-debit
 * plan) unknown (`dst.thresholdsOn: 'deposit'`, KuCoin
 * depositMinSize "Minimum deposit amount" and maxDeposit "Maximum amount of single deposit"). A
 * venue that does not show which amount its thresholds bind holds; no credit bound is assumed.
 */
function depositAmountFigures(label, dst, onChain, network) {
  const before = `before ${label}'s deposit fee`;
  if (dst.thresholdsOn !== 'deposit') {
    throw hold(
      'DEPOSIT_FEE_UNKNOWN',
      `${label}'s deposit fee is unknown and ${label} does not show which amount its deposit thresholds apply to`,
    );
  }
  if (dst.contrary) {
    throw hold(
      'DESTINATION_MINIMUM_CONTRARY',
      `${label} reports ${dst.contrary.field} with no documented meaning and its deposit fee is unknown`,
    );
  }
  if (onChain.min <= 0n) {
    throw hold(
      'CREDIT_NOT_POSITIVE',
      `the deposit reaching ${label} could be ${money(onChain.min)} USDT ${before}, so nothing would arrive`,
    );
  }
  if (dst.depositMin === null || dst.depositMin === undefined) {
    if (dst.minimum?.basis !== UNPUBLISHED_BASIS) {
      throw hold(
        'DESTINATION_MINIMUM_UNDOCUMENTED',
        dst.depositMinReason ?? `${label} names no deposit minimum`,
      );
    }
  } else if (onChain.min < dst.depositMin) {
    throw hold(
      'BELOW_DEPOSIT_MIN',
      `${label} credits deposits from ${money(dst.depositMin)} USDT (${dst.minimum.field}); the deposit ` +
        `reaching its address could be ${money(onChain.min)} USDT, ${before}`,
    );
  }
  if (dst.depositMax !== null && dst.depositMax !== undefined && onChain.max > dst.depositMax) {
    throw hold(
      'ABOVE_DEPOSIT_MAX',
      `${label} accepts at most ${money(dst.depositMax)} USDT per deposit on ${network.label}, and this ` +
        `transfer could deposit up to ${money(onChain.max)} USDT ${before}`,
    );
  }
}

/**
 * An unknown destination deposit fee plans only into KuCoin and only from an explicit source debit
 * (`amountType: "debit"`); a withdrawal amount or a target credit holds. Throws a hold.
 */
function unknownFeeGate(sourceLabel, destination, dst, request) {
  const label = destination.venue.label;
  const detail = dst.depositFee?.detail ?? `${label}'s deposit fee is unknown`;
  if (destination.exchange !== 'kucoin') throw hold('DEPOSIT_FEE_UNKNOWN', detail);
  if (request.type === 'debit') return;
  throw hold(
    'DEPOSIT_FEE_UNKNOWN',
    `${detail}. ` +
      (request.type === 'credit'
        ? `A target credit cannot be confirmed while ${label}'s deposit fee is unknown, so it is not planned. `
        : '') +
      `A plan into ${label} with an unknown deposit fee is prepared only from an explicit source debit ` +
      `(amountType "debit": the most that may leave ${sourceLabel}, fees included), and its credit stays ` +
      `unconfirmed; a withdrawal amount or a target credit plans once ${label} answers a decimal ` +
      'depositFeeRate on this chain',
  );
}

const NETWORK_ORDER = Object.keys(NETWORKS);
const SELECTION_BASIS = Object.freeze({
  withdraw: 'smallest largest total cost',
  debit: 'largest guaranteed credit',
  credit: 'smallest largest debit',
  unknown: "largest deposit before the destination's unknown fee",
});
const compareUnits = (x, y) => (x < y ? -1 : x > y ? 1 : 0);

/**
 * The networks that planned, best first, by what the request asks for, on figures computed per scenario
 * (lib/venues/calculation.mjs): a withdrawal amount by the smallest largest attainable total cost (source
 * fee plus destination fee in the worst scenario), then the smaller largest debit; a source debit by the
 * largest guaranteed credit (the smallest credit over the scenarios), then the smaller largest debit; a
 * target credit by the smallest largest debit, then the larger guaranteed credit. A network whose
 * destination deposit fee is unknown (KuCoin, on a source debit only) has no credit or cost, so it ranks
 * after every eligible network with a known fee; among those, the largest guaranteed incoming deposit
 * decides, then the smaller largest debit. Equal figures keep fundkit's fixed network order (TRC20,
 * BEP20, ERC20, TON). Returns {ranked, selection}; `selection` says what was compared, for every network.
 */
function rankNetworks(ready, request) {
  const known = (item) => !item.unknownFee;
  const order = (item) => NETWORK_ORDER.indexOf(item.network.code);
  const key = (item) => {
    if (!known(item)) return [1n, -item.onChain.min, item.debit.max];
    if (request.type === 'debit') return [0n, -item.credit.min, item.debit.max];
    if (request.type === 'credit') return [0n, item.debit.max, -item.credit.min];
    return [0n, item.cost.max, item.debit.max];
  };
  const ranked = [...ready].sort((x, y) => {
    const a = key(x);
    const b = key(y);
    for (let i = 0; i < a.length; i += 1) {
      const c = compareUnits(a[i], b[i]);
      if (c !== 0) return c;
    }
    return order(x) - order(y);
  });
  const range = ({ min, max }) => (min === max ? money(max) : `${money(min)}–${money(max)}`);
  const unknownCount = ranked.filter((item) => !known(item)).length;
  const best = ranked[0];
  const selection = {
    basis: known(best) ? SELECTION_BASIS[request.type] : SELECTION_BASIS.unknown,
    chosen: best.network.code,
    candidates: ranked.map((item) => ({
      network: item.network.code,
      debit: range(item.debit),
      onChain: range(item.onChain),
      destinationFee: known(item) ? range(item.destinationFee) : 'unknown',
      credit: known(item) ? range(item.credit) : 'unknown',
      cost: known(item) ? range(item.cost) : 'unknown',
    })),
  };
  if (unknownCount === ranked.length) {
    selection.note =
      "The destination's deposit fee is unknown on every network, so they are compared on the deposit " +
      'reaching the address before that fee; the credit stays unknown on each.';
  } else if (unknownCount > 0) {
    selection.note =
      `${unknownCount} network(s) with the destination's deposit fee unknown rank after every network ` +
      'with a known cost: their credit is unknown, so they are never shown as cheaper.';
  }
  return { ranked, selection };
}

/**
 * Why a stored plan's amount meaning and figures do not fit together, or null. A plan written before
 * `requested` existed has none and means a withdrawal amount; a `requested` that is present must name one
 * of the three meanings with an exact value, and the plan must meet it: a withdrawal amount equal to the
 * plan's amount, a debit no larger than its ceiling, an estimated credit reaching its target. An unknown
 * deposit fee is only ever a KuCoin source-debit plan with an unknown credit.
 */
export function planFieldsProblem(plan) {
  const legacy = !Object.hasOwn(plan, 'requested');
  const requested = legacy ? { type: 'withdraw', value: plan.amount } : plan.requested;
  if (requested === null || typeof requested !== 'object' || Array.isArray(requested)) {
    return 'the plan says nothing valid about what its amount means (requested)';
  }
  const { type } = requested;
  if (typeof type !== 'string' || !Object.hasOwn(AMOUNT_TYPES, type)) {
    return `the plan's amount meaning ${JSON.stringify(type ?? null)} is not withdraw, debit or credit`;
  }
  const value = typeof requested.value === 'string' ? parseDecimal(requested.value) : null;
  const amount = typeof plan.amount === 'string' ? parseDecimal(plan.amount) : null;
  const debitMax = typeof plan.debit?.max === 'string' ? parseDecimal(plan.debit.max) : null;
  if (value === null || value <= 0n || amount === null || debitMax === null) {
    return 'the plan has no exact requested value, amount or debit';
  }
  if (type === 'withdraw' && value !== amount) {
    return `the plan's withdrawal amount ${plan.amount} is not the requested ${requested.value}`;
  }
  if (type === 'debit' && debitMax > value) {
    return `the plan's debit ${plan.debit.max} is above the requested source debit ${requested.value}`;
  }
  const unknown = feeUnknown(plan.destination?.depositFee);
  const status = plan.credit?.status ?? (unknown ? undefined : 'estimated');
  if (unknown) {
    if (plan.to !== 'kucoin' || type !== 'debit' || status !== 'unknown') {
      return 'an unknown deposit fee is planned only into KuCoin from a source debit, with the credit unknown';
    }
    return null;
  }
  if (status !== 'estimated') {
    return `the plan's credit is ${JSON.stringify(status ?? null)} with a known fee`;
  }
  const creditMin = typeof plan.credit?.min === 'string' ? parseDecimal(plan.credit.min) : null;
  if (creditMin === null) return 'the plan has no exact credit';
  if (type === 'credit' && creditMin < value) {
    return `the plan's credit ${plan.credit.min} does not reach the requested ${requested.value}`;
  }
  return null;
}

const FEE_MODELS = new Set(['on top', 'included', 'unconfirmed']);
const sameJson = (a, b) => JSON.stringify(a) === JSON.stringify(b);

/**
 * Why a stored plan's sealed arithmetic is not what its own authorized inputs give, or null: the
 * calculation is recomputed from the plan's amount, source fee and model and destination fee record, and
 * every stored figure (debit, deposit reaching the address, credit, the expected destination fee and the
 * calculation record) must equal it. A plan written before the calculation record existed passes only when
 * its figures equal what the contract gives (one expected fee where the fee cannot vary); otherwise it is
 * prepared again.
 */
export function calculationProblem(plan) {
  const amount = typeof plan.amount === 'string' ? parseDecimal(plan.amount) : null;
  const fee = typeof plan.fee?.value === 'string' ? parseDecimal(plan.fee.value) : null;
  if (amount === null || amount <= 0n || fee === null || !FEE_MODELS.has(plan.fee?.model)) {
    return 'the plan has no exact amount, source fee or fee model';
  }
  const depositFee = plan.destination?.depositFee;
  let record;
  let calc;
  try {
    const input = { amount, fee, feeModel: plan.fee.model, depositFee };
    calc = calculate(input);
    record = calculationRecord(input);
  } catch (error) {
    if (!error.hold) throw error;
    return `the plan's destination fee is not an exact record (${error.message})`;
  }
  const bounds = (range) => (range === null ? null : { min: money(range.min), max: money(range.max) });
  if (!sameJson(plan.debit, bounds(calc.debit))) {
    return "the plan's debit is not what its amount and fee give";
  }
  if (!sameJson(plan.onChain, bounds(calc.incoming))) {
    return "the plan's deposit amount is not what its amount and fee give";
  }
  const credit = calc.unknownFee
    ? { status: 'unknown', min: null, max: null }
    : { status: 'estimated', ...bounds(calc.credit) };
  if (!sameJson(plan.credit, credit)) return "the plan's credit is not what its amount and fees give";
  const expected = depositFee?.expected;
  if (Object.hasOwn(plan, 'calculation')) {
    if (!sameJson(expected, calc.unknownFee ? null : bounds(calc.destinationFee))) {
      return "the plan's expected destination fee is not what its deposit amount gives";
    }
    if (!sameJson(plan.calculation, record)) {
      return "the plan's calculation record is not what its amount and fees give";
    }
    return null;
  }
  // Older plan: one expected fee, accepted only where the fee is the same in every scenario.
  const one = calc.unknownFee
    ? expected === null
    : typeof expected === 'string' &&
      calc.destinationFee.min === calc.destinationFee.max &&
      parseDecimal(expected) === calc.destinationFee.max;
  return one
    ? null
    : 'the plan predates the stored calculation and its figures do not prove what its amount gives; prepare again';
}

/**
 * The exact withdrawal a stored plan describes, built with the source venue's own withdrawArgs (the same
 * construction the prepare used) from the fields the card shows: the plan's single-use account, its
 * amount, recipient and memo, network, wallet, fee and id. A hold when the plan names something the venue
 * cannot build.
 */
function expectedCall(plan) {
  const venue = nativeVenue(plan.from);
  const network = NETWORKS[plan.network?.code];
  if (!venue || !network || plan.coin !== 'USDT' || !isPlanId(plan.planId)) {
    throw hold('PLAN_FIELDS', 'the plan names no native source, network, coin or plan id');
  }
  const W = typeof plan.amount === 'string' ? parseDecimal(plan.amount) : null;
  if (W === null || W <= 0n || !jsonSafe(W)) {
    throw hold('PLAN_FIELDS', 'the plan has no exact withdrawal amount that goes out unchanged');
  }
  const name = plan.sourceWallet?.wallet;
  const wallet = venue.walletOf ? venue.walletOf(name) : { wallet: name };
  if (typeof name !== 'string' || !wallet) {
    throw hold(
      'PLAN_FIELDS',
      `the plan's source wallet ${JSON.stringify(name ?? null)} is not one ${venue.label} withdraws from`,
    );
  }
  const { address, memo } = plan.recipient ?? {};
  if (typeof address !== 'string' || !(memo === null || typeof memo === 'string')) {
    throw hold('PLAN_FIELDS', 'the plan has no exact recipient address and memo');
  }
  return venue.withdrawArgs({
    alias: planAlias(plan.from, plan.planId),
    amount: Number(money(W)),
    recipient: { address, memo },
    network,
    wallet,
    fee: plan.fee?.value,
    planId: plan.planId,
  });
}

/**
 * Why the stored plan, its exact call and what the session registered at prepare do not describe one
 * transaction, or null. The call must be what the source venue builds from the plan's shown fields
 * (compared as canonical JSON, the amount losslessly as an exact decimal), the cap must be that amount, the
 * network ids the catalog's and the recipient read from the plan's destination profile. With the
 * session's registration (`registered`, from plan-get): the same argument hash, route, cap and expiry, and
 * the same digest of the whole transaction (lib/plans.mjs transactionOf), so a plan resealed on disk with
 * another amount, recipient, memo, wallet, fee or evidence is never shown or sent. Resolves {code, detail}.
 */
export function transactionProblem(plan, registered) {
  const problem = (code, detail) => ({ code, detail });
  const args = plan.args;
  if (args === null || typeof args !== 'object' || Array.isArray(args)) {
    return problem('PLAN_FIELDS', 'the plan has no exact call');
  }
  if (registered && (registered.argsHash !== plan.argsHash || hashOf(args) !== registered.argsHash)) {
    return problem(
      'PLAN_ARGS_CHANGED',
      'the withdrawal arguments differ from the ones registered at prepare',
    );
  }
  if (hashOf(args) !== plan.argsHash) {
    return problem('PLAN_ARGS_CHANGED', "the withdrawal arguments differ from the plan's argument hash");
  }
  let expected;
  try {
    expected = expectedCall(plan);
  } catch (error) {
    if (!error.hold) throw error;
    return problem('PLAN_FIELDS', error.message);
  }
  if (canonicalJson(expected) !== canonicalJson(args)) {
    return problem(
      'PLAN_FIELDS',
      `the exact call ${JSON.stringify(args)} is not the withdrawal the plan's amount, recipient, memo, network, ` +
        `wallet and fee describe (${JSON.stringify(expected)})`,
    );
  }
  if (typeof args.amount !== 'number' || parseDecimal(args.amount) !== parseDecimal(plan.amount)) {
    return problem(
      'PLAN_FIELDS',
      `the call's amount ${args.amount} is not exactly the plan's ${plan.amount}`,
    );
  }
  if (plan.cap !== args.amount) {
    return problem('PLAN_FIELDS', `the plan's cap ${plan.cap} is not its amount ${plan.amount}`);
  }
  const network = NETWORKS[plan.network.code];
  const catalog = {
    ...networkFacts(network, plan.from),
    sourceId: network.ids[plan.from],
    destinationId: network.ids[plan.to],
  };
  if (canonicalJson(plan.network) !== canonicalJson(catalog)) {
    return problem('PLAN_FIELDS', `the plan's network facts are not fundkit's ${network.label} entry`);
  }
  if (
    typeof plan.recipient.readFrom !== 'string' ||
    plan.recipient.readFrom !== plan.readsFrom?.destination
  ) {
    return problem('PLAN_FIELDS', "the plan's recipient was not read from its destination profile");
  }
  if (!registered) return null;
  if (
    registered.exchange !== plan.from ||
    (registered.to ?? null) !== plan.to ||
    registered.cap !== plan.cap ||
    registered.expiresAt !== plan.expiresAtMs
  ) {
    return problem(
      'PLAN_FIELDS',
      "the plan's route, cap or expiry is not the one the session registered at prepare",
    );
  }
  if (registered.digest !== transactionDigest(plan)) {
    return problem(
      'PLAN_FIELDS',
      "the plan's transaction is not the one the session registered at prepare (a field the card, the " +
        'rechecks or the exact call rely on changed); prepare again',
    );
  }
  return null;
}

/** What fundkit knows of the credit: an estimate from the plan's fees, or unknown; never confirmed. */
function creditStatus(plan) {
  const label = exchangeLabel(plan.to);
  const confirmedBy =
    `the deposit record on ${label} (its credited amount and fee), read after the deposit arrives; ` +
    'neither the plan nor the withdrawal confirms a credit';
  if (plan.credit?.status === 'unknown') {
    return { status: 'unknown', confirmed: false, reason: `${label} deposit fee unknown`, confirmedBy };
  }
  return { status: 'estimated', confirmed: false, min: plan.credit?.min, max: plan.credit?.max, confirmedBy };
}

export class NativeFlows {
  #broker;
  /** planId -> in-flight confirm */
  #inflight = new Set();

  constructor(broker) {
    this.#broker = broker;
  }

  // ------------------------------------------------------------------ shared

  #parseVenue(name, field) {
    const exchange = normalizeExchange(name);
    if (!exchange) {
      return { error: { error: 'UNKNOWN_EXCHANGE', message: `${field}: unsupported exchange ${name}` } };
    }
    const venue = nativeVenue(exchange);
    if (!venue) {
      return {
        error: {
          error: 'VENUE_NOT_NATIVE',
          message:
            `${exchangeLabel(exchange)} is not supported by this native flow yet (native: ` +
            `${Object.values(NATIVE_VENUES)
              .map((item) => item.label)
              .join(', ')}). Nothing was read.`,
        },
      };
    }
    return { exchange, venue };
  }

  async #profile(exchange, role, resume, credentials) {
    const opened = await this.#broker.openProfile({ exchange, role, credentials }, { resume });
    if (opened.error) return opened;
    return { profile: opened.profile, read: this.#reader(opened.profile) };
  }

  /**
   * A profile's reader, with `read.evidence()`: the operator evidence record the session daemon vouches
   * for this profile (bound to the key it runs with and its role, from a file the operator imported).
   * The broker never picks or trusts a record itself.
   */
  #reader(profile, timeoutMs = READ_TIMEOUT_MS) {
    const read = readerFor(profile, timeoutMs);
    read.evidence = () => this.#evidence({ venue: profile.exchange, alias: profile.alias });
    return read;
  }

  async #evidence(where) {
    const reply = await this.#broker.sessionRequest({ t: 'evidence-get', ...where });
    if (reply?.t === 'evidence') return reply;
    throw hold(
      reply?.code ?? 'NO_SESSION',
      reply?.message ?? 'the session did not answer for the operator evidence',
    );
  }

  /**
   * A manually entered key the exchange rejected on its key check (the session has already
   * dropped it): the answer offers the credentials choice again for that exchange. null otherwise.
   */
  #rejected(error, profile, { credentials, resume }) {
    if (error.code !== 'AUTH_FAILED' || profile.source !== 'manual') return null;
    const label = exchangeLabel(profile.exchange);
    return this.#broker.credentialsNeeded([profile.exchange], {
      credentials,
      resume,
      code: 'CREDENTIALS_REJECTED',
      message:
        `${label} rejected the API key entered for this chat (${error.message}). fundkit dropped it; nothing ` +
        'was sent.',
      why: `${label} rejected the API key that was entered manually.`,
    });
  }

  async #keyCheck(venue, profile, read) {
    // A key check that rests on operator evidence or on account state (`volatile`: Gate, WhiteBIT,
    // MEXC) is read again every time; only a key check that shows the key's own fixed rights is reused.
    if (!profile.keyFacts || profile.keyFacts.volatile) {
      profile.keyFacts = await venue.keyCheck(read, profile.alias);
    }
    return profile.keyFacts;
  }

  // ------------------------------------------------------------------ deposit address

  async depositAddress(args = {}) {
    const malformed = argsProblem('fundkit_deposit_address', args);
    if (malformed) return errorText(malformed);
    const refused = coinError(args.coin);
    if (refused) return errorText(refused);
    const coin = 'USDT';
    const parsed = this.#parseVenue(args.exchange, 'exchange');
    if (parsed.error) return errorText(parsed.error);
    const { exchange, venue } = parsed;
    const code = normalizeNetwork(args.network);
    if (!code || !venue.supportedNetworks.includes(code)) {
      return errorText({
        error: 'NETWORK_REQUIRED',
        message: `name one network: ${venue.supportedNetworks.join(', ')} (BSC means BEP20)`,
      });
    }
    const network = NETWORKS[code];
    const early = precheck(venue, 'deposit');
    if (early) {
      return errorText({ ...early, address: null, qr: null, note: 'No address and no QR are shown.' });
    }
    const credentials = credentialsArg(args.credentials);
    const resume = {
      tool: 'fundkit_deposit_address',
      arguments: { exchange, coin, network: args.network, ...(credentials ? { credentials } : {}) },
    };
    const missing = await this.#broker.checkCredentials([exchange], credentials, resume);
    if (missing) return errorText(missing);
    const opened = await this.#profile(exchange, 'deposit-only', resume, credentials);
    if (opened.error) return errorText(opened.error);
    const { profile, read } = opened;
    let recipient;
    let keyFacts;
    try {
      keyFacts = await this.#keyCheck(venue, profile, read);
      recipient = await venue.recipient(read, profile.alias, network, keyFacts);
    } catch (error) {
      const rejected = this.#rejected(error, profile, { credentials, resume });
      if (rejected) return errorText({ ...rejected, address: null, qr: null });
      return errorText(holdBody(error, { address: null, qr: null, note: 'No address and no QR are shown.' }));
    }
    const readAt = nowIso();
    const conditions = recipient.conditions ?? [];
    const result = {
      status: 'verified',
      verification: readinessOf(conditions),
      conditions,
      operatorInputs: operatorInputs(conditions),
      exchange,
      coin,
      network: networkFacts(network, exchange),
      address: recipient.address,
      memo: recipient.memo
        ? {
            required: true,
            value: recipient.memo,
            warning:
              'A memo/tag is required. Show it conspicuously, exactly as given (leading zeros included). ' +
              'The QR carries only the address: the memo must be entered separately.',
          }
        : { required: false, value: null },
      depositMinimum: recipient.depositMinimum,
      source: {
        alias: profile.alias,
        reads: recipient.reads,
        readAt,
        lands: recipient.lands,
        keyCheck: keyFacts,
      },
      qr: null,
    };
    let image = null;
    try {
      const qr = writeVerifiedQr(recipient.address);
      if (qr.payload !== recipient.address) {
        throw codedError('QR_MISMATCH', 'QR payload differs from the address');
      }
      image = fs.readFileSync(qr.path);
      result.qr = {
        ...qr,
        carries: 'the address only',
        markdown: `![QR ${exchangeLabel(exchange)} USDT ${network.code}](${qr.path})`,
      };
    } catch (error) {
      result.qrError = { error: error.code ?? 'QR_FAILED', message: error.message };
    }
    result.show = [
      result.qr ? 'the QR image inline with qr.markdown, exactly' : 'say that no QR could be verified',
      'the address as plain copyable text in a code block, character for character',
      `the exact network: ${network.label}, ${exchangeLabel(exchange)} network ${network.ids[exchange]}`,
      recipient.memo
        ? 'the memo first and conspicuously, and that the QR does not contain it'
        : 'that no memo/tag is needed',
      ...(conditions.length
        ? [
            'that this address relies on operator evidence, not an API field: each conditions[] fact with its ' +
              'source and time',
          ]
        : []),
      recipient.depositMinimum?.status === 'published'
        ? `the deposit minimum: ${recipient.depositMinimum.text}`
        : `the deposit minimum as advice, translated if needed, asking nothing: "${recipient.depositMinimum?.advice}"`,
      'where it was read and when; never say that anything was sent',
    ];
    const content = [{ type: 'text', text: JSON.stringify(result, null, 2) }];
    if (image) content.push({ type: 'image', data: image.toString('base64'), mimeType: 'image/png' });
    return { content, isError: false };
  }

  // ------------------------------------------------------------------ transfer: prepare

  async transferPrepare(args = {}) {
    const malformed = argsProblem('fundkit_transfer_prepare', args);
    if (malformed) return errorText(malformed);
    const refused = coinError(args.coin);
    if (refused) return errorText(refused);
    const coin = 'USDT';
    const source = this.#parseVenue(args.from, 'from');
    if (source.error) return errorText(source.error);
    const destination = this.#parseVenue(args.to, 'to');
    if (destination.error) return errorText(destination.error);
    if (source.exchange === destination.exchange) {
      return errorText({ error: 'SAME_EXCHANGE', message: 'from and to are the same exchange' });
    }
    const amount = parseDecimal(String(args.amount ?? ''));
    if (amount === null || amount <= 0n) {
      return errorText({ error: 'AMOUNT_INVALID', message: 'amount must be a positive decimal number' });
    }
    // Absent means the default; anything present but not one of the three names was refused above.
    const amountType = args.amountType === undefined ? 'withdraw' : args.amountType;
    if (typeof amountType !== 'string' || !Object.hasOwn(AMOUNT_TYPES, amountType)) {
      return errorText({ error: 'AMOUNT_TYPE_INVALID', message: AMOUNT_TYPE_MESSAGE });
    }
    const request = { type: amountType, value: amount };
    let candidates = source.venue.supportedNetworks.filter((code) =>
      destination.venue.supportedNetworks.includes(code),
    );
    if (args.network !== undefined) {
      const code = normalizeNetwork(args.network);
      if (!code || !candidates.includes(code)) {
        return errorText({
          error: 'NETWORK_UNSUPPORTED',
          message: `networks on this route: ${candidates.join(', ')}`,
        });
      }
      candidates = [code];
    }
    const early = [
      ['source', precheck(source.venue, 'withdraw')],
      ['destination', precheck(destination.venue, 'deposit')],
    ].filter(([, body]) => body);
    if (early.length) {
      // Local operator evidence, checked before credentials, a session or a read.
      return text({
        status: 'hold',
        dispatch: 'none',
        reasons: early.map(([side, body]) => ({ side, code: body.error, detail: body.message })),
        note:
          'Nothing was read or sent and there is nothing to confirm. Tell the user each exact reason; the ' +
          'operator evidence is written by the operator outside the chat, never by the agent.',
      });
    }
    const credentials = credentialsArg(args.credentials);
    const resume = {
      tool: 'fundkit_transfer_prepare',
      arguments: { ...args, coin, from: source.exchange, to: destination.exchange },
    };
    if (credentials) resume.arguments.credentials = credentials;
    else delete resume.arguments.credentials;
    // Both ends are checked first, so one choice covers every exchange that lacks credentials.
    const missing = await this.#broker.checkCredentials(
      [source.exchange, destination.exchange],
      credentials,
      resume,
    );
    if (missing) return errorText({ ...missing, status: 'hold', dispatch: 'none' });

    const a = await this.#profile(source.exchange, 'source', resume, credentials);
    if (a.error) return errorText(a.error);
    const b = await this.#profile(destination.exchange, 'deposit-only', resume, credentials);
    if (b.error) return errorText(b.error);

    let keyA;
    let keyB;
    try {
      keyA = await this.#keyCheck(source.venue, a.profile, a.read);
    } catch (error) {
      const rejected = this.#rejected(error, a.profile, { credentials, resume });
      return errorText(rejected ?? holdBody(error, { status: 'hold', dispatch: 'none' }));
    }
    try {
      keyB = await this.#keyCheck(destination.venue, b.profile, b.read);
    } catch (error) {
      const rejected = this.#rejected(error, b.profile, { credentials, resume });
      return errorText(rejected ?? holdBody(error, { status: 'hold', dispatch: 'none' }));
    }
    const right = withdrawRightOf(source.venue, keyA);
    if (right !== 'granted') {
      return text({
        status: 'hold',
        dispatch: 'none',
        reasons: [rightHold(source.venue, keyA, right)],
        sourceKey: keyA,
      });
    }

    const ready = [];
    const reasons = [];
    for (const code of candidates) {
      const network = NETWORKS[code];
      try {
        ready.push(await this.#evaluate({ source, destination, a, b, keyB, network, request }));
      } catch (error) {
        if (!error.hold && !error.code) throw error;
        reasons.push({
          network: code,
          code: error.code,
          detail: error.message,
          ...(error.manual ? { manual: error.manual } : {}),
        });
      }
    }
    if (ready.length === 0) {
      return text({
        status: 'hold',
        dispatch: 'none',
        reasons,
        note:
          'Nothing was sent and there is nothing to confirm. Tell the user each exact reason. Do not ask ' +
          'them to look up a value, open a deposit page or change a setting to get past it.',
      });
    }
    const { ranked, selection } = rankNetworks(ready, request);
    const best = ranked[0];
    const plan = await this.#buildPlan({ source, destination, a, b, keyA, best, request, coin, credentials });
    if (plan.error) return errorText(plan.error);
    const notice = minimumUnknown(plan) ? plan.destination.minimum.notice : null;
    const feeNotice = plan.depositFeeNotice ?? null;
    return text({
      status: 'ready',
      readiness: plan.readiness,
      conditions: plan.conditions,
      operatorInputs: operatorInputs(plan.conditions),
      planId: plan.planId,
      expiresAt: plan.expiresAt,
      hash: plan.hash,
      ...(notice ? { minimumNotice: notice } : {}),
      ...(feeNotice ? { depositFeeNotice: feeNotice } : {}),
      plan: planForChat(plan),
      selection,
      otherNetworks: reasons,
      next: {
        tool: 'fundkit_transfer_confirm',
        arguments: { planId: plan.planId },
        how:
          'Show the plan fields to the user in one message, then call fundkit_transfer_confirm right away. ' +
          (notice
            ? `That message must include, before the card opens: "${notice}" (translate it if the user writes ` +
              'in another language). It is a recommendation, not a check: ask nothing about it. '
            : '') +
          (feeNotice
            ? 'That message must also include, before the card opens, the deposit-fee notice in the ' +
              `user's language: in Russian exactly "${feeNotice.ru}", in English "${feeNotice.en}" ` +
              '(otherwise translated, with the same figures). The credit is unknown: never state an ' +
              'expected or estimated credit, and never 0. '
            : '') +
          (plan.readiness === 'conditional'
            ? 'This plan is conditional: it relies on operator evidence (conditions[]), not API fields; that ' +
              'message must list each fact with its source and time. '
            : '') +
          'It opens one confirmation card with these exact fields; the human approves or declines there. ' +
          'Do not ask for a typed approval in the chat and do not answer the card yourself.',
      },
    });
  }

  async #evaluate({ source, destination, a, b, keyB, network, request }) {
    const src = await source.venue.source(a.read, a.profile.alias, network);
    const recipient = await destination.venue.recipient(b.read, b.profile.alias, network, keyB);
    const dst = await destination.venue.destination(b.read, b.profile.alias, network, recipient);
    const unknownFee = feeUnknown(dst.depositFee);
    if (unknownFee) unknownFeeGate(source.venue.label, destination, dst, request);
    const f = src.fee;
    feeTerms(dst.depositFee);
    const W = withdrawAmountFor(request, src, dst.depositFee);
    if (!jsonSafe(W)) {
      throw hold('AMOUNT_NOT_REPRESENTABLE', `${money(W)} cannot be sent unchanged as a JSON number`);
    }
    sourceLimits(source.venue.label, src, W);
    // Every figure per scenario first, extrema after (lib/venues/calculation.mjs).
    const calc = calculate({ amount: W, fee: f, feeModel: src.feeModel, depositFee: dst.depositFee });
    const { debit, credit, cost, destinationFee } = calc;
    const onChain = calc.incoming;
    // The request is met exactly as asked: a debit never above its ceiling, a target always reached.
    if (request.type === 'debit' && debit.max > request.value) {
      throw hold(
        'ABOVE_DEBIT_CEILING',
        `the debit could be ${money(debit.max)}, above ${money(request.value)}`,
      );
    }
    if (request.type === 'credit' && (credit === null || credit.min < request.value)) {
      throw hold(
        credit === null ? 'DEPOSIT_FEE_UNKNOWN' : 'TARGET_UNREACHABLE',
        `the target credit ${money(request.value)} USDT is not reached`,
      );
    }
    const wallet = sourceWallet(source.venue.label, src, debit);
    destinationFigures(destination.venue.label, dst, { onChain, credit }, network);
    const route =
      (await source.venue.routeCheck?.({
        read: a.read,
        alias: a.profile.alias,
        recipient,
        network,
        amount: W,
        src,
      })) ?? [];
    const conditions = [
      ...(src.conditions ?? []),
      ...route,
      ...(recipient.conditions ?? []),
      ...(dst.conditions ?? []),
    ];
    return {
      network,
      src,
      dst,
      recipient,
      wallet,
      amount: W,
      fee: f,
      destinationFee,
      unknownFee,
      debit,
      onChain,
      credit,
      cost,
      conditions,
      readAt: nowIso(),
    };
  }

  async #buildPlan({ source, destination, a, b, keyA, best, request, coin, credentials }) {
    const amount = best.amount;
    const planId = newPlanId();
    const created = Date.now();
    const expiresAtMs = created + PLAN_TTL_MS;
    const alias = planAlias(source.exchange, planId);
    const { network, src, dst, recipient, wallet } = best;
    const args = source.venue.withdrawArgs({
      alias,
      amount: Number(money(amount)),
      recipient,
      network,
      wallet,
      fee: money(best.fee),
      planId,
    });
    const conditions = [...(keyA.condition ? [keyA.condition] : []), ...best.conditions];
    if (args.code !== 'USDT' || args.network !== network.code) {
      return {
        error: {
          error: 'PLAN_ARGS_MISMATCH',
          message: 'the withdrawal would not carry USDT on the plan network',
        },
      };
    }
    const body = {
      planId,
      version: 1,
      createdAt: new Date(created).toISOString(),
      expiresAt: new Date(expiresAtMs).toISOString(),
      expiresAtMs,
      from: source.exchange,
      to: destination.exchange,
      coin,
      readiness: readinessOf(conditions),
      conditions,
      network: {
        ...networkFacts(network, source.exchange),
        sourceId: network.ids[source.exchange],
        destinationId: network.ids[destination.exchange],
      },
      amount: money(amount),
      // What the request's amount meant (`amountType`) and its value; `amount` is the withdrawal argument.
      requested: { type: request.type, value: money(request.value) },
      fee: { value: money(best.fee), asset: src.feeAsset, model: src.feeModel, fields: src.fields },
      debit: { min: money(best.debit.min), max: money(best.debit.max) },
      // What reaches the destination's address on chain, before its own deposit fee.
      onChain: { min: money(best.onChain.min), max: money(best.onChain.max) },
      // Never confirmed by a plan: an estimate from exact fees, or unknown (no bound, never 0).
      credit: best.unknownFee
        ? { status: 'unknown', min: null, max: null }
        : { status: 'estimated', min: money(best.credit.min), max: money(best.credit.max) },
      sourceWallet: { wallet: wallet.wallet, available: money(wallet.free) },
      // The source's own read facts behind the amount (WhiteBIT: the withdrawable reads and the bound).
      ...(src.facts ? { sourceFacts: src.facts } : {}),
      recipient: {
        address: recipient.address,
        memo: recipient.memo,
        // The venue's own memo flag, normalized, bound apart from the memo (flag-bearing venues only).
        ...(recipient.memoFlag ? { memoFlag: recipient.memoFlag } : {}),
        readFrom: b.profile.alias,
        reads: recipient.reads,
        lands: recipient.lands,
        readAt: best.readAt,
      },
      destination: {
        // null when the venue publishes none (the record says "unknown"), never 0.
        depositMin: dst.depositMin === null ? null : money(dst.depositMin),
        minimum: dst.minimum,
        depositFee: {
          ...dst.depositFee,
          expected: best.unknownFee
            ? null
            : { min: money(best.destinationFee.min), max: money(best.destinationFee.max) },
        },
        ...(dst.thresholdsOn ? { thresholdsOn: dst.thresholdsOn } : {}),
        inboundCap: dst.inboundCap,
        ...(dst.minimum.basis === UNPUBLISHED_BASIS
          ? {
              recheck:
                `${destination.venue.label} USDT on ${network.label} is read again before the card and ` +
                'after the approval; any change, a read error or a venue minimum that became known means ' +
                'nothing is sent',
            }
          : {}),
      },
      sourceKey: keyA,
      args,
      argsHash: hashOf(args),
      // The whole calculation, sealed by the plan hash and recomputed at both rechecks.
      calculation: null,
      cap: Number(money(amount)),
      readsFrom: { source: a.profile.alias, destination: b.profile.alias },
      exchangeMayReject:
        'fundkit sends no travel-rule or beneficiary data; where the exchange requires it for the ' +
        "account's entity, it rejects the withdrawal before sending",
      onward:
        `Any further move after the credit on ${destination.venue.label} (for example to another wallet) is a ` +
        'separate action that this confirmation does not authorize.' +
        (best.unknownFee
          ? ` The ${destination.venue.label} credit is not confirmed: no further move may be planned from an ` +
            `estimate, only from the credited amount ${destination.venue.label}'s own deposit record shows.`
          : ''),
    };
    body.calculation = calculationRecord({
      amount,
      fee: best.fee,
      feeModel: src.feeModel,
      depositFee: body.destination.depositFee,
    });
    if (best.unknownFee) {
      body.depositFeeNotice = unknownFeeNotice({
        from: exchangeLabel(source.exchange),
        to: destination.venue.label,
        debit: body.debit,
        fee: body.fee,
        network: body.network,
        recipient: body.recipient,
      });
    }
    const plan = { ...body, hash: hashOf(body) };
    const built = transactionProblem(plan, null);
    if (built) return { error: { error: 'PLAN_ARGS_MISMATCH', message: built.detail } };
    const reply = await this.#broker.sessionRequest({
      t: 'plan-register',
      plan: {
        planId,
        exchange: source.exchange,
        to: destination.exchange,
        // The session binds the plan to the credentials it was prepared with (never stored on disk),
        // and to the key fingerprints of the two profiles it read with (the session computes them).
        ...(credentials ? { credentials } : {}),
        sourceAlias: a.profile.alias,
        destinationAlias: b.profile.alias,
        args: body.args,
        argsHash: body.argsHash,
        digest: transactionDigest(plan),
        cap: body.cap,
        expiresAt: expiresAtMs,
      },
    });
    if (reply?.t !== 'plan-registered') {
      return {
        error: {
          error: reply?.code ?? 'NO_SESSION',
          message: reply?.message ?? 'the session did not register the plan',
        },
      };
    }
    savePlan(plan);
    return plan;
  }

  // ------------------------------------------------------------------ transfer: confirm

  async transferConfirm(args = {}) {
    const malformed = argsProblem('fundkit_transfer_confirm', args);
    if (malformed) return errorText(malformed);
    const { planId } = args;
    if (!isPlanId(planId)) return errorText({ error: 'PLAN_NOT_FOUND', message: 'unknown plan id' });
    const plan = loadPlan(planId);
    if (!plan) return errorText({ error: 'PLAN_NOT_FOUND', message: 'unknown plan id' });
    if (plan.tampered || plan.planId !== planId) {
      return errorText({
        error: 'PLAN_TAMPERED',
        message: plan.misplaced
          ? `the file stored for ${planId} holds another plan; nothing was shown or sent`
          : 'the stored plan does not match its hash; nothing was sent',
      });
    }
    const previous = loadResult(planId);
    if (previous) {
      return text({ ...previous, duplicate: true, note: 'already handled; nothing was sent again' });
    }
    if (dispatchClaimed(planId) || this.#inflight.has(planId)) {
      return text({
        planId,
        status: this.#inflight.has(planId) ? 'in-progress' : 'unknown',
        duplicate: true,
        note: 'this plan was already dispatched or is being dispatched; nothing is sent again. Reconcile read-only.',
      });
    }
    if (Date.now() >= plan.expiresAtMs) {
      return this.#finish(plan, { status: 'not-sent', reason: 'PLAN_EXPIRED' });
    }
    const unfit = planFieldsProblem(plan) ?? calculationProblem(plan);
    if (unfit) return this.#finish(plan, { status: 'not-sent', reason: 'PLAN_FIELDS', detail: unfit });
    if (!this.#broker.hostElicitation) {
      return errorText({
        error: 'CONFIRMATION_UNAVAILABLE',
        planId,
        message:
          'This host offers no native confirmation form to MCP servers, so no transfer can be confirmed here. ' +
          'Nothing was sent.',
      });
    }
    this.#inflight.add(planId);
    try {
      return await this.#dispatch(plan);
    } catch (error) {
      // Nothing in #dispatch should throw; if something does, the dispatch journal decides: no claim
      // means the withdrawal was never forwarded (a definite not-sent), a claim means it may have been.
      const claimed = dispatchClaimed(planId);
      return this.#finish(plan, {
        status: claimed ? 'unknown' : 'not-sent',
        reason: claimed ? 'DISPATCH_FAILED' : 'RECHECK_FAILED',
        detail: `${error.code ?? 'ERROR'}: ${error.message}`,
      });
    } finally {
      this.#inflight.delete(planId);
    }
  }

  /**
   * Read the plan's destination again, the same way prepare read it (key check, recipient, deposit
   * facts), and compare it with the plan: same recipient and memo, deposits still enabled (on the
   * network and, where the venue shows it, for the account), the same minimum (one that became known
   * makes the approved plan stale, whatever its value), the same uninterpreted fields and deposit fee,
   * the venue's own inbound-cap holds (OKX depQuotaFixed, Bybit batchReleaseLimit) and a per-deposit
   * cap (KuCoin maxDeposit, WhiteBIT's public maxima) that still covers the largest possible credit. Never throws: resolves null when nothing changed, else {reason, detail, when}. Bounded
   * by RECHECK_DEADLINE_MS.
   */
  async #recheckDestination(plan, when) {
    const fail = (detail) => ({ reason: 'DESTINATION_RECHECK_FAILED', detail: `${when}: ${detail}`, when });
    const venue = nativeVenue(plan.to);
    const network = NETWORKS[plan.network?.code];
    if (!venue || !network || plan.coin !== 'USDT') {
      return fail('the destination venue, coin or network is not native');
    }
    const outcome = await withDeadline(async () => {
      const opened = await this.#broker.openProfile({
        exchange: plan.to,
        role: 'deposit-only',
        viaPlan: plan.planId,
      });
      if (opened.error) return { error: `${opened.error.error}: ${opened.error.message}` };
      const { profile } = opened;
      const read = this.#reader(profile, RECHECK_DEADLINE_MS);
      const keyFacts = await venue.keyCheck(read, profile.alias);
      const recipient = await venue.recipient(read, profile.alias, network, keyFacts);
      const dst = await venue.destination(read, profile.alias, network, recipient);
      return { recipient, dst };
    });
    if (outcome.timedOut) return fail(`no answer within ${RECHECK_DEADLINE_MS / 1000} s`);
    if (outcome.thrown) return fail(`${outcome.thrown.code ?? 'READ_FAILED'}: ${outcome.thrown.message}`);
    if (outcome.error) return fail(outcome.error);
    const { recipient, dst } = outcome;
    const was = plan.destination.minimum;
    if (recipient.address !== plan.recipient.address || (recipient.memo ?? null) !== plan.recipient.memo) {
      return fail('READS_DISAGREE: the recipient address or memo read now differs from the plan');
    }
    // The venue's memo flag binds apart from the memo: true <-> false with the same memo is a new plan.
    if (!sameJson(recipient.memoFlag ?? null, plan.recipient.memoFlag ?? null)) {
      const flag = (value) => (value ? `${value.field} ${value.required}` : 'none');
      return fail(
        `MEMO_FLAG_CHANGED: the memo flag is now ${flag(recipient.memoFlag)}, not ` +
          `${flag(plan.recipient.memoFlag)} as in the plan; prepare again`,
      );
    }
    const describe = (minimum) =>
      minimum.value === null
        ? `unknown (${minimum.basis})`
        : `${minimum.value} ${minimum.coin} (${minimum.basis})`;
    if (
      dst.minimum?.basis !== was.basis ||
      dst.minimum?.value !== was.value ||
      dst.minimum?.coin !== plan.coin
    ) {
      const now = dst.minimum ? describe(dst.minimum) : 'none';
      return fail(`the destination minimum is now ${now}, not ${describe(was)}; prepare again`);
    }
    if (JSON.stringify(dst.minimum.uninterpreted ?? null) !== JSON.stringify(was.uninterpreted ?? null)) {
      return fail(
        `the destination's uninterpreted fields are now ${JSON.stringify(dst.minimum.uninterpreted ?? null)}, ` +
          `not ${JSON.stringify(was.uninterpreted ?? null)}; prepare again`,
      );
    }
    // The fee's status binds as well: a fee that became known (or unknown) is a new plan, never a credit
    // the approved card did not show.
    const feeStatus = (fee) => (feeUnknown(fee) ? 'unknown' : 'known');
    const planFee = plan.destination.depositFee;
    if (
      feeStatus(dst.depositFee) !== feeStatus(planFee) ||
      (dst.depositFee?.value ?? null) !== (planFee?.value ?? null) ||
      (dst.depositFee?.rate ?? null) !== (planFee?.rate ?? null)
    ) {
      const feeText = (fee) =>
        feeUnknown(fee) ? 'unknown' : `${fee?.value ?? 'none'}${fee?.rate ? ` + ${fee.rate} × amount` : ''}`;
      return fail(
        `the destination deposit fee is now ${feeText(dst.depositFee)}, not ${feeText(planFee)} as in the ` +
          'plan; prepare again',
      );
    }
    // The sealed arithmetic must be what the plan's own authorized inputs give.
    const sealed = calculationProblem(plan);
    if (sealed) return fail(`PLAN_FIELDS: ${sealed}`);
    if (feeUnknown(planFee)) {
      if (plan.to !== 'kucoin' || plan.credit?.status !== 'unknown' || plan.requested?.type !== 'debit') {
        return fail('PLAN_FIELDS: an unknown deposit fee is planned only into KuCoin from a source debit');
      }
    }
    // The fresh destination facts, applied to the authorized withdrawal amount and source fee: no other
    // amount and no other route is ever chosen here.
    try {
      const calc = calculate({
        amount: parseDecimal(plan.amount),
        fee: parseDecimal(plan.fee.value),
        feeModel: plan.fee.model,
        depositFee: dst.depositFee,
      });
      destinationFigures(venue.label, dst, { onChain: calc.incoming, credit: calc.credit }, network);
    } catch (error) {
      return fail(`${error.code ?? 'READ_FAILED'}: ${error.message}`);
    }
    return null;
  }

  /**
   * Read the plan's source again through the plan profile, the same way prepare read it, before the
   * card and again after the approval: the key's state and withdrawal right (key check), the whole
   * source evaluation (network row, withdrawals enabled, fee and fee model, minimum, maximum, step, the
   * wallet's funds, quotas and the venue's own amount reads), the route check on the plan's recipient
   * (Gate's verified saved address, WhiteBIT's allowlist and proven bound, OKX's quota bound) and the
   * figures the card showed (`sourceUnchanged`). Any change or failed read means nothing is sent. Never
   * throws: resolves null, or {reason: 'SOURCE_RECHECK_FAILED', detail, when}.
   */
  async #recheckSource(plan, profile, when, { keyChecked = false } = {}) {
    const fail = (code, detail) => ({ reason: 'SOURCE_RECHECK_FAILED', detail: `${code}: ${detail}`, when });
    const venue = nativeVenue(plan.from);
    const network = NETWORKS[plan.network?.code];
    if (!venue || !network || plan.coin !== 'USDT') {
      return fail('PLAN_FIELDS', 'the source venue, coin or network is not native');
    }
    const W = parseDecimal(plan.amount ?? '');
    const fee = parseDecimal(plan.fee?.value ?? '');
    if (W === null || fee === null) {
      return fail('PLAN_FIELDS', 'the plan has no exact amount or fee');
    }
    const sealed = calculationProblem(plan);
    if (sealed) return fail('PLAN_FIELDS', sealed);
    const requested = plan.requested ?? { type: 'withdraw', value: plan.amount };
    const ceiling = requested.type === 'debit' ? parseDecimal(requested.value ?? '') : null;
    if (requested.type === 'debit' && ceiling === null) {
      return fail('PLAN_FIELDS', 'the plan has no exact source debit ceiling');
    }
    const read = this.#reader(profile, RECHECK_DEADLINE_MS);
    const outcome = await withDeadline(async () => {
      if (!keyChecked) {
        const keyFacts = await venue.keyCheck(read, profile.alias);
        const right = withdrawRightOf(venue, keyFacts);
        if (right !== 'granted') {
          const { code, detail } = rightHold(venue, keyFacts, right);
          throw hold(code, detail);
        }
      }
      const src = await venue.source(read, profile.alias, network);
      if (src.fee !== fee || src.feeModel !== plan.fee.model || src.feeAsset !== plan.fee.asset) {
        throw hold(
          'FEE_CHANGED',
          `the ${venue.label} fee on ${network.label} is ${money(src.fee)} ${src.feeAsset} (${src.feeModel}) ` +
            `now, not ${plan.fee.value} ${plan.fee.asset} (${plan.fee.model})`,
        );
      }
      sourceLimits(venue.label, src, W);
      const { debit } = calculate({ amount: W, fee, feeModel: src.feeModel, depositFee: { value: '0' } });
      if (ceiling !== null && debit.max > ceiling) {
        throw hold(
          'ABOVE_DEBIT_CEILING',
          `the debit could be ${money(debit.max)} USDT, above the source debit of ${requested.value} USDT`,
        );
      }
      sourceWallet(venue.label, src, debit, plan.sourceWallet?.wallet ?? null);
      await venue.routeCheck?.({
        read,
        alias: profile.alias,
        recipient: { address: plan.recipient.address, memo: plan.recipient.memo },
        network,
        amount: W,
        src,
      });
      venue.sourceUnchanged?.(plan, src);
      return {};
    });
    if (outcome.timedOut) return fail('RECHECK_TIMEOUT', `no answer within ${RECHECK_DEADLINE_MS / 1000} s`);
    if (outcome.thrown) return fail(outcome.thrown.code ?? 'READ_FAILED', outcome.thrown.message);
    return null;
  }

  /**
   * Every operator fact the plan relied on must be unchanged, still inside its maximum age and still in
   * the record bound to the same key: the source's through this plan profile, the destination's through
   * the key the session read the recipient with. Read from the session afresh each time (an import while
   * the card is open counts). Resolves null, or {reason, detail}.
   */
  async #recheckEvidence(plan, profile) {
    const evidence = new Map();
    for (const venueName of new Set((plan.conditions ?? []).map((item) => item.venue))) {
      const where =
        venueName === plan.from
          ? { venue: venueName, alias: profile.alias }
          : { venue: venueName, planId: plan.planId, side: 'destination' };
      try {
        evidence.set(venueName, await this.#evidence(where));
      } catch (error) {
        evidence.set(venueName, { error });
      }
    }
    return recheckConditions(plan.conditions, evidence);
  }

  /**
   * The plan against what the session registered at prepare (plan-get): null when they describe one
   * transaction, else {reason, detail}. A session that has no such plan is a definite not-sent too.
   */
  async #registeredProblem(plan) {
    const reply = await this.#broker.sessionRequest({ t: 'plan-get', planId: plan.planId });
    if (reply?.t !== 'plan') {
      return {
        reason: reply?.code ?? 'NO_SESSION',
        detail: reply?.message ?? 'the session did not answer for the plan',
      };
    }
    const problem = transactionProblem(plan, reply);
    return problem ? { reason: problem.code, detail: problem.detail } : null;
  }

  async #dispatch(plan) {
    const venue = nativeVenue(plan.from);
    const opened = await this.#broker.openProfile({ exchange: plan.from, planId: plan.planId });
    if (opened.error) {
      return this.#finish(plan, {
        status: 'not-sent',
        reason: opened.error.error,
        detail: opened.error.message,
      });
    }
    const { profile } = opened;
    if (profile.planId !== plan.planId) {
      await this.#broker.closeProfile(profile.alias, 'not the plan profile asked for');
      return this.#finish(plan, {
        status: 'not-sent',
        reason: 'PLAN_FIELDS',
        detail: `the session opened the profile of ${profile.planId ?? 'no plan'}, not of ${plan.planId}`,
        when: 'before the card',
      });
    }
    profile.plan = plan;
    profile.formOutcome = null;
    profile.recheckFailure = null;
    try {
      // Before any read or card: the plan, its exact call and the session's registration describe one
      // transaction (a plan resealed on disk with another amount or recipient stops here).
      const unbound = await this.#registeredProblem(plan);
      if (unbound) return this.#finish(plan, { status: 'not-sent', ...unbound, when: 'before the card' });
      const read = this.#reader(profile);
      let keyFacts;
      try {
        keyFacts = await venue.keyCheck(read, profile.alias);
      } catch (error) {
        // A key read that fails before the card is a source read like any other: a definite not-sent
        // with the same reason, `when` and inner code as the source recheck (no card is shown).
        return this.#finish(plan, {
          status: 'not-sent',
          reason: 'SOURCE_RECHECK_FAILED',
          detail: `${error.code ?? 'KEY_CHECK_FAILED'}: ${error.message}`,
          when: 'before the card',
        });
      }
      // The right is read again: a denied or unknown right never authorizes the withdrawal.
      const right = withdrawRightOf(venue, keyFacts);
      if (right !== 'granted') {
        const { code, detail } = rightHold(venue, keyFacts, right);
        return this.#finish(plan, { status: 'not-sent', reason: code, detail });
      }
      const stale = await this.#recheckEvidence(plan, profile);
      if (stale) return this.#finish(plan, { status: 'not-sent', ...stale, when: 'before the card' });
      // Before the card, both ends are evaluated again the way prepare evaluated them (and once more
      // after the approval, answerPlanForm): a stale plan never reaches the human.
      const changed =
        (await this.#recheckSource(plan, profile, 'before the card', { keyChecked: true })) ??
        (await this.#recheckDestination(plan, 'before the card'));
      if (changed) return this.#finish(plan, { status: 'not-sent', ...changed });
      // From here on the withdrawal may be submitted: only the outcome of that call decides.
      const response = await profile.request(
        'tools/call',
        { name: 'withdraw', arguments: plan.args },
        // The session forwards only the registered arguments with the registered transaction digest.
        { timeoutMs: 0, call: { channel: 'plan', digest: transactionDigest(plan) } },
      );
      const outcome = classify(response, profile.formOutcome, dispatchClaimed(plan.planId));
      if (profile.recheckFailure && outcome.status === 'not-sent') {
        return this.#finish(plan, { ...outcome, ...profile.recheckFailure });
      }
      return this.#finish(plan, outcome);
    } finally {
      await this.#broker.closeProfile(profile.alias, 'plan finished');
    }
  }

  #finish(plan, outcome) {
    const result = {
      planId: plan.planId,
      hash: plan.hash,
      at: nowIso(),
      ...outcome,
      sent: outcome.status === 'sent',
      onward: plan.onward,
    };
    // A withdrawal that may have left never confirms the credit: estimated from the plan's fees, or unknown.
    if (outcome.status === 'sent' || outcome.status === 'unknown') result.credit = creditStatus(plan);
    if (outcome.status === 'not-sent') result.note = 'Nothing was sent.';
    if (outcome.status === 'rejected') {
      result.note =
        'The withdrawal failed with a definite error (not an unknown outcome), so nothing was sent. ' +
        'This plan can never be sent again; check the withdrawal history read-only if in doubt.';
    }
    if (outcome.status === 'unknown') {
      result.note =
        'The outcome is unknown. Do not retry: this plan can never be sent again. Reconcile read-only ' +
        '(withdrawal history on the source, deposit history on the destination).';
    }
    const reconcile = nativeVenue(plan.from)?.reconcile;
    if (reconcile && (outcome.status === 'unknown' || outcome.status === 'sent')) {
      result.reconcile = reconcile.call(nativeVenue(plan.from), plan);
    }
    saveResult(plan.planId, result);
    return text(result, outcome.status === 'unknown');
  }

  /** Answer the plan profile's own form: re-shown to the human with the plan's fields. */
  async answerPlanForm(profile, params) {
    const plan = profile.plan;
    const decline = (why) => {
      profile.formOutcome = { answer: 'decline', why };
      return { action: 'decline' };
    };
    if (!plan) return decline('no plan');
    if (profile.formShown) return decline('a second form for one plan is never shown');
    profile.formShown = true;
    if (!previewMatchesPlan(params?.message, plan)) return decline('the money form did not match the plan');
    const remaining = plan.expiresAtMs - Date.now();
    if (remaining <= 0) return decline('the plan expired');

    const { response, cancel } = this.#broker.elicit({
      message: confirmationText(plan),
      requestedSchema: confirmationSchema(),
    });
    // The card leaves room for the rechecks after the approval inside ccxt-mcp's form wait.
    const timer = setTimeout(
      () => cancel('the plan expired or the form timed out'),
      Math.min(remaining, Math.max(FORM_TIMEOUT_MS - 2 * RECHECK_DEADLINE_MS, FORM_TIMEOUT_MS / 2)),
    );
    const answer = await response;
    clearTimeout(timer);
    if (answer.cancelled) return decline('no answer in time');
    if (answer.error) return decline(`the host could not show the form (${answer.error.message ?? 'error'})`);
    const { action, content } = answer.result ?? {};
    if (action !== 'accept') {
      return decline(action === 'cancel' ? 'the human cancelled' : 'the human declined');
    }
    if (content?.decision !== 'approve') return decline('the accepted form did not carry the approval');
    if (Date.now() >= plan.expiresAtMs) return decline('the approval came after the plan expired');
    // After the approval and right before the withdrawal goes out, in this order: the operator evidence
    // of both accounts (a change imported while the card was open: an allowlist switched on, another
    // entity, a re-pinned contract, a withdrawn key right), the source key's state and the whole source
    // evaluation, then the destination's. Any change, failed read or timeout declines the form, so the
    // withdrawal is never submitted and the result is a definite not-sent.
    const when = 'after the approval';
    let failure;
    try {
      // The plan on disk must still be the one the card showed, sealed, with its arithmetic intact.
      // Reloaded by the plan's own id (the one the card was opened for): another plan's file is a change.
      const stored = loadPlan(profile.planId ?? plan.planId);
      const changedPlan =
        !stored || stored.tampered || stored.planId !== plan.planId || stored.hash !== plan.hash
          ? 'the stored plan changed while the card was open'
          : (planFieldsProblem(stored) ?? calculationProblem(stored));
      if (changedPlan) {
        profile.recheckFailure = { reason: 'PLAN_FIELDS', detail: changedPlan, when };
        return decline('the stored plan changed while the card was open');
      }
      // The card's plan, its exact call and the session's registration still describe one transaction.
      const unbound = await this.#registeredProblem(stored);
      if (unbound) {
        profile.recheckFailure = { ...unbound, when };
        return decline('the plan is not the transaction registered at prepare');
      }
      const stale = await this.#recheckEvidence(plan, profile);
      failure =
        (stale ? { ...stale, when } : null) ??
        (await this.#recheckSource(plan, profile, when)) ??
        (await this.#recheckDestination(plan, when));
    } catch (error) {
      failure = {
        reason: 'SOURCE_RECHECK_FAILED',
        detail: `${error.code ?? 'RECHECK_FAILED'}: ${error.message}`,
        when,
      };
    }
    if (failure) {
      profile.recheckFailure = failure;
      return decline(`the recheck after the approval failed (${failure.reason})`);
    }
    if (Date.now() >= plan.expiresAtMs) return decline('the plan expired during the recheck');
    profile.formOutcome = { answer: 'approve' };
    return { action: 'accept', content: { confirm: true } };
  }

  // ------------------------------------------------------------------ transfer: status

  async transferStatus(args = {}) {
    const malformed = argsProblem('fundkit_transfer_status', args);
    if (malformed) return errorText(malformed);
    const { planId } = args;
    const plan = isPlanId(planId) ? loadPlan(planId) : null;
    if (!plan || plan.tampered || plan.planId !== planId) {
      return errorText({ error: 'PLAN_NOT_FOUND', message: 'unknown plan id' });
    }
    return text({
      planId,
      plan: planForChat(plan),
      credit: creditStatus(plan),
      dispatchAttempted: dispatchClaimed(planId),
      result: loadResult(planId),
      expired: Date.now() >= plan.expiresAtMs,
    });
  }
}

const bounded = ({ min, max }) => (min === max ? max : `${min}–${max}`);

/** What the agent shows the user before the confirmation card opens. */
function planForChat(plan) {
  return {
    route: `${exchangeLabel(plan.from)} (${plan.sourceWallet.wallet}) → ${exchangeLabel(plan.to)}`,
    network: `${plan.network.label}: ${exchangeLabel(plan.from)} ${plan.network.sourceId} → ${exchangeLabel(plan.to)} ${plan.network.destinationId}`,
    amountType: plan.requested?.type ?? 'withdraw',
    requested: requestedText(plan),
    amount: `${plan.amount} ${plan.coin}`,
    fee: `${plan.fee.value} ${plan.fee.asset} (${plan.fee.model})`,
    debit: plan.debit.min === plan.debit.max ? plan.debit.max : `${plan.debit.min}–${plan.debit.max}`,
    credit: feeUnknown(plan.destination?.depositFee)
      ? `unknown (${exchangeLabel(plan.to)} deposit fee unknown)`
      : plan.credit.min === plan.credit.max
        ? plan.credit.max
        : `${plan.credit.min}–${plan.credit.max}`,
    destinationFee: destinationFeeText(plan),
    ...(plan.calculation
      ? {
          cost: plan.calculation.cost
            ? `${bounded(plan.calculation.cost)} ${plan.coin} (source fee plus destination fee)`
            : 'unknown',
          scenarios: plan.calculation.scenarios.map(
            (item) =>
              `source fee ${item.sourceFee}: leaves ${item.debit}, deposit ${item.incoming}, ` +
              `destination fee ${item.destinationFee ?? 'unknown'}, arrives ${item.credit ?? 'unknown'}`,
          ),
        }
      : {}),
    ...(feeUnknown(plan.destination?.depositFee)
      ? {
          depositFee: 'unknown',
          onChain:
            `${plan.onChain.min === plan.onChain.max ? plan.onChain.max : `${plan.onChain.min}–${plan.onChain.max}`} ` +
            `${plan.coin} reaches the ${exchangeLabel(plan.to)} address, before ${exchangeLabel(plan.to)}'s deposit fee`,
          depositFeeNotice: plan.depositFeeNotice,
        }
      : {}),
    available: `${plan.sourceWallet.available} ${plan.coin} in ${plan.sourceWallet.wallet}`,
    ...(plan.sourceFacts?.withdrawable
      ? {
          withdrawable:
            `${plan.sourceFacts.withdrawable.withdrawableUsdt} ${plan.coin} proven withdrawable now ` +
            `(free ${plan.sourceFacts.withdrawable.freeUsdt}, account bound ${plan.sourceFacts.withdrawable.accountCapUsdt}; ` +
            `read automatically, read again before sending)`,
        }
      : {}),
    ...(plan.sourceFacts?.withdrawQuota
      ? {
          withdrawQuota:
            `${plan.sourceFacts.withdrawQuota.quotaCapUsdt} ${plan.coin} proven inside the 24 h quota ` +
            `(wdQuota ${plan.sourceFacts.withdrawQuota.wdQuotaUsd} USD, used ${plan.sourceFacts.withdrawQuota.usedWdQuotaUsd} USD; ` +
            `one USDT valued at most ${plan.sourceFacts.withdrawQuota.unitBound})`,
        }
      : {}),
    recipient: plan.recipient.address,
    memo: plan.recipient.memo ?? 'none',
    recipientSource: `read from your ${exchangeLabel(plan.to)} account (${plan.recipient.readFrom}) at ${plan.recipient.readAt}`,
    readiness: plan.readiness ?? 'native',
    ...(plan.conditions?.length
      ? {
          operatorEvidence: plan.conditions.map(
            (item) =>
              `${exchangeLabel(item.venue)} ${item.fact}: ${item.value} (${item.source}, ${item.at}; ${item.basis})`,
          ),
        }
      : {}),
    destinationMinimum: plan.destination.depositMin ?? 'unknown',
    ...(plan.destination.minimum
      ? { destinationMinimumBasis: minimumText(plan.destination.minimum, plan.coin) }
      : {}),
    ...(minimumUnknown(plan) ? { minimumNotice: plan.destination.minimum.notice } : {}),
    expiresAt: plan.expiresAt,
    exchangeMayReject: plan.exchangeMayReject,
    onward: plan.onward,
  };
}

/** Turn the withdraw call's response into an outcome. */
function classify(response, formOutcome, claimed) {
  const form = formOutcome ? { form: formOutcome } : {};
  if (response.error) {
    return claimed
      ? { status: 'unknown', reason: 'PROFILE_LOST', detail: response.error.message, ...form }
      : { status: 'not-sent', reason: 'PROFILE_LOST', detail: response.error.message, ...form };
  }
  const envelope = envelopeOf(response.result);
  if (!response.result?.isError && envelope.ok === true) {
    if (envelope.data?.dryRun) return { status: 'not-sent', reason: 'DRY_RUN', ...form };
    return {
      status: 'sent',
      withdrawalId: envelope.data?.id ?? null,
      exchangeResult: envelope.data,
      ...form,
    };
  }
  const code = errorCode(envelope);
  const detail = envelope.error?.message ?? envelope.message;
  if (code === 'UNKNOWN_OUTCOME') return { status: 'unknown', reason: code, detail, ...form };
  if (NOT_SENT_CODES.has(code) || !claimed) return { status: 'not-sent', reason: code, detail, ...form };
  return { status: 'rejected', reason: code, detail, ...form };
}
