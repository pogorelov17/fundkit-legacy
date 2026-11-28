// Operator evidence: facts that no venue API shows, kept by the operator in a local file that the
// native tools only read (references/recipients.md#operator-evidence).
//
// The file is `<config dir>/evidence/<venue>.json` (`~/.config/fundkit/evidence/whitebit.json`),
// format version 2. The operator writes it with an editor, outside the chat; no fundkit tool takes
// these facts as arguments or writes the file, and the agent never does either. Every fact carries
// where the operator read it (`source`) and when (`checkedAt`, `pinnedAt`, `readAt`), and each kind
// has a maximum age: an older fact is not evidence. A route that relies on a fact is never "native":
// the plan or address says `conditional` and lists each fact with its provenance.
//
// Binding. The file holds one record per account in `accounts[]`, each with a `binding`: the
// non-secret fingerprint of the API key it is about (`keyFingerprint`, printed by `fundkit evidence
// fingerprint <venue>` from the key the session actually holds), the roles it may serve (`source`,
// `deposit-only`) and the account (`platform`; on Gate also `id`, the user ID that Gate's key check
// shows, which the session compares itself). The session daemon, which holds the keys, picks the one
// record bound to the connected key and role; another key (a rotated key, or another account's) or
// another account ID matches nothing and holds. A version 1 file (bound to no key) holds.
//
// Import. A file is evidence only in a session the operator imported that exact file into, from a
// terminal (`fundkit evidence import <venue>`, which shows its digest and asks for its code); the
// session never imports for a host broker. A file changed after its import is not used until it is
// imported again.
//
// The file must be a regular file (no symlink) owned by this user with no group or other access
// (`chmod 600`), in a directory owned by this user that only it can write. Anything else is not
// evidence: the route holds.
//
// Which venue uses which section of a record:
// - `entity` (WhiteBIT, both directions): the account's entity and jurisdiction. WhiteBIT's
//   compliance page says EEA accounts cannot deposit or withdraw USDT, and EEA and Turkey deposits
//   can be frozen for the travel rule; so `WhiteBIT.com` with a jurisdiction outside both.
// - `contracts` (WhiteBIT): the USDT contract per network and direction, as the explorer linked from
//   the network's chain icon on WhiteBIT's balances page shows it (WhiteBIT help articles
//   16546110583965 and 14857492129821). It must be the reference contract fundkit pins for that
//   network, which the counterparty venue's own API also has to publish on every route.
// - `key` (WhiteBIT, Gate as source): the key's withdrawal right as the venue's API key page shows it
//   (neither venue has a key-permission read in ccxt 4.5.85); WhiteBIT also its withdrawal address
//   allowlist and withdrawal limit.
// - `withdrawable` (WhiteBIT as source): WhiteBIT's response of POST
//   /api/v4/main-account/withdrawable-balance (not in ccxt 4.5.85), unchanged, in `response`.
//   `availableBalanceStable` is a stable-coin equivalent of the whole account, never USDT; only when
//   nothing is held back (`lockedBalanceStable` 0 and `availableBalanceStable` equal to
//   `totalBalanceStable`) does the per-currency `assets.USDT` decide alone.

import crypto from 'node:crypto';
import fs from 'node:fs';
import path from 'node:path';
import { ROLE_NAMES } from '../exchanges.mjs';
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

const LABELS = Object.freeze({ whitebit: 'WhiteBIT', gate: 'Gate' });
const labelOf = (venue) => LABELS[venue] ?? venue;

/** The `binding.account.platform` a record must name, where the venue has one entity fundkit supports. */
const PLATFORMS = Object.freeze({ whitebit: 'WhiteBIT.com' });

/**
 * Venues whose key check shows the account's own ID: the session daemon keeps it from that answer (in
 * memory, never logged) and compares it with `binding.account.id`. WhiteBIT has no account read in
 * ccxt 4.5.85, so its account is only what the operator states.
 */
export const VERIFIED_IDENTITY = Object.freeze({ gate: { field: 'user_id', label: 'Gate user ID (UID)' } });

export const FINGERPRINT_PATTERN = /^fk1:[0-9a-f]{32}$/;

/**
 * The non-secret fingerprint of one API key: 128 bits of a domain-separated SHA-256 of the exchange
 * and the API key (never the secret or the passphrase). The same key always gives the same
 * fingerprint; a rotated key or another account's key gives another one.
 */
export function keyFingerprint(exchange, apiKey) {
  const digest = crypto
    .createHash('sha256')
    .update(`fundkit key fingerprint v1\n${exchange}\n${apiKey}`)
    .digest('hex');
  return `fk1:${digest.slice(0, 32)}`;
}

/** The operator's steps to bind a file to the key the session holds and import it. */
export function bindingSteps(venue) {
  return (
    `run fundkit evidence fingerprint ${venue} while the session holds the key, keep each account's facts ` +
    'in its own record of accounts[] in a version 2 file with binding.keyFingerprint, binding.roles and ' +
    'binding.account (references/recipients.md#operator-evidence), then run fundkit evidence import ' +
    `${venue} in a terminal`
  );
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

/**
 * Read the venue's evidence file and check its envelope: `{data, digest, file}`, where `digest` is the
 * SHA-256 of the exact bytes (what an import trusts). Throws a hold. Never follows a symlink.
 */
export function readEvidence(venue) {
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
  let raw;
  let data;
  try {
    raw = fs.readFileSync(file, { flag: fs.constants.O_RDONLY | fs.constants.O_NOFOLLOW });
    data = JSON.parse(raw.toString('utf8'));
  } catch (error) {
    throw invalid(venue, `${file} is not JSON (${error.code ?? error.message})`);
  }
  checkEnvelope(venue, data, file);
  return { data, digest: crypto.createHash('sha256').update(raw).digest('hex'), file };
}

/** The parsed file (envelope checked), or a hold. */
export function readEvidenceFile(venue) {
  return readEvidence(venue).data;
}

function checkEnvelope(venue, data, file) {
  if (!data || typeof data !== 'object' || Array.isArray(data)) throw invalid(venue, 'it is not an object');
  if (data.version === 1) {
    throw hold(
      'OPERATOR_EVIDENCE_UNBOUND',
      `${file} is format version 1: its facts are bound to no API key, so the key of any ${labelOf(venue)} ` +
        `account could use them. It is not used. To migrate to version 2: ${bindingSteps(venue)}.`,
    );
  }
  if (data.version !== 2) throw invalid(venue, 'version must be 2');
  if (data.venue !== venue) throw invalid(venue, `venue must be "${venue}"`);
  const { accounts } = data;
  if (!Array.isArray(accounts) || accounts.length === 0 || accounts.length > 16) {
    throw invalid(venue, 'accounts must list 1 to 16 account records, each with its binding');
  }
  const seen = new Set();
  accounts.forEach((record, index) => {
    const where = `accounts[${index}].binding`;
    const binding = record?.binding;
    if (!binding || typeof binding !== 'object' || Array.isArray(binding)) {
      throw invalid(venue, `${where} is missing: ${bindingSteps(venue)}`);
    }
    if (typeof binding.keyFingerprint !== 'string' || !FINGERPRINT_PATTERN.test(binding.keyFingerprint)) {
      throw invalid(
        venue,
        `${where}.keyFingerprint must be the fk1:… value of fundkit evidence fingerprint ${venue}`,
      );
    }
    if (seen.has(binding.keyFingerprint)) {
      throw invalid(venue, `two records are bound to ${binding.keyFingerprint}; one record per key`);
    }
    seen.add(binding.keyFingerprint);
    const roles = binding.roles;
    if (
      !Array.isArray(roles) ||
      roles.length === 0 ||
      new Set(roles).size !== roles.length ||
      !roles.every((role) => ROLE_NAMES.includes(role))
    ) {
      throw invalid(venue, `${where}.roles must list the roles it serves: source and/or deposit-only`);
    }
    const account = binding.account;
    if (!account || typeof account !== 'object' || !text(account.platform)) {
      throw invalid(venue, `${where}.account needs the platform (entity) of the account`);
    }
    const identity = VERIFIED_IDENTITY[venue];
    if (identity && (!text(account.id) || account.id.length > 64)) {
      throw invalid(
        venue,
        `${where}.account.id must be the ${identity.label} of the account, as a string; the session compares ` +
          "it with the key check's answer",
      );
    }
  });
}

/**
 * The one record bound to this key and role (the session daemon calls this with the fingerprint of
 * the credentials it holds, and the account ID the key check showed). Returns `{record, identity}`,
 * or throws a hold.
 */
export function selectRecord(data, { venue, fingerprint, role, accountId }) {
  const label = labelOf(venue);
  const record = data.accounts.find((item) => item.binding.keyFingerprint === fingerprint);
  if (!record) {
    const bound = data.accounts.map((item) => item.binding.keyFingerprint).join(', ');
    throw hold(
      'OPERATOR_EVIDENCE_BINDING_MISMATCH',
      `the ${label} operator evidence is bound to ${bound}, and the ${label} key this connection uses is ` +
        `${fingerprint ?? 'unknown'}: another key (rotated, or another account's). None of that evidence is ` +
        `used for it. If this is the right account's key, the operator reads its facts again for this key, ` +
        `adds or updates its record with binding.keyFingerprint ${fingerprint}, then runs fundkit evidence ` +
        `import ${venue} in a terminal.`,
    );
  }
  const { binding } = record;
  if (!binding.roles.includes(role)) {
    throw hold(
      'OPERATOR_EVIDENCE_SCOPE',
      `the ${label} record bound to ${fingerprint} serves ${binding.roles.join(', ')}, not ${role} ` +
        `(${role === 'source' ? 'withdrawals from' : 'deposits to'} ${label}); nothing of it is used here`,
    );
  }
  const platform = PLATFORMS[venue];
  if (platform && binding.account.platform !== platform) {
    throw hold(
      'OPERATOR_EVIDENCE_SCOPE',
      `the ${label} record bound to ${fingerprint} is for ${JSON.stringify(binding.account.platform)}, not ${platform}`,
    );
  }
  const identity = VERIFIED_IDENTITY[venue];
  if (identity) {
    if (accountId === null || accountId === undefined) {
      throw hold(
        'OPERATOR_EVIDENCE_SCOPE',
        `the ${label} key check has not shown this key's ${identity.label}, so the record cannot be matched to the account`,
      );
    }
    if (String(accountId) !== binding.account.id) {
      throw hold(
        'OPERATOR_EVIDENCE_SCOPE',
        `the ${label} key check shows another ${identity.label} than binding.account.id of the record bound to ` +
          `${fingerprint}: the key belongs to another account than the record describes. Nothing of it is used.`,
      );
    }
  }
  return { record, identity: identity ? 'verified' : 'operator-stated' };
}

/** The conditions of one evidence answer, each marked with the key it is bound to and how. */
export function bindConditions(evidence, conditions) {
  return conditions.map((item) => ({
    ...item,
    boundTo: evidence.fingerprint,
    identity: evidence.identity,
    importedAt: evidence.importedAt,
  }));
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

const WITHDRAWABLE_DOC = 'docs.whitebit.com/api-reference/account-wallet/withdrawable-balance';
const STABLE_FIELDS = ['totalBalanceStable', 'lockedBalanceStable', 'availableBalanceStable'];

/**
 * The withdrawable USDT from WhiteBIT's response of POST /api/v4/main-account/withdrawable-balance,
 * kept unchanged in the record's `withdrawable.response` with its source and time.
 *
 * WhiteBIT documents two limits at once: `assets.USDT` (the free USDT, in USDT) and
 * `availableBalanceStable` (the free value of the whole account, in a stable-coin equivalent);
 * "Whichever is smaller decides". fundkit never takes the stable-coin equivalent as USDT. So the line
 * qualifies only when nothing is held back: `lockedBalanceStable` 0 and `availableBalanceStable`
 * equal to `totalBalanceStable` (the value of the whole main and trade balance, which contains the
 * USDT), where the account-wide limit cannot be the smaller one. Then the amount is
 * min(assets.USDT, the main balance read now); a currency absent from `assets` has none free.
 * Anything else holds `WITHDRAWABLE_ACCOUNT_CAP_UNRESOLVED`. Returns `{ units, condition }`.
 */
export function withdrawable(data, { venue, label, mainUnits, now }) {
  const section = data.withdrawable;
  if (!section || typeof section !== 'object') {
    throw hold(
      'WITHDRAWABLE_NOT_VISIBLE',
      `${label}'s withdrawable amount is not in any ccxt 4.5.85 read (main_balance includes held deposits), ` +
        `and the operator evidence has no withdrawable line (WhiteBIT's ${WITHDRAWABLE_DOC} response)`,
    );
  }
  const legacy = ['USDT', 'pendingDeposit'].some((field) => Object.hasOwn(section, field));
  const response = section.response;
  if (legacy || !response || typeof response !== 'object' || Array.isArray(response)) {
    throw invalid(
      venue,
      legacy
        ? 'the withdrawable line has fields WhiteBIT does not document (USDT, pendingDeposit, a cap with a unit); ' +
            `put WhiteBIT's response of POST /api/v4/main-account/withdrawable-balance in withdrawable.response, unchanged`
        : `withdrawable.response must be WhiteBIT's response of POST /api/v4/main-account/withdrawable-balance, unchanged`,
    );
  }
  const at = factTime(venue, 'withdrawable', 'withdrawable line', section.readAt, now);
  const source = sourceOf(venue, 'the withdrawable line', section.source);
  const figures = {};
  for (const field of STABLE_FIELDS) {
    const value = response[field];
    figures[field] = typeof value === 'string' ? parseDecimal(value) : null;
    if (figures[field] === null) {
      throw invalid(
        venue,
        `withdrawable.response.${field} must be a nonnegative decimal string, as WhiteBIT documents it`,
      );
    }
  }
  const assets = response.assets;
  if (!assets || typeof assets !== 'object' || Array.isArray(assets)) {
    throw invalid(venue, 'withdrawable.response.assets must be the per-currency object WhiteBIT documents');
  }
  const usdtText = Object.hasOwn(assets, 'USDT') ? assets.USDT : '0';
  const usdt = typeof usdtText === 'string' ? parseDecimal(usdtText) : null;
  if (usdt === null) throw invalid(venue, 'withdrawable.response.assets.USDT must be a decimal string');
  const { totalBalanceStable: total, lockedBalanceStable: locked, availableBalanceStable: free } = figures;
  if (locked !== 0n || free !== total) {
    throw hold(
      'WITHDRAWABLE_ACCOUNT_CAP_UNRESOLVED',
      `${label} limits a withdrawal by two figures at once, and the smaller decides (${WITHDRAWABLE_DOC}): ` +
        `assets.USDT ${usdtText} USDT, and availableBalanceStable ${response.availableBalanceStable}, the free ` +
        'value of the whole account in a stable-coin equivalent. With lockedBalanceStable ' +
        `${response.lockedBalanceStable} held back (totalBalanceStable ${response.totalBalanceStable}), that ` +
        'account-wide figure may be the smaller one, and fundkit does not take a stable-coin equivalent as ' +
        'USDT, so no withdrawable USDT amount is shown',
    );
  }
  if (mainUnits === null) {
    throw hold('SOURCE_BALANCE_UNREADABLE', `the ${label} main balance could not be read`);
  }
  const units = usdt < mainUnits ? usdt : mainUnits;
  return {
    units,
    condition: condition(
      venue,
      'withdrawable',
      `assets.USDT ${usdtText}; lockedBalanceStable ${response.lockedBalanceStable}, availableBalanceStable ` +
        `${response.availableBalanceStable} = totalBalanceStable ${response.totalBalanceStable} (nothing held back)`,
      source,
      at,
      'withdrawable',
      digestOf(section),
    ),
  };
}

/**
 * Before a withdrawal: every condition the plan relied on must still be in the record the session
 * vouches for now (`evidence`: venue -> the daemon's answer for that side, or {error}), bound to the
 * same key, with the same digest and inside its maximum age. Returns null, or the reason nothing is
 * sent.
 */
export function recheckConditions(conditions, evidence, now = Date.now()) {
  for (const item of conditions ?? []) {
    const answer = evidence.get(item.venue);
    if (!answer || answer.error) {
      return {
        reason: answer?.error?.code ?? 'OPERATOR_EVIDENCE_MISSING',
        detail: answer?.error?.message ?? `no ${item.venue} operator evidence`,
      };
    }
    if (item.boundTo !== answer.fingerprint) {
      return {
        reason: 'OPERATOR_EVIDENCE_BINDING_MISMATCH',
        detail: `the ${item.venue} key is no longer the one the plan's evidence is bound to; prepare again`,
      };
    }
    const { record } = answer;
    const sections = [
      record.entity,
      record.key,
      record.key?.addressAllowlist,
      record.key?.withdrawLimit,
      record.withdrawable,
      ...(Array.isArray(record.contracts) ? record.contracts : []),
    ].filter((section) => section && typeof section === 'object');
    if (!sections.some((section) => digestOf(section) === item.digest)) {
      return {
        reason: 'OPERATOR_EVIDENCE_CHANGED',
        detail: `the ${item.venue} operator evidence for ${item.fact} changed after the plan was prepared; prepare again`,
      };
    }
    const kind = MAX_AGE_MS[item.kind] ? item.kind : 'withdrawable';
    if (now - Date.parse(item.at) > MAX_AGE_MS[kind]) {
      return {
        reason: 'OPERATOR_EVIDENCE_STALE',
        detail: `the ${item.venue} ${item.fact} evidence from ${item.at} is now older than ${MAX_AGE_TEXT[kind]}`,
      };
    }
  }
  return null;
}
