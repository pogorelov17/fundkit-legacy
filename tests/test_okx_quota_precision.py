"""Round 15, finding 4: OKX's USD quota is turned into USDT with a conservative unit value that keeps
every figure's own printed precision, the denominator included.

One USDT is worth at most (funding USD + one unit of its last digit) / (availBal USDT - one unit of its
last digit), and the remaining quota is (wdQuota - ulp) - (usedWdQuota + ulp). With funding "100.00",
availBal "100", wdQuota "50.00" and usedWdQuota "0.00":
    remaining = 49.98, unit <= 100.01 / 99, cap = floor12(49.98 x 99 / 100.01) = 49.475252474752.
Round 14 divided by the full availBal (100), proving floor12(49.98 x 100 / 100.01) = 49.975002499750.
The same bound applies at prepare and at both rechecks. Expected figures are computed here with Decimal,
never read from lib/. Everything is synthetic; nothing reaches a venue.
"""

from __future__ import annotations

from decimal import ROUND_FLOOR, Decimal, getcontext

from tests.test_contract_repair import RepairCase
from tests.test_venues import OKX_CURRENCIES
from tests.venue_fixtures import OKX_FUNDING, OKX_VALUATION

getcontext().prec = 50
FEE = Decimal("0.02")  # OKX USDT-BSC fee in the synthetic fixtures (fee model unconfirmed: debit ≤ W + fee)


def floor12(value: Decimal) -> Decimal:
    return value.quantize(Decimal("1e-12"), rounding=ROUND_FLOOR)


def ulp(text: str) -> Decimal:
    return Decimal(1).scaleb(-len(text.split(".")[1])) if "." in text else Decimal(1)


def cap(quota: str, used: str, funding: str, available: str) -> Decimal:
    remaining = (Decimal(quota) - ulp(quota)) - (Decimal(used) + ulp(used))
    return floor12(remaining * (Decimal(available) - ulp(available)) / (Decimal(funding) + ulp(funding)))


class OkxQuotaPrecisionTests(RepairCase):
    def setUp(self) -> None:
        super().setUp()
        self.assertEqual(cap("50.00", "0.00", "100.00", "100"), Decimal("49.475252474752"))
        self.quota()
        self.fresh_host()

    def quota(self) -> None:
        def change(f):
            for row in f[OKX_CURRENCIES]["data"]:
                row.update(wdQuota="50.00", usedWdQuota="0.00")

        self.set_venue("okx", change)
        self.funding("1000", "1000.00")

    def funding(self, available: str, usd: str) -> None:
        def change(f):
            f[OKX_FUNDING] = {
                "code": "0",
                "data": [{"ccy": "USDT", "bal": available, "frozenBal": "0", "availBal": available}],
            }
            f[OKX_VALUATION] = {
                "code": "0",
                "data": [{"details": {"funding": usd}, "totalBal": usd, "ts": "1764300000000"}],
            }

        self.set_venue("okx", change)

    def prepared(self, amount: str) -> dict:
        self.drain_terminals()
        body, _, _ = self.host_t3.tool_full(
            "fundkit_transfer_prepare",
            {"from": "okx", "to": "binance", "amount": amount, "network": "BEP20"},
            timeout=120,
        )
        return body

    def test_prepare_uses_the_denominator_margin(self):
        limit = cap("50.00", "0.00", "100.00", "100")
        fits = str(limit - FEE).rstrip("0")[: len("49.455252")]  # 49.455252: debit 49.475252 ≤ cap
        above = "49.455253"  # debit 49.475253 > cap
        self.assertLessEqual(Decimal(fits) + FEE, limit)
        self.assertGreater(Decimal(above) + FEE, limit)
        self.assertLess(Decimal(above) + FEE, cap("50.00", "0.00", "100.00", "100.00"))
        self.funding("100", "100.00")
        self.fresh_host()
        ready = self.prepared(fits)
        self.assertEqual(ready.get("status"), "ready", ready)
        self.assertIn(f"{limit} USDT", ready["plan"]["withdrawQuota"], ready["plan"])
        held = self.prepared(above)
        self.assertEqual(held.get("status"), "hold", held)
        self.assertEqual([r["code"] for r in held["reasons"]], ["WITHDRAW_QUOTA_UNPROVEN"], held)
        # The raw precision decides: availBal "100.00" loses only 0.01, and the same amount fits.
        self.funding("100.00", "100.00")
        self.fresh_host()
        precise = self.prepared(above)
        self.assertEqual(precise.get("status"), "ready", precise)
        self.assert_nothing_sent()

    def test_rechecks_use_the_same_bound(self):
        # Prepared with 1000 USDT valued at 1000.00 USD (cap 49.93…); then the funding shrinks to 100
        # USDT at 100.00 USD with the quota unchanged: the 49.475253 debit is above 49.475252474752.
        self.boundary(
            "okx",
            "binance",
            lambda: self.funding("100", "100.00"),
            inner="WITHDRAW_QUOTA_UNPROVEN",
            reason="SOURCE_RECHECK_FAILED",
            setup=self.quota,
            network="BEP20",
            amount="49.455253",
        )

    def test_rechecks_pass_with_the_same_figures_at_finer_precision(self):
        host = self.card_host(["approve"])
        body = self.prepare_on(host, "okx", "binance", "49.455253", network="BEP20")
        self.funding("100.00", "100.00")
        result = self.confirm(host, body["planId"])
        self.assertEqual(result["status"], "sent", result)
        self.assertEqual(len(self.dispatches()), 1)
