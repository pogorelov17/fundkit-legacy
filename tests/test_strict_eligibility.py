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
- Bitget's account-mode answer;
- WhiteBIT's two deposit minimums;
- WhiteBIT's entity jurisdiction;
- Gate's saved (verified) withdrawal address.

Nothing is sent unless a case approves a card on purpose; no case uses a real account or key.
"""

from __future__ import annotations

import json

from tests.native_support import params_key
from tests.test_evidence_binding import BindingTestCase
from tests.test_venues import AMOUNT, OKX_CURRENCIES
from tests.venue_fixtures import (
    BITGET_CLASSIC_PROBE,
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
            "remainingValidity negative": (mexc_key_info(remainingValidity=-1), "SOURCE_KEY_CANNOT_WITHDRAW"),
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


class BitgetAccountModeTests(BindingTestCase):
    """Bitget is read as classic only on Bitget's own statement of the mode, never on any failure."""

    def probe(self, answer) -> None:
        self.set_venue("bitget", lambda f: f.update({BITGET_SETTINGS: answer}))
        self.fresh_host()

    def test_a_failed_settings_read_alone_is_not_classic(self):
        cases = {
            "AUTH_FAILED": (
                {
                    "__error": {
                        "code": "AUTH_FAILED",
                        "message": 'bitget {"code":"40012","msg":"apikey/password is incorrect"}',
                    }
                },
                "ACCOUNT_MODE_UNREADABLE",
            ),
            "a code with no mode statement": (
                {"__error": {"code": "EXCHANGE_ERROR", "message": 'bitget {"code":"40084"}'}},
                "ACCOUNT_MODE_UNREADABLE",
            ),
            "permission denied": (
                {
                    "__error": {
                        "code": "PERMISSION_DENIED",
                        "message": 'bitget {"code":"40014","msg":"Incorrect permissions"}',
                    }
                },
                "ACCOUNT_MODE_UNREADABLE",
            ),
            "unified mode statement": (
                {
                    "__error": {
                        "code": "EXCHANGE_ERROR",
                        "message": 'bitget {"code":"40085","msg":"You are in Unified Account mode, '
                        'and the Classic Account API is not supported at this time"}',
                    }
                },
                "ACCOUNT_MODE_UNSUPPORTED",
            ),
            "settings answered, switching to classic": (
                {"code": "00000", "data": {"uid": "1", "accountMode": "switching"}},
                "ACCOUNT_MODE_UNSUPPORTED",
            ),
        }
        for name, (answer, code) in cases.items():
            with self.subTest(case=name):
                self.probe(answer)
                for source, destination in (("bitget", "okx"), ("okx", "bitget")):
                    body = self.prepare(source, destination, network="TON")
                    self.assertEqual(body.get("status"), "hold", body)
                    self.assertEqual([r["code"] for r in body["reasons"]], [code], body)
        self.assert_nothing_sent()

    def test_bitgets_classic_mode_statement_is_classic(self):
        self.probe(BITGET_CLASSIC_PROBE)
        for source, destination in (("bitget", "okx"), ("okx", "bitget")):
            body = self.prepare(source, destination, network="TON")
            self.assertEqual(body.get("status"), "ready", body)
        self.assert_nothing_sent()


class WhiteBitDepositMinimumTests(BindingTestCase):
    """WhiteBIT names a deposit minimum in two documented places; either one binds, they must agree."""

    def minimums(self, *, required, listed) -> None:
        def change(fixtures):
            for code in ("TRC20", "BEP20", "ERC20", "TON"):
                req = fixtures[whitebit_address_key(code)]["info"]["required"]
                if required is None:
                    req.pop("minAmount", None)
                else:
                    req["minAmount"] = required
                fixtures[WHITEBIT_FEES][f"USDT ({code})"]["deposit"]["min_amount"] = listed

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
        self.assertEqual(reads[-1]["params"], {"currency": "USDT", "chain": "BSC"})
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
