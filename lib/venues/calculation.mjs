// The transfer calculation, in exact units of 1e-12 USDT (lib/venues/decimal.mjs).
//
// A withdrawal amount W and the source's withdrawal fee f give one scenario per possible treatment of
// that fee: on top (debit D = W + f, incoming N = W), included (D = W, N = W − f), and, when the source
// does not confirm which (`unconfirmed`), both. Per scenario the destination's deposit fee is charged on
// the incoming deposit: d = b + ceil(r × N), rounded up once at 1e-12 USDT (b the fixed part, r the
// rate); the credit is C = N − d and the total cost D − C = f + d. Every figure is computed per scenario
// first, and only then are the extrema taken; a cost is never synthesized from mutually exclusive
// extrema (the largest debit of one scenario less the smallest credit of another).
//
// A destination fee that is unknown (KuCoin without a depositFeeRate) has no figure at all: no fee, no
// credit and no cost, never 0. Rules: references/recipients.md#transfer-calculation.

import { formatDecimal, parseDecimal } from './decimal.mjs';
import { hold } from './hold.mjs';

export const CALCULATION_VERSION = 1;
const UNIT = parseDecimal('1');
const ASSET = 'USDT';
export const FEE_BASIS = 'incoming';
const ROUNDING = 'fixed + ceil(rate × incoming), rounded up once at 0.000000000001 USDT, per scenario';

/** ceil(a / b) for b > 0 and any sign of a. */
function ceilDiv(a, b) {
  const q = a / b;
  return a % b !== 0n && a > 0n ? q + 1n : q;
}

/** The scenarios a source fee model allows, each {sourceFee, debit, incoming}, in a fixed order. */
export function scenariosOf({ amount, fee, feeModel }) {
  const onTop = { sourceFee: 'on top', debit: amount + fee, incoming: amount };
  const included = { sourceFee: 'included', debit: amount, incoming: amount - fee };
  if (feeModel === 'on top') return [onTop];
  if (feeModel === 'included') return [included];
  return [onTop, included];
}

/**
 * A destination deposit-fee record as exact terms: {status: 'unknown'}, or {status: 'known', fixed,
 * rate} (rate 0 when the record has none). Throws DEPOSIT_FEE_UNKNOWN for a record whose fixed part is
 * missing or whose parts are not exact nonnegative decimals: a malformed fee is never zero.
 */
export function feeTerms(depositFee) {
  if (depositFee?.status === 'unknown') return { status: 'unknown' };
  const fixed =
    depositFee?.value === undefined || depositFee?.value === null ? null : parseDecimal(depositFee.value);
  const rate =
    depositFee?.rate === undefined || depositFee?.rate === null ? 0n : parseDecimal(depositFee.rate);
  if (fixed === null || rate === null) {
    throw hold('DEPOSIT_FEE_UNKNOWN', "the destination's deposit fee is not an exact decimal");
  }
  return { status: 'known', fixed, rate };
}

/** The destination's deposit fee on an incoming deposit N: b + ceil(r × N), in units. */
export function destinationFeeOn(terms, incoming) {
  return terms.fixed + ceilDiv(terms.rate * incoming, UNIT);
}

function span(values) {
  if (values.some((value) => value === null)) return null;
  return {
    min: values.reduce((a, b) => (b < a ? b : a)),
    max: values.reduce((a, b) => (b > a ? b : a)),
  };
}

/**
 * Every figure of a transfer, in units: `scenarios` (each with its debit, incoming, destination fee,
 * credit and cost) and the extrema over them (`debit`, `incoming`, `destinationFee`, `credit`, `cost`;
 * the last three null when the destination fee is unknown). Throws DEPOSIT_FEE_UNKNOWN for a malformed
 * fee record.
 */
export function calculate({ amount, fee, feeModel, depositFee }) {
  const terms = feeTerms(depositFee);
  const known = terms.status === 'known';
  const scenarios = scenariosOf({ amount, fee, feeModel }).map((item) => {
    if (!known) return { ...item, destinationFee: null, credit: null, cost: null };
    const destinationFee = destinationFeeOn(terms, item.incoming);
    const credit = item.incoming - destinationFee;
    return { ...item, destinationFee, credit, cost: item.debit - credit };
  });
  const over = (name) => span(scenarios.map((item) => item[name]));
  return {
    terms,
    unknownFee: !known,
    scenarios,
    debit: over('debit'),
    incoming: over('incoming'),
    destinationFee: over('destinationFee'),
    credit: over('credit'),
    cost: over('cost'),
  };
}

/** What kind of fee the terms describe: zero, fixed, rate, fixed and rate, or unknown. */
export function feeKind(terms) {
  if (terms.status !== 'known') return 'unknown';
  if (terms.fixed === 0n && terms.rate === 0n) return 'zero';
  if (terms.rate === 0n) return 'fixed';
  if (terms.fixed === 0n) return 'rate';
  return 'fixed and rate';
}

const money = (units) => (units === null ? null : formatDecimal(units));
const bounds = (range) => (range === null ? null : { min: money(range.min), max: money(range.max) });

/**
 * The calculation as the plan stores it, immutable once sealed by the plan hash: the inputs (amount,
 * source fee and model, the destination fee's kind, fixed part, rate and basis), every scenario and the
 * extrema, as exact decimal strings. A pure function of its inputs, so a recheck recomputes it from the
 * plan's own fields and compares.
 */
export function calculationRecord({ amount, fee, feeModel, depositFee }) {
  const calc = calculate({ amount, fee, feeModel, depositFee });
  const { terms } = calc;
  const known = terms.status === 'known';
  return {
    version: CALCULATION_VERSION,
    unit: '0.000000000001 USDT',
    amount: money(amount),
    sourceFee: { value: money(fee), model: feeModel },
    destinationFee: {
      status: known ? 'known' : 'unknown',
      kind: feeKind(terms),
      asset: ASSET,
      basis: FEE_BASIS,
      fixed: known ? money(terms.fixed) : null,
      rate: known && depositFee?.rate !== undefined && depositFee?.rate !== null ? money(terms.rate) : null,
      rounding: known ? ROUNDING : null,
      min: known ? money(calc.destinationFee.min) : null,
      max: known ? money(calc.destinationFee.max) : null,
    },
    scenarios: calc.scenarios.map((item) => ({
      sourceFee: item.sourceFee,
      debit: money(item.debit),
      incoming: money(item.incoming),
      destinationFee: money(item.destinationFee),
      credit: money(item.credit),
      cost: money(item.cost),
    })),
    debit: bounds(calc.debit),
    incoming: bounds(calc.incoming),
    credit: bounds(calc.credit),
    cost: bounds(calc.cost),
  };
}

/**
 * The least withdrawal amount W, a multiple of the source step, whose credit reaches the target in every
 * possible scenario. With 0 ≤ r < 1 the incoming deposit must be at least N* = ceil((T + b) / (1 − r)) in
 * units (for integers, N − b − ceil(rN) ≥ T exactly when N(1 − r) ≥ T + b); the withdrawal is N*, plus f
 * when the source fee may be included, rounded up to the step. The forward calculation then confirms that
 * W reaches the target and that the step before it does not. A rate of 1 or more never reaches a positive
 * target (TARGET_UNREACHABLE); an unknown or malformed fee is never solved (DEPOSIT_FEE_UNKNOWN).
 */
export function solveTarget(target, { fee, feeModel, step }, depositFee) {
  const terms = feeTerms(depositFee);
  if (terms.status !== 'known') {
    throw hold('DEPOSIT_FEE_UNKNOWN', "the destination's deposit fee is unknown, so no target is solved");
  }
  if (terms.rate >= UNIT) {
    throw hold(
      'TARGET_UNREACHABLE',
      `the destination's deposit fee rate is ${formatDecimal(terms.rate)} of the deposit, so no withdrawal ` +
        `amount leaves a credit of ${formatDecimal(target)} USDT`,
    );
  }
  const unit = step > 0n ? step : 1n;
  const needed = ceilDiv((target + terms.fixed) * UNIT, UNIT - terms.rate);
  const amount = ceilDiv(needed + (feeModel === 'on top' ? 0n : fee), unit) * unit;
  const reaches = (w) => w > 0n && calculate({ amount: w, fee, feeModel, depositFee }).credit.min >= target;
  if (!reaches(amount) || reaches(amount - unit)) {
    throw hold(
      'TARGET_UNREACHABLE',
      `the solved withdrawal amount ${formatDecimal(amount)} does not check as the least one that reaches ` +
        `${formatDecimal(target)} USDT`,
    );
  }
  return amount;
}
