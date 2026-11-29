"""Mainnet addresses of the four USDT chains, built and checked in Python, independently of lib/.

The fixtures use these to make synthetic deposit addresses that are genuinely valid: an EIP-55 EVM
address, a base58check Tron address (version 0x41) and a TON user-friendly address (workchain 0, tag
0x11 or 0x51, CRC16-XMODEM). `identity` decodes a string to the account it names, as
lib/venues/addresses.mjs does, so tests can compare the two.
"""

from __future__ import annotations

import base64
import hashlib
import re

BASE58 = "123456789ABCDEFGHJKLMNPQRSTUVWXYZabcdefghijkmnopqrstuvwxyz"
_ROT = [
    [0, 36, 3, 41, 18],
    [1, 44, 10, 45, 2],
    [62, 6, 43, 15, 61],
    [28, 55, 25, 21, 56],
    [27, 20, 39, 8, 14],
]
_MASK = (1 << 64) - 1


def _round_constants() -> list[int]:
    out, lfsr = [], 1
    for _ in range(24):
        constant = 0
        for j in range(7):
            if lfsr & 1:
                constant |= 1 << ((1 << j) - 1)
            lfsr = ((lfsr << 1) ^ 0x71) & 0xFF if lfsr & 0x80 else (lfsr << 1) & 0xFF
        out.append(constant)
    return out


_RC = _round_constants()


def _rotl(value: int, shift: int) -> int:
    return ((value << shift) | (value >> (64 - shift))) & _MASK if shift else value


def keccak256(data: bytes) -> bytes:
    """Keccak-256 with the original 0x01 padding (Ethereum's), not hashlib's SHA3-256."""
    message = bytearray(data) + b"\x01"
    message += b"\x00" * (-len(message) % 136)
    message[-1] |= 0x80
    state = [0] * 25
    for offset in range(0, len(message), 136):
        for i in range(17):
            state[i] ^= int.from_bytes(message[offset + 8 * i : offset + 8 * i + 8], "little")
        for constant in _RC:
            c = [state[x] ^ state[x + 5] ^ state[x + 10] ^ state[x + 15] ^ state[x + 20] for x in range(5)]
            state = [state[i] ^ c[(i % 5 + 4) % 5] ^ _rotl(c[(i % 5 + 1) % 5], 1) for i in range(25)]
            b = [0] * 25
            for x in range(5):
                for y in range(5):
                    b[y + 5 * ((2 * x + 3 * y) % 5)] = _rotl(state[x + 5 * y], _ROT[x][y])
            state = [
                b[i] ^ (~b[(i % 5 + 1) % 5 + i // 5 * 5] & b[(i % 5 + 2) % 5 + i // 5 * 5]) for i in range(25)
            ]
            state[0] ^= constant
    return b"".join(value.to_bytes(8, "little") for value in state[:4])


def eip55(hex_digits: str) -> str:
    lower = hex_digits.lower().removeprefix("0x")
    digest = keccak256(lower.encode()).hex()
    return "0x" + "".join(ch.upper() if int(digest[i], 16) >= 8 else ch for i, ch in enumerate(lower))


def _seed(seed: str, size: int) -> bytes:
    return hashlib.sha256(seed.encode()).digest()[:size]


def evm_address(seed: str) -> str:
    """A synthetic EVM address, EIP-55 checksummed."""
    return eip55(_seed(f"evm/{seed}", 20).hex())


def _base58(data: bytes) -> str:
    value = int.from_bytes(data, "big")
    out = ""
    while value:
        value, digit = divmod(value, 58)
        out = BASE58[digit] + out
    return "1" * (len(data) - len(data.lstrip(b"\x00"))) + out


def tron_from_payload(payload21: bytes) -> str:
    checksum = hashlib.sha256(hashlib.sha256(payload21).digest()).digest()[:4]
    return _base58(payload21 + checksum)


def tron_address(seed: str) -> str:
    """A synthetic Tron address: base58check of 0x41 and a 20-byte account."""
    return tron_from_payload(b"\x41" + _seed(f"tron/{seed}", 20))


def crc16(data: bytes) -> int:
    crc = 0
    for byte in data:
        crc ^= byte << 8
        for _ in range(8):
            crc = ((crc << 1) ^ 0x1021) & 0xFFFF if crc & 0x8000 else (crc << 1) & 0xFFFF
    return crc


def ton_friendly(
    account: bytes, *, bounceable: bool = True, testnet: bool = False, workchain: int = 0, url: bool = True
) -> str:
    tag = (0x11 if bounceable else 0x51) | (0x80 if testnet else 0)
    body = bytes([tag, workchain & 0xFF]) + account
    data = body + crc16(body).to_bytes(2, "big")
    text = base64.b64encode(data).decode()
    return text.replace("+", "-").replace("/", "_") if url else text


def ton_address(seed: str, *, bounceable: bool = False) -> str:
    """A synthetic TON mainnet address on workchain 0 (non-bounceable, as wallets show by default)."""
    return ton_friendly(_seed(f"ton/{seed}", 32), bounceable=bounceable)


def ton_account(address: str) -> bytes:
    data = base64.b64decode(address.replace("-", "+").replace("_", "/"))
    return data[2:34]


def _evm_identity(address: str) -> str | None:
    match = re.fullmatch(r"0x([0-9a-fA-F]{40})", address)
    if not match:
        return None
    digits = match.group(1)
    mixed = digits not in (digits.lower(), digits.upper())
    return None if mixed and eip55(digits) != address else "evm:" + digits.lower()


def _tron_identity(address: str) -> str | None:
    if not re.fullmatch(r"T[1-9A-HJ-NP-Za-km-z]{33}", address):
        return None
    value = 0
    for ch in address:
        value = value * 58 + BASE58.index(ch)
    if value >= 1 << 200:
        return None
    data = value.to_bytes(25, "big")
    checksum = hashlib.sha256(hashlib.sha256(data[:21]).digest()).digest()[:4]
    return "tron:" + data[:21].hex() if data[0] == 0x41 and checksum == data[21:] else None


def _ton_identity(address: str) -> str | None:
    if not (re.fullmatch(r"[A-Za-z0-9_-]{48}", address) or re.fullmatch(r"[A-Za-z0-9+/]{48}", address)):
        return None
    data = base64.b64decode(address.replace("-", "+").replace("_", "/"))
    valid = (
        len(data) == 36
        and crc16(data[:34]) == int.from_bytes(data[34:], "big")
        and data[0] in (0x11, 0x51)
        and data[1] == 0
    )
    return "ton:0:" + data[2:34].hex() if valid else None


_IDENTITY = {"BEP20": _evm_identity, "ERC20": _evm_identity, "TRC20": _tron_identity, "TON": _ton_identity}


def identity(code: str, address: str) -> str | None:
    """The account a mainnet address names (None when the string is not one)."""
    if not isinstance(address, str) or address != address.strip() or code not in _IDENTITY:
        return None
    return _IDENTITY[code](address)
