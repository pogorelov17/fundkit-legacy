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
