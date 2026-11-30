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
from tests.venue_fixtures import OKX_FUNDING, OKX_TRADING, OKX_VALUATION, kucoin_quota_key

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
