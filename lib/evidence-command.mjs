// `fundkit evidence <fingerprint|import|status> <venue>`: the operator's side of operator evidence
// (references/recipients.md#operator-evidence), run in a terminal on the session's machine.
//
//   fingerprint  the non-secret fingerprints of the keys the running session holds for the venue
//                (Doppler, manual sets, running profiles), to put in binding.keyFingerprint
//   import       show the evidence file's records and digest, and trust exactly that file for the
//                running session once the operator types its code on the terminal (never from stdin,
//                argv or the environment; a host broker can never import)
//   status       what the running session has imported
//
// Nothing here prints a key, a secret or a passphrase: a fingerprint is a truncated SHA-256 of the
// exchange and the API key (lib/venues/evidence.mjs keyFingerprint).

import { requestSession, sessionStatus } from './control.mjs';
import { exchangeLabel, normalizeExchange } from './exchanges.mjs';
import { readHiddenLine } from './terminal.mjs';
import { keyFingerprint, readEvidence } from './venues/evidence.mjs';

const EXIT = Object.freeze({ OK: 0, FAILED: 1, USAGE: 2, CANCELLED: 130 });
const CONFIRM_TIMEOUT_MS = 5 * 60_000;
const USAGE = 'usage: fundkit evidence fingerprint|import|status <whitebit|gate>';

function say(line) {
  process.stderr.write(`${line}\n`);
}

function out(line) {
  process.stdout.write(`${line}\n`);
}

// Field names that look like a credential; their values are never printed, wherever they appear.
const SECRET_NAME = /secret|passphrase|password|private|mnemonic|seed|token|api.?key|credential/i;
// The record sections and fields fundkit reads (lib/venues/evidence.mjs); anything else is not read.
const KNOWN = Object.freeze({
  record: ['binding', 'entity', 'contracts', 'key'],
  entity: ['name', 'jurisdiction', 'source', 'checkedAt'],
  key: ['withdraw', 'addressAllowlist', 'source', 'checkedAt'],
  contract: ['network', 'direction', 'contract', 'explorer', 'source', 'pinnedAt'],
});
const MAX_SHOWN = 160;

/**
 * A value as the terminal shows it: control and bidirectional characters replaced (no escape sequence
 * reaches the terminal), long text cut, and the value hidden when it is the API key the session holds
 * for this venue (its fingerprint matches) or not a plain scalar.
 */
function shown(value, scrub) {
  if (value === undefined) return 'missing';
  if (value === null || typeof value === 'boolean' || typeof value === 'number') return String(value);
  if (typeof value !== 'string') return `(${Array.isArray(value) ? 'a list' : 'an object'}, not shown)`;
  if (scrub(value)) return '[redacted: this is the API key the session holds]';
  // eslint-disable-next-line no-control-regex
  const safe = value.replace(/[\u0000-\u001f\u007f-\u009f\u202a-\u202e\u2066-\u2069]/g, '?');
  return safe.length > MAX_SHOWN ? `${safe.slice(0, MAX_SHOWN)}… (${safe.length} characters)` : safe;
}

/** Paths of fields whose name looks like a credential, anywhere in the record. */
function credentialPaths(value, where, found = []) {
  if (value && typeof value === 'object') {
    for (const [name, item] of Object.entries(value)) {
      const path = Array.isArray(value) ? `${where}[${name}]` : `${where}.${name}`;
      if (!Array.isArray(value) && SECRET_NAME.test(name)) found.push(path);
      else credentialPaths(item, path, found);
    }
  }
  return found;
}

function unread(section, known) {
  return section && typeof section === 'object' && !Array.isArray(section)
    ? Object.keys(section).filter((name) => !known.includes(name) && !SECRET_NAME.test(name))
    : [];
}

/**
 * The record as the operator must see it before trusting it: its binding, and every material fact
 * fundkit would take as true (entity and jurisdiction, the key's withdrawal right, the account's
 * withdrawal allowlist and its entries, each contract pin with its explorer), with where and when each
 * was read. Credential-like fields are named, never shown; unread fields are listed by name.
 */
function describeRecord(record, index, held, scrub) {
  const show = (value) => shown(value, scrub);
  const { binding } = record;
  const account = binding.account;
  const where = `accounts[${index}]`;
  const lines = [
    `  record ${index + 1}: key ${binding.keyFingerprint} ` +
      `(${held.has(binding.keyFingerprint) ? 'held by this session now' : 'NOT held by this session now'})`,
    `    roles ${binding.roles.map(show).join(', ')}; account ${show(account.platform)}` +
      `${account.id ? `, id ${show(account.id)}` : ''}${account.label ? ` (${show(account.label)})` : ''}`,
  ];
  const when = (section, field) =>
    `(${show(section.source ?? 'no source')}, ${show(section[field] ?? 'no time')})`;
  const { entity, key, contracts } = record;
  if (entity && typeof entity === 'object') {
    lines.push(
      `    entity: ${show(entity.name)}, jurisdiction ${show(entity.jurisdiction)} ${when(entity, 'checkedAt')}`,
    );
  } else if (entity !== undefined) lines.push(`    entity: ${show(entity)}`);
  if (key && typeof key === 'object') {
    lines.push(`    key: withdraw ${show(key.withdraw)} ${when(key, 'checkedAt')}`);
    const allowlist = key.addressAllowlist;
    if (allowlist && typeof allowlist === 'object' && !Array.isArray(allowlist)) {
      const entries = Array.isArray(allowlist.entries) ? allowlist.entries : [];
      lines.push(
        `    withdrawal allowlist: ${allowlist.enabled === true ? 'on' : allowlist.enabled === false ? 'off' : `enabled ${show(allowlist.enabled)}`}` +
          `${allowlist.enabled === true ? `, ${entries.length} entr${entries.length === 1 ? 'y' : 'ies'}` : ''}`,
      );
      for (const entry of allowlist.enabled === true ? entries : []) {
        lines.push(
          `      ${show(entry?.network)} ${show(entry?.address)}${entry?.memo !== undefined ? ` memo ${show(entry.memo)}` : ''}`,
        );
      }
    } else if (allowlist !== undefined) lines.push(`    withdrawal allowlist: ${show(allowlist)}`);
  } else if (key !== undefined) lines.push(`    key: ${show(key)}`);
  if (Array.isArray(contracts)) {
    lines.push(`    contracts: ${contracts.length} pin(s)`);
    for (const pin of contracts) {
      let explorer = show(pin?.explorer);
      try {
        explorer = new URL(pin.explorer).origin;
      } catch {
        // shown as written
      }
      lines.push(
        `      ${show(pin?.network)} ${show(pin?.direction)}: ${show(pin?.contract)}, explorer ${shown(explorer, scrub)} ` +
          `${when(pin ?? {}, 'pinnedAt')}`,
      );
    }
  } else if (contracts !== undefined) lines.push(`    contracts: ${show(contracts)}`);
  const ignored = [
    ...unread(record, KNOWN.record),
    ...unread(entity, KNOWN.entity).map((name) => `entity.${name}`),
    ...unread(key, KNOWN.key).map((name) => `key.${name}`),
  ];
  if (ignored.length) {
    lines.push(`    not read by fundkit (values not shown): ${ignored.map(show).join(', ')}`);
  }
  for (const path of credentialPaths(record, where)) {
    lines.push(
      `    WARNING: ${show(path)} looks like a credential; its value is not shown. fundkit never reads ` +
        'credentials from this file: remove it.',
    );
  }
  return lines;
}

async function fingerprints(venue) {
  const reply = await requestSession({ t: 'evidence-fingerprints', venue }, { timeoutMs: 60_000 });
  if (reply?.t !== 'evidence-fingerprints') {
    say(reply ? `The session refused: ${reply.message}` : 'The session did not answer.');
    return null;
  }
  return reply;
}

async function runFingerprint(venue) {
  const reply = await fingerprints(venue);
  if (!reply) return EXIT.FAILED;
  const label = exchangeLabel(venue);
  out(
    `${label} API keys this session holds (fingerprints are not secret; copy one into binding.keyFingerprint):`,
  );
  if (reply.keys.length === 0) out('  none: give the session the key first (Doppler or a manual entry)');
  for (const key of reply.keys) {
    const where =
      key.credentials === 'doppler'
        ? `doppler${key.doppler ? ` ${key.doppler.project}/${key.doppler.config}` : ''}`
        : `manual set ${key.set}`;
    out(key.fingerprint ? `  ${key.fingerprint}  ${where}` : `  ${where}: ${key.error} (${key.message})`);
  }
  for (const profile of reply.profiles) {
    out(`  ${profile.fingerprint ?? 'unknown'}  running profile ${profile.alias} (${profile.role})`);
  }
  return EXIT.OK;
}

async function runImport(venue) {
  const label = exchangeLabel(venue);
  let read;
  try {
    read = readEvidence(venue);
  } catch (error) {
    say(`${error.code}: ${error.message}`);
    say('Nothing was imported.');
    return EXIT.FAILED;
  }
  const reply = await fingerprints(venue);
  if (!reply) return EXIT.FAILED;
  const held = new Set([...reply.keys, ...reply.profiles].map((item) => item.fingerprint).filter(Boolean));
  // A value equal to an API key this session holds is never printed (it would be the key itself).
  const scrub = (value) => held.has(keyFingerprint(venue, value));
  say(`${label} operator evidence ${read.file}`);
  say(`  sha256 ${read.digest}`);
  read.data.accounts.forEach((record, index) => {
    for (const line of describeRecord(record, index, held, scrub)) say(line);
  });
  say(
    'Import only a file you wrote or checked yourself: for this session, fundkit then takes these facts as ' +
      'true for the key each record is bound to.',
  );
  const code = read.digest.slice(0, 8);
  let typed;
  try {
    typed = await readHiddenLine(`To trust this file for this session, type its code ${code}: `, {
      timeoutMs: CONFIRM_TIMEOUT_MS,
    });
  } catch (error) {
    say(
      error.code === 'NO_TTY'
        ? 'No terminal: the operator runs fundkit evidence import in an interactive terminal. Nothing was imported.'
        : `Cancelled (${error.message}). Nothing was imported.`,
    );
    return error.code === 'NO_TTY' ? EXIT.USAGE : EXIT.CANCELLED;
  }
  if (typed.trim().toLowerCase() !== code) {
    say('That is not the code of this file: nothing was imported.');
    return EXIT.FAILED;
  }
  const answer = await requestSession({ t: 'evidence-import', venue, digest: read.digest });
  if (answer?.t !== 'evidence-imported') {
    say(
      answer
        ? `The session refused it: ${answer.message}`
        : 'The session did not answer; nothing was imported.',
    );
    return EXIT.FAILED;
  }
  say(
    `Imported for this session (${answer.records} record(s)). Editing the file again needs another ` +
      `fundkit evidence import ${venue}; a new session starts with nothing imported.`,
  );
  return EXIT.OK;
}

async function runEvidenceStatus() {
  const session = await sessionStatus();
  out(JSON.stringify(session?.evidence ?? {}, null, 2));
  return EXIT.OK;
}

export async function runEvidenceCommand(argv) {
  const [action, name] = argv;
  const venue = normalizeExchange(name);
  if (action === 'status' && argv.length === 1) {
    if (!(await sessionStatus())) {
      say('no fundkit session: start one with fundkit session first');
      return EXIT.FAILED;
    }
    return runEvidenceStatus();
  }
  if (
    argv.length !== 2 ||
    !['fingerprint', 'import'].includes(action) ||
    !['whitebit', 'gate'].includes(venue)
  ) {
    say(USAGE);
    return EXIT.USAGE;
  }
  if (!(await sessionStatus())) {
    say('no fundkit session: start one with fundkit session (or the chat), then run this again');
    return EXIT.FAILED;
  }
  return action === 'fingerprint' ? runFingerprint(venue) : runImport(venue);
}
