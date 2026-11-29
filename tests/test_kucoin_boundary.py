"""Round 15, finding 2: KuCoin's chain row is read twice in one boundary (the recipient, then the
deposit facts), so both reads must show the same `needTag`.

The prepare and each recheck read GET /api/v3/currencies/USDT once for the recipient (contract,
`isDepositEnabled`, `needTag`) and once more for the deposit facts (fee rate, minimum, cap). A `needTag`
that changes between the two would leave the plan bound to a memo flag the second read no longer shows;
the second read must agree with the first (`READS_DISAGREE`), or nothing is planned or sent.

The fake ccxt-mcp answers a {"__sequence": [...]} fixture item by item, so one boundary sees one value
per read. Everything is synthetic; nothing reaches a venue.
"""

from __future__ import annotations

import copy

from tests.test_contract_repair import RepairCase, kucoin_rates
from tests.test_final_recheck import kucoin_row
from tests.venue_fixtures import kucoin_currency_key


def flag_sequence(fixtures: dict, code: str, *flags) -> None:
    """The currency read answers with `needTag` = each flag in turn (None: the field is missing)."""
    base = fixtures[kucoin_currency_key()]
    answers = []
    for flag in flags:
        answer = copy.deepcopy(base)
        row = kucoin_row({kucoin_currency_key(): answer}, code)
        if flag is None:
            row.pop("needTag", None)
        else:
            row["needTag"] = flag
        answers.append(answer)
    fixtures[kucoin_currency_key()] = {"__sequence": answers}


class KucoinNeedTagAgreementTests(RepairCase):
    def setUp(self) -> None:
        super().setUp()
        self.rate()
        self.fresh_host()

    def rate(self) -> None:
        self.set_venue("kucoin", lambda f: kucoin_rates(f, BEP20="0.0275", TON="0.0275"))

    def codes(self, body: dict) -> list[str]:
        self.assertEqual(body.get("status"), "hold", body)
        return [reason["code"] for reason in body["reasons"]]

    def test_prepare_holds_when_the_two_reads_disagree(self):
        for code, flags in (
            ("BEP20", (False, True)),
            ("BEP20", (False, None)),
            ("TON", (True, False)),
        ):
            with self.subTest(network=code, flags=flags):
                self.reset()
                self.rate()
                self.set_venue("kucoin", lambda f, c=code, fl=flags: flag_sequence(f, c, *fl))
                self.fresh_host()
                body = self.prepare("okx", "kucoin", network=code, amount="40")
                self.assertEqual(self.codes(body), ["READS_DISAGREE"], body)
        self.assertEqual(self.dispatches(), [])

    def test_agreeing_reads_still_plan_and_send(self):
        for code, flags in (("BEP20", (False, False)), ("TON", (True, True))):
            with self.subTest(network=code):
                self.reset()
                self.rate()
                self.set_venue("kucoin", lambda f, c=code, fl=flags: flag_sequence(f, c, *fl))
                self.fresh_host()
                body = self.prepare("okx", "kucoin", network=code, amount="40")
                self.assertEqual(body.get("status"), "ready", body)

    def test_a_flag_flip_inside_a_recheck_sends_nothing(self):
        # The first read of the recheck shows the plan's flag (false), the second shows true.
        self.boundary(
            "okx",
            "kucoin",
            lambda: self.set_venue("kucoin", lambda f: flag_sequence(f, "BEP20", False, True)),
            inner="READS_DISAGREE",
            reason="DESTINATION_RECHECK_FAILED",
            setup=self.rate,
            network="BEP20",
        )

    def test_unchanged_flags_send_once(self):
        sent = self.sends("okx", "kucoin", network="BEP20")
        self.assertEqual(len(self.dispatches()), 1)
        self.assertEqual(sent["result"]["status"], "sent")
