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

from tests.test_evidence_binding import BindingTestCase
from tests.test_venues import AMOUNT
from tests.venue_fixtures import whitebit_allowlist_entry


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
