// Operator evidence: facts that no venue API shows, kept by the operator in a local file that the
// native tools only read (references/recipients.md#operator-evidence).
//
// The file is `<config dir>/evidence/<venue>.json` (`~/.config/fundkit/evidence/whitebit.json`). The
// operator writes it with an editor, outside the chat; no fundkit tool takes these facts as
// arguments or writes the file, and the agent never does either. Every fact carries where the
// operator read it (`source`) and when (`checkedAt`, `pinnedAt`, `readAt`), and each kind has a
// maximum age: an older fact is not evidence. A route that relies on a fact is never "native": the
// plan or address says `conditional` and lists each fact with its provenance.
//
// The file must be a regular file (no symlink) owned by this user with no group or other access
// (`chmod 600`), in a directory owned by this user that only it can write. Anything else is not
// evidence: the route holds.
//
// Which venue uses which section:
// - `entity` (WhiteBIT, both directions): the account's entity and jurisdiction. WhiteBIT's
//   compliance page says EEA accounts cannot deposit or withdraw USDT, and EEA and Turkey deposits
//   can be frozen for the travel rule; so `WhiteBIT.com` with a jurisdiction outside both.
// - `contracts` (WhiteBIT): the USDT contract per network and direction, as the explorer linked from
//   the network's chain icon on WhiteBIT's Wallet page shows it (WhiteBIT help article
//   16546110583965). It must be the reference contract fundkit pins for that network, which the
//   counterparty venue's own API also has to publish on every route (each adapter checks that).
// - `key` (WhiteBIT, Gate as source): the key's withdrawal right as the venue's API key page shows it
//   (neither venue has a key-permission read in ccxt 4.5.85); WhiteBIT also its withdrawal address
//   allowlist and withdrawal limit.
// - `withdrawable` (WhiteBIT as source): the response of WhiteBIT's POST
//   /api/v4/main-account/withdrawable-balance (not in ccxt 4.5.85) or the same figures in the UI:
//   the USDT amount, the held (pending) deposit part of the main balance, and the account-wide
//   stable-coin cap with its unit exactly as stated.

import crypto from 'node:crypto';
import fs from 'node:fs';
import path from 'node:path';
import { configDir } from '../paths.mjs';
import { parseDecimal } from './decimal.mjs';
import { hold } from './hold.mjs';
import { sameContract } from './networks.mjs';

const MINUTE = 60_000;
const DAY = 24 * 60 * MINUTE;

/** Maximum age per kind of fact. A fact older than this is not evidence. */
export const MAX_AGE_MS = Object.freeze({
  entity: 90 * DAY,
  contract: 90 * DAY,
  key: 30 * DAY,
  withdrawable: 30 * MINUTE,
});

const MAX_AGE_TEXT = { entity: '90 days', contract: '90 days', key: '30 days', withdrawable: '30 minutes' };

// A timestamp this far ahead of the clock is a typo or a wrong clock, not a reading.
const CLOCK_SKEW_MS = 5 * MINUTE;
const MAX_FILE_BYTES = 64 * 1024;

/** EU member states plus Iceland, Liechtenstein and Norway. */
export const EEA = Object.freeze(
  new Set([
    'AT',
    'BE',
    'BG',
    'HR',
    'CY',
    'CZ',
    'DK',
    'EE',
    'FI',
    'FR',
    'DE',
    'GR',
    'HU',
    'IE',
    'IT',
    'LV',
    'LT',
    'LU',
    'MT',
    'NL',
    'PL',
    'PT',
    'RO',
    'SK',
    'SI',
    'ES',
    'SE',
    'IS',
    'LI',
    'NO',
  ]),
);

export const BASIS = 'operator evidence, not an API field';

export function evidencePath(venue) {
  return path.join(configDir(), 'evidence', `${venue}.json`);
}

function unsafe(file, why) {
  return hold(
    'OPERATOR_EVIDENCE_UNSAFE',
    `${file} is not used as operator evidence: ${why}. It must be a regular file owned by this user ` +
      'with mode 600, in a directory only this user can write.',
  );
}

function invalid(venue, why) {
  return hold('OPERATOR_EVIDENCE_INVALID', `the ${venue} operator evidence is invalid: ${why}`);
}

/** Read and parse the venue's evidence file, or throw a hold. Never follows a symlink. */
export function readEvidenceFile(venue) {
  const file = evidencePath(venue);
  const dir = path.dirname(file);
  let dirStat;
  let stat;
  try {
    dirStat = fs.lstatSync(dir);
    stat = fs.lstatSync(file);
  } catch (error) {
    if (error.code === 'ENOENT') {
      throw hold(
        'OPERATOR_EVIDENCE_MISSING',
        `there is no operator evidence for ${venue} (${file}); the operator writes it once, outside the chat ` +
          '(references/recipients.md#operator-evidence)',
      );
    }
    throw unsafe(file, `it cannot be read (${error.code})`);
  }
  const uid = typeof process.getuid === 'function' ? process.getuid() : null;
  if (!dirStat.isDirectory()) throw unsafe(file, 'its directory is not a directory');
  if (uid !== null && dirStat.uid !== uid) throw unsafe(file, 'its directory belongs to another user');
  if ((dirStat.mode & 0o022) !== 0) throw unsafe(file, 'its directory is writable by others');
  if (!stat.isFile()) throw unsafe(file, 'it is not a regular file');
  if (uid !== null && stat.uid !== uid) throw unsafe(file, 'it belongs to another user');
  if ((stat.mode & 0o077) !== 0) throw unsafe(file, 'group or others can access it');
  if (stat.size > MAX_FILE_BYTES) throw unsafe(file, 'it is larger than 64 KiB');
  let data;
  try {
    data = JSON.parse(
      fs.readFileSync(file, { encoding: 'utf8', flag: fs.constants.O_RDONLY | fs.constants.O_NOFOLLOW }),
    );
  } catch (error) {
    throw invalid(venue, `${file} is not JSON (${error.code ?? error.message})`);
  }
  if (!data || typeof data !== 'object' || Array.isArray(data)) throw invalid(venue, 'it is not an object');
  if (data.version !== 1) throw invalid(venue, 'version must be 1');
  if (data.venue !== venue) throw invalid(venue, `venue must be "${venue}"`);
  return data;
}

function text(value) {
  return typeof value === 'string' && value.trim().length > 0;
}

/** The time of a fact, checked against its maximum age. */
function factTime(venue, kind, what, value, now) {
  if (!text(value) || !/^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}(:\d{2}(\.\d+)?)?Z$/.test(value)) {
    throw invalid(venue, `${what} needs a UTC timestamp like 2026-11-28T09:30:00Z`);
  }
  const at = Date.parse(value);
  if (!Number.isFinite(at)) throw invalid(venue, `${what} is not a valid time`);
  if (at > now + CLOCK_SKEW_MS) throw invalid(venue, `${what} (${value}) is in the future`);
  if (now - at > MAX_AGE_MS[kind]) {
    throw hold(
      'OPERATOR_EVIDENCE_STALE',
      `the ${venue} ${what} is from ${value}, older than ${MAX_AGE_TEXT[kind]}; the operator reads it again ` +
        'and updates the evidence file',
    );
  }
  return value;
}

function sourceOf(venue, what, value) {
  if (!text(value)) throw invalid(venue, `${what} needs a source (where the operator read it)`);
  return value.trim();
}

/** A stable digest of one section, bound into a plan and compared again before the withdrawal. */
export function digestOf(value) {
  const canonical = (item) => {
    if (Array.isArray(item)) return item.map(canonical);
    if (item && typeof item === 'object') {
      return Object.fromEntries(
        Object.keys(item)
          .sort()
          .map((key) => [key, canonical(item[key])]),
      );
    }
    return item;
  };
  return crypto
    .createHash('sha256')
    .update(JSON.stringify(canonical(value)))
    .digest('hex');
}

/** One fact as a plan or an address answer lists it. */
function condition(venue, fact, value, source, at, kind, digest) {
  return { venue, fact, value, source, at, kind, maxAge: MAX_AGE_TEXT[kind], basis: BASIS, digest };
}

/**
 * The entity line: `WhiteBIT.com` and an ISO 3166-1 alpha-2 jurisdiction outside the EEA and Turkey,
 * for either direction. Returns the condition, or throws a hold.
 */
export function entityCondition(data, { venue, label, platform, excluded, direction, now }) {
  const entity = data.entity;
  if (!entity || typeof entity !== 'object') {
    throw hold(
      'ENTITY_UNKNOWN',
      `the ${label} operator evidence names no entity; USDT on ${label} depends on the account's entity`,
    );
  }
  const at = factTime(venue, 'entity', 'entity line', entity.checkedAt, now);
  const source = sourceOf(venue, 'the entity line', entity.source);
  if (entity.name !== platform) {
    throw hold(
      'ENTITY_NOT_SUPPORTED',
      `the ${label} account's entity is ${JSON.stringify(entity.name ?? null)}, not ${platform}`,
    );
  }
  const jurisdiction = entity.jurisdiction;
  if (typeof jurisdiction !== 'string' || !/^[A-Z]{2}$/.test(jurisdiction)) {
    throw hold('ENTITY_UNKNOWN', `the ${label} entity line has no ISO 3166-1 alpha-2 jurisdiction`);
  }
  if (excluded.has(jurisdiction)) {
    throw hold(
      'ENTITY_RESTRICTED',
      `${label} restricts USDT for accounts in ${jurisdiction} (${direction}): its compliance page says EEA ` +
        'accounts cannot deposit or withdraw USDT, and EEA and Turkey deposits can be frozen for the travel rule',
    );
  }
  return condition(
    venue,
    'entity',
    `${platform}, jurisdiction ${jurisdiction}`,
    source,
    at,
    'entity',
    digestOf(entity),
  );
}

/** The pinned contract for one network and direction; it must be the reference contract. */
export function contractCondition(data, { venue, label, network, direction, now }) {
  const rows = Array.isArray(data.contracts)
    ? data.contracts.filter((row) => row?.network === network.code && row?.direction === direction)
    : [];
  if (rows.length === 0) {
    throw hold(
      'CONTRACT_NOT_PINNED',
      `no ${label} USDT contract for ${network.label} (${direction}) is pinned in the operator evidence. ` +
        `${label}'s APIs publish none; the operator reads it from the explorer linked on ${label}'s Wallet page ` +
        '(the network chain icon) and pins it',
    );
  }
  if (rows.length > 1) {
    throw invalid(
      venue,
      `${rows.length} contract pins for ${network.label} (${direction}); exactly one is required`,
    );
  }
  const row = rows[0];
  const at = factTime(venue, 'contract', `${network.label} ${direction} contract pin`, row.pinnedAt, now);
  const source = sourceOf(venue, `the ${network.label} contract pin`, row.source);
  if (!sameContract(network, row.contract)) {
    throw hold(
      'CONTRACT_MISMATCH',
      `the ${label} ${network.label} contract pinned by the operator (${JSON.stringify(row.contract ?? null)}) is ` +
        `not the USDT ${network.label} contract ${network.contract}`,
    );
  }
  let explorer;
  try {
    explorer = new URL(row.explorer);
  } catch {
    throw invalid(venue, `the ${network.label} contract pin needs the explorer URL it was read from`);
  }
  const shown = decodeURIComponent(explorer.pathname + explorer.search + explorer.hash);
  const contains = network.evm
    ? shown.toLowerCase().includes(network.contract.toLowerCase())
    : shown.includes(network.contract);
  if (explorer.protocol !== 'https:' || !contains) {
    throw invalid(venue, `the ${network.label} explorer URL is not an https page of that contract`);
  }
  return condition(
    venue,
    `contract ${network.code} ${direction}`,
    network.contract,
    `${source}; explorer ${explorer.origin}`,
    at,
    'contract',
    digestOf(row),
  );
}

/**
 * The key's withdrawal right from the evidence: 'granted' (withdraw: true and fresh), 'denied'
 * (withdraw: false) or 'unknown' (anything else), with the reason and the condition.
 */
export function keyRight(data, { venue, label, now }) {
  const key = data?.key;
  if (!key || typeof key !== 'object') {
    return { right: 'unknown', reason: `the ${label} operator evidence has no key line` };
  }
  try {
    const at = factTime(venue, 'key', 'key line', key.checkedAt, now);
    const source = sourceOf(venue, 'the key line', key.source);
    if (key.withdraw === false) {
      return { right: 'denied', reason: `the ${label} key line says withdraw: false` };
    }
    if (key.withdraw !== true) {
      return { right: 'unknown', reason: `the ${label} key line has no withdraw: true or false` };
    }
    return {
      right: 'granted',
      condition: condition(venue, 'key withdrawal right', 'withdraw: true', source, at, 'key', digestOf(key)),
    };
  } catch (error) {
    return { right: 'unknown', reason: error.message };
  }
}

/** The evidence for a venue's key right; a missing or unusable file is "unknown", never "granted". */
export function keyRightFromFile(venue, label, now = Date.now()) {
  try {
    return keyRight(readEvidenceFile(venue), { venue, label, now });
  } catch (error) {
    return { right: 'unknown', reason: error.message };
  }
}

/**
 * The address allowlist and the withdrawal limit on the key line (WhiteBIT as source), for one
 * recipient and amount. Returns the conditions, or throws a hold.
 */
export function allowlistAndLimit(data, { venue, label, recipient, network, amountUnits, now }) {
  const key = data.key ?? {};
  factTime(venue, 'key', 'key line', key.checkedAt, now);
  const source = sourceOf(venue, 'the key line', key.source);
  const allowlist = key.addressAllowlist;
  const conditions = [];
  if (!allowlist || typeof allowlist.enabled !== 'boolean') {
    throw hold(
      'ALLOWLIST_UNKNOWN',
      `the ${label} key line does not say whether the withdrawal address allowlist is on (addressAllowlist.enabled)`,
    );
  }
  if (allowlist.enabled) {
    const entries = Array.isArray(allowlist.entries) ? allowlist.entries : [];
    const listed = entries.some(
      (entry) =>
        entry?.network === network.code &&
        entry?.address === recipient.address &&
        (entry?.memo ?? null) === (recipient.memo ?? null),
    );
    if (!listed) {
      throw hold(
        'RECIPIENT_NOT_ALLOWLISTED',
        `${label}'s withdrawal allowlist is on, and the operator evidence does not list ${recipient.address}` +
          `${recipient.memo ? ` with memo ${recipient.memo}` : ''} on ${network.label}; ${label} would refuse it`,
      );
    }
    conditions.push(
      condition(
        venue,
        'allowlist entry',
        `${network.code} ${recipient.address}`,
        source,
        key.checkedAt,
        'key',
        digestOf(allowlist),
      ),
    );
  } else {
    conditions.push(condition(venue, 'allowlist', 'off', source, key.checkedAt, 'key', digestOf(allowlist)));
  }
  const limit = key.withdrawLimit;
  if (limit && limit.none === true && Object.keys(limit).length === 1) {
    conditions.push(
      condition(venue, 'withdrawal limit', 'none', source, key.checkedAt, 'key', digestOf(limit)),
    );
    return conditions;
  }
  const remaining = parseDecimal(limit?.remaining);
  if (!limit || remaining === null) {
    throw hold(
      'WITHDRAW_LIMIT_UNKNOWN',
      `the ${label} key line has no exact withdrawLimit (remaining with its unit, or none: true)`,
    );
  }
  if (limit.unit !== 'USDT') {
    throw hold(
      'WITHDRAW_LIMIT_UNIT',
      `the ${label} withdrawal limit is in ${JSON.stringify(limit.unit ?? null)}, not USDT; fundkit does not ` +
        'convert it',
    );
  }
  if (amountUnits > remaining) {
    throw hold('ABOVE_WITHDRAW_LIMIT', `the ${label} withdrawal limit left is ${limit.remaining} USDT`);
  }
  conditions.push(
    condition(
      venue,
      'withdrawal limit',
      `${limit.remaining} USDT remaining`,
      source,
      key.checkedAt,
      'key',
      digestOf(limit),
    ),
  );
  return conditions;
}

/**
 * The withdrawable USDT from the evidence, bounded by the native main balance minus the held part:
 * min(withdrawable USDT, main − pending, the stable-coin cap when its unit is USDT). Returns
 * `{ units, condition }`, or throws a hold.
 */
export function withdrawable(data, { venue, label, mainUnits, now }) {
  const section = data.withdrawable;
  if (!section || typeof section !== 'object') {
    throw hold(
      'WITHDRAWABLE_NOT_VISIBLE',
      `${label}'s withdrawable amount is not in any ccxt 4.5.85 read (main_balance includes held deposits); ` +
        'the operator evidence has no fresh withdrawable line',
    );
  }
  const at = factTime(venue, 'withdrawable', 'withdrawable line', section.readAt, now);
  const source = sourceOf(venue, 'the withdrawable line', section.source);
  const usdt = parseDecimal(section.USDT);
  const pending = parseDecimal(section.pendingDeposit);
  if (usdt === null || pending === null) {
    throw invalid(venue, 'the withdrawable line needs exact USDT and pendingDeposit amounts');
  }
  const cap = section.availableBalanceStable;
  const capUnits = parseDecimal(cap?.value);
  if (!cap || capUnits === null || !text(cap.unit)) {
    throw invalid(venue, 'the withdrawable line needs availableBalanceStable with its exact value and unit');
  }
  if (cap.unit !== 'USDT') {
    throw hold(
      'WITHDRAWABLE_CAP_UNIT',
      `${label}'s account-wide withdrawable cap is stated in ${JSON.stringify(cap.unit)}, not USDT; fundkit does ` +
        'not take a stable-coin equivalent as USDT',
    );
  }
  if (mainUnits === null) {
    throw hold('SOURCE_BALANCE_UNREADABLE', `the ${label} main balance could not be read`);
  }
  if (pending > mainUnits) {
    throw hold('READS_DISAGREE', `the ${label} held deposit amount is larger than the main balance read now`);
  }
  const free = mainUnits - pending;
  if (usdt > free) {
    throw hold(
      'READS_DISAGREE',
      `the ${label} withdrawable USDT in the operator evidence is more than the main balance minus held deposits read now`,
    );
  }
  const units = [usdt, free, capUnits].reduce((low, value) => (value < low ? value : low));
  return {
    units,
    condition: condition(
      venue,
      'withdrawable',
      `USDT ${section.USDT}, pending deposit ${section.pendingDeposit}, availableBalanceStable ${cap.value} ${cap.unit}`,
      source,
      at,
      'withdrawable',
      digestOf(section),
    ),
  };
}

/**
 * Before a withdrawal: every condition the plan relied on must still be in the evidence file with the
 * same digest and inside its maximum age. Returns null, or the reason nothing is sent.
 */
export function recheckConditions(conditions, now = Date.now()) {
  const byVenue = new Map();
  for (const item of conditions ?? []) {
    if (!byVenue.has(item.venue)) byVenue.set(item.venue, []);
    byVenue.get(item.venue).push(item);
  }
  for (const [venue, items] of byVenue) {
    let data;
    try {
      data = readEvidenceFile(venue);
    } catch (error) {
      return { reason: error.code, detail: error.message };
    }
    const sections = [
      data.entity,
      data.key,
      data.key?.addressAllowlist,
      data.key?.withdrawLimit,
      data.withdrawable,
      ...(Array.isArray(data.contracts) ? data.contracts : []),
    ].filter((section) => section && typeof section === 'object');
    const digests = new Set(sections.map(digestOf));
    for (const item of items) {
      if (!digests.has(item.digest)) {
        return {
          reason: 'OPERATOR_EVIDENCE_CHANGED',
          detail: `the ${venue} operator evidence for ${item.fact} changed after the plan was prepared; prepare again`,
        };
      }
      const kind = MAX_AGE_MS[item.kind] ? item.kind : 'withdrawable';
      if (now - Date.parse(item.at) > MAX_AGE_MS[kind]) {
        return {
          reason: 'OPERATOR_EVIDENCE_STALE',
          detail: `the ${venue} ${item.fact} evidence from ${item.at} is now older than ${MAX_AGE_TEXT[kind]}`,
        };
      }
    }
  }
  return null;
}
