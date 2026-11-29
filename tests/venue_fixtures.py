"""Offline fixtures for the eight native venues, for tests/fake_ccxt_mcp.mjs.

Each builder returns the fake server's fixture map for one exchange ({"<tool>:<method>[:<params>]":
data}), shaped after the venue's published API reference and the response comments in ccxt 4.5.85's
parser (references/recipients.md, references/exchanges.md). Every value is synthetic: the deposit
addresses are made up per venue, only the USDT token contracts are the real reference contracts. The
params order is the order fundkit sends them in.
"""

from __future__ import annotations

import copy
import hashlib
import json
import time
from pathlib import Path

from tests.native_support import (
    BINANCE_BSC,
    BINANCE_TON,
    BINANCE_TON_MEMO,
    BINANCE_TRX,
    BYBIT_BSC,
    USDT_BSC,
    USDT_ETH,
    USDT_TON,
    USDT_TRX,
    binance_fixtures,
    bybit_fixtures,
    fee_key,
    params_key,
    set_binance_address,
)
from tests.support import DOPPLER_CONFIG

CODES = ("TRC20", "BEP20", "ERC20", "TON")
VENUES = ("binance", "bybit", "okx", "bitget", "gate", "kucoin", "mexc", "whitebit")
LABELS = {
    "binance": "Binance",
    "bybit": "Bybit",
    "okx": "OKX",
    "bitget": "Bitget",
    "gate": "Gate",
    "kucoin": "KuCoin",
    "mexc": "MEXC",
    "whitebit": "WhiteBIT",
}
CONTRACTS = {"TRC20": USDT_TRX, "BEP20": USDT_BSC, "ERC20": USDT_ETH, "TON": USDT_TON}
IDS = {
    "okx": {"TRC20": "USDT-TRC20", "BEP20": "USDT-BSC", "ERC20": "USDT-ERC20", "TON": "USDT-TON"},
    "bitget": {"TRC20": "TRC20", "BEP20": "BEP20", "ERC20": "ERC20", "TON": "TON"},
    "gate": {"TRC20": "TRX", "BEP20": "BSC", "ERC20": "ETH", "TON": "TON"},
    "kucoin": {"TRC20": "trx", "BEP20": "bsc", "ERC20": "eth", "TON": "ton"},
    "mexc": {"TRC20": "TRX", "BEP20": "BSC", "ERC20": "ETH", "TON": "TONCOIN"},
    "bybit": {"TRC20": "TRX", "BEP20": "BSC", "ERC20": "ETH", "TON": "TON"},
    "binance": {"TRC20": "TRX", "BEP20": "BSC", "ERC20": "ETH", "TON": "TON"},
    "whitebit": {"TRC20": "TRC20", "BEP20": "BEP20", "ERC20": "ERC20", "TON": "TON"},
}
# MEXC's `network` strings, as its config rows and deposit address rows name the chains.
MEXC_NETWORKS = {
    "TRC20": "Tron(TRC20)",
    "BEP20": "BNB Smart Chain(BEP20)",
    "ERC20": "Ethereum(ERC20)",
    "TON": "Toncoin(TON)",
}
TON_MEMOS = {
    "okx": "7654321",
    "gate": "1029384756",
    "kucoin": "000987",
    "mexc": "5566778899",
    "whitebit": "0048565488244493",
}

_BASE58 = "123456789ABCDEFGHJKLMNPQRSTUVWXYZabcdefghijkmnopqrstuvwxyz"
_URLSAFE = "ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789-_"


def _digits(seed: str, alphabet: str, count: int) -> str:
    data = b""
    counter = 0
    while len(data) < count:
        data += hashlib.sha256(f"{seed}/{counter}".encode()).digest()
        counter += 1
    return "".join(alphabet[byte % len(alphabet)] for byte in data[:count])


def address(venue: str, code: str) -> str:
    """A synthetic deposit address of the chain's format (one EVM address for BEP20 and ERC20)."""
    if code in ("BEP20", "ERC20"):
        return "0x" + hashlib.sha256(f"evm/{venue}".encode()).hexdigest()[:40]
    if code == "TRC20":
        return "T" + _digits(f"tron/{venue}", _BASE58, 33)
    return "EQ" + _digits(f"ton/{venue}", _URLSAFE, 46)


def memo(venue: str, code: str) -> str | None:
    return TON_MEMOS.get(venue) if code == "TON" else None


BALANCE = 812.44


# --------------------------------------------------------------------------- Binance, Bybit
def binance_all_chains() -> dict:
    """Binance with an address on all four chains (BEP20 and ERC20 share one EVM address)."""
    fixtures = binance_fixtures(free_spot=BALANCE)
    set_binance_address(fixtures, "ERC20", BINANCE_BSC, "", space="ETH")
    return fixtures


def bybit_all_chains() -> dict:
    """Bybit with all four USDT chains (the base fixture has BSC only)."""
    fixtures = bybit_fixtures(free=BALANCE)
    info = fixtures[fee_key()]["info"]
    fees = {"TRC20": "1", "ERC20": "3", "TON": "0.3"}
    for code in ("TRC20", "ERC20", "TON"):
        chain_id = IDS["bybit"][code]
        contract = CONTRACTS[code].lower() if code == "ERC20" else CONTRACTS[code]
        info["chains"].append(
            {
                "chain": chain_id,
                "chainType": chain_id,
                "chainDeposit": "1",
                "chainWithdraw": "1",
                "withdrawMin": "10",
                "contractAddress": contract,
                "minAccuracy": "4",
                "withdrawFee": fees[code],
                "withdrawPercentageFee": "0",
                "depositMin": "1",
                "withdrawMax": "-1",
            }
        )
        entry = {
            "chainType": chain_id,
            "chain": chain_id,
            "addressDeposit": BYBIT_BSC if code == "ERC20" else address("bybit", code),
            "tagDeposit": memo("bybit", code) or "",
            "contractAddress": contract[-6:],
            "batchReleaseLimit": "-1",
        }
        fixtures[params_key("call_read_method", "fetchDepositAddressesByNetwork", {"network": code})] = {
            code: {"address": entry["addressDeposit"], "tag": None, "network": code, "info": entry}
        }
        fixtures[
            params_key(
                "call_implicit_get",
                "privateGetV5AssetDepositQueryAddress",
                {"coin": "USDT", "chainType": chain_id},
            )
        ] = {"retCode": 0, "result": {"coin": "USDT", "chains": [entry]}}
    return fixtures


# --------------------------------------------------------------------------- OKX
def okx_currency_row(code: str, **fields) -> dict:
    fees = {"TRC20": "1.5", "BEP20": "0.02", "ERC20": "3", "TON": "0.5"}
    return {
        "ccy": "USDT",
        "chain": IDS["okx"][code],
        "name": "Tether",
        "canDep": True,
        "canWd": True,
        "canInternal": True,
        "minDep": "0.00000001",
        "minWd": "1",
        "maxWd": "10000000",
        "wdTickSz": "6",
        "fee": fees[code],
        "minFee": fees[code],
        "maxFee": fees[code],
        "ctAddr": CONTRACTS[code].lower() if code in ("BEP20", "ERC20") else CONTRACTS[code],
        "needTag": False,
        "mainNet": False,
        "wdQuota": "10000000",
        "usedWdQuota": "0",
        "depQuotaFixed": "",
        "usedDepQuotaFixed": "",
        "burningFeeRate": "",
        **fields,
    }


def okx_address_row(code: str, **fields) -> dict:
    row = {
        "chain": IDS["okx"][code],
        "ctAddr": CONTRACTS[code][-6:],
        "ccy": "USDT",
        "to": "6",
        "addr": address("okx", code),
        "selected": True,
    }
    if memo("okx", code):
        row["addrEx"] = {"comment": memo("okx", code)}
    row.update(fields)
    return row


def okx_fixtures(*, perm: str = "read_only,withdraw") -> dict:
    rows = [okx_address_row(code) for code in CODES]
    rows.append({**okx_address_row("BEP20"), "addr": "0x" + "8" * 40, "selected": False})
    fixtures = {
        params_key("call_implicit_get", "privateGetAccountConfig"): {
            "code": "0",
            "data": [{"uid": "UID-OKX-1", "perm": perm, "label": "fundkit", "ip": "203.0.113.7"}],
        },
        params_key("call_implicit_get", "privateGetAssetCurrencies", {"ccy": "USDT"}): {
            "code": "0",
            "data": [okx_currency_row(code) for code in CODES],
        },
        params_key("call_implicit_get", "privateGetAssetDepositAddress", {"ccy": "USDT"}): {
            "code": "0",
            "data": rows,
        },
        params_key("call_read_method", "fetchBalance", {"type": "funding"}): {"USDT": {"free": BALANCE}},
        # The USD valuation behind the 24 h quota (OKX v5 "Get balance" and "Get account asset
        # valuation", "Get balance" of the trading account): the funding account holds the 812.44 USDT
        # and a little else, valued 812.52 USD; the trading account holds no USDT.
        OKX_FUNDING: {
            "code": "0",
            "data": [{"ccy": "USDT", "bal": str(BALANCE), "frozenBal": "0", "availBal": str(BALANCE)}],
        },
        OKX_VALUATION: {
            "code": "0",
            "data": [
                {
                    "details": {"classic": "0", "earn": "0", "funding": "812.52", "trading": "0"},
                    "totalBal": "812.52",
                    "ts": "1764300000000",
                }
            ],
        },
        OKX_TRADING: {"code": "0", "data": [{"details": [], "totalEq": "0"}]},
    }
    for code in CODES:
        okx_gated(fixtures, code, okx_address_row(code))
    return fixtures


OKX_FUNDING = params_key("call_implicit_get", "privateGetAssetBalances", {"ccy": "USDT"})
OKX_VALUATION = params_key("call_implicit_get", "privateGetAssetAssetValuation", {"ccy": "USD"})
OKX_TRADING = params_key("call_implicit_get", "privateGetAccountBalance", {"ccy": "USDT"})


def okx_gated(fixtures: dict, code: str, row: dict, network: str | None = None) -> None:
    """ccxt's parse of an OKX address row, as fetchDepositAddress with params.network returns it."""
    tag = row.get("tag") or row.get("memo") or row.get("pmtId") or (row.get("addrEx") or {}).get("comment")
    fixtures[params_key("call_read_method", "fetchDepositAddress", {"network": code})] = {
        "currency": "USDT",
        "network": network or code,
        "address": row["addr"],
        **({"tag": tag} if tag else {}),
        "info": row,
    }


# --------------------------------------------------------------------------- Bitget
def bitget_chain_row(code: str, **fields) -> dict:
    fees = {"TRC20": "1.5", "BEP20": "0.15", "ERC20": "2", "TON": "0.3"}
    return {
        "chain": IDS["bitget"][code],
        "needTag": "false",
        "withdrawable": "true",
        "rechargeable": "true",
        "withdrawFee": fees[code],
        "extraWithdrawFee": "0",
        "depositConfirm": "1",
        "withdrawConfirm": "1",
        "minDepositAmount": "0.01",
        "minWithdrawAmount": "10",
        "browserUrl": "https://example.invalid/tx/",
        "contractAddress": CONTRACTS[code].lower() if code in ("BEP20", "ERC20") else CONTRACTS[code],
        "withdrawStep": "0",
        "withdrawMinScale": "6",
        "congestion": "normal",
        **fields,
    }


# Bitget unified trading account (UTA), in the shapes of Bitget's UTA reference (read 2026-11-29):
# https://www.bitget.com/docs/catalog/account/account-settings (Get Account Info, Get Account Setting),
# .../deposit-withdrawal (Get Deposit Address) and .../assets-balance (Get Account Funding Assets).
BITGET_INFO = params_key("call_implicit_get", "privateUtaGetV3AccountInfo")
BITGET_SETTINGS = params_key("call_implicit_get", "privateUtaGetV3AccountSettings")
BITGET_FUNDING = params_key("call_implicit_get", "privateUtaGetV3AccountFundingAssets", {"coin": "USDT"})


def bitget_address_key(code: str) -> str:
    return params_key(
        "call_implicit_get",
        "privateUtaGetV3AccountDepositAddress",
        {"coin": "USDT", "chain": IDS["bitget"][code]},
    )


def bitget_address(code: str, **fields) -> dict:
    """GET /api/v3/account/deposit-address: Bitget's example names the chain in lower case ("erc20")
    and answers `"tag": null`, `"url": ""`."""
    return {
        "code": "00000",
        "msg": "success",
        "requestTime": 1730189276579,
        "data": {
            "address": address("bitget", code),
            "chain": IDS["bitget"][code].lower(),
            "coin": "USDT",
            "tag": None,
            "url": "",
            **fields,
        },
    }


def bitget_info(**fields) -> dict:
    """GET /api/v3/account/info (no permission required): the key's `permType` and `permissions`."""
    return {
        "code": "00000",
        "msg": "success",
        "requestTime": 1744617600000,
        "data": {
            "userId": "UID-BITGET-1",
            "inviterId": "987654321",
            "parentId": "",
            "channelCode": "6258",
            "channel": "official",
            "ips": "203.0.113.7",
            "permType": "read-and-write",
            "permissions": ["uta_mgt", "uta_trade", "withdraw"],
            "traderType": "not_trader",
            "regisTime": "1704067200000",
            **fields,
        },
    }


def bitget_settings(mode: str = "unified", **fields) -> dict:
    """GET /api/v3/account/settings (UTA mgt. read): `accountMode` unified, hybrid, upgrading or
    switching (Bitget's example answers hybrid)."""
    return {
        "code": "00000",
        "msg": "success",
        "requestTime": 1753787749280,
        "data": {
            "uid": "UID-BITGET-1",
            "accountMode": mode,
            "assetMode": "multi_assets",
            "accountLevel": "advanced",
            "holdMode": "one_way_mode",
            "stpMode": "none",
            "deltaSwitch": "no",
            "repayMode": "manual",
            "symbolConfigList": [],
            "coinConfigList": [{"coin": "USDT", "leverage": "6"}],
            **fields,
        },
    }


def bitget_funding(available: str = str(BALANCE)) -> dict:
    """GET /api/v3/account/funding-assets?coin=USDT ("only return the coins with assets")."""
    return {
        "code": "00000",
        "msg": "success",
        "requestTime": 1750396239013,
        "data": [{"coin": "USDT", "available": available, "frozen": "0", "balance": available}],
    }


def bitget_fixtures() -> dict:
    fixtures = {
        BITGET_INFO: bitget_info(),
        BITGET_SETTINGS: bitget_settings(),
        fee_key(): {"info": {"coin": "USDT", "coinId": "2", "chains": [bitget_chain_row(c) for c in CODES]}},
        BITGET_FUNDING: bitget_funding(),
    }
    for code in CODES:
        fixtures[bitget_address_key(code)] = bitget_address(code)
    return fixtures


# --------------------------------------------------------------------------- Gate
def gate_chain_row(code: str, **fields) -> dict:
    return {
        "chain": IDS["gate"][code],
        "name_cn": IDS["gate"][code],
        "name_en": IDS["gate"][code],
        "contract_address": CONTRACTS[code],
        "is_disabled": 0,
        "is_deposit_disabled": 0,
        # The live public read of 2026-11-25 showed USDT TON with withdrawals disabled.
        "is_withdraw_disabled": 1 if code == "TON" else 0,
        "decimal": "6",
        "is_tag": 1 if code == "TON" else 0,
        "withdraw_amount_min": "10" if code == "TRC20" else "1",
        **fields,
    }


def gate_address_row(code: str, **fields) -> dict:
    return {
        "chain": IDS["gate"][code],
        "address": address("gate", code),
        "payment_id": memo("gate", code) or "",
        "payment_name": "memo" if memo("gate", code) else "",
        "obtain_failed": 0,
        **fields,
    }


def gate_withdraw_status(**fields) -> list:
    fixed = {"TRX": "1", "BSC": "0.1", "ETH": "2", "TON": "0.4"}
    return [
        {
            "currency": "USDT",
            "name": "Tether",
            "name_cn": "Tether",
            "deposit": "0",
            "withdraw_percent": "0%",
            "withdraw_fix": "1",
            "withdraw_day_limit": "500000",
            "withdraw_amount_mini": "1",
            "withdraw_day_limit_remain": "500000",
            "withdraw_eachtime_limit": "500000",
            "withdraw_fix_on_chains": fixed,
            "withdraw_percent_on_chains": dict.fromkeys(fixed, "0%"),
            **fields,
        }
    ]


def gate_set_addresses(fixtures: dict, rows: list[dict], **top) -> None:
    """Gate's address response (raw) and ccxt's per-network parse of it (gated)."""
    first = rows[0]["address"] if rows else ""
    fixtures[params_key("call_implicit_get", "privateWalletGetDepositAddress", {"currency": "USDT"})] = {
        "currency": "USDT",
        "address": first,
        "multichain_addresses": rows,
        "min_deposit_amount": "1",
        **top,
    }
    for code in CODES:
        match = [
            row for row in rows if row["chain"] == IDS["gate"][code] and str(row["obtain_failed"]) == "0"
        ]
        key = params_key("call_read_method", "fetchDepositAddress", {"network": code})
        if match:
            fixtures[key] = {
                "currency": "USDT",
                "network": code,
                "address": match[-1]["address"],
                "tag": match[-1]["payment_id"],
                "info": match[-1],
            }
        else:
            fixtures[key] = {"__error": {"code": "BAD_REQUEST", "message": "gate no address"}}


def gate_fixtures() -> dict:
    fixtures = {
        params_key("call_implicit_get", "privateAccountGetDetail"): {
            "user_id": 1667201533,
            "ip_whitelist": ["203.0.113.7"],
            "currency_pairs": [],
            "key": {"mode": 1},
            "tier": 2,
        },
        params_key("call_implicit_get", "publicWalletGetCurrencyChains", {"currency": "USDT"}): [
            gate_chain_row(code) for code in CODES
        ],
        params_key("call_implicit_get", "privateWalletGetWithdrawStatus", {"currency": "USDT"}): (
            gate_withdraw_status()
        ),
        params_key("call_read_method", "fetchBalance", {}): {"USDT": {"free": BALANCE}},
    }
    gate_set_addresses(fixtures, [gate_address_row(code) for code in CODES])
    return fixtures


# --------------------------------------------------------------------------- KuCoin
def kucoin_chain_row(code: str, **fields) -> dict:
    fees = {"TRC20": "1.5", "BEP20": "0.2", "ERC20": "3.5", "TON": "0.4"}
    return {
        "chainName": {"TRC20": "TRC20", "BEP20": "BEP20", "ERC20": "ERC20", "TON": "TON"}[code],
        "chainId": IDS["kucoin"][code],
        "withdrawalMinSize": "10",
        "depositMinSize": None,
        "withdrawFeeRate": "0",
        "withdrawalMinFee": fees[code],
        "isWithdrawEnabled": True,
        "isDepositEnabled": True,
        "confirms": 1,
        "preConfirms": 1,
        "contractAddress": CONTRACTS[code].lower() if code in ("BEP20", "ERC20") else CONTRACTS[code],
        "withdrawPrecision": 6,
        "maxWithdraw": None,
        "maxDeposit": None,
        "needTag": code == "TON",
        # A documented case that settles: a decimal rate (0) and no tier fee. The live public read of
        # 2026-11-25 had both null; kucoin_live_fee_shape() gives that.
        "depositFeeRate": "0",
        "depositTierFee": None,
        **fields,
    }


def kucoin_address(code: str, **fields) -> dict:
    return {
        "address": address("kucoin", code),
        "memo": memo("kucoin", code) or "",
        "chainId": IDS["kucoin"][code],
        "to": "MAIN",
        "expirationDate": 0,
        "currency": "USDT",
        "contractAddress": CONTRACTS[code].lower() if code in ("BEP20", "ERC20") else CONTRACTS[code],
        "chainName": code,
        **fields,
    }


def kucoin_address_key(code: str) -> str:
    return params_key(
        "call_implicit_get",
        "privateGetDepositAddresses",
        {"currency": "USDT", "chain": IDS["kucoin"][code], "version": "v3"},
    )


def kucoin_currency_key() -> str:
    return params_key("call_implicit_get", "publicGetCurrenciesCurrency", {"currency": "USDT"})


def kucoin_fixtures(*, permission: str = "General,Withdrawal", mode: str = "CLASSIC") -> dict:
    fixtures = {
        params_key("call_implicit_get", "privateGetUserApiKey"): {
            "code": "200000",
            "data": {
                "uid": "UID-KUCOIN-1",
                "permission": permission,
                "isMaster": True,
                "ipWhitelist": "203.0.113.7",
                "remark": "fundkit",
                "apiKey": "[redacted:apiKey]",
            },
        },
        params_key("call_implicit_get", "utaPrivateGetAccountMode"): {
            "code": "200000",
            "data": {"selfAccountMode": mode, "unifiedSubAccount": [], "classicSubAccount": []},
        },
        kucoin_currency_key(): {
            "code": "200000",
            "data": {"currency": "USDT", "precision": 8, "chains": [kucoin_chain_row(c) for c in CODES]},
        },
        params_key("call_read_method", "fetchBalance", {"type": "main"}): {"USDT": {"free": BALANCE}},
    }
    for code in CODES:
        fixtures[kucoin_address_key(code)] = {"code": "200000", "data": [kucoin_address(code)]}
        fixtures[kucoin_quota_key(code)] = {"code": "200000", "data": kucoin_quota(code)}
    return fixtures


def kucoin_quota_key(code: str) -> str:
    return params_key(
        "call_implicit_get",
        "privateGetWithdrawalsQuotas",
        {"currency": "USDT", "chain": IDS["kucoin"][code]},
    )


def kucoin_quota(code: str, **fields) -> dict:
    """GET /api/v1/withdrawals/quotas for USDT on one chain (KuCoin's reference shape)."""
    row = kucoin_chain_row(code)
    return {
        "currency": "USDT",
        "limitBTCAmount": "15.79590095",
        "usedBTCAmount": "0.00000000",
        "quotaCurrency": "USDT",
        "limitQuotaCurrencyAmount": "999999.00000000",
        "usedQuotaCurrencyAmount": "0",
        "remainAmount": "999999",
        "availableAmount": str(BALANCE),
        "withdrawMinFee": row["withdrawalMinFee"],
        "innerWithdrawMinFee": "0",
        "withdrawMinSize": row["withdrawalMinSize"],
        "isWithdrawEnabled": True,
        "precision": 6,
        "chain": row["chainName"],
        "reason": None,
        "lockedAmount": "0",
        **fields,
    }


def kucoin_live_fee_shape(fixtures: dict) -> None:
    """KuCoin's live public read of 2026-11-25: depositFeeRate and depositTierFee both null."""
    for chain in fixtures[kucoin_currency_key()]["data"]["chains"]:
        chain.update(depositFeeRate=None, depositTierFee=None)


# --------------------------------------------------------------------------- MEXC
def mexc_network_row(code: str, **fields) -> dict:
    fees = {"TRC20": "1", "BEP20": "0.08", "ERC20": "2.5", "TON": "0.25"}
    return {
        "coin": "USDT",
        "depositDesc": None,
        "depositEnable": True,
        "minConfirm": 1,
        "name": "Tether",
        "netWork": IDS["mexc"][code],
        "network": MEXC_NETWORKS[code],
        "withdrawEnable": True,
        "withdrawFee": fees[code],
        "withdrawIntegerMultiple": "0.000001",
        "withdrawMax": "1000000",
        "withdrawMin": "5",
        "sameAddress": False,
        "contract": CONTRACTS[code],
        "withdrawTips": None,
        "depositTips": None,
        **fields,
    }


def mexc_address_key(code: str, network: str | None = None) -> str:
    return params_key(
        "call_implicit_get",
        "spotPrivateGetCapitalDepositAddress",
        {"coin": "USDT", "network": network or MEXC_NETWORKS[code]},
    )


def mexc_address(code: str, **fields) -> dict:
    return {
        "coin": "USDT",
        "network": MEXC_NETWORKS[code],
        "address": address("mexc", code),
        "memo": memo("mexc", code),
        **fields,
    }


MEXC_KEY_INFO = params_key("call_implicit_get", "spotPrivateGetApiKeyInfo")
OWN_KEY = "__FUNDKIT_OWN_APIKEY__"


def mexc_key_info(**fields) -> dict:
    """GET /api/v3/apiKeyInfo in the shape of MEXC's "Query APIKey Info" reference (read 2026-11-29):
    `status` VALID, DELETE or FROZEN; `permissions` comma-separated; `remainingValidity` in days
    (-999 permanent, 0 expired, above 0 active); `createTime` a string."""
    return {
        "note": "fundkit",
        "apikey": OWN_KEY,
        "createTime": "2026-08-31T02:22:18.000+00:00",
        "permissions": "SPOT_ACCOUNT_READ,SPOT_WITHDRAW_READ,SPOT_WITHDRAW_WRITE",
        "remainingValidity": 66,
        "ipWhiteList": "203.0.113.7",
        "status": "VALID",
        **fields,
    }


def mexc_fixtures(*, can_withdraw: bool = True) -> dict:
    fixtures = {
        params_key("call_implicit_get", "spotPrivateGetAccount"): {
            "makerCommission": None,
            "canTrade": True,
            "canWithdraw": can_withdraw,
            "canDeposit": True,
            "updateTime": None,
            "accountType": "SPOT",
            "balances": [{"asset": "USDT", "free": str(BALANCE), "locked": "0"}],
            "permissions": ["SPOT"],
        },
        # GET /api/v3/apiKeyInfo for the session's own key: the session adds accessKey, and the fake
        # server puts that key into `apikey`, which the session then redacts.
        MEXC_KEY_INFO: mexc_key_info(),
        fee_key(): {
            "info": {"coin": "USDT", "name": "Tether", "networkList": [mexc_network_row(c) for c in CODES]}
        },
        params_key("call_read_method", "fetchBalance", {}): {"USDT": {"free": BALANCE}},
    }
    for code in CODES:
        fixtures[mexc_address_key(code)] = [mexc_address(code)]
    return fixtures


# --------------------------------------------------------------------------- WhiteBIT
# Shapes: GET /api/v4/public/assets and /api/v4/public/fee (ccxt 4.5.85 parser comments), and
# POST /api/v4/main-account/address and /main-account/balance (WhiteBIT reference, ccxt comments).
WHITEBIT_WITHDRAW_FEES = {"TRC20": "1", "BEP20": "0.05", "ERC20": "3", "TON": "0.2"}


def whitebit_asset(**fields) -> dict:
    return {
        "name": "Tether US",
        "unified_cryptoasset_id": "825",
        "can_withdraw": True,
        "can_deposit": True,
        "min_withdraw": "5",
        "max_withdraw": "0",
        "min_deposit": "1",
        "max_deposit": "0",
        "networks": {"deposits": list(CODES), "withdraws": list(CODES), "default": "ERC20"},
        "limits": {
            "deposit": {code: {"min": "1"} for code in CODES},
            "withdraw": {code: {"min": "5"} for code in CODES},
        },
        "currency_precision": "6",
        "is_memo": False,
        **fields,
    }


def whitebit_fee_row(code: str, **fields) -> dict:
    return {
        "ticker": "USDT",
        "name": "Tether US",
        "is_depositable": True,
        "is_withdrawal": True,
        "is_api_withdrawal": True,
        "is_api_depositable": True,
        "providers": [],
        "withdraw": {
            "max_amount": "0",
            "min_amount": "5",
            "fixed": WHITEBIT_WITHDRAW_FEES[code],
            "flex": None,
        },
        "deposit": {"max_amount": "0", "min_amount": "1", "fixed": None, "flex": None},
        **fields,
    }


def whitebit_address(code: str, **required) -> dict:
    account = {"address": address("whitebit", code)}
    if memo("whitebit", code):
        account["memo"] = memo("whitebit", code)
    return {
        "info": {
            "account": account,
            "required": {
                "fixedFee": "0",
                "flexFee": {"maxFee": "0", "minFee": "0", "percent": "0"},
                "maxAmount": "0",
                "minAmount": "1",
                **required,
            },
        },
        "currency": "USDT",
        "address": address("whitebit", code),
        "tag": memo("whitebit", code),
    }


def whitebit_address_key(code: str) -> str:
    return params_key("call_read_method", "fetchDepositAddress", {"network": IDS["whitebit"][code]})


WHITEBIT_ASSETS = params_key("call_implicit_get", "v4PublicGetAssets")
WHITEBIT_FEES = params_key("call_implicit_get", "v4PublicGetFee")
# The profile host's typed reads (lib/venues/typed-reads.mjs), answered raw as WhiteBIT documents them:
# POST /api/v4/main-account/balance (no ticker) and POST /api/v4/main-account/withdrawable-balance.
WHITEBIT_MAIN = params_key("fundkit_typed_read", "mainBalance")
WHITEBIT_WITHDRAWABLE = params_key("fundkit_typed_read", "withdrawableBalance")

# WhiteBIT's own example response of POST /api/v4/main-account/withdrawable-balance, verbatim
# (docs.whitebit.com/api-reference/account-wallet/withdrawable-balance, read 2026-11-28): 247.869 of
# 795.738 held back by unconfirmed deposits, assets.USDT 300.
WHITEBIT_DOCUMENTED_WITHDRAWABLE = {
    "totalBalanceStable": "795.738",
    "lockedBalanceStable": "247.869",
    "availableBalanceStable": "547.869",
    "assets": {"ETH": "0.1", "USDT": "300"},
}


def whitebit_main(balance: str = str(BALANCE), pending: str = "0") -> dict:
    """The raw main-balance answer in WhiteBIT's documented per-currency shape."""
    return {
        "BTC": {"main_balance": "0", "pending_deposit_amount": "0"},
        "USDT": {"main_balance": balance, "pending_deposit_amount": pending},
    }


def whitebit_withdrawable(
    *, usdt: str | None = "500", total: str = "5000", locked: str = "0", available: str | None = None
) -> dict:
    """A withdrawable-balance answer in WhiteBIT's documented shape; by default nothing is held back."""
    assets = {"ETH": "0.1"}
    if usdt is not None:
        assets["USDT"] = usdt
    return {
        "totalBalanceStable": total,
        "lockedBalanceStable": locked,
        "availableBalanceStable": total if available is None else available,
        "assets": assets,
    }


def whitebit_fixtures() -> dict:
    fixtures = {
        WHITEBIT_ASSETS: {"USDT": whitebit_asset(), "BTC": {"name": "Bitcoin", "currency_precision": "8"}},
        WHITEBIT_FEES: {f"USDT ({code})": whitebit_fee_row(code) for code in CODES},
        WHITEBIT_MAIN: whitebit_main(),
        WHITEBIT_WITHDRAWABLE: whitebit_withdrawable(),
    }
    for code in CODES:
        fixtures[whitebit_address_key(code)] = whitebit_address(code)
    return fixtures


# --------------------------------------------------------------------------- operator evidence
# The operator's local evidence files (lib/venues/evidence.mjs), written by the tests as the operator
# would: ~/.config/fundkit/evidence/<venue>.json, mode 600, directory 700.
EXPLORERS = {
    "TRC20": "https://tronscan.org/#/token20/",
    "BEP20": "https://bscscan.com/token/",
    "ERC20": "https://etherscan.io/token/",
    "TON": "https://tonviewer.com/",
}


def iso(seconds_ago: float = 0) -> str:
    return time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(time.time() - seconds_ago))


# The key fingerprint `fundkit evidence fingerprint <venue>` prints (lib/venues/evidence.mjs
# keyFingerprint): not secret, stable for one API key, different for a rotated or another key.
def key_fingerprint(exchange: str, api_key: str) -> str:
    text = f"fundkit key fingerprint v1\n{exchange}\n{api_key}"
    return "fk1:" + hashlib.sha256(text.encode()).hexdigest()[:32]


def doppler_fingerprint(exchange: str, config: dict | None = None) -> str:
    return key_fingerprint(exchange, (config or DOPPLER_CONFIG)[f"{exchange.upper()}_APIKEY"])


ROLES_BOTH = ("source", "deposit-only")
# Gate's key check (privateAccountGetDetail) answers user_id: the Gate fixture's (gate_fixtures).
GATE_UID = "1667201533"


def binding(
    exchange: str,
    *,
    fingerprint: str | None = None,
    roles=ROLES_BOTH,
    platform: str,
    account_id: str | None = None,
    age: float = 60,
) -> dict:
    account = {"platform": platform, "label": "operator's main account (synthetic)"}
    if account_id is not None:
        account["id"] = account_id
    return {
        "keyFingerprint": fingerprint or doppler_fingerprint(exchange),
        "roles": list(roles),
        "account": account,
        "source": f"fundkit evidence fingerprint {exchange} (Doppler fundkit-test/prd)",
        "boundAt": iso(age),
    }


def whitebit_account(
    *,
    jurisdiction: str = "UA",
    age: float = 60,
    fingerprint: str | None = None,
    roles=ROLES_BOTH,
) -> dict:
    """The one-time enrollment facts of one WhiteBIT account: entity, contract pins, key right and the
    account's withdrawal allowlist setting (off by default)."""
    pins = [
        {
            "network": code,
            "direction": direction,
            "contract": CONTRACTS[code],
            "explorer": EXPLORERS[code] + CONTRACTS[code],
            "source": "WhiteBIT Wallet > USDT > network chain icon (help article 16546110583965)",
            "pinnedAt": iso(age),
        }
        for code in CODES
        for direction in ("deposit", "withdraw")
    ]
    return {
        "binding": binding(
            "whitebit", fingerprint=fingerprint, roles=roles, platform="WhiteBIT.com", age=age
        ),
        "entity": {
            "name": "WhiteBIT.com",
            "jurisdiction": jurisdiction,
            "source": "WhiteBIT account verification page",
            "checkedAt": iso(age),
        },
        "contracts": pins,
        "key": {
            "withdraw": True,
            "source": "whitebit.com/settings/api (API key settings)",
            "checkedAt": iso(age),
            # WhiteBIT's account allowlist (Settings > Allowlist, help article 33181700172061).
            "addressAllowlist": {"enabled": False},
        },
    }


def whitebit_allowlist_entry(venue: str, code: str) -> dict:
    """One row of WhiteBIT's withdrawal allowlist as the operator copies it: the destination's address."""
    entry = {"network": code, "address": address(venue, code)}
    if memo(venue, code):
        entry["memo"] = memo(venue, code)
    return entry


def whitebit_evidence(*, accounts: list | None = None, **account) -> dict:
    return {
        "version": 2,
        "venue": "whitebit",
        "writtenBy": "operator (synthetic test record)",
        "accounts": accounts or [whitebit_account(**account)],
    }


def gate_account(
    *,
    withdraw: bool = True,
    age: float = 60,
    fingerprint: str | None = None,
    roles=ROLES_BOTH,
    account_id: str = GATE_UID,
) -> dict:
    return {
        "binding": binding(
            "gate", fingerprint=fingerprint, roles=roles, platform="Gate", account_id=account_id, age=age
        ),
        "key": {"withdraw": withdraw, "source": "Gate API key management page", "checkedAt": iso(age)},
    }


def gate_evidence(*, accounts: list | None = None, **account) -> dict:
    return {
        "version": 2,
        "venue": "gate",
        "writtenBy": "operator (synthetic test record)",
        "accounts": accounts or [gate_account(**account)],
    }


def legacy_evidence(venue: str) -> dict:
    """A version 1 file as round 4 documented it: facts at the top level, bound to no key."""
    record = whitebit_account() if venue == "whitebit" else gate_account()
    record.pop("binding")
    if venue == "whitebit":
        record["withdrawable"] = {
            "USDT": "500",
            "pendingDeposit": "0",
            "availableBalanceStable": {"value": "5000", "unit": "USDT"},
            "source": "POST /api/v4/main-account/withdrawable-balance",
            "readAt": iso(60),
        }
    return {"version": 1, "venue": venue, "writtenBy": "operator (synthetic test record)", **record}


def all_evidence() -> dict:
    return {"whitebit": whitebit_evidence(), "gate": gate_evidence()}


def evidence_file(home: Path, venue: str) -> Path:
    return home / ".config" / "fundkit" / "evidence" / f"{venue}.json"


def write_evidence(home: Path, venue: str, data: dict, mode: int = 0o600) -> Path:
    """Write one evidence file as the operator would: mode 600 in a directory with mode 700."""
    path = evidence_file(home, venue)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.parent.chmod(0o700)
    path.unlink(missing_ok=True)
    path.write_text(json.dumps(data, indent=1))
    path.chmod(mode)
    return path


# --------------------------------------------------------------------------- all eight
def recipient_of(venue: str, code: str) -> tuple[str, str | None]:
    """The deposit address and memo each venue's fixture answers on one chain."""
    if venue == "binance":
        return {
            "BEP20": (BINANCE_BSC, None),
            "ERC20": (BINANCE_BSC, None),
            "TRC20": (BINANCE_TRX, None),
            "TON": (BINANCE_TON, BINANCE_TON_MEMO),
        }[code]
    if venue == "bybit" and code in ("BEP20", "ERC20"):
        return BYBIT_BSC, None
    return address(venue, code), memo(venue, code)


GATE_SAVED_PAGE_SIZE = 100  # Gate's saved_address `limit`: "Maximum number returned, up to 100"


def gate_saved_key(code: str, page: int = 1) -> str:
    """One page of Gate's GET /wallet/saved_address, as fundkit asks for it (the largest page size)."""
    return params_key(
        "call_implicit_get",
        "privateWalletGetSavedAddress",
        {
            "currency": "USDT",
            "chain": IDS["gate"][code],
            "limit": str(GATE_SAVED_PAGE_SIZE),
            "page": str(page),
        },
    )


def gate_saved_pages(fixtures: dict, code: str, pages: list) -> None:
    """Gate's address book for one chain as consecutive pages (each a list, or an answer such as an error)."""
    for key in [key for key in fixtures if key.startswith(gate_saved_key(code, 1).rsplit('"page"', 1)[0])]:
        del fixtures[key]
    for number, rows in enumerate(pages, start=1):
        fixtures[gate_saved_key(code, number)] = rows


def gate_filler_rows(code: str, count: int, *, start: int = 0) -> list:
    """Verified saved addresses of other recipients (never one of the venues' own addresses)."""
    return [
        {
            "currency": "USDT",
            "chain": IDS["gate"][code],
            "address": address(f"other-{start + n}", code),
            "name": f"other {start + n}",
            "tag": "",
            "verified": "1",
        }
        for n in range(count)
    ]


def gate_saved_row(venue: str, code: str, **fields) -> dict:
    """One row of Gate's GET /wallet/saved_address (gateapi SavedAddress: currency, chain, address,
    name, tag, verified), for a destination venue's own address."""
    addr, tag = recipient_of(venue, code)
    return {
        "currency": "USDT",
        "chain": IDS["gate"][code],
        "address": addr,
        "name": f"{venue} {code}",
        "tag": tag or "",
        "verified": "1",
        **fields,
    }


def gate_save_recipients(fixtures: dict) -> None:
    """Gate's verified withdrawal address book holds every other venue's address on every chain."""
    for code in CODES:
        fixtures[gate_saved_key(code)] = [gate_saved_row(venue, code) for venue in VENUES if venue != "gate"]


def all_venue_fixtures() -> dict:
    fixtures = {
        "binance": binance_all_chains(),
        "bybit": bybit_all_chains(),
        "okx": okx_fixtures(),
        "bitget": bitget_fixtures(),
        "gate": gate_fixtures(),
        "kucoin": kucoin_fixtures(),
        "mexc": mexc_fixtures(),
        "whitebit": whitebit_fixtures(),
    }
    gate_save_recipients(fixtures["gate"])
    return fixtures


def mutated(fixtures: dict, venue: str, change) -> dict:
    """A deep copy of all fixtures with `change(venue_fixtures)` applied to one venue."""
    result = copy.deepcopy(fixtures)
    change(result[venue])
    return result
