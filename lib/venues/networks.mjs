// USDT chains fundkit supports, with each venue's own id (SKILL.md, Chains). The ids are the ones
// each venue's own network data names (references/exchanges.md, network data sources): OKX `chain`,
// Bitget `chain` (BEP20, not ccxt's BSC), Gate `chain`, KuCoin `chainId`, MEXC `netWork`, WhiteBIT's
// `USDT (<NET>)` key.

import { addressIdentity, contractIdentity } from './addresses.mjs';

export const NETWORKS = Object.freeze({
  TRC20: {
    code: 'TRC20',
    label: 'Tron (TRC20)',
    chainId: null,
    contract: 'TR7NHqjeKQxGTCi8q8ZY4pL8otSzgjLj6t',
    evm: false,
    ids: {
      binance: 'TRX',
      bybit: 'TRX',
      okx: 'USDT-TRC20',
      bitget: 'TRC20',
      gate: 'TRX',
      kucoin: 'trx',
      mexc: 'TRX',
      whitebit: 'TRC20',
    },
    synonyms: ['TRC20', 'TRC-20', 'TRON', 'TRX'],
  },
  BEP20: {
    code: 'BEP20',
    label: 'BNB Smart Chain (BEP20)',
    chainId: 56,
    contract: '0x55d398326f99059fF775485246999027B3197955',
    evm: true,
    ids: {
      binance: 'BSC',
      bybit: 'BSC',
      okx: 'USDT-BSC',
      bitget: 'BEP20',
      gate: 'BSC',
      kucoin: 'bsc',
      mexc: 'BSC',
      whitebit: 'BEP20',
    },
    synonyms: ['BEP20', 'BEP-20', 'BSC', 'BNB SMART CHAIN', 'BNB CHAIN', 'BNBSMARTCHAIN'],
  },
  ERC20: {
    code: 'ERC20',
    label: 'Ethereum (ERC20)',
    chainId: 1,
    contract: '0xdAC17F958D2ee523a2206206994597C13D831ec7',
    evm: true,
    ids: {
      binance: 'ETH',
      bybit: 'ETH',
      okx: 'USDT-ERC20',
      bitget: 'ERC20',
      gate: 'ETH',
      kucoin: 'eth',
      mexc: 'ETH',
      whitebit: 'ERC20',
    },
    synonyms: ['ERC20', 'ERC-20', 'ETH', 'ETHEREUM'],
  },
  TON: {
    code: 'TON',
    label: 'TON',
    chainId: null,
    contract: 'EQCxE6mUtQJKFnGfaROTKOt1lZbDiiX1kCixRv7Nw2Id_sDs',
    evm: false,
    ids: {
      binance: 'TON',
      bybit: 'TON',
      okx: 'USDT-TON',
      bitget: 'TON',
      gate: 'TON',
      kucoin: 'ton',
      mexc: 'TONCOIN',
      whitebit: 'TON',
    },
    synonyms: ['TON', 'THE OPEN NETWORK'],
  },
});

/** The canonical code for a user's network name ("BSC", "bep20", "BNB Smart Chain"), or null. */
export function normalizeNetwork(name) {
  const key = String(name ?? '')
    .trim()
    .toUpperCase()
    .replace(/\s+/g, ' ');
  return Object.values(NETWORKS).find((network) => network.synonyms.includes(key))?.code ?? null;
}

/**
 * Whether a venue's contract string names the reference contract: any mainnet encoding of the same
 * account (EVM: any letter case that is a valid encoding; TON: bounceable or not, either base64
 * alphabet, or the raw `0:<hex>` form). A testnet encoding or an invalid checksum never matches.
 */
export function sameContract(network, value) {
  const identity = contractIdentity(network, value);
  return identity !== null && identity === contractIdentity(network, network.contract);
}

/** Whether a contract suffix (Bybit shows the last 6 characters) ends the reference contract. */
export function contractSuffixMatches(network, suffix) {
  if (typeof suffix !== 'string' || suffix.length < 6) return false;
  const reference = network.evm ? network.contract.toLowerCase() : network.contract;
  const tail = network.evm ? suffix.toLowerCase() : suffix;
  return reference.endsWith(tail);
}

/**
 * A mainnet address of the chain with a valid checksum (lib/venues/addresses.mjs): EIP-55 on mixed-case
 * EVM addresses, base58check on Tron, the CRC16 user-friendly form on TON (workchain 0, not testnet).
 * Never a substitute for reading the address.
 */
export function addressShapeOk(network, address) {
  return addressIdentity(network, address).ok;
}

/** Why a string is not a mainnet address of the chain, or null when it is one. */
export function addressProblem(network, address) {
  const decoded = addressIdentity(network, address);
  return decoded.ok ? null : decoded.reason;
}

/**
 * Whether an address names a USDT reference contract in any encoding: the chain's own, or on an EVM
 * chain the other EVM chain's (the same 20 bytes are not a deposit account there either).
 */
export function isUsdtContract(network, address) {
  const identity = contractIdentity(network, address);
  if (identity === null) return false;
  return Object.values(NETWORKS)
    .filter((other) => other.code === network.code || (network.evm && other.evm))
    .some((other) => contractIdentity(other, other.contract) === identity);
}
