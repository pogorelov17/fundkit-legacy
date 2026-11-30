"""Round 16, item 5: a printed figure's value and its last-digit margin come from the same text.

OKX's 24 h quota bound and WhiteBIT's withdrawable bound move every printed figure by one unit of its own
last digit the unsafe way. The value was parsed from the trimmed text, but the margin was counted on the
raw text, so a trailing space or newline ("100.00 ") added a decimal place: a tenfold smaller margin, a
larger proven amount. Now both come from one normalized text: whitespace never adds precision or raises a
bound, while trailing zeros keep their meaning ("100.0000" is finer than "100.00"). A contradictory OKX
trading valuation (eqUsd 0 for a positive eq) proves nothing by itself, and legitimate funding evidence
still decides. Expected figures are computed here with Decimal from the documented formulas, never read
from lib/. Everything is synthetic; nothing reaches a venue.
"""

from __future__ import annotations

from decimal import ROUND_FLOOR, Decimal, getcontext

from tests.test_contract_repair import RepairCase
from tests.test_venues import OKX_CURRENCIES
from tests.venue_fixtures import (
    OKX_FUNDING,
    OKX_TRADING,
    OKX_VALUATION,
    WHITEBIT_MAIN,
    WHITEBIT_WITHDRAWABLE,
    whitebit_main,
    whitebit_withdrawable,
)

getcontext().prec = 50
OKX_FEE = Decimal("0.02")  # OKX USDT-BSC fee in the synthetic fixtures (unconfirmed: debit <= W + fee)
STEP = Decimal("0.000001")
PADS = ("{} ", " {}", "{}\n", "\t{}\t")


def floor12(value: Decimal) -> Decimal:
    return value.quantize(Decimal("1e-12"), rounding=ROUND_FLOOR)


def ulp(text: str) -> Decimal:
    text = text.strip()
    return Decimal(1).scaleb(-len(text.split(".")[1])) if "." in text else Decimal(1)


def okx_cap(quota: str, used: str, units: list[tuple[str, str]]) -> Decimal:
    """(wdQuota - ulp) - (usedWdQuota + ulp) over the smallest unit bound (usd + ulp) / (usdt - ulp)."""
    remaining = (Decimal(quota.strip()) - ulp(quota)) - (Decimal(used.strip()) + ulp(used))
    bound = min(
        (Decimal(usd.strip()) + ulp(usd)) / (Decimal(usdt.strip()) - ulp(usdt)) for usd, usdt in units
    )
    return floor12(remaining / bound)


def okx_amounts(cap: Decimal) -> tuple[str, str]:
    """The largest amount whose debit fits the cap, and the next one up (OKX step 1e-6)."""
    fits = ((cap - OKX_FEE) / STEP).to_integral_value(rounding=ROUND_FLOOR) * STEP
    return str(fits.normalize()), str((fits + STEP).normalize())


def whitebit_cap(available: str, main: str, total: str) -> Decimal:
    """floor12((A - ulp(A)) * M / (T + ulp(T)))."""
    low = Decimal(available.strip()) - ulp(available)
    return floor12(low * Decimal(main.strip()) / (Decimal(total.strip()) + ulp(total)))


class OkxFigureTextTests(RepairCase):
    QUOTA = ("50.00", "0.00")

    def setUp(self) -> None:
        super().setUp()
        self.figures()
        self.fresh_host()

    def figures(self, quota="50.00", used="0.00", available="100.00", usd="100.00", trading=None) -> None:
        def change(f):
            for row in f[OKX_CURRENCIES]["data"]:
                row.update(wdQuota=quota, usedWdQuota=used)
            f[OKX_FUNDING] = {
                "code": "0",
                "data": [{"ccy": "USDT", "bal": available, "frozenBal": "0", "availBal": available}],
            }
            f[OKX_VALUATION] = {
                "code": "0",
                "data": [{"details": {"funding": usd}, "totalBal": usd, "ts": "1764300000000"}],
            }
            details = [] if trading is None else [{"ccy": "USDT", "eq": trading[0], "eqUsd": trading[1]}]
            f[OKX_TRADING] = {"code": "0", "data": [{"details": details, "totalEq": "0"}]}

        self.set_venue("okx", change)

    def asked(self, amount: str) -> dict:
        self.drain_terminals()
        body, _, _ = self.host_t3.tool_full(
            "fundkit_transfer_prepare",
            {"from": "okx", "to": "binance", "amount": amount, "network": "BEP20"},
            timeout=120,
        )
        return body

    def assert_bound(self, cap: Decimal, label: str) -> None:
        fits, above = okx_amounts(cap)
        ready = self.asked(fits)
        self.assertEqual(ready.get("status"), "ready", (label, ready))
        self.assertIn(
            f"{cap.normalize()} USDT proven", ready["plan"]["withdrawQuota"], (label, ready["plan"])
        )
        held = self.asked(above)
        self.assertEqual(held.get("status"), "hold", (label, held))
        self.assertEqual([r["code"] for r in held["reasons"]], ["WITHDRAW_QUOTA_UNPROVEN"], (label, held))

    def test_whitespace_never_adds_precision(self):
        clean = {"quota": "50.00", "used": "0.00", "available": "100.00", "usd": "100.00"}
        cap = okx_cap("50.00", "0.00", [("100.00", "100.00")])
        self.assertEqual(cap, floor12(Decimal("49.98") * Decimal("99.99") / Decimal("100.01")))
        self.assert_bound(cap, "clean")
        for field, value in clean.items():
            for pad in PADS:
                with self.subTest(field=field, pad=repr(pad)):
                    self.figures(**{**clean, field: pad.format(value)})
                    self.fresh_host()
                    self.assert_bound(cap, f"{field} {pad!r}")
        self.assert_nothing_sent()

    def test_trailing_zeros_and_fractions_keep_their_meaning(self):
        for figures in (
            {"available": "100.0000", "usd": "100.00"},
            {"available": "100", "usd": "100.00"},
            {"available": "100.5", "usd": "99.95"},
            {"available": "100.50", "usd": "99.950", "quota": "50.5", "used": "0.25"},
        ):
            with self.subTest(**figures):
                quota, used = figures.get("quota", "50.00"), figures.get("used", "0.00")
                self.figures(**figures)
                self.fresh_host()
                cap = okx_cap(quota, used, [(figures["usd"], figures["available"])])
                self.assert_bound(cap, str(figures))
        self.assert_nothing_sent()

    def test_a_contradictory_trading_valuation_proves_nothing(self):
        funding_only = okx_cap("50.00", "0.00", [("100.00", "100.00")])
        for trading in (("100", "0"), ("100", "0.00"), ("250.5", "0.000")):
            with self.subTest(eq=trading[0], eqUsd=trading[1]):
                self.figures(trading=trading)
                self.fresh_host()
                self.assert_bound(funding_only, str(trading))
                self.assertIn("asset-valuation funding", self.asked("1")["plan"]["withdrawQuota"])
        # A legitimate trading valuation still bounds the unit (here below the funding one).
        self.figures(trading=("100", "99.00"))
        self.fresh_host()
        both = okx_cap("50.00", "0.00", [("100.00", "100.00"), ("99.00", "100")])
        self.assertGreater(both, funding_only)
        self.assert_bound(both, "legitimate trading")
        self.assert_nothing_sent()

    def test_rechecks_use_the_normalized_figures(self):
        # Prepared with ample funding; at the recheck the same small figures with a trailing newline must
        # bound as without it: the debit above the right bound sends nothing, before or after the card.
        cap = okx_cap("50.00", "0.00", [("100.00", "100.00")])
        _fits, above = okx_amounts(cap)
        self.boundary(
            "okx",
            "binance",
            lambda: self.figures(available="100.00\n", usd="100.00\n", quota="50.00\n", used="0.00\n"),
            inner="WITHDRAW_QUOTA_UNPROVEN",
            reason="SOURCE_RECHECK_FAILED",
            setup=lambda: self.figures(available="1000.00", usd="1000.00"),
            network="BEP20",
            amount=above,
        )

    def test_padded_unchanged_figures_still_confirm(self):
        cap = okx_cap("50.00", "0.00", [("100.00", "100.00")])
        fits, _above = okx_amounts(cap)
        host = self.card_host(["approve"])
        body = self.prepare_on(host, "okx", "binance", fits, network="BEP20")
        self.figures(available=" 100.00 ", usd="100.00 ", quota="50.00 ", used=" 0.00")
        result = self.confirm(host, body["planId"])
        self.assertEqual(result["status"], "sent", result)
        self.assertEqual(len(self.dispatches()), 1)


class WhiteBitFigureTextTests(RepairCase):
    def answers(self, *, available="100.00", total="5000.00", main="812.44", usdt="900") -> None:
        def change(f):
            f[WHITEBIT_WITHDRAWABLE] = whitebit_withdrawable(usdt=usdt, total=total, available=available)
            f[WHITEBIT_MAIN] = whitebit_main(main)

        self.set_venue("whitebit", change)
        self.fresh_host()

    def shown(self) -> str:
        # 6 USDT: above WhiteBIT's minimum (5) and inside every bound below (about 16 USDT).
        body = self.prepare("whitebit", "okx", network="BEP20", amount="6")
        self.assertEqual(body.get("status"), "ready", body)
        return body["plan"]["withdrawable"]

    def test_whitespace_never_adds_precision(self):
        cap = whitebit_cap("100.00", "812.44", "5000.00")
        self.answers()
        self.assertTrue(self.shown().startswith(f"{cap.normalize()} USDT proven withdrawable"))
        for field, value in (("available", "100.00"), ("total", "5000.00"), ("main", "812.44")):
            for pad in PADS:
                with self.subTest(field=field, pad=repr(pad)):
                    self.answers(**{field: pad.format(value)})
                    self.assertTrue(self.shown().startswith(f"{cap.normalize()} USDT proven withdrawable"))
        self.assert_nothing_sent()

    def test_trailing_zeros_and_fractions_keep_their_meaning(self):
        for available, total, main in (
            ("100.0000", "5000.00", "812.44"),
            ("100", "5000", "812.44"),
            ("99.95", "4999.5", "812.4"),
        ):
            with self.subTest(available=available, total=total, main=main):
                self.answers(available=available, total=total, main=main)
                cap = whitebit_cap(available, main, total)
                self.assertTrue(self.shown().startswith(f"{cap.normalize()} USDT proven withdrawable"))
        self.assert_nothing_sent()

    def test_limits_on_both_sides_and_the_confirmation(self):
        cap = whitebit_cap("100.00", "812.44", "5000.00")
        self.answers(available="100.00 ", total="5000.00\n")
        # WhiteBIT's fee is included in the amount: the withdrawal amount itself must fit the bound.
        step = Decimal("0.000001")
        fits = (cap / step).to_integral_value(rounding=ROUND_FLOOR) * step
        held = self.prepare("whitebit", "okx", network="BEP20", amount=str((fits + step).normalize()))
        self.assertEqual(held.get("status"), "hold", held)
        self.assertEqual([r["code"] for r in held["reasons"]], ["WITHDRAWABLE_ACCOUNT_CAP_UNPROVEN"], held)
        host = self.card_host(["approve"])
        body = self.prepare_on(host, "whitebit", "okx", str(fits.normalize()), network="BEP20")
        result = self.confirm(host, body["planId"])
        self.assertEqual(result["status"], "sent", result)
        self.assertEqual(len(self.dispatches()), 1)
