"""Round 16, item 1: a stored plan is the plan of the id it is asked for.

A plan file is named by its id, and its hash covers only its own fields, so a file copied over another
plan's file (FK-A.json holding plan FK-B, sealed and valid) passed the hash check. Confirming FK-A then
opened FK-B's card, rechecked FK-B, dispatched FK-B and wrote FK-B's result: the requested id did not
decide which registration, card or outcome was used. The id inside the file must now equal the requested
id on every load (confirm, status, the reload after the approval); otherwise the file is not that plan,
nothing is shown or sent, and the other plan's outcome is untouched.

Everything is synthetic (the fake ccxt-mcp and a simulated T3 host); nothing reaches a venue.
"""

from __future__ import annotations

from tests.test_contract_repair import RepairCase


class PlanIdentityTests(RepairCase):
    def setUp(self) -> None:
        super().setUp()
        self.fresh_host()

    def plans_dir(self):
        return self.plan_path("FK-AAAAAAAA").parent

    def status(self, host, plan_id: str) -> tuple[dict, bool]:
        body, is_error, _ = host.tool_full("fundkit_transfer_status", {"planId": plan_id}, timeout=60)
        return body, is_error

    def two_plans(self, host) -> tuple[str, str]:
        a = self.prepare_on(host, "okx", "binance", "40", network="BEP20")["planId"]
        b = self.prepare_on(host, "okx", "binance", "25", network="BEP20")["planId"]
        self.assertNotEqual(a, b)
        return a, b

    def assert_untouched(self, plan_id: str) -> None:
        self.assertFalse((self.plans_dir() / f"{plan_id}.result.json").exists())
        self.assertFalse((self.plans_dir() / f"{plan_id}.dispatch").exists())

    def test_a_misplaced_valid_plan_is_never_shown_or_sent_under_another_id(self):
        # If a card opened it would be approved: only the identity check keeps FK-B from going out.
        host = self.card_host(["approve", "approve"])
        a, b = self.two_plans(host)
        self.plan_path(a).write_text(self.plan_path(b).read_text())
        body, is_error, _ = host.tool_full("fundkit_transfer_confirm", {"planId": a}, timeout=120)
        self.assertTrue(is_error, body)
        self.assertEqual(body.get("error"), "PLAN_TAMPERED", body)
        self.assertEqual(host.cards, [])
        self.assertEqual(self.dispatches(), [])
        self.assert_untouched(a)
        self.assert_untouched(b)
        # Asked again, the same answer; the status of either id names no other plan.
        again, again_error, _ = host.tool_full("fundkit_transfer_confirm", {"planId": a}, timeout=120)
        self.assertEqual((again_error, again.get("error")), (True, "PLAN_TAMPERED"), again)
        status_a, status_a_error = self.status(host, a)
        self.assertEqual((status_a_error, status_a.get("error")), (True, "PLAN_NOT_FOUND"), status_a)
        status_b, status_b_error = self.status(host, b)
        self.assertFalse(status_b_error, status_b)
        self.assertEqual(
            (status_b["planId"], status_b["result"], status_b["dispatchAttempted"]), (b, None, False)
        )
        self.assertEqual(host.cards, [])
        self.assertEqual(self.dispatches(), [])
        # FK-B's own outcome is unchanged by the misplaced copy: confirmed under its own id it sends once.
        result = self.confirm(host, b)
        self.assertEqual((result["status"], result["planId"]), ("sent", b), result)
        self.assertEqual(len(host.cards), 1)
        self.assertIn(b, host.cards[0]["message"])
        self.assertEqual([call["args"]["amount"] for call in self.dispatches()], [25])
        self.assert_untouched(a)

    def test_a_plan_misplaced_while_the_card_is_open_sends_nothing(self):
        holder: dict = {}

        def while_open(_params):
            self.plan_path(holder["a"]).write_text(self.plan_path(holder["b"]).read_text())
            return "approve"

        host = self.card_host([while_open, "approve"])
        holder["a"], holder["b"] = self.two_plans(host)
        result = self.confirm(host, holder["a"])
        self.assert_not_sent(
            result, host, reason="PLAN_FIELDS", when="after the approval", cards=1, inner="changed"
        )
        self.assertEqual(result["planId"], holder["a"])
        self.assertEqual(self.dispatches(), [])
        self.assert_untouched(holder["b"])
        sent = self.confirm(host, holder["b"])
        self.assertEqual((sent["status"], sent["planId"]), ("sent", holder["b"]), sent)
        self.assertEqual([call["args"]["amount"] for call in self.dispatches()], [25])

    def test_an_unmoved_plan_still_sends_under_its_own_id(self):
        host = self.card_host(["approve"])
        a, _ = self.two_plans(host)
        result = self.confirm(host, a)
        self.assertEqual((result["status"], result["planId"]), ("sent", a), result)
        self.assertEqual([call["args"]["amount"] for call in self.dispatches()], [40])
