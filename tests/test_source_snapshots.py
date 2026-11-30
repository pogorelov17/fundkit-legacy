"""Round 17, rulings 1 and 2: source facts that must agree inside one raw answer before fundkit uses them.

1. OKX `GET /api/v5/asset/balances?ccy=USDT` (read twice around the USD valuation): in each snapshot the
   available USDT (`availBal`) can never exceed the balance (`bal`). A snapshot where it does contradicts
   itself, so it proves neither the availability nor the quota's unit value, whatever other valuation exists
   and however small the amount: `WITHDRAW_QUOTA_UNREADABLE`, at prepare and at both rechecks. Equal or lower
   availability plans as before, with every figure's last-digit margin kept.
2. KuCoin's signed `GET /api/v1/withdrawals/quotas` `chain` and the selected public chain row's `chainName`
   must both be nonblank strings and exactly equal (chain selection stays on `chainId` and the contract, the
   quota request stays scoped to the `chainId`). Absent on one or both, null, blank, another type or another
   name holds; `bsc` with `chainName` "BEP20" on both is the positive control.

Expected figures are computed here (Decimal), never read from lib/. Everything is synthetic; nothing
reaches a venue unless a control approves a card on purpose.
"""

from __future__ import annotations

from decimal import Decimal

from tests.test_contract_repair import RepairCase
from tests.test_final_recheck import kucoin_row
from tests.test_okx_quota_precision import FEE, cap
from tests.test_venues import OKX_CURRENCIES
from tests.venue_fixtures import OKX_FUNDING, OKX_TRADING, OKX_VALUATION, kucoin_quota_key, params_key

MISSING = object()
ABSENT = object()


def funding_answer(bal: str, avail: str) -> dict:
    return {"code": "0", "data": [{"ccy": "USDT", "bal": bal, "frozenBal": "0", "availBal": avail}]}


class OkxFundingSnapshotTests(RepairCase):
    def setUp(self) -> None:
        super().setUp()
        self.fresh_host()

    def okx(self, *snapshots, usd: str = "1000.00", quota: tuple = ("50.00", "0.00"), trading: bool = False):
        """The funding answers in turn (one pair (bal, availBal) per read), the funding valuation in USD,
        the quota and optionally a legitimate trading valuation (1000 USDT at 1000 USD)."""

        def change(f):
            for row in f[OKX_CURRENCIES]["data"]:
                row.update(wdQuota=quota[0], usedWdQuota=quota[1])
            answers = [funding_answer(bal, avail) for bal, avail in snapshots]
            f[OKX_FUNDING] = answers[0] if len(answers) == 1 else {"__sequence": answers}
            f[OKX_VALUATION] = {
                "code": "0",
                "data": [{"details": {"funding": usd}, "totalBal": usd, "ts": "1764300000000"}],
            }
            if trading:
                f[OKX_TRADING] = {
                    "code": "0",
                    "data": [
                        {"details": [{"ccy": "USDT", "eq": "1000", "eqUsd": "1000.00"}], "totalEq": "1000"}
                    ],
                }

        self.set_venue("okx", change)

    def held(self, amount: str = "15") -> dict:
        self.fresh_host()
        body = self.prepare("okx", "binance", network="BEP20", amount=amount)
        self.assertEqual(body.get("status"), "hold", body)
        return body

    def test_available_above_the_balance_in_both_snapshots_holds(self):
        for bal, avail in (("99.99", "100"), ("100", "100.000001"), ("0", "1"), ("812.43", "812.44")):
            for trading in (False, True):
                with self.subTest(bal=bal, availBal=avail, trading=trading):
                    self.reset()
                    self.okx((bal, avail), trading=trading)
                    body = self.held()
                    self.assertEqual(self.hold_codes(body), ["WITHDRAW_QUOTA_UNREADABLE"], body)
                    detail = body["reasons"][0]["detail"]
                    self.assertIn(f"availBal {avail}", detail, body)
                    self.assertIn(f"bal {bal}", detail, body)
        self.assert_nothing_sent()

    def test_a_contradiction_in_either_snapshot_holds(self):
        for name, snapshots in (
            ("first", [("100", "100.01"), ("100", "100")]),
            ("second", [("100", "100"), ("100", "100.01")]),
        ):
            with self.subTest(snapshot=name):
                self.reset()
                self.okx(*snapshots, trading=True)
                body = self.held()
                self.assertEqual(self.hold_codes(body), ["WITHDRAW_QUOTA_UNREADABLE"], body)
                self.assertIn("availBal 100.01", body["reasons"][0]["detail"], body)
        self.assert_nothing_sent()

    def test_equal_or_lower_availability_plans_with_its_margins(self):
        limit = cap("50.00", "0.00", "100.00", "100")
        self.assertEqual(limit, Decimal("49.475252474752"))
        fits, above = "49.455252", "49.455253"
        self.assertLessEqual(Decimal(fits) + FEE, limit)
        self.assertGreater(Decimal(above) + FEE, limit)
        # Equal values in other precisions, and lower availability: the bound is the availBal's own.
        for bal, avail in (("100", "100"), ("100.00", "100"), ("1000", "100"), ("100.000001", "100")):
            with self.subTest(bal=bal, availBal=avail):
                self.reset()
                self.okx((bal, avail), usd="100.00")
                self.fresh_host()
                ready = self.prepare("okx", "binance", network="BEP20", amount=fits)
                self.assertEqual(ready.get("status"), "ready", ready)
                self.assertIn(f"{limit} USDT", ready["plan"]["withdrawQuota"], ready["plan"])
                held = self.prepare("okx", "binance", network="BEP20", amount=above)
                self.assertEqual(self.hold_codes(held), ["WITHDRAW_QUOTA_UNPROVEN"], held)
        # The last digit of an equal pair: availBal "100.000001" of bal "100.000001" plans.
        self.reset()
        self.okx(("100.000001", "100.000001"), usd="100.00")
        self.fresh_host()
        edge = self.prepare("okx", "binance", network="BEP20", amount="15")
        self.assertEqual(edge.get("status"), "ready", edge)
        self.assert_nothing_sent()

    def test_a_contradiction_around_the_card_sends_nothing(self):
        self.boundary(
            "okx",
            "binance",
            lambda: self.okx(("100", "100.01"), trading=True),
            inner="WITHDRAW_QUOTA_UNREADABLE",
            reason="SOURCE_RECHECK_FAILED",
            setup=lambda: self.okx(("1000", "1000"), trading=True),
            network="BEP20",
            amount="15",
        )

    def test_unchanged_consistent_snapshots_send_once(self):
        self.okx(("1000", "999.5"), trading=True)
        self.fresh_host()
        sent = self.sends("okx", "binance", "15", network="BEP20")
        self.assertEqual(sent["result"]["status"], "sent")
        self.assertEqual(len(self.dispatches()), 1)


class KucoinQuotaChainTests(RepairCase):
    def setUp(self) -> None:
        super().setUp()
        self.fresh_host()

    def names(self, quota=MISSING, row=MISSING) -> None:
        """Set the signed quota's `chain` and the public BEP20 row's `chainName` (MISSING: unchanged;
        `None` is JSON null; ABSENT removes the field)."""

        def change(f):
            for target, field, value in (
                (f[kucoin_quota_key("BEP20")]["data"], "chain", quota),
                (kucoin_row(f, "BEP20"), "chainName", row),
            ):
                if value is ABSENT:
                    target.pop(field)
                elif value is not MISSING:
                    target[field] = value

        self.set_venue("kucoin", change)

    def test_both_names_are_nonblank_equal_strings(self):
        cases = {
            "quota chain absent": {"quota": ABSENT},
            "row chainName absent": {"row": ABSENT},
            "both absent": {"quota": ABSENT, "row": ABSENT},
            "quota chain null": {"quota": None},
            "row chainName null": {"row": None},
            "both null": {"quota": None, "row": None},
            "quota chain empty": {"quota": ""},
            "both empty": {"quota": "", "row": ""},
            "both blank": {"quota": "  ", "row": "  "},
            "quota chain a number": {"quota": 56},
            "row chainName a list": {"row": ["BEP20"]},
            "both a number": {"quota": 56, "row": 56},
            "quota chain an object": {"quota": {"name": "BEP20"}},
            "another quota chain": {"quota": "ERC20"},
            "another case": {"quota": "bep20"},
            "padded quota chain": {"quota": " BEP20"},
            "another row chainName": {"row": "BSC"},
        }
        for name, change in cases.items():
            with self.subTest(case=name):
                self.reset()
                self.names(**change)
                self.fresh_host()
                body = self.prepare("kucoin", "binance", network="BEP20")
                self.assertEqual(body.get("status"), "hold", body)
                codes = self.hold_codes(body)
                expected = (
                    "WRONG_CHAIN"
                    if name.startswith("another") or name == "padded quota chain"
                    else "SOURCE_FIELDS"
                )
                self.assertEqual(codes, [expected], body)
                self.assertIn("chain", body["reasons"][0]["detail"], body)
        self.assert_nothing_sent()

    def test_a_changed_name_around_the_card_sends_nothing(self):
        for value, inner in (("ERC20", "WRONG_CHAIN"), (ABSENT, "SOURCE_FIELDS")):
            with self.subTest(quota=value if value is not ABSENT else "absent"):
                self.boundary(
                    "kucoin",
                    "binance",
                    lambda v=value: self.names(quota=v),
                    inner=inner,
                    reason="SOURCE_RECHECK_FAILED",
                    network="BEP20",
                )
        self.assertEqual(self.dispatches(), [])

    def test_bsc_named_bep20_on_both_plans_and_sends(self):
        def calls():
            return [c for c in self.calls() if c["args"].get("method") == "privateGetWithdrawalsQuotas"]

        before = len(calls())
        sent = self.sends("kucoin", "binance", network="BEP20")
        self.assertEqual(sent["result"]["status"], "sent")
        quota_reads = calls()[before:]
        self.assertTrue(quota_reads)
        # The request stays scoped to KuCoin's chainId.
        self.assertTrue(all(c["args"]["params"] == {"currency": "USDT", "chain": "bsc"} for c in quota_reads))
        self.assertEqual(len(self.dispatches()), 1)


# --------------------------------------------------------------------------------------- round 18
HEALTHY = ("812.44", "812.44")
OKX_FETCH_BALANCE = params_key("call_read_method", "fetchBalance", {"type": "funding"})


def okx_balance_reads(calls: list[dict]) -> list[dict]:
    """fundkit's OKX funding reads: the raw asset/balances rows and any unified fetchBalance."""
    return [
        c
        for c in calls
        if c["args"].get("exchange") == "okx"
        and c["args"].get("method") in ("privateGetAssetBalances", "fetchBalance")
    ]


class OkxWalletObservationTests(RepairCase):
    """Round 18: the funding wallet's free USDT, the figure the plan shows and every recheck compares
    with the debit, comes from a third fresh raw `asset/balances?ccy=USDT` snapshot, validated like the
    two around the valuation (availBal within bal). Each source evaluation reads exactly three scoped
    rows and no unified fetchBalance, so a third snapshot that contradicts itself, is malformed or is
    short holds, whatever the two valuation-bracket snapshots show; an empty answer is zero."""

    def setUp(self) -> None:
        super().setUp()
        self.fresh_host()

    def third(self, answer: dict, *, evaluations: int = 1, tag: str = "") -> None:
        """Each evaluation reads two healthy 812.44/812.44 snapshots, then `answer`. The unified funding
        fetchBalance fixture is poisoned (1e9 free): any use of it would show."""

        def change(f):
            for row in f[OKX_CURRENCIES]["data"]:
                row.update(wdQuota="50.00", usedWdQuota="0.00")
            healthy = {**funding_answer(*HEALTHY), "msg": tag}
            f[OKX_FUNDING] = {"__sequence": [healthy, healthy, answer] * evaluations}
            f[OKX_FETCH_BALANCE] = {"USDT": {"free": 1_000_000_000, "used": 0, "total": 1_000_000_000}}
            f[OKX_VALUATION] = {
                "code": "0",
                "data": [{"details": {"funding": "1000.00"}, "totalBal": "1000.00", "ts": "1764300000000"}],
            }

        self.set_venue("okx", change)

    def healthy(self) -> None:
        self.third(funding_answer(*HEALTHY), tag="healthy")

    def assert_three_scoped_reads(self, start: int, evaluations: int) -> None:
        reads = okx_balance_reads(self.calls())[start:]
        self.assertEqual(
            [(c["args"]["method"], c["args"].get("params")) for c in reads],
            [("privateGetAssetBalances", {"ccy": "USDT"})] * (3 * evaluations),
            reads,
        )

    def test_a_contradictory_third_snapshot_holds_at_prepare(self):
        for bal, avail in (("1", "812.44"), ("812.43", "812.44"), ("0", "0.000001")):
            with self.subTest(bal=bal, availBal=avail):
                self.reset()
                self.third(funding_answer(bal, avail), tag=f"{bal}/{avail}")
                self.fresh_host()
                start = len(okx_balance_reads(self.calls()))
                body = self.prepare("okx", "binance", network="BEP20", amount="25")
                self.assertEqual(body.get("status"), "hold", body)
                self.assertEqual(self.hold_codes(body), ["WITHDRAW_QUOTA_UNREADABLE"], body)
                detail = body["reasons"][0]["detail"]
                self.assertIn(f"availBal {avail} above bal {bal}", detail, body)
                self.assert_three_scoped_reads(start, 1)
        self.assert_nothing_sent()

    def test_a_contradictory_third_snapshot_around_the_card_sends_nothing(self):
        self.boundary(
            "okx",
            "binance",
            lambda: self.third(funding_answer("1", "812.44"), tag="around the card"),
            inner="WITHDRAW_QUOTA_UNREADABLE",
            reason="SOURCE_RECHECK_FAILED",
            setup=self.healthy,
            network="BEP20",
            amount="25",
        )
        self.assertEqual(self.dispatches(), [])

    def test_the_contradiction_is_named_in_the_not_sent_detail(self):
        for when in ("before the card", "after the approval"):
            with self.subTest(when=when):
                self.reset()
                self.healthy()
                self.fresh_host()

                def change(when=when):
                    self.third(funding_answer("1", "812.44"), tag=when)

                def while_open(_params):
                    change()
                    return "approve"

                host = self.card_host([while_open] if when == "after the approval" else [])
                body = self.prepare_on(host, "okx", "binance", "25", network="BEP20")
                self.assertEqual(body["plan"]["available"], "812.44 USDT in funding", body["plan"])
                if when == "before the card":
                    change()
                result = self.confirm(host, body["planId"])
                self.assertEqual(
                    (result["status"], result.get("reason")), ("not-sent", "SOURCE_RECHECK_FAILED")
                )
                self.assertEqual(result.get("when"), when, result)
                self.assertTrue(result["detail"].startswith("WITHDRAW_QUOTA_UNREADABLE"), result)
                self.assertIn("availBal 812.44 above bal 1", result["detail"], result)
                self.assertEqual(len(host.cards), 0 if when == "before the card" else 1)
        self.assertEqual(self.dispatches(), [])

    def test_a_valid_third_snapshot_is_the_available_figure_and_covers_the_debit(self):
        self.third(funding_answer("50", "50"), evaluations=3, tag="50/50")
        self.fresh_host()
        start = len(okx_balance_reads(self.calls()))
        sent = self.sends("okx", "binance", "25", network="BEP20")
        self.assertEqual(sent["body"]["plan"]["available"], "50 USDT in funding", sent["body"]["plan"])
        # OKX's fee model is unconfirmed: the debit is 25 or 25 + 0.02.
        self.assertEqual(sent["body"]["plan"]["debit"], "25\u201325.02", sent["body"]["plan"])
        self.assertEqual(sent["result"]["status"], "sent")
        self.assertEqual(len(self.dispatches()), 1)
        # Prepare, the recheck before the card and the one after the approval: three scoped reads each.
        self.assert_three_scoped_reads(start, 3)

    def test_a_short_third_snapshot_is_insufficient_at_every_boundary(self):
        self.reset()
        self.third(funding_answer("1", "1"), tag="1/1 prepare")
        self.fresh_host()
        body = self.prepare("okx", "binance", network="BEP20", amount="25")
        self.assertEqual(self.hold_codes(body), ["INSUFFICIENT_BALANCE"], body)
        self.assertIn("funding 1", body["reasons"][0]["detail"], body)
        self.boundary(
            "okx",
            "binance",
            lambda: self.third(funding_answer("1", "1"), tag="1/1 around the card"),
            inner="INSUFFICIENT_BALANCE",
            reason="SOURCE_RECHECK_FAILED",
            setup=self.healthy,
            network="BEP20",
            amount="25",
        )
        self.assertEqual(self.dispatches(), [])

    def test_malformed_and_empty_third_snapshots(self):
        row = funding_answer(*HEALTHY)["data"][0]
        cases = {
            "availBal not a decimal": ({"code": "0", "data": [{**row, "availBal": "812.44x"}]}, "UNREADABLE"),
            "availBal missing": (
                {"code": "0", "data": [{k: v for k, v in row.items() if k != "availBal"}]},
                "UNREADABLE",
            ),
            "bal a number": ({"code": "0", "data": [{**row, "bal": 812.44}]}, "UNREADABLE"),
            "error code": ({"code": "50011", "msg": "Too Many Requests", "data": []}, "UNREADABLE"),
            "two USDT rows": ({"code": "0", "data": [row, row]}, "UNREADABLE"),
            "no data list": ({"code": "0", "data": None}, "UNREADABLE"),
            # The documented empty answer: no USDT row is no USDT.
            "empty": ({"code": "0", "data": []}, "EMPTY"),
        }
        for name, (answer, kind) in cases.items():
            with self.subTest(case=name):
                self.reset()
                self.third(answer, tag=name)
                self.fresh_host()
                body = self.prepare("okx", "binance", network="BEP20", amount="25")
                self.assertEqual(body.get("status"), "hold", body)
                if kind == "EMPTY":
                    self.assertEqual(self.hold_codes(body), ["INSUFFICIENT_BALANCE"], body)
                    self.assertIn("funding 0", body["reasons"][0]["detail"], body)
                else:
                    self.assertEqual(self.hold_codes(body), ["WITHDRAW_QUOTA_UNREADABLE"], body)
        self.assert_nothing_sent()


# --------------------------------------------------------------------------------------- round 19
COMPANION = {"bal": "1", "availBal": "1"}  # an unlabeled row beside the USDT one
FRESH = funding_answer("50", "50")  # a valid third snapshot that covers the 25-USDT debit


def rows(*items) -> dict:
    return {"code": "0", "data": list(items)}


def usdt_row(bal: str = "50", avail: str = "50") -> dict:
    return funding_answer(bal, avail)["data"][0]


# Third-snapshot shapes that are not an empty list and not exactly one exact-USDT object: each holds.
UNREADABLE_SHAPES = {
    "companion after": rows(usdt_row(), COMPANION),
    "companion before": rows(COMPANION, usdt_row()),
    "BTC row after": rows(usdt_row(), {"ccy": "BTC", "bal": "1", "availBal": "1"}),
    "BTC row before": rows({"ccy": "BTC", "bal": "1", "availBal": "1"}, usdt_row()),
    "null row after": rows(usdt_row(), None),
    "null row before": rows(None, usdt_row()),
    "unknown ccy row": rows(usdt_row(), {"ccy": "XYZ", "bal": "0", "availBal": "0"}),
    "null ccy row": rows({"ccy": None, "bal": "1", "availBal": "1"}, usdt_row()),
    "duplicate": rows(usdt_row(), usdt_row()),
    "BTC alone": rows({"ccy": "BTC", "bal": "50", "availBal": "50"}),
    "ccy absent": rows({"bal": "50", "availBal": "50"}),
    "ccy padded": rows({**usdt_row(), "ccy": " USDT"}),
    "ccy padded after": rows({**usdt_row(), "ccy": "USDT\n"}),
    "ccy lower case": rows({**usdt_row(), "ccy": "usdt"}),
    "ccy null": rows({**usdt_row(), "ccy": None}),
    "ccy a list": rows({**usdt_row(), "ccy": ["USDT"]}),
    "ccy a number": rows({**usdt_row(), "ccy": 1}),
    "row null": rows(None),
    "row a string": rows("USDT"),
    "row a list": rows([usdt_row()]),
    "row a number": rows(50),
    "contradictory": rows(usdt_row("1", "812.44")),
}


class OkxFundingShapeTests(RepairCase):
    """Round 19: every `asset/balances?ccy=USDT` snapshot (the two around the valuation and the third, the
    wallet) is validated whole before any figure is used. A successful `code` "0" with `data` [] is 0;
    exactly one object whose `ccy` is exactly "USDT", with decimal-string `bal` and `availBal` and
    availBal within bal, is the balance (other fields are ignored). Any other list holds
    WITHDRAW_QUOTA_UNREADABLE: unrelated or unlabeled rows are never filtered away. The unified funding
    fetchBalance fixture is poisoned (1e9 free), as in round 18."""

    def setUp(self) -> None:
        super().setUp()
        self.fresh_host()

    def snapshots(self, evaluation: list[dict], *, evaluations: int = 1) -> None:
        def change(f):
            for row in f[OKX_CURRENCIES]["data"]:
                row.update(wdQuota="50.00", usedWdQuota="0.00")
            f[OKX_FUNDING] = {"__sequence": evaluation * evaluations}
            f[OKX_FETCH_BALANCE] = {"USDT": {"free": 1_000_000_000, "used": 0, "total": 1_000_000_000}}
            f[OKX_VALUATION] = {
                "code": "0",
                "data": [{"details": {"funding": "1000.00"}, "totalBal": "1000.00", "ts": "1764300000000"}],
            }

        self.set_venue("okx", change)

    @staticmethod
    def with_companion(observation: int, *, first: bool = False) -> list[dict]:
        """Valid brackets 812.44/812.44 and a valid fresh 50/50 third, with the unlabeled companion row
        beside the USDT row of `observation` (1 and 2 bracket the valuation, 3 is the wallet)."""
        evaluation = [funding_answer(*HEALTHY), funding_answer(*HEALTHY), FRESH]
        row = evaluation[observation - 1]["data"][0]
        evaluation[observation - 1] = rows(COMPANION, row) if first else rows(row, COMPANION)
        return evaluation

    def prepared(self) -> tuple[dict, list]:
        self.fresh_host()
        start = len(okx_balance_reads(self.calls()))
        body = self.prepare("okx", "binance", network="BEP20", amount="25")
        return body, okx_balance_reads(self.calls())[start:]

    def assert_scoped(self, reads: list, count: int) -> None:
        self.assertEqual(
            [(c["args"]["method"], c["args"].get("params")) for c in reads],
            [("privateGetAssetBalances", {"ccy": "USDT"})] * count,
            reads,
        )

    def test_an_unlabeled_companion_in_any_observation_holds_at_prepare(self):
        for observation in (1, 2, 3):
            for first in (False, True):
                with self.subTest(observation=observation, companion_first=first):
                    self.reset()
                    self.snapshots(self.with_companion(observation, first=first))
                    body, reads = self.prepared()
                    self.assertEqual(body.get("status"), "hold", body)
                    self.assertEqual(self.hold_codes(body), ["WITHDRAW_QUOTA_UNREADABLE"], body)
                    self.assertIn("asset/balances", body["reasons"][0]["detail"], body)
                    # The evaluation stops at the snapshot that holds.
                    self.assert_scoped(reads, observation)
        self.assert_nothing_sent()

    def test_an_unlabeled_companion_around_the_card_sends_nothing(self):
        for observation in (1, 2, 3):
            with self.subTest(observation=observation):
                self.boundary(
                    "okx",
                    "binance",
                    lambda observation=observation: self.snapshots(self.with_companion(observation)),
                    inner="WITHDRAW_QUOTA_UNREADABLE",
                    reason="SOURCE_RECHECK_FAILED",
                    setup=lambda: self.snapshots([funding_answer(*HEALTHY)] * 2 + [FRESH]),
                    network="BEP20",
                    amount="25",
                )
        self.assertEqual(self.dispatches(), [])

    def test_every_other_third_snapshot_shape_holds(self):
        for name, third in UNREADABLE_SHAPES.items():
            with self.subTest(shape=name):
                self.reset()
                self.snapshots([funding_answer(*HEALTHY), funding_answer(*HEALTHY), third])
                body, reads = self.prepared()
                self.assertEqual(body.get("status"), "hold", body)
                self.assertEqual(self.hold_codes(body), ["WITHDRAW_QUOTA_UNREADABLE"], body)
                self.assert_scoped(reads, 3)
        self.assert_nothing_sent()

    def test_controls(self):
        # [] is zero; one valid USDT row is its figure (unused fields allowed), shown against the
        # 812.44 brackets; a valid short row is insufficient.
        extra = rows({**usdt_row(), "frozenBal": "0", "uTime": "1764300000000", "note": None})
        for name, third, expected in (
            ("empty", rows(), ("hold", "INSUFFICIENT_BALANCE", "funding 0")),
            ("short 1/1", rows(usdt_row("1", "1")), ("hold", "INSUFFICIENT_BALANCE", "funding 1")),
            ("fresh 50/50", FRESH, ("ready", None, "50 USDT in funding")),
            ("fresh with unused fields", extra, ("ready", None, "50 USDT in funding")),
        ):
            with self.subTest(control=name):
                self.reset()
                self.snapshots([funding_answer(*HEALTHY), funding_answer(*HEALTHY), third])
                body, reads = self.prepared()
                status, code, shown = expected
                self.assertEqual(body.get("status"), status, body)
                if code:
                    self.assertEqual(self.hold_codes(body), [code], body)
                    self.assertIn(shown, body["reasons"][0]["detail"], body)
                else:
                    self.assertEqual(body["plan"]["available"], shown, body["plan"])
                    self.assertIn("availBal 812.44", body["plan"]["withdrawQuota"], body["plan"])
                self.assert_scoped(reads, 3)
        self.assert_nothing_sent()

    def test_a_valid_fresh_snapshot_sends_once(self):
        self.snapshots([funding_answer(*HEALTHY), funding_answer(*HEALTHY), FRESH], evaluations=3)
        self.fresh_host()
        start = len(okx_balance_reads(self.calls()))
        sent = self.sends("okx", "binance", "25", network="BEP20")
        self.assertEqual(sent["body"]["plan"]["available"], "50 USDT in funding", sent["body"]["plan"])
        self.assertEqual(len(self.dispatches()), 1)
        self.assert_scoped(okx_balance_reads(self.calls())[start:], 9)


# --------------------------------------------------------------------------------------- round 20
def aggregate(funding: str) -> dict:
    """One `asset-valuation?ccy=USD` aggregate (OKX v5 "Get account asset valuation")."""
    return {
        "details": {"classic": "0", "earn": "0", "funding": funding, "trading": "0"},
        "totalBal": funding,
        "ts": "1764300000000",
    }


ARBITER_CAP = cap("50.00", "0.00", "100.00", "100")  # 49.475252474752: the 100.00 aggregate alone
TRADING_100 = {
    "code": "0",
    "data": [{"details": [{"ccy": "USDT", "eq": "100.00", "eqUsd": "100.00"}], "totalEq": "100.00"}],
}
# Successful valuation answers whose `data` is not exactly one aggregate, or whose one aggregate shows no
# decimal `details.funding`: none of them proves the quota, in either order of its rows.
UNUSABLE_VALUATIONS = {
    "conflict 100 then 300": rows(aggregate("100.00"), aggregate("300.00")),
    "conflict 300 then 100": rows(aggregate("300.00"), aggregate("100.00")),
    "identical pair": rows(aggregate("100.00"), aggregate("100.00")),
    "three aggregates": rows(aggregate("100.00"), aggregate("100.00"), aggregate("100.00")),
    "null companion after": rows(aggregate("100.00"), None),
    "null companion before": rows(None, aggregate("100.00")),
    "empty companion after": rows(aggregate("100.00"), {}),
    "companion without funding before": rows({"details": {}, "ts": "1764300000000"}, aggregate("100.00")),
    "malformed companion funding after": rows(aggregate("100.00"), aggregate("1e2")),
    "string companion after": rows(aggregate("100.00"), "100.00"),
    "empty": rows(),
    "one null aggregate": rows(None),
    "one empty aggregate": rows({}),
    "details null": rows({**aggregate("100.00"), "details": None}),
    "details a list": rows({**aggregate("100.00"), "details": [{"funding": "100.00"}]}),
    "funding a number": rows({**aggregate("100.00"), "details": {"funding": 100}}),
    "funding missing": rows({**aggregate("100.00"), "details": {"trading": "0"}}),
    "aggregate a list": rows([aggregate("100.00")]),
}


class OkxValuationAggregateTests(RepairCase):
    """Round 20 (arbiter-upheld): `asset-valuation?ccy=USD` must answer exactly one usable aggregate before
    its `details.funding` bounds the unit value of USDT. The arbiter's case: 25 USDT (debit up to 25.02) from
    100 USDT in funding, 50.00 USD quota, 0.00 used, no trading bound, and two same-timestamp aggregates
    with funding 100.00 and 300.00. Taking the first gave ready (cap 49.475252474752) in one order and
    WITHDRAW_QUOTA_UNPROVEN in the other; any count other than one, identical or not, now holds
    WITHDRAW_QUOTA_UNREADABLE at prepare and at both rechecks, and nothing is sent."""

    def setUp(self) -> None:
        super().setUp()
        self.fresh_host()

    def okx(self, valuation: dict, *, trading: dict | None = None) -> None:
        def change(f):
            for row in f[OKX_CURRENCIES]["data"]:
                row.update(wdQuota="50.00", usedWdQuota="0.00")
            f[OKX_FUNDING] = funding_answer("100", "100")
            f[OKX_VALUATION] = valuation
            if trading is not None:
                f[OKX_TRADING] = trading

        self.set_venue("okx", change)

    def prepared(self, amount: str = "25") -> dict:
        self.fresh_host()
        return self.prepare("okx", "binance", network="BEP20", amount=amount)

    def test_two_conflicting_aggregates_hold_in_either_order(self):
        for name in ("conflict 100 then 300", "conflict 300 then 100"):
            for trading in (None, TRADING_100):
                with self.subTest(order=name, trading=trading is not None):
                    self.reset()
                    self.okx(UNUSABLE_VALUATIONS[name], trading=trading)
                    body = self.prepared()
                    self.assertEqual(body.get("status"), "hold", body)
                    self.assertEqual(self.hold_codes(body), ["WITHDRAW_QUOTA_UNREADABLE"], body)
                    self.assertIn("asset-valuation", body["reasons"][0]["detail"], body)
        self.assert_nothing_sent()

    def test_every_unusable_valuation_holds(self):
        for name, valuation in UNUSABLE_VALUATIONS.items():
            with self.subTest(valuation=name):
                self.reset()
                self.okx(valuation)
                body = self.prepared()
                self.assertEqual(body.get("status"), "hold", body)
                self.assertEqual(self.hold_codes(body), ["WITHDRAW_QUOTA_UNREADABLE"], body)
        self.assert_nothing_sent()

    def test_conflicting_aggregates_around_the_card_send_nothing(self):
        for name in ("conflict 100 then 300", "conflict 300 then 100"):
            with self.subTest(order=name):
                self.boundary(
                    "okx",
                    "binance",
                    lambda name=name: self.okx(UNUSABLE_VALUATIONS[name]),
                    inner="WITHDRAW_QUOTA_UNREADABLE",
                    reason="SOURCE_RECHECK_FAILED",
                    setup=lambda: self.okx(rows(aggregate("100.00"))),
                    network="BEP20",
                    amount="25",
                )
        self.assertEqual(self.dispatches(), [])

    def test_controls(self):
        self.assertEqual(ARBITER_CAP, Decimal("49.475252474752"))
        # The valid 100.00 aggregate alone: ready with its own cap.
        self.okx(rows(aggregate("100.00")))
        ready = self.prepared()
        self.assertEqual(ready.get("status"), "ready", ready)
        self.assertIn(f"{ARBITER_CAP} USDT", ready["plan"]["withdrawQuota"], ready["plan"])
        # The valid 300.00 aggregate alone proves at most 16.49... USDT: unproven.
        self.reset()
        self.okx(rows(aggregate("300.00")))
        held = self.prepared()
        self.assertEqual(self.hold_codes(held), ["WITHDRAW_QUOTA_UNPROVEN"], held)
        # A failed read and an error code stay unreadable, with no fallback to the trading bound.
        for name, valuation in (
            ("failed read", {"__error": {"code": "EXCHANGE_ERROR", "message": "x"}}),
            ("error code", {"code": "50011", "msg": "Too Many Requests", "data": []}),
        ):
            with self.subTest(control=name):
                self.reset()
                self.okx(valuation, trading=TRADING_100)
                body = self.prepared()
                self.assertEqual(self.hold_codes(body), ["WITHDRAW_QUOTA_UNREADABLE"], body)
        # The valid 300.00 aggregate with a valid independent trading bound (eq = eqUsd = 100.00):
        # min(300.01 / 99, 100.01 / 99.99) is the trading one, so 49.98 * 99.99 / 100.01.
        trading_cap = (Decimal("49.98") * Decimal("99.99") / Decimal("100.01")).quantize(
            Decimal("1e-12"), rounding="ROUND_FLOOR"
        )
        self.assertEqual(trading_cap.normalize(), Decimal("49.9700049995"))
        self.reset()
        self.okx(rows(aggregate("300.00")), trading=TRADING_100)
        both = self.prepared()
        self.assertEqual(both.get("status"), "ready", both)
        self.assertIn("49.9700049995 USDT", both["plan"]["withdrawQuota"], both["plan"])
        self.assertIn("eqUsd 100.00", both["plan"]["withdrawQuota"], both["plan"])
        self.assert_nothing_sent()

    def test_a_valid_singleton_sends_once(self):
        self.okx(rows(aggregate("100.00")))
        self.fresh_host()
        sent = self.sends("okx", "binance", "25", network="BEP20")
        self.assertEqual(sent["result"]["status"], "sent")
        self.assertEqual(len(self.dispatches()), 1)
