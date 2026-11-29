"""Round 15, finding 1: the card, the evidence, the fresh rechecks and the exact call describe one
authorized transaction, the one the session registered at prepare, even when the stored plan is resealed.

A writer of the plan directory can edit a stored plan and seal its hash again. Round 14 recomputed the
plan's arithmetic from its own shown amount, so a plan whose shown figures were all taken from a prepared
4 USDT plan passed every check while its exact call still withdrew 40; a shown recipient switched to a
new address passed the destination recheck once the venue answered the new one, while the call still
paid the old one. The session now keeps the digest of the plan's whole transaction (lib/plans.mjs
transactionOf) and the exact arguments from the prepare; the broker rebuilds the call with the source
venue's own withdrawArgs from the shown fields and compares both before the card and right after the
approval, and the session forwards only the registered arguments with the registered digest.

Everything is synthetic (the fake ccxt-mcp and a simulated T3 host); nothing reaches a venue.
"""

from __future__ import annotations

import json

from tests.chain_addresses import evm_address
from tests.native_support import BINANCE_BSC, set_binance_address
from tests.test_contract_repair import RepairCase

NEW_RECIPIENT = evm_address("round15-new-recipient")
# The figures a plan's amount decides; a resealed plan takes them from a prepared plan of another amount.
AMOUNT_FIELDS = ("amount", "requested", "debit", "onChain", "credit", "calculation")


class TransactionBindingTests(RepairCase):
    def setUp(self) -> None:
        super().setUp()
        self.fresh_host()

    def stored(self, plan_id: str) -> dict:
        return json.loads(self.plan_path(plan_id).read_text())

    def donor(self, amount: str) -> dict:
        """A plan prepared for `amount` on the same route, never confirmed: the source of shown figures."""
        host = self.card_host([])
        body = self.prepare_on(host, "okx", "binance", amount, network="BEP20")
        return self.stored(body["planId"])

    def shown_amount(self, donor: dict, *, cap: bool):
        def change(stored: dict) -> None:
            for key in AMOUNT_FIELDS:
                stored[key] = donor[key]
            stored["destination"]["depositFee"]["expected"] = donor["destination"]["depositFee"]["expected"]
            if cap:
                stored["cap"] = donor["cap"]

        return change

    def check(self, change, *, when: str, inner: str, switch=None) -> None:
        """Prepare 40 OKX -> Binance BEP20, reseal the stored plan (before the card, or while it is
        open), confirm and confirm again: never dispatched, the same unsent result twice."""
        holder: dict = {}

        def while_open(_params):
            self.reseal(holder["planId"], change)
            if switch:
                switch()
            return "approve"

        host = self.card_host([while_open] if when == "after the approval" else [])
        body = self.prepare_on(host, "okx", "binance", "40", network="BEP20")
        holder["planId"] = body["planId"]
        self.assertEqual(self.stored(body["planId"])["args"]["amount"], 40)
        before = len(self.dispatches())
        if when == "before the card":
            self.reseal(body["planId"], change)
            if switch:
                switch()
        result = self.confirm(host, body["planId"])
        cards = 0 if when == "before the card" else 1
        self.assert_not_sent(result, host, reason="PLAN_FIELDS", when=when, cards=cards, inner=inner)
        again = self.confirm(host, body["planId"])
        self.assertEqual((again["status"], again.get("reason")), ("not-sent", "PLAN_FIELDS"), again)
        self.assertTrue(again.get("duplicate"), again)
        self.assertEqual(len(host.cards), cards)
        self.assertEqual(len(self.dispatches()), before)

    def test_shown_amount_4_with_a_call_of_40_is_never_shown_or_sent(self):
        donor = self.donor("4")
        self.assertEqual((donor["amount"], donor["args"]["amount"]), ("4", 4))
        for cap in (False, True):
            for when in ("before the card", "after the approval"):
                with self.subTest(cap=cap, when=when):
                    inner = "is not the withdrawal" if when == "before the card" else "changed"
                    self.check(self.shown_amount(donor, cap=cap), when=when, inner=inner)
        self.assertEqual(self.dispatches(), [])

    def test_new_shown_recipient_with_the_old_call_is_never_shown_or_sent(self):
        def change(stored: dict) -> None:
            stored["recipient"]["address"] = NEW_RECIPIENT

        def switch() -> None:
            # The venue now answers the new address too, so a fresh recheck alone would agree with it.
            self.set_venue("binance", lambda f: set_binance_address(f, "BEP20", NEW_RECIPIENT, ""))

        for when in ("before the card", "after the approval"):
            with self.subTest(when=when):
                self.reset()
                self.fresh_host()
                self.check(change, when=when, inner="", switch=switch)
        self.assertEqual(self.dispatches(), [])

    def test_cap_that_is_not_the_amount_is_refused(self):
        for when in ("before the card", "after the approval"):
            with self.subTest(when=when):
                # While the card is open the stored hash already differs from the card's plan.
                inner = "cap 4 is not its amount 40" if when == "before the card" else "changed"
                self.check(lambda s: s.update(cap=4), when=when, inner=inner)
        self.assertEqual(self.dispatches(), [])

    def test_dropped_evidence_is_refused(self):
        # OKX -> WhiteBIT relies on the operator's WhiteBIT evidence; a plan resealed without it would show
        # a card without those facts and skip their recheck.
        host = self.card_host([])
        body = self.prepare_on(host, "okx", "whitebit", "40", network="BEP20")
        self.assertTrue(self.stored(body["planId"])["conditions"])
        self.reseal(body["planId"], lambda s: s.update(conditions=[], readiness="native"))
        result = self.confirm(host, body["planId"])
        self.assert_not_sent(result, host, reason="PLAN_FIELDS", when="before the card", cards=0, inner="")
        self.assertEqual(self.dispatches(), [])

    def test_unchanged_plan_sends_exactly_its_call_once(self):
        sent = self.sends("okx", "binance", "40", network="BEP20")
        stored = self.stored(sent["body"]["planId"])
        dispatches = self.dispatches()
        self.assertEqual(len(dispatches), 1)
        args = dispatches[0]["args"]
        self.assertEqual((args["amount"], args["address"], args["network"]), (40, BINANCE_BSC, "BEP20"))
        self.assertEqual(args, stored["args"])
        self.assertIn("Amount (withdrawal amount): 40 USDT", sent["card"])
        self.assertIn(f"Recipient address (read from your account Binance): {BINANCE_BSC}", sent["card"])
        self.assertIn(
            f"Exact call: withdraw {json.dumps(stored['args'], separators=(',', ':'))}", sent["card"]
        )
        again = self.confirm(sent["host"], sent["body"]["planId"])
        self.assertEqual((again["status"], again.get("duplicate")), ("sent", True), again)
        self.assertEqual(len(self.dispatches()), 1)

    def test_a_plan_older_than_the_record_still_sends_when_its_figures_prove_it(self):
        # The digest leaves out only the recomputed figures, so round 14's older-plan control still holds.
        host = self.card_host(["approve"])
        body = self.prepare_on(host, "okx", "binance", "25", network="BEP20")
        self.reseal(
            body["planId"],
            lambda s: (s.pop("calculation"), s["destination"]["depositFee"].update(expected="0")),
        )
        result = self.confirm(host, body["planId"])
        self.assertEqual(result["status"], "sent", result)
        self.assertEqual(len(self.dispatches()), 1)
