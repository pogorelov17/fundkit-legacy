"""Round 16, item 3: one prepare or recheck holds one memo flag, on every venue that publishes one.

Each flag venue reads the network row that carries its memo flag twice in one boundary: once for the
recipient (where the flag is checked against the memo and bound into the plan) and once more for the
deposit facts. Round 15 required the second read to agree only on KuCoin; on OKX (`needTag`), Gate
(`is_tag`), Bitget (`needTag`) and WhiteBIT (`is_memo`) the second read was not compared, so a flag that
flipped between the two reads, or vanished, left a plan bound to a flag its own deposit facts no longer
showed. Now the second read's flag, normalized the same way, must equal the recipient's on all five
(`READS_DISAGREE` otherwise, a missing or malformed newer flag included): no plan at prepare, no card
before the card, no dispatch after the approval. Unchanged flags, a documented false with a returned memo
included, still plan and send with the memo.

The fake ccxt-mcp answers a {"__sequence": [...]} fixture item by item, so one boundary sees one value
per read. Everything is synthetic; nothing reaches a venue.
"""

from __future__ import annotations

import copy

from tests.native_support import fee_key
from tests.test_contract_repair import RepairCase
from tests.test_final_recheck import GATE_CHAINS, kucoin_row, okx_row
from tests.test_memo_flags import bitget_chain, gate_chain
from tests.test_venues import OKX_CURRENCIES
from tests.venue_fixtures import WHITEBIT_ASSETS, kucoin_currency_key, memo

MISSING = object()

# venue: (fixture key, the row holding the flag, its field, (true, false, malformed) in the venue's forms)
FLAGS = {
    "okx": (OKX_CURRENCIES, lambda f: okx_row(f, "TON"), "needTag", (True, False, "true")),
    "bitget": (fee_key(), lambda f: bitget_chain(f, "TON"), "needTag", ("true", "false", "yes")),
    "gate": (GATE_CHAINS, lambda f: gate_chain(f, "TON"), "is_tag", (1, 0, "1")),
    "kucoin": (kucoin_currency_key(), lambda f: kucoin_row(f, "TON"), "needTag", (True, False, "true")),
    "whitebit": (WHITEBIT_ASSETS, lambda f: f[WHITEBIT_ASSETS]["USDT"], "is_memo", (True, False, "false")),
}


def plan_flag(fixtures: dict, venue: str):
    _key, row, field, _forms = FLAGS[venue]
    return row(fixtures)[field]


def opposite(venue: str, value):
    true, false, _ = FLAGS[venue][3]
    return false if value == true else true


def flag_sequence(fixtures: dict, venue: str, *values) -> None:
    """The flag-bearing read answers with the flag = each value in turn (MISSING: the field is absent)."""
    key, row, field, _forms = FLAGS[venue]
    base = fixtures[key]
    answers = []
    for value in values:
        answer = copy.deepcopy(base)
        target = row({key: answer, **{k: v for k, v in fixtures.items() if k != key}})
        if value is MISSING:
            target.pop(field, None)
        else:
            target[field] = value
        answers.append(answer)
    fixtures[key] = {"__sequence": answers}


class MemoAgreementTests(RepairCase):
    def setUp(self) -> None:
        super().setUp()
        self.fresh_host()

    def initial(self, venue: str):
        return plan_flag(self.fixtures[venue], venue)

    def test_prepare_holds_when_the_second_read_shows_another_flag(self):
        for venue in FLAGS:
            first = self.initial(venue)
            malformed = FLAGS[venue][3][2]
            for name, second in (
                ("opposite", opposite(venue, first)),
                ("missing", MISSING),
                ("malformed", malformed),
            ):
                with self.subTest(venue=venue, second=name):
                    self.reset()
                    self.set_venue(venue, lambda f, v=venue, a=first, b=second: flag_sequence(f, v, a, b))
                    self.fresh_host()
                    body = self.prepare("bybit", venue, network="TON", amount="25")
                    self.assertEqual(body.get("status"), "hold", body)
                    self.assertEqual(self.hold_codes(body), ["READS_DISAGREE"], body)
                    self.assertIn("deposit-facts read", body["reasons"][0]["detail"], body)
        self.assertEqual(self.dispatches(), [])

    def test_a_flag_that_changes_inside_a_recheck_sends_nothing(self):
        for venue in FLAGS:
            first = self.initial(venue)
            with self.subTest(venue=venue):
                self.boundary(
                    "bybit",
                    venue,
                    lambda v=venue, a=first: self.set_venue(
                        v, lambda f: flag_sequence(f, v, a, opposite(v, a))
                    ),
                    inner="READS_DISAGREE",
                    reason="DESTINATION_RECHECK_FAILED",
                    amount="25",
                    network="TON",
                )
        self.assertEqual(self.dispatches(), [])

    def test_agreeing_reads_plan_and_send_with_the_memo(self):
        for venue in FLAGS:
            first = self.initial(venue)
            with self.subTest(venue=venue):
                self.reset()
                self.set_venue(venue, lambda f, v=venue, a=first: flag_sequence(f, v, a, a))
                self.fresh_host()
                before = len(self.dispatches())
                sent = self.sends("bybit", venue, "25", network="TON")
                stored = self.stored(sent["body"]["planId"])
                # Bitget's synthetic TON row needs no tag (needTag "false", tag null): none is sent.
                self.assertEqual(stored["recipient"]["memo"], memo(venue, "TON"))
                self.assertEqual(stored["args"].get("tag"), memo(venue, "TON"))
                self.assertEqual(len(self.dispatches()), before + 1)
                self.assertEqual(self.dispatches()[-1]["args"].get("tag"), memo(venue, "TON"))

    def test_a_stable_documented_false_keeps_the_returned_memo(self):
        # OKX needTag false on TON with addrEx.comment, WhiteBIT is_memo false on TON with its memo: both
        # flags stay false in every read and the memo goes out exactly.
        for venue in ("okx", "whitebit"):
            with self.subTest(venue=venue):
                self.reset()
                self.fresh_host()
                self.assertIn(self.initial(venue), (False,))
                sent = self.sends("bybit", venue, "25", network="TON")
                stored = self.stored(sent["body"]["planId"])
                self.assertEqual(stored["recipient"]["memoFlag"]["required"], False)
                self.assertTrue(stored["recipient"]["memo"])
                self.assertEqual(self.dispatches()[-1]["args"]["tag"], stored["recipient"]["memo"])
