// Exact decimal amounts as BigInt units of 1e-12, so fees, minimums and steps compare without
// floating-point error. Only plain decimal strings and finite numbers are accepted.

const SCALE = 12;
const UNIT = 10n ** BigInt(SCALE);
const DECIMAL = /^(\d+)(?:\.(\d+))?$/;

/** Parse a nonnegative decimal ("300", "0.3", 1.5) into units; null when not exact or invalid. */
export function parseDecimal(value) {
  let text = value;
  if (typeof value === 'number') {
    if (!Number.isFinite(value) || value < 0) return null;
    text = String(value);
    if (/e/i.test(text)) return null;
  }
  if (typeof text !== 'string') return null;
  const match = DECIMAL.exec(text.trim());
  if (!match) return null;
  const [, whole, fraction = ''] = match;
  if (fraction.length > SCALE) return null;
  return BigInt(whole) * UNIT + BigInt(fraction.padEnd(SCALE, '0'));
}

/**
 * One unit of the last printed digit of a decimal string, in units (1 for "25", 0.01 for "0.50"), counted
 * on the same trimmed text parseDecimal reads, so whitespace never adds a decimal place while trailing
 * zeros keep theirs ("100.0000" is finer than "100.00").
 */
export function ulpOf(text) {
  const fraction = String(text).trim().split('.')[1] ?? '';
  return UNIT / 10n ** BigInt(Math.min(fraction.length, SCALE));
}

/**
 * A printed decimal figure as {text, units}: its value and the text its last-digit margin is counted on,
 * both from the same trimmed string; null when it is not a plain decimal string.
 */
export function decimalText(value) {
  if (typeof value !== 'string') return null;
  const text = value.trim();
  const units = parseDecimal(text);
  return units === null ? null : { text, units };
}

/** Units back to the shortest exact decimal string. */
export function formatDecimal(units) {
  const sign = units < 0n ? '-' : '';
  const absolute = units < 0n ? -units : units;
  const whole = absolute / UNIT;
  const fraction = (absolute % UNIT).toString().padStart(SCALE, '0').replace(/0+$/, '');
  return `${sign}${whole}${fraction ? `.${fraction}` : ''}`;
}

/**
 * A decimal-places count in one of the forms venues document: a JSON integer (KuCoin
 * `withdrawPrecision`: 6) or a string of digits (Bybit `minAccuracy`: "4", OKX `wdTickSz`, Gate
 * `decimal`), 0 to 12. Anything else is null: no coercion (null, "", booleans, lists, "4.0", "1e1",
 * " 4", "04", "0x4" and fractions are not a count).
 */
export function decimalPlaces(value) {
  let places = null;
  if (typeof value === 'number' && Number.isInteger(value)) places = value;
  else if (typeof value === 'string' && /^(0|[1-9]\d?)$/.test(value)) places = Number(value);
  return places !== null && places >= 0 && places <= SCALE ? places : null;
}

/** The step for a decimal-places count (decimalPlaces), in units; null when it is not one. */
export function stepFromDecimals(decimals) {
  const places = decimalPlaces(decimals);
  return places === null ? null : 10n ** BigInt(SCALE - places);
}

export function isMultiple(units, step) {
  return step > 0n && units % step === 0n;
}

/** Significant digits of an amount as sent in JSON; MCP passes it as a number. */
export function jsonSafe(units) {
  const text = formatDecimal(units);
  return text.replace('.', '').replace(/^0+/, '').length <= 15 && Number(text) >= 0.000001;
}
