// The destination's deposit minimum and the amounts it is checked against.
//
// Fundkit sets no deposit minimum of its own, for any of the eight destinations. A minimum has a
// basis:
// - `venue`: the destination venue's own published field for that coin and chain (Bybit
//   `depositMin`, or a `depositMin` Binance supplies on its network row), enforced on the
//   conservative credit whatever its value, 0 included;
// - `venue-unpublished`: the venue's healthy lookup for that chain publishes none. The venue
//   minimum is recorded as unknown (never 0), any positive credit qualifies, and the plan carries
//   a non-binding recommendation of at least 1 USDT. That figure is advice only: it is never
//   compared with an amount, never a threshold and never a guarantee of the credit.
// A field that is present but not an exact decimal holds, and so does an unhealthy read or
// contrary evidence; none of them is ever reported as "not published".
// Rules: references/deposit-minimum.md.

import { formatDecimal, parseDecimal } from './decimal.mjs';
import { hold } from './hold.mjs';

export const VENUE_BASIS = 'venue';
export const UNPUBLISHED_BASIS = 'venue-unpublished';

/** The eight supported destinations; every one follows the same rule. */
export const DESTINATIONS = Object.freeze({
  binance: 'Binance',
  bybit: 'Bybit',
  okx: 'OKX',
  bitget: 'Bitget',
  gate: 'Gate',
  kucoin: 'KuCoin',
  mexc: 'MEXC',
  whitebit: 'WhiteBIT',
});

/** fundkit supports USDT only. */
export const COINS = Object.freeze(['USDT']);

/**
 * The advice shown wherever a destination's minimum is unknown: the address and QR, a wallet
 * top-up sheet, the transfer plan and its card. A recommendation only, never a check.
 */
export const RECOMMENDATION = Object.freeze({ value: '1', coin: 'USDT' });
export const UNPUBLISHED_ADVICE =
  'The exchange has not published a minimum for this network. ' +
  `Fundkit recommends depositing at least ${RECOMMENDATION.value} ${RECOMMENDATION.coin}.`;
/** The same advice in a transfer plan: in the chat summary before the card, and on the card. */
export const UNKNOWN_NOTICE =
  'Destination deposit minimum unknown. ' +
  `Fundkit recommends depositing at least ${RECOMMENDATION.value} ${RECOMMENDATION.coin}.`;
export const UNREADABLE_ADVICE =
  "The exchange's minimum for this network could not be read, so Fundkit does not know it. " +
  `Fundkit recommends depositing at least ${RECOMMENDATION.value} ${RECOMMENDATION.coin}.`;

function scope(exchange, coin) {
  if (!COINS.includes(coin)) {
    throw hold('UNSUPPORTED_COIN', `fundkit supports USDT only, not ${JSON.stringify(coin ?? null)}`);
  }
  const venue = DESTINATIONS[exchange];
  if (!venue) throw hold('VENUE_NOT_SUPPORTED', `${exchange} is not a supported destination`);
  return venue;
}

/** The plan's minimum record for a venue's own value. */
export function venueMinimum(units, field, coin) {
  const value = formatDecimal(units);
  return { value, coin, basis: VENUE_BASIS, field, venueMinimum: value };
}

/**
 * The plan's minimum record when the venue publishes none: unknown, never 0. `uninterpreted`
 * names fields the venue returned whose meaning it does not document (bound into the plan so a
 * change makes it stale, never treated as the minimum).
 */
export function unpublishedMinimum({ venue, coin, networkLabel, field, uninterpreted }) {
  return {
    value: null,
    coin,
    basis: UNPUBLISHED_BASIS,
    field,
    venueMinimum: 'unknown',
    notice: UNKNOWN_NOTICE,
    advice: UNPUBLISHED_ADVICE,
    statement:
      `${venue} publishes no deposit minimum for ${coin} on ${networkLabel}. ` +
      'Fundkit sets no minimum of its own; any positive credit qualifies and the credit is not guaranteed.',
    ...(uninterpreted ? { uninterpreted } : {}),
  };
}

/**
 * The destination minimum from one healthy venue read:
 * - `published.present` false (the venue's row has no minimum field): unknown, `depositMin` null;
 * - present and an exact nonnegative decimal (0 included): the venue's own minimum;
 * - present otherwise (null, empty, text, negative): hold, never "unknown".
 * Returns `{ depositMin, minimum }` with `depositMin` in units, or null when unknown.
 */
export function resolveMinimum({ exchange, coin, networkLabel, published, field, uninterpreted }) {
  const venue = scope(exchange, coin);
  if (published.present) {
    const units = parseDecimal(published.value);
    if (units === null) {
      throw hold(
        'DESTINATION_MINIMUM_UNREADABLE',
        `${venue} ${field} for ${coin} on ${networkLabel} is present but not an exact decimal ` +
          `(${JSON.stringify(published.value ?? null)}), so no minimum is assumed`,
      );
    }
    return { depositMin: units, minimum: venueMinimum(units, field, coin) };
  }
  return {
    depositMin: null,
    minimum: unpublishedMinimum({ venue, coin, networkLabel, field, uninterpreted }),
  };
}

/**
 * The minimum as the address-only flow shows it, from the network row that flow already reads.
 * It never throws and never blocks the address or QR: no amount is involved.
 */
export function describeMinimum({ exchange, coin, networkLabel, published, field }) {
  const venue = DESTINATIONS[exchange] ?? exchange;
  if (!published.present) {
    return { status: 'unpublished', venueMinimum: 'unknown', field, advice: UNPUBLISHED_ADVICE };
  }
  const units = parseDecimal(published.value);
  if (units === null) {
    return {
      status: 'unreadable',
      venueMinimum: 'unknown',
      field,
      detail: `${venue} ${field} is present but not an exact decimal (${JSON.stringify(published.value ?? null)})`,
      advice: UNREADABLE_ADVICE,
    };
  }
  const value = formatDecimal(units);
  return {
    status: 'published',
    value,
    coin,
    field,
    venueMinimum: value,
    text: `${venue} publishes a deposit minimum of ${value} ${coin} on ${networkLabel} (${field}).`,
  };
}

/** Whether a plan's destination minimum is unknown (and so is read again before submission). */
export function minimumUnknown(plan) {
  return plan?.destination?.minimum?.basis === UNPUBLISHED_BASIS;
}

/**
 * What leaves the source for a withdrawal amount `amount`, in exact units, under the source's fee
 * model: `on top` adds the fee, `included` takes it out of the amount, and any other model
 * (`unconfirmed`) may do either, so the debit is a range.
 */
export function debitOf({ amount, fee, feeModel }) {
  if (feeModel === 'included') return { min: amount, max: amount };
  if (feeModel === 'on top') return { min: amount + fee, max: amount + fee };
  return { min: amount, max: amount + fee };
}

/**
 * What reaches the destination's deposit address on chain for a withdrawal amount, before the
 * destination's own deposit fee: the amount when the fee is on top, the amount less the fee when it
 * is included, either of the two otherwise.
 */
export function onChainOf({ amount, fee, feeModel }) {
  if (feeModel === 'included') return { min: amount - fee, max: amount - fee };
  if (feeModel === 'on top') return { min: amount, max: amount };
  return { min: amount - fee, max: amount };
}

/**
 * What leaves the source and what arrives, in exact units. `on top`: the fee is added to the
 * debit; any other model is treated as possibly taken from the amount, so the conservative
 * credit subtracts it. The destination's deposit fee is always subtracted.
 */
export function transferAmounts({ amount, fee, feeModel, depositFee }) {
  const onChain = onChainOf({ amount, fee, feeModel });
  return {
    debit: debitOf({ amount, fee, feeModel }),
    onChain,
    credit: { min: onChain.min - depositFee, max: onChain.max - depositFee },
  };
}

/** What `fundkit_transfer_prepare`'s `amount` means (`amountType`); `withdraw` is the default. */
export const AMOUNT_TYPES = Object.freeze({
  withdraw: 'the withdrawal amount argument',
  debit: 'the most that may leave the source, fees included (source debit)',
  credit: 'the least that must arrive on the destination (target credit)',
});

const floorTo = (units, step) => (step > 0n ? (units / step) * step : units);

/**
 * The withdrawal amount for a request `{type, value}` on one source network (`src`: fee, fee model,
 * step), in exact units:
 * - `withdraw`: the value itself (fundkit's original meaning);
 * - `debit`: the largest step-aligned amount whose largest debit stays within the value (the value less
 *   the fee unless the fee is included); at or below the fee: DEBIT_BELOW_FEE;
 * - `credit`: the smallest step-aligned amount whose conservative credit reaches the value, with the
 *   destination's exact deposit fee record `depositFee` (fixed `value` plus `rate` × amount, see
 *   creditTarget).
 * Throws a hold; never rounds a debit up or a credit down.
 */
export function withdrawAmountFor({ type, value }, src, depositFee) {
  const { fee, feeModel, step } = src;
  if (type === 'debit') {
    const amount = floorTo(feeModel === 'included' ? value : value - fee, step);
    if (amount <= 0n) {
      throw hold(
        'DEBIT_BELOW_FEE',
        `a source debit of at most ${formatDecimal(value)} USDT leaves nothing to withdraw after the ` +
          `${formatDecimal(fee)} USDT withdrawal fee (${feeModel})`,
      );
    }
    return amount;
  }
  if (type !== 'credit') return value;
  return creditTarget(value, src, depositFee);
}

const UNIT = parseDecimal('1');

/**
 * The smallest withdrawal amount W, a multiple of the source step, whose conservative credit
 * c(W) = onChain.min(W) − fixed − ceil(rate × W) reaches the target, found exactly:
 * - c is non-decreasing in W when 0 ≤ rate < 1: one more unit of W adds one unit on chain and at most
 *   one unit of fee (ceil(r(W+1)) − ceil(rW) ≤ 1 for r < 1), so a binary search over the step multiples
 *   between a lower bound (c(W) ≤ W − the fees, so W ≥ target) and an upper bound
 *   W_hi = ceil((target + fees + 1 unit) / (1 − rate)) (where c(W_hi) ≥ target, since ceil adds less
 *   than one unit) finds the least one in at most log2(W_hi / step) + 1 rounds;
 * - a rate of 1 or more never reaches a positive target: TARGET_UNREACHABLE;
 * - a fee that is not exact: DEPOSIT_FEE_UNKNOWN.
 */
export function creditTarget(target, { fee, feeModel, step }, depositFee) {
  const fixed =
    depositFee?.value === undefined || depositFee?.value === null ? null : parseDecimal(depositFee.value);
  const rate =
    depositFee?.rate === undefined || depositFee?.rate === null ? 0n : parseDecimal(depositFee.rate);
  if (feeUnknown(depositFee) || fixed === null || rate === null) {
    throw hold('DEPOSIT_FEE_UNKNOWN', "the destination's deposit fee is not an exact decimal");
  }
  if (rate >= UNIT) {
    throw hold(
      'TARGET_UNREACHABLE',
      `the destination's deposit fee rate is ${formatDecimal(rate)} of the amount, so no withdrawal amount ` +
        `leaves a credit of ${formatDecimal(target)} USDT`,
    );
  }
  const unit = step > 0n ? step : 1n;
  const sourceCut = feeModel === 'on top' ? 0n : fee;
  const credit = (amount) => onChainOf({ amount, fee, feeModel }).min - depositFeeUnits(depositFee, amount);
  const ceilDiv = (a, b) => (a + b - 1n) / b;
  let low = ceilDiv(target + sourceCut + fixed, unit);
  let high = ceilDiv(ceilDiv((target + sourceCut + fixed + 1n) * UNIT, UNIT - rate), unit);
  if (high < low) high = low;
  if (credit(high * unit) < target) {
    throw hold(
      'TARGET_UNREACHABLE',
      'no withdrawal amount within the solver bound reaches the target credit',
    );
  }
  while (low < high) {
    const middle = (low + high) / 2n;
    if (credit(middle * unit) >= target) high = middle;
    else low = middle + 1n;
  }
  return high * unit;
}

/**
 * The destination's deposit fee for an amount, in units: the fixed `value` plus, where the venue
 * publishes a rate (KuCoin `depositFeeRate`), the rate times the amount, rounded up. null when a
 * field is not an exact decimal.
 */
export function depositFeeUnits(depositFee, amount) {
  // An unknown fee has no units: it is never 0 and never computed (KuCoin without depositFeeRate).
  if (feeUnknown(depositFee) || depositFee?.value === undefined || depositFee.value === null) return null;
  const fixed = parseDecimal(depositFee.value);
  if (fixed === null) return null;
  if (depositFee.rate === undefined || depositFee.rate === null) return fixed;
  const rate = parseDecimal(depositFee.rate);
  if (rate === null) return null;
  const scale = parseDecimal('1');
  return fixed + (rate * amount + scale - 1n) / scale;
}

/** Whether a destination deposit-fee record says the fee is unknown (no value, never zero). */
export function feeUnknown(depositFee) {
  return depositFee?.status === 'unknown';
}

const FEE_MODEL_TEXT = Object.freeze({
  en: {
    'on top': 'fee on top',
    included: 'fee included in the amount',
    unconfirmed: 'fee treatment unconfirmed',
  },
  ru: { 'on top': 'сверх суммы', included: 'входит в сумму', unconfirmed: 'способ удержания не подтверждён' },
});
export const UNKNOWN_FEE_LEAD = Object.freeze({
  en: (to) => `${to} deposit fee unknown. The credited amount is not confirmed.`,
  ru: (to) => `Комиссия ${to} неизвестна. Сумма зачисления не подтверждена.`,
});

/**
 * The plan's notice when the destination's deposit fee is unknown, in English and Russian: the
 * unknown fee and unconfirmed credit first, then the debit (a range when the source's fee treatment
 * is unconfirmed), the source's withdrawal fee and the verified route. Shown in the chat before the
 * card, on the card, and in the status.
 */
export function unknownFeeNotice({ from, to, debit, fee, network, recipient }) {
  const amount = debit.min === debit.max ? debit.max : `${debit.min}–${debit.max}`;
  const ids = `${from} ${network.sourceId} → ${to} ${network.destinationId}`;
  const model = (lang) => FEE_MODEL_TEXT[lang][fee.model] ?? fee.model;
  return {
    en:
      `${UNKNOWN_FEE_LEAD.en(to)} Leaves ${from}: ${amount} USDT (withdrawal fee ${fee.value} ${fee.asset}, ` +
      `${model('en')}); ${network.label} (${ids}) to the verified ${to} address ${recipient.address}` +
      `${recipient.memo ? `, memo ${recipient.memo}` : ''}.`,
    ru:
      `${UNKNOWN_FEE_LEAD.ru(to)} Списание с ${from}: ${amount} USDT (комиссия за вывод ${fee.value} ` +
      `${fee.asset}, ${model('ru')}); сеть ${network.label} (${ids}), проверенный адрес ${to} ` +
      `${recipient.address}${recipient.memo ? `, мемо ${recipient.memo}` : ''}.`,
  };
}

/**
 * Hold unless the conservative credit is positive and, where the venue publishes a minimum,
 * reaches it (inclusive). An unknown minimum adds no threshold, and the 1 USDT recommendation
 * is never compared. `destination.contrary` (`{ units, field, raw }`): a venue field whose
 * meaning is undocumented; a credit at or below it holds as contrary evidence, never as a
 * minimum. The coin is the plan's coin; every message names it.
 */
export function checkDestinationMinimum(creditMin, destination, venueLabel, coin) {
  const credit = formatDecimal(creditMin);
  if (creditMin <= 0n) {
    throw hold(
      'CREDIT_NOT_POSITIVE',
      `the expected credit after fees is ${credit} ${coin}, so nothing would arrive`,
    );
  }
  const unknown = destination.minimum?.basis === UNPUBLISHED_BASIS;
  if (destination.depositMin === null || destination.depositMin === undefined) {
    if (!unknown) {
      throw hold(
        'DESTINATION_MINIMUM_UNDOCUMENTED',
        destination.depositMinReason ?? `${venueLabel} names no deposit minimum`,
      );
    }
    const contrary = destination.contrary;
    if (contrary && creditMin <= contrary.units) {
      throw hold(
        'DESTINATION_MINIMUM_CONTRARY',
        `${venueLabel} reports ${contrary.field} ${JSON.stringify(contrary.raw)} and the expected credit after ` +
          `fees is ${credit} ${coin}; ${venueLabel} documents no meaning for that field, so it is not the ` +
          'minimum, but fundkit does not send at or below it',
      );
    }
    return;
  }
  if (creditMin >= destination.depositMin) return;
  const min = formatDecimal(destination.depositMin);
  throw hold(
    'BELOW_DEPOSIT_MIN',
    `${venueLabel} credits deposits from ${min} ${coin}; the expected credit after fees is ${credit} ${coin}`,
  );
}

/** A plan minimum record as the chat summary shows it (the card adds its label to a known one). */
export function minimumText(minimum, coin = minimum.coin) {
  if (minimum.basis === UNPUBLISHED_BASIS) return minimum.notice;
  return `${minimum.value} ${coin}, venue minimum (${minimum.field})`;
}
