"""Eligibility stays strict where a route could otherwise look ready or send on stale facts.

Each class reproduces one review finding through the public tools (fundkit_transfer_prepare,
fundkit_deposit_address, fundkit_transfer_confirm) on the synthetic ccxt-mcp, and keeps the eligible
fixtures of tests/venue_fixtures.py ready:

- operator evidence changed while the confirmation card is open (both accounts);
- WhiteBIT withdrawable figures that contradict each other, and the zero-lock rounding;
- WhiteBIT public payloads too large for ccxt-mcp's serialization;
- OKX's 24 h withdrawal quota in USD;
- KuCoin's signed withdrawal quota and its deposit cap;
- MEXC apiKeyInfo identity and validity;
- Bitget's unified-account (UTA) answers;
- OKX's quota and valuation read again right before the withdrawal;
- WhiteBIT's two deposit minimums;
- WhiteBIT's entity jurisdiction;
- Gate's saved (verified) withdrawal address.

Nothing is sent unless a case approves a card on purpose; no case uses a real account or key.
"""

from __future__ import annotations

import json

from tests.native_support import fee_key, params_key
from tests.test_evidence_binding import BindingTestCase
from tests.test_venues import AMOUNT, OKX_CURRENCIES
from tests.venue_fixtures import (
    BITGET_FUNDING,
    BITGET_INFO,
    BITGET_SETTINGS,
    MEXC_KEY_INFO,
    OKX_FUNDING,
    OKX_TRADING,
    OKX_VALUATION,
    OWN_KEY,
    WHITEBIT_ASSETS,
    WHITEBIT_FEES,
    WHITEBIT_MAIN,
    WHITEBIT_WITHDRAWABLE,
    address,
    bitget_address,
    bitget_address_key,
    bitget_funding,
    bitget_info,
    bitget_settings,
    gate_saved_key,
    gate_saved_row,
    kucoin_currency_key,
    kucoin_quota_key,
    mexc_key_info,
    whitebit_address_key,
    whitebit_allowlist_entry,
    whitebit_asset,
    whitebit_fee_row,
    whitebit_main,
    whitebit_withdrawable,
)


class CardOpenEvidenceTests(BindingTestCase):
    """Evidence the plan relied on is checked again after the approval, right before the withdrawal."""

    def confirm_changing(self, source: str, destination: str, change) -> tuple[dict, object]:
        self.host_t3.close()

        def while_open(_params):
            change()
            return "approve"

        host = self.host_t3 = self.t3(decisions=[while_open])
        body, _, _ = host.tool_full(
            "fundkit_transfer_prepare",
            {"from": source, "to": destination, "amount": AMOUNT, "network": "BEP20"},
            timeout=120,
        )
        self.assertEqual(body.get("status"), "ready", body)
        result = self.confirm(host, body["planId"])
        return result, host

    def test_evidence_changed_while_the_card_is_open_sends_nothing(self):
        listed = {"enabled": True, "entries": [whitebit_allowlist_entry("okx", "BEP20")]}
        cases = {
            "WhiteBIT source allowlist off -> on, empty": (
                "whitebit",
                "okx",
                lambda: self.set_evidence(
                    "whitebit",
                    lambda d: d["key"].update(addressAllowlist={"enabled": True, "entries": []}),
                ),
            ),
            "WhiteBIT source allowlist on -> on without the recipient": (
                "whitebit",
                "okx",
                lambda: self.set_evidence(
                    "whitebit",
                    lambda d: d["key"]["addressAllowlist"].update(entries=[]),
                ),
            ),
            "WhiteBIT destination entity moved to an excluded jurisdiction": (
                "okx",
                "whitebit",
                lambda: self.set_evidence("whitebit", lambda d: d["entity"].update(jurisdiction="DE")),
            ),
            "WhiteBIT destination contract pin re-sourced": (
                "okx",
                "whitebit",
                lambda: self.set_evidence(
                    "whitebit",
                    lambda d: [
                        pin.update(source="edited while the card was open")
                        for pin in d["contracts"]
                        if pin["network"] == "BEP20" and pin["direction"] == "deposit"
                    ],
                ),
            ),
            "Gate source key right withdrawn": (
                "gate",
                "okx",
                lambda: self.set_evidence("gate", lambda d: d["key"].update(withdraw=False)),
            ),
        }
        for name, (source, destination, change) in cases.items():
            with self.subTest(case=name):
                self.reset()
                if name.startswith("WhiteBIT source allowlist on"):
                    self.set_evidence("whitebit", lambda d: d["key"].update(addressAllowlist=listed))
                before = len(self.dispatches())
                result, host = self.confirm_changing(source, destination, change)
                self.assertEqual(len(host.cards), 1, result)
                self.assertEqual(result["status"], "not-sent", result)
                self.assertEqual(result["reason"], "OPERATOR_EVIDENCE_CHANGED", result)
                self.assertEqual(result.get("when"), "after the approval", result)
                self.assertEqual(len(self.dispatches()), before)
        self.assertEqual(self.dispatches(), [])

    def test_unchanged_evidence_still_sends_once(self):
        result, host = self.confirm_changing("whitebit", "okx", lambda: None)
        self.assertEqual(result["status"], "sent", result)
        self.assertEqual(len(self.dispatches()), 1)
        self.assertEqual(len(host.cards), 1)


class WhiteBitWithdrawableStrictTests(BindingTestCase):
    """WhiteBIT's withdrawable figures: contradictions hold, the zero-lock case keeps its margins."""

    def set_answers(self, *, withdrawable: dict, main: dict) -> None:
        def change(fixtures):
            fixtures[WHITEBIT_WITHDRAWABLE] = withdrawable
            fixtures[WHITEBIT_MAIN] = main

        self.set_venue("whitebit", change)
        self.fresh_host()

    def test_figures_that_contradict_each_other_hold(self):
        cases = {
            "USDT on main and in assets, every stable figure 0": (
                whitebit_main("25"),
                whitebit_withdrawable(usdt="25", total="0", locked="0", available="0"),
            ),
            "USDT on main only, every stable figure 0": (
                whitebit_main("25"),
                {
                    "totalBalanceStable": "0",
                    "lockedBalanceStable": "0",
                    "availableBalanceStable": "0",
                    "assets": {},
                },
            ),
            "held plus available above the total": (
                whitebit_main("500"),
                whitebit_withdrawable(usdt="500", total="1000", locked="600", available="600"),
            ),
        }
        for name, (main, withdrawable) in cases.items():
            with self.subTest(case=name):
                self.set_answers(withdrawable=withdrawable, main=main)
                body = self.prepare("whitebit", "okx", network="BEP20")
                self.assertEqual(body.get("status"), "hold", body)
                self.assertEqual([r["code"] for r in body["reasons"]], ["WITHDRAWABLE_UNREADABLE"], body)
        self.assert_nothing_sent()

    def test_nothing_held_back_still_keeps_the_rounding_margin(self):
        """lockedBalanceStable 0 and available = total: no 1:1, the bound stays below the main balance."""
        self.set_answers(
            main=whitebit_main("25"),
            withdrawable=whitebit_withdrawable(usdt="25", total="25", locked="0"),
        )
        body = self.prepare("whitebit", "okx", network="BEP20")
        self.assertEqual(body.get("status"), "hold", body)
        self.assertEqual([r["code"] for r in body["reasons"]], ["WITHDRAWABLE_ACCOUNT_CAP_UNPROVEN"], body)
        # (25 - 1) * 25 / (25 + 1) = 23.0769...: 23 is proven, the whole main balance is not.
        body = self.prepare("whitebit", "okx", network="BEP20", amount="23")
        self.assertEqual(body.get("status"), "ready", body)
        self.assertTrue(
            body["plan"]["withdrawable"].startswith("23.076923076923 USDT proven withdrawable"), body
        )
        self.assert_nothing_sent()

    def test_eligible_fixture_stays_ready_with_the_margin(self):
        body = self.prepare("whitebit", "okx", network="BEP20")
        self.assertEqual(body.get("status"), "ready", body)
        # (5000 - 1) * 812.44 / (5000 + 1), rounded down to 1e-12.
        bound = (4999 * 81244 * 10**10) // 5001
        text = f"{bound // 10**12}.{bound % 10**12:012d}".rstrip("0")
        self.assertIn(f"account bound {text}", body["plan"]["withdrawable"])
        self.assert_nothing_sent()


def unrelated_whitebit_rows(count: int = 600) -> tuple[dict, dict]:
    """`count` other currencies in WhiteBIT's public assets and fee lists (about 206 KB of fee rows)."""
    assets = {}
    fees = {}
    for index in range(count):
        ticker = f"TKN{index:04d}"
        assets[ticker] = whitebit_asset(name=f"Token {index}")
        fees[f"{ticker} (ERC20)"] = whitebit_fee_row("ERC20", ticker=ticker, name=f"Token {index}")
    return assets, fees


class WhiteBitLargePublicListTests(BindingTestCase):
    """WhiteBIT's public lists are narrowed to USDT inside the profile before ccxt-mcp serializes them."""

    def large_lists(self, *, usdt_first: bool) -> None:
        assets, fees = unrelated_whitebit_rows()

        def change(fixtures):
            usdt_assets = {"USDT": fixtures[WHITEBIT_ASSETS]["USDT"]}
            usdt_fees = {key: row for key, row in fixtures[WHITEBIT_FEES].items() if key.startswith("USDT (")}
            if usdt_first:
                fixtures[WHITEBIT_ASSETS] = {**usdt_assets, **assets}
                fixtures[WHITEBIT_FEES] = {**usdt_fees, **fees}
            else:
                fixtures[WHITEBIT_ASSETS] = {**assets, **usdt_assets}
                fixtures[WHITEBIT_FEES] = {**fees, **usdt_fees}

        self.set_venue("whitebit", change)
        self.assertGreater(len(json.dumps(self.fixtures["whitebit"][WHITEBIT_FEES])), 200_000)
        self.fresh_host()

    def test_large_lists_keep_both_directions_ready(self):
        for usdt_first in (True, False):
            with self.subTest(usdt_first=usdt_first):
                self.reset()
                self.large_lists(usdt_first=usdt_first)
                out = self.prepare("whitebit", "okx", network="BEP20")
                self.assertEqual(out.get("status"), "ready", out)
                self.assertEqual(out["plan"]["fee"], "0.05 USDT (included)")
                inbound = self.prepare("okx", "whitebit", network="BEP20")
                self.assertEqual(inbound.get("status"), "ready", inbound)
                body, is_error = self.address("whitebit", "BEP20")
                self.assertFalse(is_error, body)
                self.assertEqual(body.get("status"), "verified", body)
        self.assert_nothing_sent()

    def test_narrowed_lists_stay_strict(self):
        cases = {
            "USDT fee row for another ticker": (
                lambda f: f[WHITEBIT_FEES]["USDT (BEP20)"].update(ticker="USDC"),
                "WRONG_COIN",
            ),
            "no USDT fee row for the network": (lambda f: f[WHITEBIT_FEES].pop("USDT (BEP20)"), "NO_ROW"),
            "no USDT asset": (lambda f: f[WHITEBIT_ASSETS].pop("USDT"), "BAD_RESPONSE"),
        }
        for name, (change, code) in cases.items():
            with self.subTest(case=name):
                self.reset()
                self.large_lists(usdt_first=False)
                self.set_venue("whitebit", change)
                for source, destination in (("whitebit", "okx"), ("okx", "whitebit")):
                    body = self.prepare(source, destination, network="BEP20")
                    self.assertEqual(body.get("status"), "hold", body)
                    self.assertEqual([r["code"] for r in body["reasons"]], [code], body)
        self.assert_nothing_sent()


class OkxWithdrawalQuotaTests(BindingTestCase):
    """OKX's 24 h quota is in USD: a USDT amount fits it only through OKX's own USD valuation."""

    def okx(self, *, quota=None, valuation=None, trading=None, balances=None, drop=()) -> None:
        def change(fixtures):
            for row in fixtures[OKX_CURRENCIES]["data"]:
                if quota is not None:
                    row.update(quota)
                for field in drop:
                    row.pop(field, None)
            if valuation is not None:
                fixtures[OKX_VALUATION] = valuation
            if trading is not None:
                fixtures[OKX_TRADING] = trading
            if balances is not None:
                fixtures[OKX_FUNDING] = balances

        self.set_venue("okx", change)
        self.fresh_host()

    def held(self, amount: str = AMOUNT) -> list[str]:
        body = self.prepare("okx", "binance", network="BEP20", amount=amount)
        self.assertEqual(body.get("status"), "hold", body)
        return [reason["code"] for reason in body["reasons"]]

    def test_usd_quota_is_not_taken_as_usdt(self):
        # 25 USD left: with OKX valuing funding at 812.52 USD for 812.44 USDT, 25 USDT (plus fee) is
        # not proven to fit; the bound is (25 - 1 - (0 + 1)) * 812.44 / (812.52 + 0.01).
        self.okx(quota={"wdQuota": "25", "usedWdQuota": "0"})
        self.assertEqual(self.held(), ["WITHDRAW_QUOTA_UNPROVEN"])
        body = self.prepare("okx", "binance", network="BEP20", amount="20")
        self.assertEqual(body.get("status"), "ready", body)
        self.assert_nothing_sent()

    def test_missing_or_unreadable_quota_figures_hold(self):
        cases = {
            "usedWdQuota missing": {"drop": ("usedWdQuota",)},
            "usedWdQuota empty": {"quota": {"usedWdQuota": ""}},
            "wdQuota missing": {"drop": ("wdQuota",)},
            "valuation read fails": {"valuation": {"__error": {"code": "EXCHANGE_ERROR", "message": "x"}}},
            "valuation in no USD figure": {"valuation": {"code": "0", "data": [{"details": {}}]}},
            "funding valued 0 with USDT on it": {
                "valuation": {"code": "0", "data": [{"details": {"funding": "0"}, "totalBal": "0"}]}
            },
        }
        for name, change in cases.items():
            with self.subTest(case=name):
                self.reset()
                self.okx(**change)
                self.assertEqual(self.held(), ["WITHDRAW_QUOTA_UNREADABLE"])
        self.assert_nothing_sent()

    def test_trading_usdt_valuation_also_bounds_the_unit(self):
        """Funding mostly other assets: OKX's own eqUsd of USDT on the trading account bounds one USDT."""
        rich = {"code": "0", "data": [{"details": {"funding": "100000"}, "totalBal": "100000"}]}
        self.okx(quota={"wdQuota": "25", "usedWdQuota": "0"}, valuation=rich)
        self.assertEqual(self.held("20"), ["WITHDRAW_QUOTA_UNPROVEN"])
        trading = {"code": "0", "data": [{"details": [{"ccy": "USDT", "eq": "100", "eqUsd": "100.01"}]}]}
        self.okx(trading=trading)
        body = self.prepare("okx", "binance", network="BEP20", amount="20")
        self.assertEqual(body.get("status"), "ready", body)
        self.assert_nothing_sent()

    def test_eligible_fixture_is_ready_with_the_bound_shown(self):
        body = self.prepare("okx", "binance", network="BEP20")
        self.assertEqual(body.get("status"), "ready", body)
        self.assertTrue(body["plan"]["withdrawQuota"].endswith("USDT)"), body["plan"])
        self.assertIn("wdQuota 10000000 USD, used 0 USD", body["plan"]["withdrawQuota"])
        self.assert_nothing_sent()


class KuCoinQuotaAndCapTests(BindingTestCase):
    """KuCoin: the signed withdrawal quota per asset and chain, and the deposit cap per chain."""

    def quota(self, code: str = "BEP20", **fields) -> None:
        self.set_venue("kucoin", lambda f: f[kucoin_quota_key(code)]["data"].update(fields))
        self.fresh_host()

    def held(self, **extra) -> list[str]:
        body = self.prepare("kucoin", "okx", network="BEP20", **extra)
        self.assertEqual(body.get("status"), "hold", body)
        return [reason["code"] for reason in body["reasons"]]

    def test_quota_holds_even_with_a_healthy_main_balance_and_coin_row(self):
        cases = {
            "isWithdrawEnabled false": ({"isWithdrawEnabled": False}, "WITHDRAW_DISABLED"),
            "availableAmount 0": ({"availableAmount": "0"}, "INSUFFICIENT_BALANCE"),
            "availableAmount below the debit": ({"availableAmount": "25.1"}, "INSUFFICIENT_BALANCE"),
            "remainAmount 0": ({"remainAmount": "0"}, "ABOVE_WITHDRAW_MAX"),
            "withdrawMinFee differs from the coin row": ({"withdrawMinFee": "0.8"}, "FEE_NOT_EXACT"),
            "withdrawMinSize above the amount": ({"withdrawMinSize": "30"}, "BELOW_WITHDRAW_MIN"),
            "another chain": ({"chain": "ERC20"}, "WRONG_CHAIN"),
            "another currency": ({"currency": "USDC"}, "WRONG_COIN"),
            "availableAmount not a decimal": ({"availableAmount": None}, "SOURCE_FIELDS"),
        }
        for name, (fields, code) in cases.items():
            with self.subTest(case=name):
                self.reset()
                self.quota(**fields)
                self.assertEqual(self.held(), [code])
        self.assert_nothing_sent()

    def test_failed_quota_read_holds(self):
        self.set_venue(
            "kucoin",
            lambda f: f.update(
                {kucoin_quota_key("BEP20"): {"__error": {"code": "EXCHANGE_ERROR", "message": "x"}}}
            ),
        )
        self.fresh_host()
        self.assertEqual(self.held(), ["SOURCE_FIELDS"])
        self.assert_nothing_sent()

    def test_quota_is_read_with_currency_and_chain(self):
        body = self.prepare("kucoin", "okx", network="BEP20")
        self.assertEqual(body.get("status"), "ready", body)
        calls = [
            call["args"]
            for call in self.calls()
            if call["args"].get("method") == "privateGetWithdrawalsQuotas"
        ]
        self.assertEqual(calls[-1]["params"], {"currency": "USDT", "chain": "bsc"})
        self.assert_nothing_sent()

    def test_deposit_cap_blocks_a_larger_possible_credit(self):
        def cap(value):
            def change(f):
                for chain in f[kucoin_currency_key()]["data"]["chains"]:
                    chain["maxDeposit"] = value

            return change

        self.set_venue("kucoin", cap("2"))
        self.fresh_host()
        body = self.prepare("okx", "kucoin", network="BEP20")
        self.assertEqual(body.get("status"), "hold", body)
        self.assertEqual([r["code"] for r in body["reasons"]], ["ABOVE_DEPOSIT_MAX"], body)
        # At or below the cap (credit at most 2): planned.
        body = self.prepare("okx", "kucoin", network="BEP20", amount="1.98")
        self.assertEqual(body.get("status"), "ready", body)
        self.set_venue("kucoin", cap("two"))
        self.fresh_host()
        body = self.prepare("okx", "kucoin", network="BEP20")
        self.assertEqual([r["code"] for r in body["reasons"]], ["DESTINATION_FIELD_UNREADABLE"], body)
        self.assert_nothing_sent()


GATE_CHAINS = params_key("call_implicit_get", "publicWalletGetCurrencyChains", {"currency": "USDT"})
FOREIGN_MEXC_KEY = "mx0vglFOREIGNKEY0123456789abcdef"


class MexcKeyInfoTests(BindingTestCase):
    """MEXC apiKeyInfo: the one valid entry about this key decides; frozen, expired or foreign hold."""

    def right(self, answer) -> dict:
        self.set_venue("mexc", lambda f: f.update({MEXC_KEY_INFO: answer}))
        self.fresh_host()
        return self.prepare("mexc", "binance", network="BEP20")

    def codes(self, body: dict) -> list[str]:
        self.assertEqual(body.get("status"), "hold", body)
        return [reason["code"] for reason in body["reasons"]]

    def test_matching_identity_in_either_field_shape_wins(self):
        accessed = mexc_key_info()
        accessed["accessKey"] = accessed.pop("apikey")
        cases = {
            "apikey": mexc_key_info(),
            "accessKey": accessed,
            "both fields, the same own key": mexc_key_info(accessKey=OWN_KEY),
            "a list with another key first": [mexc_key_info(apikey=FOREIGN_MEXC_KEY), mexc_key_info()],
        }
        for name, answer in cases.items():
            with self.subTest(case=name):
                body = self.right(answer)
                self.assertEqual(body.get("status"), "ready", body)
                self.assertNotIn(FOREIGN_MEXC_KEY, json.dumps(body))
        self.assert_nothing_sent()

    def test_frozen_expired_invalid_or_foreign_keys_hold(self):
        cases = {
            "status FROZEN": (mexc_key_info(status="FROZEN"), "SOURCE_KEY_CANNOT_WITHDRAW"),
            "remainingValidity 0": (mexc_key_info(remainingValidity=0), "SOURCE_KEY_CANNOT_WITHDRAW"),
            # Not a documented value (-999 is permanent, 0 expired): unknown, never a right.
            "remainingValidity negative": (mexc_key_info(remainingValidity=-1), "SOURCE_KEY_RIGHT_UNKNOWN"),
            "remainingValidity not a number": (
                mexc_key_info(remainingValidity="soon"),
                "SOURCE_KEY_RIGHT_UNKNOWN",
            ),
            "status unknown": (mexc_key_info(status=7), "SOURCE_KEY_RIGHT_UNKNOWN"),
            "status missing": (
                {k: v for k, v in mexc_key_info().items() if k != "status"},
                "SOURCE_KEY_RIGHT_UNKNOWN",
            ),
            "own apikey, foreign accessKey": (
                mexc_key_info(accessKey=FOREIGN_MEXC_KEY),
                "SOURCE_KEY_RIGHT_UNKNOWN",
            ),
            "foreign key only, in accessKey": (
                {
                    **{k: v for k, v in mexc_key_info().items() if k != "apikey"},
                    "accessKey": FOREIGN_MEXC_KEY,
                },
                "SOURCE_KEY_RIGHT_UNKNOWN",
            ),
            "no identity field": (
                {k: v for k, v in mexc_key_info().items() if k != "apikey"},
                "SOURCE_KEY_RIGHT_UNKNOWN",
            ),
            "two entries for this key": ([mexc_key_info(), mexc_key_info()], "SOURCE_KEY_RIGHT_UNKNOWN"),
        }
        for name, (answer, code) in cases.items():
            with self.subTest(case=name):
                body = self.right(answer)
                self.assertEqual(self.codes(body), [code], body)
                self.assertNotIn(FOREIGN_MEXC_KEY, json.dumps(body))
        self.assert_nothing_sent()


class MexcKeyStatusTests(BindingTestCase):
    """MEXC documents apiKeyInfo `status` as VALID, DELETE or FROZEN and `remainingValidity` in days
    (-999 permanent, 0 expired, above 0 active): only VALID with a documented validity qualifies."""

    def right(self, answer) -> dict:
        self.set_venue("mexc", lambda f: f.update({MEXC_KEY_INFO: answer}))
        self.fresh_host()
        return self.prepare("mexc", "binance", network="BEP20")

    def test_documented_valid_keys_qualify(self):
        cases = {
            "VALID, 66 days left (the reference example)": mexc_key_info(),
            "VALID, permanent (-999)": mexc_key_info(remainingValidity=-999),
            "VALID, 1 day left": mexc_key_info(remainingValidity=1),
            "VALID, days as a decimal string": mexc_key_info(remainingValidity="66"),
            "permissions as a list": mexc_key_info(permissions=["SPOT_ACCOUNT_READ", "SPOT_WITHDRAW_WRITE"]),
        }
        for name, answer in cases.items():
            with self.subTest(case=name):
                body = self.right(answer)
                self.assertEqual(body.get("status"), "ready", body)
        self.assert_nothing_sent()

    def test_explicit_negative_or_undocumented_status_and_validity_hold(self):
        without_validity = {k: v for k, v in mexc_key_info().items() if k != "remainingValidity"}
        cases = {
            "DELETE": (mexc_key_info(status="DELETE"), "SOURCE_KEY_CANNOT_WITHDRAW"),
            "FROZEN": (mexc_key_info(status="FROZEN"), "SOURCE_KEY_CANNOT_WITHDRAW"),
            "expired (0 days)": (mexc_key_info(remainingValidity=0), "SOURCE_KEY_CANNOT_WITHDRAW"),
            "status 1": (mexc_key_info(status=1), "SOURCE_KEY_RIGHT_UNKNOWN"),
            "status '1'": (mexc_key_info(status="1"), "SOURCE_KEY_RIGHT_UNKNOWN"),
            "status NORMAL": (mexc_key_info(status="NORMAL"), "SOURCE_KEY_RIGHT_UNKNOWN"),
            "status ACTIVE": (mexc_key_info(status="ACTIVE"), "SOURCE_KEY_RIGHT_UNKNOWN"),
            "status ENABLED": (mexc_key_info(status="ENABLED"), "SOURCE_KEY_RIGHT_UNKNOWN"),
            "status valid (lower case)": (mexc_key_info(status="valid"), "SOURCE_KEY_RIGHT_UNKNOWN"),
            "status empty": (mexc_key_info(status=""), "SOURCE_KEY_RIGHT_UNKNOWN"),
            "remainingValidity -1": (mexc_key_info(remainingValidity=-1), "SOURCE_KEY_RIGHT_UNKNOWN"),
            "remainingValidity -998": (mexc_key_info(remainingValidity=-998), "SOURCE_KEY_RIGHT_UNKNOWN"),
            "remainingValidity 1.5": (mexc_key_info(remainingValidity=1.5), "SOURCE_KEY_RIGHT_UNKNOWN"),
            "remainingValidity missing": (without_validity, "SOURCE_KEY_RIGHT_UNKNOWN"),
            "remainingValidity null": (mexc_key_info(remainingValidity=None), "SOURCE_KEY_RIGHT_UNKNOWN"),
            "remainingValidity true": (mexc_key_info(remainingValidity=True), "SOURCE_KEY_RIGHT_UNKNOWN"),
        }
        for name, (answer, code) in cases.items():
            with self.subTest(case=name):
                body = self.right(answer)
                self.assertEqual(body.get("status"), "hold", body)
                self.assertEqual([reason["code"] for reason in body["reasons"]], [code], body)
        self.assert_nothing_sent()


class OkxQuotaRecheckTests(BindingTestCase):
    """OKX's USD quota and the valuation behind it are read again in the plan profile before the card
    and after the approval, right before the withdrawal: a change in the quota figures the card showed,
    a debit the new figures no longer prove, or a failed read sends nothing and shows no second card."""

    def okx(self, *, quota=None, valuation=None, balances=None, row=None) -> None:
        def change(fixtures):
            for entry in fixtures[OKX_CURRENCIES]["data"]:
                if quota is not None:
                    entry.update(quota)
                if row is not None and entry["chain"] == "USDT-BSC":
                    entry.update(row)
            if valuation is not None:
                fixtures[OKX_VALUATION] = valuation
            if balances is not None:
                fixtures[OKX_FUNDING] = balances

        self.set_venue("okx", change)

    def prepared(self, decisions, amount: str = AMOUNT):
        self.host_t3.close()
        host = self.host_t3 = self.t3(decisions=decisions)
        body, _, _ = host.tool_full(
            "fundkit_transfer_prepare",
            {"from": "okx", "to": "binance", "amount": amount, "network": "BEP20"},
            timeout=120,
        )
        self.assertEqual(body.get("status"), "ready", body)
        return host, body

    def confirm_changing(self, change, amount: str = AMOUNT) -> tuple[dict, object]:
        def while_open(_params):
            change()
            return "approve"

        host, body = self.prepared([while_open], amount)
        return self.confirm(host, body["planId"]), host

    def assert_not_sent(self, result: dict, host, *, when: str, cards: int, inner: str) -> None:
        self.assertEqual(len(host.cards), cards, result)
        self.assertEqual((result["status"], result["reason"]), ("not-sent", "SOURCE_RECHECK_FAILED"), result)
        self.assertEqual(result.get("when"), when, result)
        self.assertTrue(result["detail"].startswith(inner), result)

    def test_changed_or_insufficient_after_the_approval_sends_nothing(self):
        many = {"code": "0", "data": [{"details": {"funding": "1000"}, "totalBal": "1000"}]}
        cases = {
            "usedWdQuota went up": (
                {},
                lambda: self.okx(quota={"usedWdQuota": "1"}),
                AMOUNT,
                "WITHDRAW_QUOTA_CHANGED",
            ),
            "wdQuota went down": (
                {},
                lambda: self.okx(quota={"wdQuota": "9000000"}),
                AMOUNT,
                "WITHDRAW_QUOTA_CHANGED",
            ),
            "the valuation no longer proves the debit": (
                {"quota": {"wdQuota": "25", "usedWdQuota": "0"}},
                lambda: self.okx(valuation=many),
                "20",
                "WITHDRAW_QUOTA_UNPROVEN",
            ),
            "funding USDT below the debit": (
                {},
                lambda: self.okx(
                    balances={
                        "code": "0",
                        "data": [{"ccy": "USDT", "bal": "10", "frozenBal": "0", "availBal": "10"}],
                    },
                    valuation={"code": "0", "data": [{"details": {"funding": "10"}, "totalBal": "10"}]},
                ),
                AMOUNT,
                "INSUFFICIENT_BALANCE",
            ),
            "the valuation read fails": (
                {},
                lambda: self.okx(valuation={"__error": {"code": "EXCHANGE_ERROR", "message": "x"}}),
                AMOUNT,
                "WITHDRAW_QUOTA_UNREADABLE",
            ),
            "withdrawals switched off": (
                {},
                lambda: self.okx(row={"canWd": False}),
                AMOUNT,
                "WITHDRAW_DISABLED",
            ),
            "the fee changed": ({}, lambda: self.okx(row={"fee": "0.5"}), AMOUNT, "FEE_CHANGED"),
        }
        for name, (start, change, amount, inner) in cases.items():
            with self.subTest(case=name):
                self.reset()
                if start:
                    self.okx(**start)
                before = len(self.dispatches())
                result, host = self.confirm_changing(change, amount)
                self.assert_not_sent(result, host, when="after the approval", cards=1, inner=inner)
                self.assertEqual(len(self.dispatches()), before)
        self.assertEqual(self.dispatches(), [])

    def test_changed_before_the_card_shows_no_card(self):
        host, body = self.prepared(["approve"])
        self.okx(quota={"usedWdQuota": "5"})
        result = self.confirm(host, body["planId"])
        self.assert_not_sent(result, host, when="before the card", cards=0, inner="WITHDRAW_QUOTA_CHANGED")
        self.assertEqual(self.dispatches(), [])

    def test_unchanged_quota_sends_once_after_reading_it_again_in_the_plan_profile(self):
        host, body = self.prepared(["approve"])
        calls_before = len(self.calls())
        result = self.confirm(host, body["planId"])
        self.assertEqual(result["status"], "sent", result)
        self.assertEqual(len(self.dispatches()), 1)
        self.assertEqual(len(host.cards), 1)
        plan_alias = f"okx-{body['planId'].lower()}"
        plan_reads = [
            call["args"]["method"]
            for call in self.calls()[calls_before:]
            if call["name"] == "call_implicit_get" and call["args"].get("account") == plan_alias
        ]
        # Before the card and after the approval: the quota row, funding USDT, valuation, funding again,
        # then the funding USDT a third time for the wallet's available figure (round 18), all scoped.
        for method in (
            "privateGetAssetCurrencies",
            "privateGetAssetBalances",
            "privateGetAssetAssetValuation",
        ):
            self.assertEqual(
                plan_reads.count(method), 2 if method != "privateGetAssetBalances" else 6, plan_reads
            )
        plan_calls = [c for c in self.calls()[calls_before:] if c["args"].get("account") == plan_alias]
        self.assertEqual(
            {
                str(c["args"].get("params"))
                for c in plan_calls
                if c["args"].get("method") == "privateGetAssetBalances"
            },
            {str({"ccy": "USDT"})},
        )
        # No unified fetchBalance: its unscoped asset/balances read is not the checked row.
        self.assertFalse([c for c in plan_calls if c["args"].get("method") == "fetchBalance"], plan_calls)


class BitgetUnifiedAccountTests(BindingTestCase):
    """Bitget plans on a unified trading account (UTA) only, from Bitget's documented UTA answers.

    The mode is Bitget's own `accountMode` in a successful GET /api/v3/account/settings: `unified` or
    `hybrid` qualify, the transitions (`upgrading`, `switching`) hold. A failed read, whatever its
    wording, never shows a mode, so it is never taken as classic (or as anything else).
    """

    BOTH_WAYS = (("bitget", "okx"), ("okx", "bitget"))

    def change(self, change) -> None:
        self.set_venue("bitget", change)
        self.fresh_host()

    def codes(self, body: dict) -> list[str]:
        self.assertEqual(body.get("status"), "hold", body)
        return [reason["code"] for reason in body["reasons"]]

    def stored_args(self, plan_id: str) -> dict:
        path = self.home / f".local/state/fundkit/plans/{plan_id}.json"
        return json.loads(path.read_text())["args"]

    def bitget_calls(self) -> list[dict]:
        return [call["args"] for call in self.calls() if call["args"].get("exchange") == "bitget"]

    def test_unified_and_hybrid_accounts_plan_both_ways_from_documented_answers(self):
        for mode in ("unified", "hybrid"):
            with self.subTest(mode=mode):
                self.reset()
                self.change(lambda f, mode=mode: f.update({BITGET_SETTINGS: bitget_settings(mode)}))
                out = self.prepare("bitget", "okx", network="TON")
                self.assertEqual(out.get("status"), "ready", out)
                args = self.stored_args(out["planId"])
                self.assertEqual(args["params"], {"uta": True, "accountType": "funding"}, args)
                self.assertEqual((args["code"], args["network"]), ("USDT", "TON"))
                inbound = self.prepare("okx", "bitget", network="TON")
                self.assertEqual(inbound.get("status"), "ready", inbound)
                self.assertEqual(inbound["plan"]["recipient"], address("bitget", "TON"))
                self.assertEqual(inbound["plan"]["memo"], "none")
                body, is_error = self.address("bitget", "TON")
                self.assertFalse(is_error, body)
                self.assertEqual(body.get("status"), "verified", body)
        methods = {call.get("method") for call in self.bitget_calls()}
        self.assertTrue(
            {
                "privateUtaGetV3AccountInfo",
                "privateUtaGetV3AccountSettings",
                "privateUtaGetV3AccountDepositAddress",
                "privateUtaGetV3AccountFundingAssets",
            }
            <= methods,
            methods,
        )
        # The classic (v2) private API is never asked.
        self.assertFalse([m for m in methods if str(m).startswith("privateSpotGetV2")], methods)
        address_reads = [
            call["params"]
            for call in self.bitget_calls()
            if call.get("method") == "privateUtaGetV3AccountDepositAddress"
        ]
        self.assertEqual(
            {json.dumps(p, sort_keys=True) for p in address_reads}, {'{"chain": "TON", "coin": "USDT"}'}
        )
        funding = [
            call["params"]
            for call in self.bitget_calls()
            if call.get("method") == "privateUtaGetV3AccountFundingAssets"
        ]
        self.assertEqual({json.dumps(p, sort_keys=True) for p in funding}, {'{"coin": "USDT"}'})
        self.assert_nothing_sent()

    def test_transitions_hold(self):
        for mode in ("upgrading", "switching"):
            with self.subTest(mode=mode):
                self.change(lambda f, mode=mode: f.update({BITGET_SETTINGS: bitget_settings(mode)}))
                for source, destination in self.BOTH_WAYS:
                    body = self.prepare(source, destination, network="TON")
                    self.assertEqual(self.codes(body), ["ACCOUNT_MODE_UNSUPPORTED"], body)
                body, _ = self.address("bitget", "TON")
                self.assertEqual(
                    (body.get("error"), body.get("address")), ("ACCOUNT_MODE_UNSUPPORTED", None), body
                )
        self.assert_nothing_sent()

    def test_the_mode_is_never_inferred_from_a_failure_or_its_wording(self):
        def error(code: str, message: str) -> dict:
            return {"__error": {"code": code, "message": message}}

        cases = {
            "AUTH_FAILED": error(
                "AUTH_FAILED", 'bitget {"code":"40012","msg":"apikey/password is incorrect"}'
            ),
            "a classic-sounding statement": error(
                "EXCHANGE_ERROR",
                'bitget {"code":"40084","msg":"You are in Classic Account mode, and the Unified '
                'Account API is not supported at this time"}',
            ),
            "a unified-sounding statement": error(
                "EXCHANGE_ERROR",
                'bitget {"code":"40085","msg":"You are in Unified Account mode, and the Classic '
                'Account API is not supported at this time"}',
            ),
            "permission denied": error(
                "PERMISSION_DENIED", 'bitget {"code":"40014","msg":"Incorrect permissions"}'
            ),
            "timeout": error("TIMEOUT", "timeout"),
            "answered with another code": {"code": "40001", "msg": "x", "data": None},
            "answered with no accountMode": bitget_settings(accountMode=None),
            "answered accountMode classic": bitget_settings("classic"),
            "answered accountMode empty": bitget_settings(""),
            "answered accountMode in another case": bitget_settings("UNIFIED"),
            "answered with no data": {"code": "00000", "msg": "success", "data": None},
        }
        for name, answer in cases.items():
            with self.subTest(case=name):
                self.change(lambda f, answer=answer: f.update({BITGET_SETTINGS: answer}))
                for source, destination in self.BOTH_WAYS:
                    body = self.prepare(source, destination, network="TON")
                    self.assertEqual(self.codes(body), ["ACCOUNT_MODE_UNREADABLE"], body)
        self.assert_nothing_sent()

    def test_key_permissions_as_documented(self):
        cases = {
            "no withdraw permission": (
                bitget_info(permissions=["uta_mgt", "uta_trade"]),
                "SOURCE_KEY_CANNOT_WITHDRAW",
            ),
            "no permission list": (bitget_info(permissions=None), "SOURCE_KEY_RIGHT_UNKNOWN"),
            "withdraw on a read-only key": (bitget_info(permType="read-only"), "SOURCE_KEY_RIGHT_UNKNOWN"),
            "no UTA management permission": (bitget_info(permissions=["withdraw"]), "KEY_CANNOT_READ"),
        }
        for name, (info, code) in cases.items():
            with self.subTest(case=name):
                self.change(lambda f, info=info: f.update({BITGET_INFO: info}))
                body = self.prepare("bitget", "okx", network="TON")
                if code == "KEY_CANNOT_READ":
                    # A key-check hold answers as an error body, before any other read.
                    self.assertEqual((body.get("status"), body.get("error")), ("hold", code), body)
                else:
                    self.assertEqual(self.codes(body), [code], body)
        self.assert_nothing_sent()

    def test_uta_deposit_address_stays_strict(self):
        def needs_tag(f):
            for row in f[fee_key()]["info"]["chains"]:
                row["needTag"] = "true"

        def answer(**fields):
            return lambda f: f.update({bitget_address_key("TON"): bitget_address("TON", **fields)})

        cases = {
            "another chain": (answer(chain="ton-other"), "WRONG_CHAIN"),
            "another coin": (answer(coin="USDC"), "WRONG_COIN"),
            "tag missing": (lambda f: f[bitget_address_key("TON")]["data"].pop("tag"), "MEMO_FIELD_MISSING"),
            "tag null where a tag is required": (needs_tag, "MEMO_REQUIRED_MISSING"),
            "answered with another code": (
                lambda f: f[bitget_address_key("TON")].update(code="40001"),
                "BAD_RESPONSE",
            ),
        }
        for name, (change, code) in cases.items():
            with self.subTest(case=name):
                self.reset()
                self.change(change)
                body = self.prepare("okx", "bitget", network="TON")
                self.assertEqual(self.codes(body), [code], body)
        # BEP20: Bitget's address row says bsc where its coin row says BEP20; not the same name.
        self.reset()
        self.change(lambda f: f.update({bitget_address_key("BEP20"): bitget_address("BEP20", chain="bsc")}))
        body = self.prepare("okx", "bitget", network="BEP20")
        self.assertEqual(self.codes(body), ["WRONG_CHAIN"], body)
        # The documented lower-case chain and the coin row's upper-case one are the same name.
        self.reset()
        self.change(lambda f: f.update({bitget_address_key("BEP20"): bitget_address("BEP20", chain="BEP20")}))
        self.assertEqual(self.prepare("okx", "bitget", network="BEP20").get("status"), "ready")
        self.assert_nothing_sent()

    def test_only_the_funding_account_pays(self):
        cases = {
            "no USDT on funding": {"code": "00000", "msg": "success", "data": []},
            "funding below the debit": bitget_funding("10"),
            "read fails": {"__error": {"code": "EXCHANGE_ERROR", "message": "x"}},
            "two USDT rows": {
                "code": "00000",
                "data": bitget_funding()["data"] * 2,
            },
        }
        for name, answer in cases.items():
            with self.subTest(case=name):
                self.change(lambda f, answer=answer: f.update({BITGET_FUNDING: answer}))
                body = self.prepare("bitget", "okx", network="TON")
                self.assertEqual(self.codes(body), ["INSUFFICIENT_BALANCE"], body)
        self.assert_nothing_sent()


class WhiteBitDepositMinimumTests(BindingTestCase):
    """WhiteBIT names a deposit minimum in three documented places (the public network limit, the fee
    row and the address answer); any one binds, all present must agree. The public network limit
    follows the fee row here (both public, re-synced together)."""

    def minimums(self, *, required, listed) -> None:
        def change(fixtures):
            for code in ("TRC20", "BEP20", "ERC20", "TON"):
                req = fixtures[whitebit_address_key(code)]["info"]["required"]
                if required is None:
                    req.pop("minAmount", None)
                else:
                    req["minAmount"] = required
                fixtures[WHITEBIT_FEES][f"USDT ({code})"]["deposit"]["min_amount"] = listed
                limit = fixtures[WHITEBIT_ASSETS]["USDT"]["limits"]["deposit"][code]
                if listed is None:
                    limit.pop("min", None)
                else:
                    limit["min"] = listed

        self.set_venue("whitebit", change)
        self.fresh_host()

    def test_public_minimum_binds_when_the_address_answer_names_none(self):
        self.minimums(required=None, listed="100")
        body = self.prepare("okx", "whitebit", network="BEP20")
        self.assertEqual(body.get("status"), "hold", body)
        self.assertEqual([r["code"] for r in body["reasons"]], ["BELOW_DEPOSIT_MIN"], body)
        body = self.prepare("okx", "whitebit", network="BEP20", amount="150")
        self.assertEqual(body.get("status"), "ready", body)
        self.assertEqual(body["plan"]["destinationMinimum"], "100")
        address, _ = self.address("whitebit", "BEP20")
        self.assertEqual(address["depositMinimum"]["venueMinimum"], "100", address)
        self.assert_nothing_sent()

    def test_address_minimum_binds_when_the_public_row_names_none(self):
        self.minimums(required="100", listed=None)
        body = self.prepare("okx", "whitebit", network="BEP20")
        self.assertEqual([r["code"] for r in body["reasons"]], ["BELOW_DEPOSIT_MIN"], body)
        self.assert_nothing_sent()

    def test_two_different_minimums_hold(self):
        self.minimums(required="1", listed="100")
        body = self.prepare("okx", "whitebit", network="BEP20", amount="150")
        self.assertEqual(body.get("status"), "hold", body)
        self.assertEqual([r["code"] for r in body["reasons"]], ["READS_DISAGREE"], body)
        self.assert_nothing_sent()

    def test_equal_minimums_settle(self):
        self.minimums(required="1", listed="1")
        body = self.prepare("okx", "whitebit", network="BEP20")
        self.assertEqual(body.get("status"), "ready", body)
        self.assert_nothing_sent()


class WhiteBitJurisdictionTests(BindingTestCase):
    """The entity line's jurisdiction must be an assigned ISO 3166-1 alpha-2 code outside the EEA and TR."""

    def test_unassigned_or_user_assigned_codes_hold_both_ways(self):
        for jurisdiction in ("ZZ", "XK", "AA", "QM", "XA", "AB", "EU", "UK"):
            with self.subTest(jurisdiction=jurisdiction):
                self.set_evidence("whitebit", lambda d, j=jurisdiction: d["entity"].update(jurisdiction=j))
                for source, destination in (("whitebit", "okx"), ("okx", "whitebit")):
                    body = self.prepare(source, destination, network="BEP20")
                    self.assertEqual(body.get("status"), "hold", body)
                    self.assertEqual([r["code"] for r in body["reasons"]], ["ENTITY_UNKNOWN"], body)
                body, _ = self.address("whitebit", "BEP20")
                self.assertEqual(body.get("error"), "ENTITY_UNKNOWN", body)
        self.assert_nothing_sent()

    def test_assigned_codes_outside_the_restricted_area_settle(self):
        for jurisdiction, status in (("UA", "ready"), ("GB", "ready"), ("DE", "hold"), ("TR", "hold")):
            with self.subTest(jurisdiction=jurisdiction):
                self.set_evidence("whitebit", lambda d, j=jurisdiction: d["entity"].update(jurisdiction=j))
                body = self.prepare("okx", "whitebit", network="BEP20")
                self.assertEqual(body.get("status"), status, body)
        self.assert_nothing_sent()


class GateSavedAddressTests(BindingTestCase):
    """Gate as source: exactly one verified saved address equal to the recipient, chain and memo."""

    def rows(self, code: str, rows: list) -> None:
        def change(fixtures):
            fixtures[gate_saved_key(code)] = rows
            # The fixture follows Gate's live TON row (withdrawals disabled); open it for the memo cases.
            for row in fixtures[GATE_CHAINS]:
                row["is_withdraw_disabled"] = 0

        self.set_venue("gate", change)
        self.fresh_host()

    def test_saved_address_is_read_for_the_chain(self):
        body = self.prepare("gate", "okx", network="BEP20")
        self.assertEqual(body.get("status"), "ready", body)
        reads = [
            call["args"]
            for call in self.calls()
            if call["args"].get("method") == "privateWalletGetSavedAddress"
        ]
        # One page of at most 100 (Gate's largest), page 1; the book has fewer, so it ends there.
        self.assertEqual(
            reads[-1]["params"], {"currency": "USDT", "chain": "BSC", "limit": "100", "page": "1"}
        )
        self.assert_nothing_sent()

    def test_recipient_must_be_saved_verified_and_unique(self):
        okx = gate_saved_row("okx", "BEP20")
        okx_ton = gate_saved_row("okx", "TON")
        cases = {
            "not saved": ("BEP20", [gate_saved_row("kucoin", "BEP20")], "RECIPIENT_NOT_WHITELISTED"),
            "saved, not verified": ("BEP20", [{**okx, "verified": "0"}], "RECIPIENT_NOT_VERIFIED"),
            "saved twice": ("BEP20", [okx, {**okx, "name": "again"}], "AMBIGUOUS_ROWS"),
            "letter case differs": (
                "BEP20",
                [{**okx, "address": okx["address"].upper()}],
                "RECIPIENT_NOT_WHITELISTED",
            ),
            "on another chain": ("BEP20", [{**okx, "chain": "ETH"}], "RECIPIENT_NOT_WHITELISTED"),
            "another currency": ("BEP20", [{**okx, "currency": "USDC"}], "RECIPIENT_NOT_WHITELISTED"),
            "memo differs": ("TON", [{**okx_ton, "tag": "1"}], "RECIPIENT_NOT_WHITELISTED"),
            "memo missing": ("TON", [{**okx_ton, "tag": ""}], "RECIPIENT_NOT_WHITELISTED"),
            "read fails": (
                "BEP20",
                {"__error": {"code": "EXCHANGE_ERROR", "message": "x"}},
                "WHITELIST_UNREADABLE",
            ),
            "not a list": ("BEP20", {"rows": []}, "WHITELIST_UNREADABLE"),
        }
        for name, (code, rows, hold_code) in cases.items():
            with self.subTest(case=name):
                self.reset()
                self.rows(code, rows)
                body = self.prepare("gate", "okx", network=code)
                self.assertEqual(body.get("status"), "hold", body)
                self.assertEqual([r["code"] for r in body["reasons"]], [hold_code], body)
        self.assert_nothing_sent()

    def test_removed_while_the_card_is_open_sends_nothing(self):
        self.host_t3.close()

        def while_open(_params):
            self.set_venue("gate", lambda f: f.update({gate_saved_key("BEP20"): []}))
            return "approve"

        host = self.host_t3 = self.t3(decisions=[while_open])
        body, _, _ = host.tool_full(
            "fundkit_transfer_prepare",
            {"from": "gate", "to": "okx", "amount": AMOUNT, "network": "BEP20"},
            timeout=120,
        )
        self.assertEqual(body.get("status"), "ready", body)
        result = self.confirm(host, body["planId"])
        self.assertEqual(len(host.cards), 1, result)
        self.assertEqual((result["status"], result["reason"]), ("not-sent", "SOURCE_RECHECK_FAILED"), result)
        self.assertEqual(result.get("when"), "after the approval", result)
        self.assertEqual(self.dispatches(), [])

    def test_saved_address_still_there_sends_once(self):
        self.host_t3.close()
        host = self.host_t3 = self.t3(decisions=["approve"])
        body, _, _ = host.tool_full(
            "fundkit_transfer_prepare",
            {"from": "gate", "to": "okx", "amount": AMOUNT, "network": "BEP20"},
            timeout=120,
        )
        result = self.confirm(host, body["planId"])
        self.assertEqual(result["status"], "sent", result)
        self.assertEqual(len(self.dispatches()), 1)
