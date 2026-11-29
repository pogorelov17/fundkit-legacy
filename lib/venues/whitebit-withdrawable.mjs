// WhiteBIT's withdrawable USDT, read automatically and bounded in USDT without any valuation
// (references/recipients.md#withdrawable-usdt).
//
// Reads (typed reads, lib/venues/typed-reads.mjs; signed on the account's own ccxt instance):
//   1. POST /api/v4/main-account/balance (no ticker): USDT `main_balance` M and
//      `pending_deposit_amount` P ("Part of main_balance that comes from deposits credited before the
//      network fully confirmed them. Tradable, but until confirmation completes it cannot be
//      withdrawn").
//   2. POST /api/v4/main-account/withdrawable-balance: `totalBalanceStable` T ("Total value of the
//      main and trade balances, in a stable-coin equivalent"), `lockedBalanceStable` L,
//      `availableBalanceStable` A ("Value that can still be withdrawn, in a stable-coin equivalent"),
//      and `assets` ("Free amount per currency, in that currency's own units"; a currency with
//      neither a balance nor a hold is omitted).
//   3. The main balance again: M and P must be unchanged, so 2 saw the same USDT holdings.
//
// WhiteBIT: "Two limits apply at once — the free amount of the currency itself, shown in `assets`,
// and the free value of the whole account, shown in `availableBalanceStable`. Whichever is smaller
// decides." A withdrawal also debits the main balance, whose withdrawable part is M − P.
//
// A USDT amount X is provably withdrawable when all three hold:
//   (a) X ≤ M − P                         the main balance's own free USDT (USDT units);
//   (b) X ≤ assets.USDT                   the currency limit (USDT units);
//   (c) value(X) ≤ A                      the account limit (stable-coin equivalent).
// fundkit never converts (c) with a rate. Instead: the M USDT on the main balance are part of the
// balances T values, and no balance has a negative value, so value(M USDT) ≤ T, i.e. the value of one
// USDT is at most T / M. Hence value(X) ≤ X · T / M, and (c) holds whenever X ≤ A · M / T. The stable
// figures are decimal strings of limited precision, so fundkit takes A one unit of its last printed
// digit lower and T one unit higher (whatever rounding WhiteBIT uses, the exact figures lie inside):
//   cap = floor((A − ulp(A)) · M / (T + ulp(T))).
// The margins apply in every case, also with nothing held back (L = 0 and A = T as printed): a hold
// below the last printed digit prints as 0, so A = T is not proof that the value of all M USDT fits A,
// and no USDT is ever taken as one stable-coin unit.
//
// Figures that contradict each other are not read at all (`WITHDRAWABLE_UNREADABLE`): A or L above T,
// L + A above T beyond their printed precision (held and available parts of one total), and a total of 0
// (as printed, so below ulp(T)) while USDT is on the main balance or free in `assets`, since a positive
// USDT amount has a positive value.

import { formatDecimal, parseDecimal } from './decimal.mjs';
import { hold } from './hold.mjs';

const UNIT = 10n ** 12n;
const DOC = 'docs.whitebit.com/api-reference/account-wallet/withdrawable-balance';
const STABLE = ['totalBalanceStable', 'lockedBalanceStable', 'availableBalanceStable'];

function unreadable(detail) {
  return hold('WITHDRAWABLE_UNREADABLE', `WhiteBIT's withdrawable amount cannot be shown: ${detail}`);
}

/** One unit of the last printed digit of a decimal string, in 1e-12 units. */
function ulpOf(text) {
  const fraction = text.split('.')[1] ?? '';
  return UNIT / 10n ** BigInt(fraction.length);
}

function decimalField(container, field, where) {
  const value = container?.[field];
  const units = typeof value === 'string' ? parseDecimal(value) : null;
  if (units === null) {
    throw unreadable(`${where}.${field} is ${JSON.stringify(value ?? null)}, not a decimal string`);
  }
  return { text: value, units };
}

/** USDT on the main balance, from the raw (untickered) main-balance answer. */
export function mainUsdt(answer) {
  const row = answer?.USDT;
  if (!row || typeof row !== 'object' || Array.isArray(row)) {
    throw unreadable('the main-balance answer has no USDT entry');
  }
  const balance = decimalField(row, 'main_balance', 'main balance USDT');
  const pending = decimalField(row, 'pending_deposit_amount', 'main balance USDT');
  if (pending.units > balance.units) {
    throw unreadable(
      `pending_deposit_amount ${pending.text} is larger than main_balance ${balance.text} (USDT)`,
    );
  }
  return { balance, pending };
}

/** Whether two main-balance reads agree on USDT. */
export function sameMain(first, second) {
  return first.balance.text === second.balance.text && first.pending.text === second.pending.text;
}

/**
 * The withdrawable USDT from the three reads: `{free, cap, units, facts}` where `free` is
 * min(M − P, assets.USDT) (above it a withdrawal is short), `cap` the proven account-limit bound,
 * and `units` = min(free, cap).
 */
export function withdrawableUsdt(main, response) {
  if (!response || typeof response !== 'object' || Array.isArray(response)) {
    throw unreadable('the withdrawable-balance answer is not an object');
  }
  const figures = Object.fromEntries(
    STABLE.map((field) => [field, decimalField(response, field, 'withdrawable')]),
  );
  const {
    totalBalanceStable: total,
    lockedBalanceStable: locked,
    availableBalanceStable: available,
  } = figures;
  if (available.units > total.units || locked.units > total.units) {
    throw unreadable(
      `availableBalanceStable ${available.text} or lockedBalanceStable ${locked.text} is above ` +
        `totalBalanceStable ${total.text}`,
    );
  }
  const assets = response.assets;
  if (!assets || typeof assets !== 'object' || Array.isArray(assets)) {
    throw unreadable('withdrawable assets is not the per-currency object WhiteBIT documents');
  }
  // "Currencies with neither a balance nor a hold are omitted": an absent USDT has none free.
  const currency = Object.hasOwn(assets, 'USDT')
    ? decimalField(assets, 'USDT', 'withdrawable assets')
    : { text: '0 (absent)', units: 0n };
  const slack = ulpOf(total.text) + ulpOf(locked.text) + ulpOf(available.text);
  if (locked.units + available.units > total.units + slack) {
    throw unreadable(
      `lockedBalanceStable ${locked.text} plus availableBalanceStable ${available.text} is above ` +
        `totalBalanceStable ${total.text}: the held and the free value are parts of the total`,
    );
  }
  const M = main.balance.units;
  if (total.units === 0n && (M > 0n || currency.units > 0n)) {
    throw unreadable(
      `totalBalanceStable is ${total.text} while the main balance holds ${main.balance.text} USDT and ` +
        `assets.USDT is ${currency.text}: a positive USDT amount has a positive value, so the figures contradict each other`,
    );
  }
  const mainFree = M - main.pending.units;
  const free = currency.units < mainFree ? currency.units : mainFree;
  let cap;
  let capBasis;
  if (M === 0n) {
    cap = 0n;
    capBasis = 'no USDT on the main balance';
  } else {
    const low = available.units > ulpOf(available.text) ? available.units - ulpOf(available.text) : 0n;
    const high = total.units + ulpOf(total.text);
    cap = (low * M) / high;
    capBasis =
      `(availableBalanceStable ${available.text} − ${formatDecimal(ulpOf(available.text))}) × main_balance ` +
      `${main.balance.text} / (totalBalanceStable ${total.text} + ${formatDecimal(ulpOf(total.text))}), rounded down`;
  }
  const units = free < cap ? free : cap;
  return {
    free,
    cap,
    units,
    facts: {
      source: `WhiteBIT POST /api/v4/main-account/balance (read before and after) and POST /api/v4/main-account/withdrawable-balance (${DOC})`,
      mainBalance: main.balance.text,
      pendingDeposit: main.pending.text,
      assetsUsdt: currency.text,
      totalBalanceStable: total.text,
      lockedBalanceStable: locked.text,
      availableBalanceStable: available.text,
      freeUsdt: formatDecimal(free),
      accountCapUsdt: formatDecimal(cap),
      accountCapBasis: capBasis,
      withdrawableUsdt: formatDecimal(units),
    },
  };
}

/** The hold for an amount above the proven account-limit bound (it may still be withdrawable). */
export function capUnproven(amountUnits, bound) {
  return hold(
    'WITHDRAWABLE_ACCOUNT_CAP_UNPROVEN',
    `WhiteBIT limits a withdrawal by the free value of the whole account (availableBalanceStable ` +
      `${bound.facts.availableBalanceStable}, a stable-coin equivalent, with lockedBalanceStable ` +
      `${bound.facts.lockedBalanceStable} held back) as well as by the free USDT (${bound.facts.freeUsdt}). ` +
      `fundkit proves at most ${bound.facts.accountCapUsdt} USDT against the account limit without a rate ` +
      `(${bound.facts.accountCapBasis}); ${formatDecimal(amountUnits)} USDT is above it, so it is not planned. ` +
      'A smaller amount, or the same amount once the held deposits are confirmed, can be planned.',
  );
}
