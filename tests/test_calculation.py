"""Round 14 (arbitrated contract, item 1): the transfer calculation, checked against an independent model.

The model below is written from the contract, not from lib/: integer units of 1e-12 USDT, a withdrawal
amount W and a source fee f; the source fee is either on top (debit D = W + f, incoming N = W), included
(D = W, N = W - f), or unconfirmed (both scenarios are possible). Per scenario the destination's deposit
fee is d = b + ceil(r * N), rounded up once at 1e-12, the credit C = N - d and the total cost D - C = f + d.
Extrema are taken over the scenarios after each scenario is computed, never from mutually exclusive
extrema. A target credit T at 0 <= r < 1 needs N* = ceil((T + b) / (1 - r)); the withdrawal is N* (plus f
when the fee may be included), rounded up to the source step; r >= 1 never reaches a positive target.

lib/venues/calculation.mjs is evaluated with node; nothing here reads a venue or sends anything.
"""

from __future__ import annotations

import itertools
import json
import subprocess
import unittest
from decimal import ROUND_CEILING, Decimal, localcontext

from tests.support import NODE, ROOT

CALCULATION = ROOT / "lib" / "venues" / "calculation.mjs"
DECIMAL = ROOT / "lib" / "venues" / "decimal.mjs"
U = Decimal("1e-12")
MODELS = ("on top", "included", "unconfirmed")


def text(value: Decimal | None) -> str | None:
    """The shortest exact decimal string (as lib/venues/decimal.mjs formatDecimal prints it)."""
    if value is None:
        return None
    value = value.quantize(U)
    sign = "-" if value < 0 else ""
    whole, _, fraction = f"{abs(value):f}".partition(".")
    fraction = fraction.rstrip("0")
    return f"{sign}{whole}{'.' + fraction if fraction else ''}"


# ----------------------------------------------------------------------------- independent model
def ceil_units(value: Decimal) -> Decimal:
    with localcontext() as ctx:
        ctx.prec = 80
        return (value / U).to_integral_value(rounding=ROUND_CEILING) * U


def scenarios(w: Decimal, f: Decimal, model: str) -> list[tuple[str, Decimal, Decimal]]:
    on_top = ("on top", w + f, w)
    included = ("included", w, w - f)
    return {"on top": [on_top], "included": [included]}.get(model, [on_top, included])


def model_calculation(w: str, f: str, model: str, fixed: str | None, rate: str | None) -> dict:
    """The contract's figures, as strings; `fixed` None means the destination fee is unknown."""
    amount, source_fee = Decimal(w), Decimal(f)
    rows = []
    for basis, debit, incoming in scenarios(amount, source_fee, model):
        if fixed is None:
            rows.append((basis, debit, incoming, None, None, None))
            continue
        with localcontext() as ctx:
            ctx.prec = 80
            fee = Decimal(fixed) + ceil_units(Decimal(rate or "0") * incoming)
        credit = incoming - fee
        rows.append((basis, debit, incoming, fee, credit, debit - credit))

    def span(index: int) -> dict | None:
        values = [row[index] for row in rows]
        if any(value is None for value in values):
            return None
        return {"min": text(min(values)), "max": text(max(values))}

    return {
        "scenarios": [
            {
                "sourceFee": basis,
                "debit": text(debit),
                "incoming": text(incoming),
                "destinationFee": text(fee),
                "credit": text(credit),
                "cost": text(cost),
            }
            for basis, debit, incoming, fee, credit, cost in rows
        ],
        "debit": span(1),
        "incoming": span(2),
        "destinationFeeRange": span(3),
        "credit": span(4),
        "cost": span(5),
    }


def model_credit_min(w: Decimal, f: Decimal, model: str, fixed: str, rate: str) -> Decimal:
    figures = model_calculation(str(w), str(f), model, fixed, rate)
    return Decimal(figures["credit"]["min"])


def model_target(target: str, f: str, model: str, fixed: str, rate: str, step: str) -> Decimal:
    """The least step multiple W > 0 whose worst credit reaches the target, by a search on the model's
    own forward figures (monotone for r < 1), independent of any closed form."""
    goal, source_fee, unit = Decimal(target), Decimal(f), Decimal(step)

    def reaches(k: int) -> bool:
        return k > 0 and model_credit_min(unit * k, source_fee, model, fixed, rate) >= goal

    high = 1
    while not reaches(high):
        high *= 2
    low = 0
    while high - low > 1:
        middle = (low + high) // 2
        if reaches(middle):
            high = middle
        else:
            low = middle
    return unit * high


# ----------------------------------------------------------------------------- the implementation
def run_js(body: str):
    script = (
        f"const c = await import({json.dumps(CALCULATION.as_uri())});"
        f"const d = await import({json.dumps(DECIMAL.as_uri())});"
        "const p = d.parseDecimal;"
        f"const run = () => {{ {body} }};"
        "try { console.log(JSON.stringify({ ok: run() ?? null })); }"
        "catch (error) {"
        " console.log(JSON.stringify({ code: error.code ?? 'THROWN', message: error.message })); }"
    )
    result = subprocess.run(
        [NODE, "--input-type=module", "-e", script], capture_output=True, text=True, timeout=60, check=False
    )
    if result.returncode != 0:
        errors = [line for line in result.stderr.splitlines() if "Error" in line]
        return {"code": "NODE_FAILED", "message": errors[:1] or result.stderr.strip().splitlines()[-1:]}
    return json.loads(result.stdout)


def fee_record(fixed: str | None, rate: str | None) -> dict:
    if fixed is None:
        return {"status": "unknown", "value": None, "rate": None}
    return {"value": fixed, **({"rate": rate} if rate is not None else {})}


def lib_record(w: str, f: str, model: str, fixed: str | None, rate: str | None) -> dict:
    deposit_fee = json.dumps(fee_record(fixed, rate))
    return run_js(
        f"return c.calculationRecord({{ amount: p('{w}'), fee: p('{f}'), feeModel: '{model}', "
        f"depositFee: {deposit_fee} }});"
    )


def lib_target(target: str, f: str, model: str, fixed: str, rate: str, step: str) -> dict:
    deposit_fee = json.dumps(fee_record(fixed, rate))
    return run_js(
        f"return d.formatDecimal(c.solveTarget(p('{target}'), {{ fee: p('{f}'), feeModel: '{model}', "
        f"step: p('{step}') }}, {deposit_fee}));"
    )


# Destination fees: (fixed, rate). None as fixed: unknown.
FEES = {
    "known zero": ("0", None),
    "zero rate": ("0", "0"),
    "fixed": ("1.1", None),
    "rate": ("0", "0.0275"),
    "fixed and rate": ("0.5", "0.01"),
    "near one": ("0", "0.999999"),
    "finest rate": ("0", "0.000000000001"),
    "fractional fixed": ("0.000000000001", "0.333333333333"),
}


class CalculationModelTests(unittest.TestCase):
    """Every figure of the stored calculation equals the independent model, scenario by scenario."""

    def test_every_model_fee_kind_and_amount(self):
        amounts = (("40", "0.4"), ("1.000000000001", "0.000000000001"), ("25", "0"), ("100.02", "0.02"))
        for (w, f), model, (name, (fixed, rate)) in itertools.product(amounts, MODELS, FEES.items()):
            with self.subTest(W=w, f=f, model=model, fee=name):
                got = lib_record(w, f, model, fixed, rate)
                self.assertIn("ok", got, got)
                record = got["ok"]
                expected = model_calculation(w, f, model, fixed, rate)
                self.assertEqual(record["scenarios"], expected["scenarios"])
                self.assertEqual(record["debit"], expected["debit"])
                self.assertEqual(record["incoming"], expected["incoming"])
                self.assertEqual(record["credit"], expected["credit"])
                self.assertEqual(record["cost"], expected["cost"])
                fee = record["destinationFee"]
                self.assertEqual(fee["status"], "known")
                self.assertEqual(fee["asset"], "USDT")
                self.assertEqual(fee["basis"], "incoming")
                self.assertEqual(
                    {"min": fee["min"], "max": fee["max"]}, expected["destinationFeeRange"], record
                )
                for row in record["scenarios"]:
                    self.assertEqual(Decimal(row["cost"]), Decimal(f) + Decimal(row["destinationFee"]), row)

    def test_unknown_fee_has_no_credit_and_no_cost(self):
        for model in MODELS:
            with self.subTest(model=model):
                record = lib_record("40", "0.4", model, None, None)["ok"]
                expected = model_calculation("40", "0.4", model, None, None)
                self.assertEqual(record["scenarios"], expected["scenarios"])
                self.assertEqual(record["incoming"], expected["incoming"])
                self.assertIsNone(record["credit"])
                self.assertIsNone(record["cost"])
                fee = record["destinationFee"]
                self.assertEqual(
                    (fee["status"], fee["kind"], fee["min"], fee["max"]), ("unknown",) * 2 + (None,) * 2
                )

    def test_fee_kinds_are_named(self):
        for name, kind in (
            ("known zero", "zero"),
            ("zero rate", "zero"),
            ("fixed", "fixed"),
            ("rate", "rate"),
            ("fixed and rate", "fixed and rate"),
        ):
            with self.subTest(fee=name):
                fixed, rate = FEES[name]
                fee = lib_record("40", "0.4", "on top", fixed, rate)["ok"]["destinationFee"]
                self.assertEqual(fee["kind"], kind)
                self.assertEqual(fee["fixed"], fixed)
                self.assertEqual(fee["rate"], rate if rate not in (None,) else None)

    def test_the_arbitrated_examples(self):
        # Rate 0.0275, W 40, source fee 0.4 unconfirmed: fee 1.089-1.1, credit 38.511-38.9, cost 1.489-1.5.
        record = lib_record("40", "0.4", "unconfirmed", "0", "0.0275")["ok"]
        self.assertEqual(record["destinationFee"]["min"], "1.089")
        self.assertEqual(record["destinationFee"]["max"], "1.1")
        self.assertEqual(record["credit"], {"min": "38.511", "max": "38.9"})
        self.assertEqual(record["cost"], {"min": "1.489", "max": "1.5"})
        self.assertEqual(record["incoming"], {"min": "39.6", "max": "40"})
        # Fixed 1.1 with fee 0.4 costs 1.5 in either scenario; fee 1 with no destination fee costs 1.
        self.assertEqual(
            lib_record("40", "0.4", "unconfirmed", "1.1", None)["ok"]["cost"], {"min": "1.5", "max": "1.5"}
        )
        self.assertEqual(
            lib_record("40", "1", "unconfirmed", "0", None)["ok"]["cost"], {"min": "1", "max": "1"}
        )

    def test_cost_is_never_synthesized_from_exclusive_extrema(self):
        # Largest debit (fee on top) less smallest credit (fee included) would be 2f + d: never reported.
        record = lib_record("40", "0.4", "unconfirmed", "1.1", None)["ok"]
        synthesized = Decimal(record["debit"]["max"]) - Decimal(record["credit"]["min"])
        self.assertEqual(synthesized, Decimal("1.9"))
        self.assertEqual(Decimal(record["cost"]["max"]), Decimal("1.5"))

    def test_malformed_fee_is_not_a_figure(self):
        for deposit_fee in ({"value": "x"}, {"value": None}, {"value": "1", "rate": "-1"}, {}):
            with self.subTest(depositFee=deposit_fee):
                got = run_js(
                    "return c.calculationRecord({ amount: p('40'), fee: p('0.4'), feeModel: 'on top', "
                    f"depositFee: {json.dumps(deposit_fee)} }});"
                )
                self.assertEqual(got.get("code"), "DEPOSIT_FEE_UNKNOWN", got)


class TargetSolverTests(unittest.TestCase):
    """The least withdrawal on the source step whose worst credit reaches the target."""

    def test_the_arbitrated_case(self):
        # Rate 0.9, target 10: Bybit (on top, 0.3, step 0.0001) 100, WhiteBIT (included, 0.05, step 1e-6)
        # 100.05, OKX (unconfirmed, 0.02, step 1e-6) 100.02.
        for model, f, step, expected in (
            ("on top", "0.3", "0.0001", "100"),
            ("included", "0.05", "0.000001", "100.05"),
            ("unconfirmed", "0.02", "0.000001", "100.02"),
        ):
            with self.subTest(model=model):
                self.assertEqual(lib_target("10", f, model, "0", "0.9", step), {"ok": expected})
                self.assertEqual(model_target("10", f, model, "0", "0.9", step), Decimal(expected))

    def test_matches_the_independent_search(self):
        cases = [
            ("10", "0", "0.9"),
            ("10", "1.1", None),
            ("7.123457", "0", "0.5"),
            ("3", "0.5", "0.75"),
            ("30", "0", "0.001"),
            ("1", "0", "0"),
            ("0.000001", "0", "0.999999"),
            ("5.5", "0.000000000001", "0.333333333333"),
            ("38.511", "0", "0.0275"),
        ]
        for (target, fixed, rate), model, (f, step) in itertools.product(
            cases, MODELS, (("0.4", "0.000001"), ("0", "0.0001"), ("0.05", "0.01"), ("0.3", "1"))
        ):
            with self.subTest(target=target, fixed=fixed, rate=rate, model=model, f=f, step=step):
                got = lib_target(target, f, model, fixed, rate or "0", step)
                expected = model_target(target, f, model, fixed, rate or "0", step)
                self.assertEqual(got, {"ok": text(expected)}, (target, fixed, rate, model, f, step))
                # The predecessor on the step does not reach the target.
                below = expected - Decimal(step)
                if below > 0:
                    self.assertLess(
                        model_credit_min(below, Decimal(f), model, fixed, rate or "0"), Decimal(target)
                    )

    def test_a_rate_of_one_or_more_is_unreachable(self):
        for rate in ("1", "1.5", "2"):
            with self.subTest(rate=rate):
                got = lib_target("10", "0.3", "on top", "0", rate, "0.0001")
                self.assertEqual(got.get("code"), "TARGET_UNREACHABLE", got)

    def test_an_unknown_fee_is_never_solved(self):
        got = run_js(
            "return c.solveTarget(p('10'), { fee: p('0.3'), feeModel: 'on top', step: p('0.0001') }, "
            "{ status: 'unknown', value: null, rate: null });"
        )
        self.assertEqual(got.get("code"), "DEPOSIT_FEE_UNKNOWN", got)


class SourceDebitStaysTests(unittest.TestCase):
    """The source-debit ceiling still rounds the withdrawal down; a legacy amount is the withdrawal."""

    def test_debit_rounds_down_and_withdraw_is_unchanged(self):
        minimum = (ROOT / "lib" / "venues" / "minimum.mjs").as_uri()
        for request, f, model, step, expected in (
            ("{type:'debit', value: p('40')}", "0.4", "unconfirmed", "0.000001", "39.6"),
            ("{type:'debit', value: p('40')}", "0.3", "on top", "0.0001", "39.7"),
            ("{type:'debit', value: p('40.00009')}", "0.3", "on top", "0.0001", "39.7"),
            ("{type:'debit', value: p('40')}", "0.05", "included", "0.000001", "40"),
            ("{type:'withdraw', value: p('39.123')}", "0.3", "on top", "0.0001", "39.123"),
        ):
            with self.subTest(request=request, model=model):
                script = (
                    f"const m = await import({json.dumps(minimum)});"
                    f"const d = await import({json.dumps(DECIMAL.as_uri())});"
                    "const p = d.parseDecimal;"
                    f"console.log(d.formatDecimal(m.withdrawAmountFor({request}, "
                    f"{{ fee: p('{f}'), feeModel: '{model}', step: p('{step}') }}, {{ value: '0' }})));"
                )
                run = subprocess.run(
                    [NODE, "--input-type=module", "-e", script],
                    capture_output=True,
                    text=True,
                    timeout=30,
                    check=False,
                )
                self.assertEqual(run.stdout.strip(), expected, run.stderr)


if __name__ == "__main__":  # pragma: no cover
    unittest.main()
