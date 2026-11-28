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
import { readEvidence } from './venues/evidence.mjs';

const EXIT = Object.freeze({ OK: 0, FAILED: 1, USAGE: 2, CANCELLED: 130 });
const CONFIRM_TIMEOUT_MS = 5 * 60_000;
const USAGE = 'usage: fundkit evidence fingerprint|import|status <whitebit|gate>';

function say(line) {
  process.stderr.write(`${line}\n`);
}

function out(line) {
  process.stdout.write(`${line}\n`);
}

/** One line per record: its binding and where each of its facts was read, and when. */
function describeRecord(record, index, held) {
  const { binding } = record;
  const account = binding.account;
  const lines = [
    `  record ${index + 1}: key ${binding.keyFingerprint} ` +
      `(${held.has(binding.keyFingerprint) ? 'held by this session now' : 'NOT held by this session now'})`,
    `    roles ${binding.roles.join(', ')}; account ${account.platform}` +
      `${account.id ? `, id ${account.id}` : ''}${account.label ? ` (${account.label})` : ''}`,
  ];
  const facts = [
    ['entity', record.entity, 'checkedAt'],
    ['key', record.key, 'checkedAt'],
    ['withdrawable', record.withdrawable, 'readAt'],
  ];
  for (const [name, section, field] of facts) {
    if (section && typeof section === 'object') {
      lines.push(`    ${name}: ${section.source ?? 'no source'}, ${section[field] ?? 'no time'}`);
    }
  }
  if (Array.isArray(record.contracts)) lines.push(`    contracts: ${record.contracts.length} pin(s)`);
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
  say(`${label} operator evidence ${read.file}`);
  say(`  sha256 ${read.digest}`);
  read.data.accounts.forEach((record, index) => {
    for (const line of describeRecord(record, index, held)) say(line);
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
