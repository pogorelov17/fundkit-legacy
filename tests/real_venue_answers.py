"""Raw venue answers for the pinned ccxt 4.5.85 behind tests/real_ccxt_recorder.mjs.

Keyed by ccxt exchange id, then by request path. The recorder answers a GET from these (for that
exchange only), refuses every other method, and sends nothing. Shapes follow each venue's published
reference and the response comments in ccxt's own parsers; every value is synthetic except the
USDT token contracts. An answer {"__throw": "<ccxt error class>", "message": ...} makes the
transport throw that ccxt error, as an exchange error reply would.
"""

from __future__ import annotations

from tests.venue_fixtures import (
    BALANCE,
    CODES,
    CONTRACTS,
    IDS,
    MEXC_NETWORKS,
    VENUES,
    WHITEBIT_DOCUMENTED_WITHDRAWABLE,
    address,
    bitget_address,
    bitget_funding,
    bitget_info,
    bitget_settings,
    gate_address_row,
    gate_chain_row,
    gate_saved_row,
    gate_withdraw_status,
    kucoin_address,
    kucoin_chain_row,
    kucoin_quota,
    mexc_network_row,
    okx_address_row,
    okx_currency_row,
    whitebit_address,
    whitebit_asset,
    whitebit_fee_row,
    whitebit_main,
)
from tests.venue_fixtures import bitget_chain_row as _bitget_chain_row

FREE = str(BALANCE)


def okx() -> dict:
    return {
        "/api/v5/account/config": {
            "code": "0",
            "data": [{"uid": "UID-REAL-OKX", "perm": "read_only,withdraw", "label": "fundkit", "ip": ""}],
        },
        "/api/v5/asset/currencies": {"code": "0", "msg": "", "data": [okx_currency_row(c) for c in CODES]},
        "/api/v5/public/instruments": {"code": "0", "msg": "", "data": []},
        "/api/v5/asset/deposit-address": {
            "code": "0",
            "msg": "",
            "data": [okx_address_row(c) for c in CODES],
        },
        "/api/v5/asset/balances": {
            "code": "0",
            "msg": "",
            "data": [{"ccy": "USDT", "availBal": FREE, "bal": FREE, "frozenBal": "0"}],
        },
        # OKX's USD valuation of the funding account (the 24 h quota is in USD) and the trading
        # account's USDT (none here), in the shapes of OKX's v5 reference.
        "/api/v5/asset/asset-valuation": {
            "code": "0",
            "msg": "",
            "data": [
                {
                    "details": {"classic": "0", "earn": "0", "funding": "812.52", "trading": "0"},
                    "totalBal": "812.52",
                    "ts": "1764300000000",
                }
            ],
        },
        "/api/v5/account/balance": {"code": "0", "msg": "", "data": [{"details": [], "totalEq": "0"}]},
    }


def bitget_deposit_address(code: str) -> dict:
    """GET /api/v3/account/deposit-address, as Bitget's UTA reference shows it (lower-case chain)."""
    return bitget_address(code)


def bitget(code: str = "TON") -> dict:
    """A Bitget unified trading account, in the shapes of Bitget's UTA reference (read 2026-11-29)."""
    return {
        "/api/v2/spot/public/coins": {
            "code": "00000",
            "msg": "success",
            "data": [
                {
                    "coinId": "2",
                    "coin": "USDT",
                    "transfer": "true",
                    "chains": [_bitget_chain_row(c) for c in CODES],
                }
            ],
        },
        # Bitget's own mode statement: a successful settings read with accountMode. ccxt's loadMarkets
        # also reads it (handleUTAAndParams) and then loads the UTA instruments.
        "/api/v3/account/settings": bitget_settings("unified"),
        "/api/v3/market/instruments": {"code": "00000", "msg": "success", "data": []},
        # The classic market lists, which ccxt loads when its own settings probe fails.
        "/api/v2/spot/public/symbols": {"code": "00000", "data": []},
        "/api/v2/margin/currencies": {"code": "00000", "data": []},
        "/api/v2/mix/market/contracts": {"code": "00000", "data": []},
        "/api/v3/account/info": bitget_info(userId="UID-REAL-BITGET", ips=""),
        "/api/v3/account/deposit-address": bitget_deposit_address(code),
        "/api/v3/account/funding-assets": bitget_funding(FREE),
    }


def gate() -> dict:
    # Gate's verified withdrawal address book: every other venue's address on every chain.
    saved = [gate_saved_row(venue, c) for venue in VENUES if venue != "gate" for c in CODES]
    return {
        "/api/v4/wallet/saved_address": saved,
        "/api/v4/spot/currencies": [
            {
                "currency": "USDT",
                "name": "Tether",
                "delisted": False,
                "withdraw_disabled": False,
                "withdraw_delayed": False,
                "deposit_disabled": False,
                "trade_disabled": False,
                "chains": [
                    {
                        "name": IDS["gate"][c],
                        "addr": CONTRACTS[c],
                        "withdraw_disabled": False,
                        "deposit_disabled": False,
                    }
                    for c in CODES
                ],
            }
        ],
        "/api/v4/spot/currency_pairs": [],
        "/api/v4/margin/currency_pairs": [],
        "/api/v4/futures/usdt/contracts": [],
        "/api/v4/futures/btc/contracts": [],
        "/api/v4/delivery/usdt/contracts": [],
        "/api/v4/options/underlyings": [],
        "/api/v4/account/detail": {
            "user_id": 1,
            "ip_whitelist": [],
            "currency_pairs": [],
            "key": {"mode": 1},
        },
        "/api/v4/wallet/currency_chains": [gate_chain_row(c) for c in CODES],
        "/api/v4/wallet/withdraw_status": gate_withdraw_status(),
        "/api/v4/wallet/deposit_address": {
            "currency": "USDT",
            "address": address("gate", "TRC20"),
            "multichain_addresses": [gate_address_row(c) for c in CODES],
            "min_deposit_amount": "1",
        },
        "/api/v4/spot/accounts": [{"currency": "USDT", "available": FREE, "locked": "0"}],
    }


def kucoin(code: str = "BEP20") -> dict:
    currency = {
        "currency": "USDT",
        "name": "USDT",
        "fullName": "Tether",
        "precision": 8,
        "chains": [kucoin_chain_row(c) for c in CODES],
    }
    return {
        "/api/ua/v1/account/mode": {
            "code": "200000",
            "data": {"selfAccountMode": "CLASSIC", "unifiedSubAccount": [], "classicSubAccount": []},
        },
        "/api/v3/currencies": {"code": "200000", "data": [currency]},
        "/api/v3/currencies/USDT": {"code": "200000", "data": currency},
        "/api/v2/symbols": {"code": "200000", "data": []},
        "/api/v3/margin/symbols": {"code": "200000", "data": {"items": []}},
        "/api/v1/isolated/symbols": {"code": "200000", "data": []},
        "/api/v1/market/allTickers": {"code": "200000", "data": {"ticker": []}},
        "/api/v1/contracts/active": {"code": "200000", "data": []},
        "/api/v1/hf/accounts/opened": {"code": "200000", "data": False},
        "/api/v1/user/api-key": {
            "code": "200000",
            "data": {
                "uid": "UID-REAL-KUCOIN",
                "permission": "General,Withdrawal",
                "isMaster": True,
                "ipWhitelist": "",
                "remark": "fundkit",
            },
        },
        "/api/v3/deposit-addresses": {"code": "200000", "data": [kucoin_address(code)]},
        # The signed withdrawal quota for USDT on the chain (KuCoin's reference shape).
        "/api/v1/withdrawals/quotas": {"code": "200000", "data": kucoin_quota(code)},
        "/api/v1/accounts": {
            "code": "200000",
            "data": [
                {
                    "id": "1",
                    "currency": "USDT",
                    "type": "main",
                    "balance": FREE,
                    "available": FREE,
                    "holds": "0",
                }
            ],
        },
    }


def mexc(code: str = "BEP20") -> dict:
    return {
        "/api/v3/capital/config/getall": [
            {"coin": "USDT", "name": "Tether", "networkList": [mexc_network_row(c) for c in CODES]}
        ],
        "/api/v3/exchangeInfo": {"timezone": "CST", "serverTime": 1, "symbols": []},
        "/api/v1/contract/detail": {"success": True, "code": 0, "data": []},
        "/api/v3/account": {
            "canTrade": True,
            "canWithdraw": True,
            "canDeposit": True,
            "accountType": "SPOT",
            "balances": [{"asset": "USDT", "free": FREE, "locked": "0"}],
            "permissions": ["SPOT"],
        },
        # MEXC "Query APIKey Info": status VALID, comma-separated permissions, validity in days.
        "/api/v3/apiKeyInfo": {
            "note": "fundkit",
            "apikey": "__ACCESS_KEY__",
            "createTime": "2026-08-31T02:22:18.000+00:00",
            "permissions": "SPOT_ACCOUNT_READ,SPOT_WITHDRAW_READ,SPOT_WITHDRAW_WRITE",
            "remainingValidity": 66,
            "ipWhiteList": "",
            "status": "VALID",
        },
        "/api/v3/capital/deposit/address": [
            {
                "coin": "USDT",
                "network": MEXC_NETWORKS[code],
                "address": address("mexc", code),
                "memo": None if code != "TON" else "5566778899",
            }
        ],
    }


def whitebit(code: str = "BEP20") -> dict:
    """Public reads as GETs; the signed reads are POSTs (main-account/address, main-account/balance,
    main-account/withdrawable-balance). The withdrawable answer is WhiteBIT's documented example
    (deposits held back), on a main balance of 300 USDT: fundkit proves 206.550640348154 USDT."""
    answer = whitebit_address(code)
    return {
        "/api/v4/public/markets": [],
        "/api/v4/public/assets": {"USDT": whitebit_asset()},
        "/api/v4/public/fee": {f"USDT ({c})": whitebit_fee_row(c) for c in CODES},
        "POST /api/v4/main-account/address": answer["info"],
        "POST /api/v4/main-account/balance": whitebit_main("300"),
        "POST /api/v4/main-account/withdrawable-balance": dict(WHITEBIT_DOCUMENTED_WITHDRAWABLE),
    }


def all_answers() -> dict:
    return {
        "okx": okx(),
        "bitget": bitget(),
        "gate": gate(),
        "kucoin": kucoin(),
        "mexc": mexc(),
        "whitebit": whitebit(),
    }
