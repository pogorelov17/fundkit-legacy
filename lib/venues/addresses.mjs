// Mainnet address formats of the four USDT chains, decoded to the account they name (references/
// recipients.md#address-checks). A string is a recipient only when it is one exact mainnet encoding with
// a valid checksum; two strings name the same account when their decoded identities are equal, whatever
// the encoding (letter case, bounceable or not, base64 alphabet).
//
// - EVM (BEP20, ERC20): `0x` + 40 hex digits. All-lowercase or all-uppercase digits carry no checksum;
//   mixed case must be exactly the EIP-55 checksum (Keccak-256 of the lowercase hex). Identity: the 20
//   bytes.
// - Tron: base58check of 25 bytes, version byte 0x41, 20-byte account, the first 4 bytes of a double
//   SHA-256 over the first 21; the canonical 34-character `T…` form only. Identity: the 21 bytes.
// - TON: the 48-character user-friendly form in base64url or standard base64 (one alphabet, no
//   padding): 36 bytes, tag 0x11 (bounceable) or 0x51 (non-bounceable), workchain 0, a 32-byte account
//   and the CRC16-XMODEM of the first 34 bytes. A testnet tag (0x80 set) or another workchain (the
//   masterchain −1) is not a recipient. Identity: workchain and account. The raw `0:<64 hex>` form has
//   no checksum, so it is never a recipient; it is decoded only to compare a venue's contract field.

import crypto from 'node:crypto';
import { keccak256 } from './keccak.mjs';

const BASE58 = '123456789ABCDEFGHJKLMNPQRSTUVWXYZabcdefghijkmnopqrstuvwxyz';
const sha256 = (bytes) => crypto.createHash('sha256').update(bytes).digest();

/** The EIP-55 checksummed form of 40 hex digits (any case), with `0x`. */
export function eip55(hex) {
  const lower = hex.toLowerCase();
  const hash = keccak256(Buffer.from(lower, 'ascii')).toString('hex');
  let out = '0x';
  for (let i = 0; i < 40; i += 1) {
    out += parseInt(hash[i], 16) >= 8 ? lower[i].toUpperCase() : lower[i];
  }
  return out;
}

function evmIdentity(address) {
  const match = /^0x([0-9a-fA-F]{40})$/.exec(address);
  if (!match) return { ok: false, reason: 'not 0x and 40 hex digits' };
  const digits = match[1];
  const lower = digits.toLowerCase();
  const mixed = digits !== lower && digits !== digits.toUpperCase();
  if (mixed && eip55(digits) !== address) {
    return { ok: false, reason: 'mixed case that is not its EIP-55 checksum' };
  }
  return { ok: true, identity: `evm:${lower}` };
}

function base58Decode(text) {
  let value = 0n;
  for (const char of text) {
    const digit = BASE58.indexOf(char);
    if (digit < 0) return null;
    value = value * 58n + BigInt(digit);
  }
  const bytes = [];
  while (value > 0n) {
    bytes.unshift(Number(value & 0xffn));
    value >>= 8n;
  }
  for (const char of text) {
    if (char !== '1') break;
    bytes.unshift(0);
  }
  return Buffer.from(bytes);
}

function base58Encode(bytes) {
  let value = BigInt(`0x${Buffer.from(bytes).toString('hex') || '0'}`);
  let out = '';
  while (value > 0n) {
    out = BASE58[Number(value % 58n)] + out;
    value /= 58n;
  }
  for (const byte of bytes) {
    if (byte !== 0) break;
    out = `1${out}`;
  }
  return out;
}

function tronIdentity(address) {
  if (!/^T[1-9A-HJ-NP-Za-km-z]{33}$/.test(address)) {
    return { ok: false, reason: 'not T and 33 base58 characters' };
  }
  const bytes = base58Decode(address);
  if (!bytes || bytes.length !== 25 || bytes[0] !== 0x41) {
    return { ok: false, reason: 'not 25 bytes with version 0x41' };
  }
  const check = sha256(sha256(bytes.subarray(0, 21))).subarray(0, 4);
  if (!check.equals(bytes.subarray(21))) return { ok: false, reason: 'base58check checksum mismatch' };
  if (base58Encode(bytes) !== address) return { ok: false, reason: 'not the canonical base58 form' };
  return { ok: true, identity: `tron:${bytes.subarray(0, 21).toString('hex')}` };
}

function crc16(bytes) {
  let crc = 0;
  for (const byte of bytes) {
    crc ^= byte << 8;
    for (let bit = 0; bit < 8; bit += 1) {
      crc = crc & 0x8000 ? ((crc << 1) ^ 0x1021) & 0xffff : (crc << 1) & 0xffff;
    }
  }
  return crc;
}

/** A TON user-friendly address decoded: {tag, workchain, account, testnet, bounceable}, or a reason. */
export function decodeTonFriendly(address) {
  if (!/^[A-Za-z0-9_-]{48}$/.test(address) && !/^[A-Za-z0-9+/]{48}$/.test(address)) {
    return { ok: false, reason: 'not 48 characters of one base64 alphabet' };
  }
  const bytes = Buffer.from(address.replace(/-/g, '+').replace(/_/g, '/'), 'base64');
  if (bytes.length !== 36) return { ok: false, reason: 'not 36 bytes' };
  if (crc16(bytes.subarray(0, 34)) !== bytes.readUInt16BE(34)) {
    return { ok: false, reason: 'CRC16 checksum mismatch' };
  }
  const tag = bytes[0];
  return {
    ok: true,
    tag,
    testnet: (tag & 0x80) !== 0,
    bounceable: (tag & 0x7f) === 0x11,
    knownTag: (tag & 0x7f) === 0x11 || (tag & 0x7f) === 0x51,
    workchain: bytes[1] === 0xff ? -1 : bytes[1],
    account: bytes.subarray(2, 34).toString('hex'),
  };
}

function tonIdentity(address) {
  const decoded = decodeTonFriendly(address);
  if (!decoded.ok) return decoded;
  if (!decoded.knownTag) {
    return { ok: false, reason: `tag 0x${decoded.tag.toString(16)} is not 0x11 or 0x51` };
  }
  if (decoded.testnet) return { ok: false, reason: 'a testnet address (tag bit 0x80)' };
  if (decoded.workchain !== 0) return { ok: false, reason: `workchain ${decoded.workchain}, not 0` };
  return { ok: true, identity: `ton:0:${decoded.account}` };
}

/**
 * The account a mainnet address names on the network, or why the string is not one:
 * {ok: true, identity} or {ok: false, reason}. Leading or trailing space, another type or another
 * format is never an address.
 */
export function addressIdentity(network, address) {
  if (typeof address !== 'string' || address.length === 0 || address !== address.trim()) {
    return { ok: false, reason: 'not a nonempty string without surrounding space' };
  }
  if (network.evm) return evmIdentity(address);
  if (network.code === 'TRC20') return tronIdentity(address);
  if (network.code === 'TON') return tonIdentity(address);
  return { ok: false, reason: `no address format for ${network.code}` };
}

/**
 * The identity of a venue's contract field: any mainnet encoding addressIdentity accepts, and on TON
 * also the raw `0:<64 hex>` form (no checksum, but no other account either). null when it is neither.
 */
export function contractIdentity(network, value) {
  const decoded = addressIdentity(network, value);
  if (decoded.ok) return decoded.identity;
  if (network.code === 'TON' && typeof value === 'string') {
    const raw = /^0:([0-9a-fA-F]{64})$/.exec(value);
    if (raw) return `ton:0:${raw[1].toLowerCase()}`;
  }
  return null;
}
