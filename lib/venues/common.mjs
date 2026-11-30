// Checks shared by the native venue adapters (lib/venues/*.mjs). Every failed check throws a hold
// with an exact reason; nothing here guesses a field or derives one from another.

import { addressProblem, contractSuffixMatches, isUsdtContract, sameContract } from './networks.mjs';
import { parseDecimal, stepFromDecimals } from './decimal.mjs';
import { hold } from './hold.mjs';

export const COIN = 'USDT';

/**
 * A memo field that the venue puts on every address row: `""` means none, a missing field is an
 * incomplete response, anything but a string (or a whitespace-only string) holds.
 */
export function memoValue(raw, { field, venue }) {
  if (raw === undefined) {
    throw hold('MEMO_FIELD_MISSING', `${venue} returned no ${field} field; the response is incomplete`);
  }
  if (typeof raw !== 'string') throw hold('MEMO_FIELD_INVALID', `${venue} ${field} is not a string`);
  if (raw.length > 0 && raw.trim().length === 0) {
    throw hold('MEMO_FIELD_INVALID', `${venue} ${field} is whitespace`);
  }
  return raw === '' ? null : raw;
}

/**
 * A memo flag the network data publishes, read only in the forms the venue documents (`forms`: the
 * values that mean true and false). A missing flag or any other value shows neither, so whether a memo
 * is needed is unknown: MEMO_FLAG_UNKNOWN, never "no memo".
 */
export function memoFlag(row, name, { venue, network, forms }) {
  const value = row !== null && typeof row === 'object' ? row[name] : undefined;
  if (forms.true.some((item) => Object.is(item, value))) return true;
  if (forms.false.some((item) => Object.is(item, value))) return false;
  throw hold(
    'MEMO_FLAG_UNKNOWN',
    `${venue}'s ${name} on ${network.label} is ${value === undefined ? 'missing' : JSON.stringify(value)}, ` +
      'not one of its documented values, so whether a memo is needed is not shown',
  );
}

/**
 * The venue's memo flag as the plan binds it, apart from the memo itself: `{field, required}`. A flag that
 * changes between prepare and either recheck (true <-> false), even with the same memo, needs a new plan.
 */
export function flagRecord(venue, name, required) {
  return { field: `${venue} ${name}`, required };
}

/**
 * One prepare or recheck reads the network row that carries the memo flag twice: for the recipient (whose
 * flag is checked against the memo and bound into the plan) and again for the deposit facts. The second
 * read must show the same flag, read in the same documented `forms`; another value, a missing flag or one
 * outside those forms leaves the boundary without one coherent memo flag: READS_DISAGREE.
 */
export function sameMemoFlag(recipient, row, name, { venue, network, forms }) {
  const verified = recipient?.memoFlag;
  let now;
  try {
    now = memoFlag(row, name, { venue, network, forms });
  } catch (error) {
    if (!error.hold) throw error;
    now = undefined;
  }
  if (
    verified?.field !== `${venue} ${name}` ||
    typeof verified.required !== 'boolean' ||
    now !== verified.required
  ) {
    const value = row !== null && typeof row === 'object' ? row[name] : undefined;
    throw hold(
      'READS_DISAGREE',
      `${venue}'s ${name} on ${network.label} was ${JSON.stringify(verified?.required ?? null)} for the recipient ` +
        `and is ${value === undefined ? 'missing' : JSON.stringify(value)} in the deposit-facts read of the same ` +
        'check; prepare again',
    );
  }
}

/** A memo flag the network data publishes (`needTag`, `is_tag`): a required memo must be there. */
export function requireFlaggedMemo(flag, memo, { venue, network }) {
  if (flag && memo === null) {
    throw hold(
      'MEMO_REQUIRED_MISSING',
      `${venue} marks a memo as required for USDT on ${network.label}, but the address row has none`,
    );
  }
}

/**
 * The deposit address must be one valid mainnet address of the chain (checksum included) and must not
 * name a USDT contract in any encoding (references/recipients.md#address-checks).
 */
export function checkAddress(network, address, venue) {
  const problem = addressProblem(network, address);
  if (problem !== null) {
    throw hold(
      'ADDRESS_INVALID',
      `${venue} returned an address that is not a ${network.label} mainnet address (${problem})`,
    );
  }
  if (isUsdtContract(network, address)) {
    throw hold('ADDRESS_IS_CONTRACT', `${venue} returned a USDT token contract, not a deposit address`);
  }
}

export function checkContract(network, value, venue, field) {
  if (!sameContract(network, value)) {
    throw hold(
      'CONTRACT_MISMATCH',
      `${venue} ${field} for ${network.label} is not the USDT ${network.label} contract`,
    );
  }
}

export function checkContractSuffix(network, value, venue, field) {
  if (!contractSuffixMatches(network, value)) {
    throw hold(
      'CONTRACT_MISMATCH',
      `${venue} ${field} on the address row does not end the USDT ${network.label} contract`,
    );
  }
}

export function only(rows, what) {
  if (rows.length === 0) throw hold('NO_ROW', `no ${what}`);
  if (rows.length > 1) {
    throw hold('AMBIGUOUS_ROWS', `${rows.length} rows for ${what}; exactly one is required`);
  }
  return rows[0];
}

/** A venue flag that is true as a boolean or as the string "true". */
export function flagTrue(value) {
  return value === true || value === 'true';
}

/** A venue flag that is false as a boolean or the string "false". Anything else is not evidence. */
export function flagFalse(value) {
  return value === false || value === 'false';
}

/** Exact decimal units of a required field, or a hold naming it. */
export function exact(value, { code = 'SOURCE_FIELDS', venue, field }) {
  const units = parseDecimal(value);
  if (units === null) {
    throw hold(
      code,
      `${venue} ${field} is missing or not an exact decimal (${JSON.stringify(value ?? null)})`,
    );
  }
  return units;
}

/**
 * A limit or rate the venue always answers: a missing field is never "no limit" or "no fee" (an answer
 * that no longer carries it holds); only the values in `none`, the ones the venue documents for none,
 * mean none; anything else must be exact. `row` is the object the field belongs to.
 */
export function documentedExact(row, name, { code = 'SOURCE_FIELDS', venue, field = name, none = [] }) {
  const present = row !== null && typeof row === 'object' && Object.hasOwn(row, name);
  if (!present || row[name] === undefined) {
    throw hold(code, `${venue} ${field} is missing from the answer, so it is not shown to be none`);
  }
  if (none.some((value) => Object.is(value, row[name]))) return null;
  return exact(row[name], { code, venue, field });
}

/** An optional limit: absent or empty means none; present must be exact. */
export function optionalExact(value, { code = 'SOURCE_FIELDS', venue, field }) {
  if (value === undefined || value === null || value === '') return null;
  return exact(value, { code, venue, field });
}

/** A step from a decimal-places count, or a hold. */
export function stepOf(places, { venue, field }) {
  const step = stepFromDecimals(places);
  if (step === null || step === 0n) {
    throw hold('SOURCE_FIELDS', `${venue} ${field} is missing or not a decimal-places count`);
  }
  return step;
}

/** The free USDT in one wallet from a unified fetchBalance, or null when the read fails. */
export async function freeUsdt(read, args) {
  try {
    const balance = await read('call_read_method', { ...args, method: 'fetchBalance' });
    return parseDecimal(balance?.USDT?.free ?? 0);
  } catch {
    // An unreadable wallet is reported as such and never chosen.
    return null;
  }
}
