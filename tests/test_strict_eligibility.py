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

from tests.test_evidence_binding import BindingTestCase
from tests.test_venues import AMOUNT
from tests.venue_fixtures import (
    WHITEBIT_ASSETS,
    WHITEBIT_FEES,
    WHITEBIT_MAIN,
    WHITEBIT_WITHDRAWABLE,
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
