"""Round 14 (arbitrated contract): the calculation, the sealed plan, WhiteBIT's incoming limits, memo
flags, Binance's busy flag and the coin argument, through the public tools.

Every expected figure below is computed in this file from the contract (tests/test_calculation.py's
independent model, or by hand in the comments), never read back from lib/. Each boundary follows one
matrix: invalid recipient facts give no verified address, an invalid prepare gives no plan, a change
before the card gives no card and no dispatch, a change after the card one card and no dispatch, and a
repeated confirm the same unsent result; each has a positive control that still plans or sends.

Nothing is sent unless a case approves a card on purpose; no case uses a real account or key.
"""

from __future__ import annotations

import json
from decimal import Decimal

from tests.test_amount_review import PublicArgumentsTests
from tests.test_calculation import model_calculation, model_target, text
from tests.test_documented_fields import wb_asset, wb_required, wb_row
from tests.test_final_recheck import kucoin_row, okx_row
from tests.test_memo_flags import bitget_chain, gate_chain, gate_set_memo, okx_set_row
from tests.test_native import binance_bsc_row
from tests.test_source_debit import AmountCase
from tests.venue_fixtures import bitget_address_key, memo

OKX_FEES = {"TRC20": "1", "BEP20": "0.4", "ERC20": "3", "TON": "2"}


def okx_fees(f: dict, fees: dict = OKX_FEES) -> None:
    for code, fee in fees.items():
        okx_row(f, code).update(fee=fee, minFee=fee, maxFee=fee)


def whitebit_deposit_fee(f: dict, code: str, fee: str | None) -> None:
    """WhiteBIT's fixed deposit fee in both places it publishes it (public row, signed address answer)."""
    wb_row(f, code)["deposit"]["fixed"] = fee
    wb_required(f, code)["fixedFee"] = fee or "0"


def kucoin_rates(f: dict, **rates) -> None:
    for code, rate in rates.items():
        kucoin_row(f, code)["depositFeeRate"] = rate


class RepairCase(AmountCase):
    def plan_path(self, plan_id: str):
        return self.home / f".local/state/fundkit/plans/{plan_id}.json"

    def reseal(self, plan_id: str, change) -> None:
        """Edit the stored plan and seal it again, as a writer of the plan directory could."""
        path = self.plan_path(plan_id)
        stored = json.loads(path.read_text())
        change(stored)
        stored.pop("hash")
        stored["hash"] = PublicArgumentsTests.node_hash(self, stored)
        path.write_text(json.dumps(stored))

    def card_host(self, decisions):
        self.host_t3.close()
        self.host_t3 = self.t3(decisions=decisions)
        return self.host_t3

    def prepare_on(self, host, source: str, destination: str, amount: str = "40", **extra) -> dict:
        self.drain_terminals()
        body, _, _ = host.tool_full(
            "fundkit_transfer_prepare",
            {"from": source, "to": destination, "amount": amount, **extra},
            timeout=120,
        )
        self.assertEqual(body.get("status"), "ready", body)
        return body

    def boundary(
        self, source: str, destination: str, change, *, inner: str, reason: str, setup=None, **extra
    ) -> None:
        """A change made before the card (no card) and while it is open (one card): never dispatched; a
        second confirm repeats the unsent result. `setup` prepares the fixtures afresh for each case."""
        for when in ("before the card", "after the approval"):
            with self.subTest(when=when):
                self.reset()
                if setup:
                    setup()
                self.fresh_host()
                before = len(self.dispatches())

                def while_open(_params):
                    change()
                    return "approve"

                host = self.card_host([while_open] if when == "after the approval" else [])
                body = self.prepare_on(host, source, destination, **extra)
                if when == "before the card":
                    change()
                result = self.confirm(host, body["planId"])
                self.assert_not_sent(
                    result,
                    host,
                    reason=reason,
                    when=when,
                    cards=0 if when == "before the card" else 1,
                    inner=inner,
                )
                again = self.confirm(host, body["planId"])
                self.assertEqual((again["status"], again.get("reason")), ("not-sent", reason), again)
                self.assertTrue(again.get("duplicate"), again)
                self.assertEqual(len(host.cards), 0 if when == "before the card" else 1)
                self.assertEqual(len(self.dispatches()), before)

    def sends(self, source: str, destination: str, amount: str = "40", **extra) -> dict:
        host = self.card_host(["approve"])
        body = self.prepare_on(host, source, destination, amount, **extra)
        result = self.confirm(host, body["planId"])
        self.assertEqual(result["status"], "sent", result)
        self.assertEqual(len(host.cards), 1)
        return {"body": body, "result": result, "card": host.cards[0]["message"], "host": host}


# ----------------------------------------------------------------------------------------- item 1
class NetworkRankingTests(RepairCase):
    """A withdrawal ranks by the largest attainable cost of each network, computed per scenario."""

    def test_fixed_destination_fees(self):
        # OKX (fee treatment unconfirmed) -> WhiteBIT: BEP20 0.4 + WhiteBIT's fixed 1.1 = 1.5 in either
        # scenario; TRC20 1 + 0 = 1. Mixing extrema would give BEP20 1.9 and TRC20 2 and pick BEP20.
        self.set_venue("okx", okx_fees)
        self.set_venue("whitebit", lambda f: whitebit_deposit_fee(f, "BEP20", "1.1"))
        self.fresh_host()
        body = self.ask("okx", "whitebit", "40")
        self.assertEqual(body.get("status"), "ready", body)
        costs = {item["network"]: item["cost"] for item in body["selection"]["candidates"]}
        self.assertEqual(costs["BEP20"], "1.5", body["selection"])
        self.assertEqual(costs["TRC20"], "1", body["selection"])
        self.assertEqual(self.stored(body["planId"])["network"]["code"], "TRC20", body["selection"])

    def test_rate_destination_fee(self):
        # OKX -> KuCoin, KuCoin 2.75 % on BEP20: cost 1.489 (fee included: 0.4 + 1.089) to 1.5 (on top:
        # 0.4 + 1.1); TRC20 costs 1.
        self.set_venue("okx", okx_fees)
        self.set_venue("kucoin", lambda f: kucoin_rates(f, BEP20="0.0275", TRC20="0", ERC20="0", TON="0"))
        self.fresh_host()
        body = self.ask("okx", "kucoin", "40")
        self.assertEqual(body.get("status"), "ready", body)
        costs = {item["network"]: item["cost"] for item in body["selection"]["candidates"]}
        self.assertEqual(costs["BEP20"], "1.489\u20131.5", body["selection"])
        self.assertEqual(costs["TRC20"], "1", body["selection"])
        self.assertEqual(self.stored(body["planId"])["network"]["code"], "TRC20")

    def test_debit_and_target_rank_by_their_own_figures(self):
        self.set_venue("okx", okx_fees)
        self.set_venue("kucoin", lambda f: kucoin_rates(f, BEP20="0.0275", TRC20="0", ERC20="0", TON="0"))
        self.fresh_host()
        # Debit 40: the largest guaranteed credit (BEP20 W 39.6: 38.122 against TRC20's 38).
        expected = {
            code: Decimal(
                model_calculation(str(Decimal("40") - Decimal(f)), f, "unconfirmed", "0", rate)["credit"][
                    "min"
                ]
            )
            for code, f, rate in (
                ("BEP20", "0.4", "0.0275"),
                ("TRC20", "1", "0"),
                ("ERC20", "3", "0"),
                ("TON", "2", "0"),
            )
        }
        best = max(expected, key=lambda code: expected[code])
        body = self.ask("okx", "kucoin", "40", "debit")
        self.assertEqual(self.stored(body["planId"])["network"]["code"], best, body["selection"])
        self.assertEqual(body["selection"]["basis"], "largest guaranteed credit")
        # Target 30: the smallest largest debit (OKX step 1e-6).
        debits = {}
        for code, f, rate in (
            ("BEP20", "0.4", "0.0275"),
            ("TRC20", "1", "0"),
            ("ERC20", "3", "0"),
            ("TON", "2", "0"),
        ):
            w = model_target("30", f, "unconfirmed", "0", rate, "0.000001")
            debits[code] = Decimal(model_calculation(str(w), f, "unconfirmed", "0", rate)["debit"]["max"])
        best = min(debits, key=lambda code: debits[code])
        body = self.ask("okx", "kucoin", "30", "credit")
        stored = self.stored(body["planId"])
        self.assertEqual(stored["network"]["code"], best, body["selection"])
        self.assertEqual(Decimal(stored["debit"]["max"]), debits[best])
        self.assertEqual(body["selection"]["basis"], "smallest largest debit")

    def test_withdraw_basis_is_named(self):
        body = self.ask("okx", "binance", "25")
        self.assertEqual(body["selection"]["basis"], "smallest largest total cost")


class TargetCreditTests(RepairCase):
    """A target credit with a fixed and with a rate fee, solved by the contract's closed form."""

    def test_fixed_fee_target(self):
        # OKX -> WhiteBIT BEP20 (fixed 1.1, OKX 0.02 unconfirmed): N* = 11.1, W = 11.12.
        self.set_venue("whitebit", lambda f: whitebit_deposit_fee(f, "BEP20", "1.1"))
        self.fresh_host()
        body = self.ask("okx", "whitebit", "10", "credit", network="BEP20")
        stored = self.stored(body["planId"])
        self.assertEqual(
            stored["amount"], text(model_target("10", "0.02", "unconfirmed", "1.1", "0", "0.000001"))
        )
        self.assertEqual(stored["amount"], "11.12")
        self.assertEqual(stored["credit"]["min"], "10")

    def test_fractional_rate_target(self):
        self.set_venue("kucoin", lambda f: kucoin_rates(f, BEP20="0.333333333333"))
        self.fresh_host()
        for source, f, model, step in (
            ("bybit", "0.3", "on top", "0.0001"),
            ("okx", "0.02", "unconfirmed", "0.000001"),
        ):
            with self.subTest(source=source):
                body = self.ask(source, "kucoin", "7.123457", "credit", network="BEP20")
                stored = self.stored(body["planId"])
                self.assertEqual(
                    stored["amount"], text(model_target("7.123457", f, model, "0", "0.333333333333", step))
                )


# ----------------------------------------------------------------------------------------- item 2
class CalculationDisclosureTests(RepairCase):
    """The plan stores its calculation and shows the destination fee and credit on the prepare result,
    the card and the status."""

    def setUp(self) -> None:
        super().setUp()
        self.set_venue("okx", okx_fees)
        self.set_venue("kucoin", lambda f: kucoin_rates(f, BEP20="0.0275"))
        self.fresh_host()

    def test_rate_fee_is_disclosed_everywhere(self):
        sent = self.sends("okx", "kucoin", network="BEP20")
        body, card, host = sent["body"], sent["card"], sent["host"]
        stored = self.stored(body["planId"])
        expected = model_calculation("40", "0.4", "unconfirmed", "0", "0.0275")
        calc = stored["calculation"]
        self.assertEqual(calc["scenarios"], expected["scenarios"])
        self.assertEqual((calc["destinationFee"]["min"], calc["destinationFee"]["max"]), ("1.089", "1.1"))
        self.assertEqual(calc["destinationFee"]["kind"], "rate")
        self.assertEqual(calc["destinationFee"]["rate"], "0.0275")
        self.assertEqual(calc["destinationFee"]["asset"], "USDT")
        self.assertEqual(calc["destinationFee"]["basis"], "incoming")
        self.assertEqual(calc["credit"], {"min": "38.511", "max": "38.9"})
        self.assertEqual(stored["credit"]["min"], "38.511")
        self.assertEqual(stored["onChain"], {"min": "39.6", "max": "40"})
        self.assertEqual(stored["destination"]["depositFee"]["expected"], {"min": "1.089", "max": "1.1"})
        plan = body["plan"]
        self.assertEqual(plan["credit"], "38.511\u201338.9")
        self.assertIn("1.089\u20131.1 USDT", plan["destinationFee"])
        self.assertIn("0.0275", plan["destinationFee"])
        self.assertIn("Destination deposit fee: 1.089\u20131.1 USDT", card)
        self.assertIn("Arrives: 38.511\u201338.9 USDT", card)
        status, _, _ = host.tool_full("fundkit_transfer_status", {"planId": body["planId"]})
        self.assertIn("1.089\u20131.1 USDT", status["plan"]["destinationFee"])
        self.assertEqual(status["plan"]["credit"], "38.511\u201338.9")

    def test_known_zero_and_fixed_fees_are_disclosed(self):
        body = self.ask("okx", "binance", "25", network="BEP20")
        self.assertEqual(self.stored(body["planId"])["calculation"]["destinationFee"]["kind"], "zero")
        self.assertIn("0 USDT", body["plan"]["destinationFee"])
        self.set_venue("whitebit", lambda f: whitebit_deposit_fee(f, "BEP20", "1.1"))
        self.fresh_host()
        body = self.ask("okx", "whitebit", "25", network="BEP20")
        stored = self.stored(body["planId"])
        self.assertEqual(stored["calculation"]["destinationFee"]["kind"], "fixed")
        self.assertIn("1.1 USDT", body["plan"]["destinationFee"])
        # OKX's BEP20 fee is 0.4 here (setUp): 25 - 0.4 - 1.1 = 23.5 to 25 - 1.1 = 23.9.
        expected = model_calculation("25", "0.4", "unconfirmed", "1.1", None)["credit"]
        self.assertEqual(expected, {"min": "23.5", "max": "23.9"})
        self.assertEqual(stored["credit"], {"status": "estimated", **expected})


TAMPERS = {
    "credit bound": lambda s: s["credit"].update(min="38.6"),
    "calculation credit": lambda s: s["calculation"]["credit"].update(min="38.6"),
    "scenario credit": lambda s: s["calculation"]["scenarios"][1].update(credit="38.6"),
    "destination fee bound": lambda s: s["calculation"]["destinationFee"].update(min="1"),
    "expected fee": lambda s: s["destination"]["depositFee"].update(expected={"min": "1", "max": "1.1"}),
    "rate": lambda s: s["destination"]["depositFee"].update(rate="0.02"),
    "incoming": lambda s: s["onChain"].update(min="39.7"),
    "debit": lambda s: s["debit"].update(max="40.3"),
}


class SealedPlanTests(RepairCase):
    """Both rechecks validate the sealed arithmetic and the fresh reads against the authorized W."""

    def setUp(self) -> None:
        super().setUp()
        self.rate_route()
        self.fresh_host()

    def rate_route(self) -> None:
        self.set_venue("okx", okx_fees)
        self.set_venue("kucoin", lambda f: kucoin_rates(f, BEP20="0.0275"))

    def test_tampered_bounds_before_the_card(self):
        for name, change in TAMPERS.items():
            with self.subTest(tamper=name):
                host = self.card_host([])
                body = self.prepare_on(host, "okx", "kucoin", network="BEP20")
                self.reseal(body["planId"], change)
                result = self.confirm(host, body["planId"])
                self.assertEqual(
                    (result["status"], result.get("reason")), ("not-sent", "PLAN_FIELDS"), result
                )
                self.assertEqual(host.cards, [])
                again = self.confirm(host, body["planId"])
                self.assertEqual((again["status"], again.get("reason")), ("not-sent", "PLAN_FIELDS"), again)
        self.assertEqual(self.dispatches(), [])

    def test_tampered_bounds_while_the_card_is_open(self):
        for name in ("credit bound", "scenario credit", "rate"):
            with self.subTest(tamper=name):
                holder = {}

                def while_open(_params, name=name, holder=holder):
                    self.reseal(holder["planId"], TAMPERS[name])
                    return "approve"

                host = self.card_host([while_open])
                self.drain_terminals()
                body, _, _ = host.tool_full(
                    "fundkit_transfer_prepare",
                    {"from": "okx", "to": "kucoin", "amount": "40", "network": "BEP20"},
                    timeout=120,
                )
                holder["planId"] = body["planId"]
                result = self.confirm(host, body["planId"])
                self.assertEqual(len(host.cards), 1)
                self.assertEqual(
                    (result["status"], result.get("reason")), ("not-sent", "PLAN_FIELDS"), result
                )
                self.assertEqual(result.get("when"), "after the approval", result)
        self.assertEqual(self.dispatches(), [])

    def test_changed_fee_limit_and_evidence(self):
        self.boundary(
            "okx",
            "kucoin",
            lambda: self.set_venue("kucoin", lambda f: kucoin_rates(f, BEP20="0.03")),
            inner="deposit fee",
            reason="DESTINATION_RECHECK_FAILED",
            setup=self.rate_route,
            network="BEP20",
        )
        self.boundary(
            "okx",
            "kucoin",
            lambda: self.set_venue("okx", lambda f: okx_fees(f, {"BEP20": "0.5"})),
            inner="FEE_CHANGED",
            reason="SOURCE_RECHECK_FAILED",
            setup=self.rate_route,
            network="BEP20",
        )
        # Incoming 39.6-40: a cap of 39.99 binds the on-top scenario.
        self.boundary(
            "okx",
            "kucoin",
            lambda: self.set_venue("kucoin", lambda f: kucoin_row(f, "BEP20").update(maxDeposit="39.99")),
            inner="ABOVE_DEPOSIT_MAX",
            reason="DESTINATION_RECHECK_FAILED",
            setup=self.rate_route,
            network="BEP20",
        )
        self.boundary(
            "okx",
            "whitebit",
            lambda: self.set_evidence("whitebit", lambda d: d["entity"].update(jurisdiction="DE")),
            inner="",
            reason="OPERATOR_EVIDENCE_CHANGED",
            network="BEP20",
        )

    def test_unchanged_plan_sends_once(self):
        sent = self.sends("okx", "kucoin", network="BEP20")
        self.assertEqual(len(self.dispatches()), 1)
        self.assertEqual(sent["result"]["credit"]["min"], "38.511")

    def test_an_older_plan_only_when_its_figures_prove_the_amount(self):
        # A plan without the calculation record whose figures the contract reproduces (no destination
        # fee): it is still sent once.
        self.reset()
        self.fresh_host()
        host = self.card_host(["approve"])
        body = self.prepare_on(host, "okx", "binance", "25", network="BEP20")
        self.reseal(
            body["planId"],
            lambda s: (s.pop("calculation"), s["destination"]["depositFee"].update(expected="0")),
        )
        result = self.confirm(host, body["planId"])
        self.assertEqual(result["status"], "sent", result)
        # A plan written with the earlier rule (KuCoin's rate on the withdrawal amount, one expected fee):
        # its figures do not prove what the authorized amount gives, so it is not sent.
        self.set_venue("okx", okx_fees)
        self.set_venue("kucoin", lambda f: kucoin_rates(f, BEP20="0.0275"))
        host = self.card_host(["approve"])
        body = self.prepare_on(host, "okx", "kucoin", network="BEP20")

        def earlier(s):
            s.pop("calculation")
            s["destination"]["depositFee"]["expected"] = "1.1"
            s["credit"].update(min="38.5", max="38.9")

        self.reseal(body["planId"], earlier)
        result = self.confirm(host, body["planId"])
        self.assertEqual((result["status"], result.get("reason")), ("not-sent", "PLAN_FIELDS"), result)
        self.assertEqual(host.cards, [])
        self.assertEqual(len(self.dispatches()), 1)


# ----------------------------------------------------------------------------------------- item 3
class WhitebitIncomingLimitTests(RepairCase):
    """WhiteBIT's public per-deposit maxima bind the largest incoming deposit, not the credit."""

    def fee_one(self, f: dict) -> None:
        whitebit_deposit_fee(f, "BEP20", "1")

    def with_cap(self, where: str, value: str):
        def change(f):
            self.fee_one(f)
            if where == "network":
                wb_asset(f)["limits"]["deposit"]["BEP20"]["max"] = value
            elif where == "fee row":
                wb_row(f)["deposit"]["max_amount"] = value
            else:
                wb_asset(f)["max_deposit"] = value

        return change

    def test_incoming_40_fee_1(self):
        # Bybit (fee on top) withdraws 40: 40 arrives, WhiteBIT keeps 1, credits 39.
        for where in ("network", "fee row", "asset"):
            for cap, expected in (("39.5", "ABOVE_DEPOSIT_MAX"), ("40", None), ("40.5", None)):
                with self.subTest(where=where, cap=cap):
                    self.reset()
                    self.set_venue("whitebit", self.with_cap(where, cap))
                    self.fresh_host()
                    body = self.ask("bybit", "whitebit", "40", network="BEP20")
                    if expected:
                        self.assertEqual(self.hold_codes(body), [expected], body)
                        self.assertIn("40", body["reasons"][0]["detail"])
                    else:
                        self.assertEqual(body.get("status"), "ready", body)
                        self.assertEqual(self.stored(body["planId"])["credit"]["max"], "39")
        self.assertEqual(self.dispatches(), [])

    def test_unconfirmed_straddle(self):
        # OKX (fee 0.02, unconfirmed) withdraws 40: 39.98 or 40 arrives.
        for cap, expected in (("39.99", "ABOVE_DEPOSIT_MAX"), ("39.98", "ABOVE_DEPOSIT_MAX"), ("40", None)):
            with self.subTest(cap=cap):
                self.reset()
                self.set_venue("whitebit", self.with_cap("network", cap))
                self.fresh_host()
                body = self.ask("okx", "whitebit", "40", network="BEP20")
                if expected:
                    self.assertEqual(self.hold_codes(body), [expected], body)
                else:
                    self.assertEqual(body.get("status"), "ready", body)

    def test_signed_maximum_is_not_a_cap(self):
        self.set_venue("whitebit", lambda f: (self.fee_one(f), wb_required(f).update(maxAmount="39.5")))
        self.fresh_host()
        self.assertEqual(self.ask("bybit", "whitebit", "40", network="BEP20").get("status"), "ready")

    def test_minimums(self):
        def minimum(value):
            return lambda f: (
                self.fee_one(f),
                wb_asset(f)["limits"]["deposit"]["BEP20"].update(min=value),
                wb_row(f)["deposit"].update(min_amount=value),
                wb_required(f).update(minAmount=value),
            )

        # Incoming 40, credit 39: a minimum above the incoming deposit holds, and the conservative
        # minimum-credit gate stays (39.5 > 39 holds, 39 passes).
        for value, expected in (
            ("40.000001", "BELOW_DEPOSIT_MIN"),
            ("39.5", "BELOW_DEPOSIT_MIN"),
            ("39", None),
        ):
            with self.subTest(minimum=value):
                self.reset()
                self.set_venue("whitebit", minimum(value))
                self.fresh_host()
                body = self.ask("bybit", "whitebit", "40", network="BEP20")
                if expected:
                    self.assertEqual(self.hold_codes(body), [expected], body)
                else:
                    self.assertEqual(body.get("status"), "ready", body)

    def test_cap_appearing_around_the_card(self):
        self.boundary(
            "bybit",
            "whitebit",
            lambda: self.set_venue("whitebit", self.with_cap("asset", "39.5")),
            inner="ABOVE_DEPOSIT_MAX",
            reason="DESTINATION_RECHECK_FAILED",
            setup=lambda: self.set_venue("whitebit", self.fee_one),
            network="BEP20",
        )


# ----------------------------------------------------------------------------------------- item 4
class WhitebitMemoFlagTests(RepairCase):
    """WhiteBIT's is_memo must be a JSON boolean, false included; TON still needs a memo."""

    def test_is_memo_must_be_a_boolean(self):
        for code in ("BEP20", "TON"):
            for name, value in (
                ("missing", ...),
                ("null", None),
                ("string", "false"),
                ("zero", 0),
                ("one", 1),
            ):
                with self.subTest(network=code, is_memo=name):
                    self.reset()
                    if value is ...:
                        self.set_venue("whitebit", lambda f: wb_asset(f).pop("is_memo"))
                    else:
                        self.set_venue("whitebit", lambda f, v=value: wb_asset(f).update(is_memo=v))
                    self.fresh_host()
                    body, is_error = self.address("whitebit", code)
                    self.assertTrue(is_error, body)
                    self.assertEqual(body["error"], "MEMO_FLAG_UNKNOWN", body)
                    self.assertIsNone(body["address"])
                    plan = self.ask("bybit", "whitebit", "25", network=code)
                    self.assertEqual(self.hold_codes(plan), ["MEMO_FLAG_UNKNOWN"], plan)
                    self.assertNotIn("planId", plan)
        self.assertEqual(self.dispatches(), [])

    def test_ton_memo_rule_and_valid_flags(self):
        self.reset()
        self.fresh_host()
        body, is_error = self.address("whitebit", "TON")
        self.assertFalse(is_error, body)
        self.assertEqual(body["memo"]["value"], memo("whitebit", "TON"))
        bep, is_error = self.address("whitebit", "BEP20")
        self.assertFalse(is_error, bep)
        self.assertEqual(bep["memo"]["value"], None)


class OkxAttachmentTests(RepairCase):
    """OKX addrEx: only {comment} is a supported memo; an empty or other attachment holds, never dropped."""

    def test_unsupported_or_empty_attachments_hold(self):
        for name, addr_ex, code in (
            ("empty", {}, "MEMO_REQUIRED_MISSING"),
            ("payment", {"payment": "0012"}, "MEMO_ATTACHMENT_UNSUPPORTED"),
            ("comment and more", {"comment": "0012", "payment": "1"}, "MEMO_ATTACHMENT_UNSUPPORTED"),
        ):
            with self.subTest(addrEx=name):
                self.reset()
                self.set_venue(
                    "okx",
                    lambda f, x=addr_ex: (
                        okx_row(f, "TON").update(needTag=True),
                        okx_set_row(f, "TON", addrEx=x),
                    ),
                )
                self.fresh_host()
                body, is_error = self.address("okx", "TON")
                self.assertTrue(is_error, body)
                self.assertEqual(body["error"], code, body)
                self.assertIsNone(body["address"])
                plan = self.ask("bybit", "okx", "25", network="TON")
                self.assertEqual(self.hold_codes(plan), [code], plan)
        self.assertEqual(self.dispatches(), [])

    def test_comment_is_kept_everywhere(self):
        self.set_venue(
            "okx",
            lambda f: (
                okx_row(f, "TON").update(needTag=True),
                okx_set_row(f, "TON", addrEx={"comment": "0012"}),
            ),
        )
        self.fresh_host()
        body, is_error = self.address("okx", "TON")
        self.assertFalse(is_error, body)
        self.assertEqual(body["memo"]["value"], "0012")
        sent = self.sends("bybit", "okx", "25", network="TON")
        stored = self.stored(sent["body"]["planId"])
        self.assertEqual(stored["recipient"]["memo"], "0012")
        self.assertEqual(stored["args"]["tag"], "0012")
        self.assertEqual(sent["body"]["plan"]["memo"], "0012")
        self.assertIn("Memo/tag: 0012", sent["card"])

    def test_no_attachment_with_no_memo_needed_passes(self):
        body, is_error = self.address("okx", "BEP20")
        self.assertFalse(is_error, body)
        self.assertIsNone(body["memo"]["value"])


FLIPS = {
    "okx true->false": (
        lambda f: (
            okx_row(f, "TON").update(needTag=True),
            okx_set_row(f, "TON", addrEx={"comment": "0012"}),
        ),
        lambda f: okx_row(f, "TON").update(needTag=False),
    ),
    "okx false->true": (
        lambda f: (
            okx_row(f, "TON").update(needTag=False),
            okx_set_row(f, "TON", addrEx={"comment": "0012"}),
        ),
        lambda f: okx_row(f, "TON").update(needTag=True),
    ),
    "bitget true->false": (
        lambda f: (
            bitget_chain(f, "TON").update(needTag="true"),
            f[bitget_address_key("TON")]["data"].update(tag="0042"),
        ),
        lambda f: bitget_chain(f, "TON").update(needTag="false"),
    ),
    "gate 1->0": (
        lambda f: gate_set_memo(f, "TON", "000777"),
        lambda f: gate_chain(f, "TON").update(is_tag=0),
    ),
    "kucoin true->false": (lambda f: None, lambda f: kucoin_row(f, "TON").update(needTag=False)),
    "whitebit false->true": (lambda f: None, lambda f: wb_asset(f).update(is_memo=True)),
}


class MemoFlagBindingTests(RepairCase):
    """The venue's normalized memo flag is bound into the plan apart from the memo: a flag that changes
    with the memo unchanged needs a new authorization, at either recheck."""

    def test_flag_flips_need_a_new_authorization(self):
        for name, (initial, flip) in FLIPS.items():
            venue = name.split()[0]
            with self.subTest(flip=name):
                self.boundary(
                    "bybit",
                    venue,
                    lambda flip=flip, venue=venue: self.set_venue(venue, flip),
                    inner="MEMO_FLAG_CHANGED",
                    reason="DESTINATION_RECHECK_FAILED",
                    setup=lambda initial=initial, venue=venue: self.set_venue(venue, initial),
                    amount="25",
                    network="TON",
                )
        self.assertEqual(self.dispatches(), [])

    def test_unchanged_flags_send_and_keep_the_memo(self):
        # OKX needTag false with a comment on the row: the memo is kept and sent.
        self.set_venue(
            "okx",
            lambda f: (
                okx_row(f, "TON").update(needTag=False),
                okx_set_row(f, "TON", addrEx={"comment": "0012"}),
            ),
        )
        self.fresh_host()
        sent = self.sends("bybit", "okx", "25", network="TON")
        self.assertEqual(self.stored(sent["body"]["planId"])["args"]["tag"], "0012")
        self.assertEqual(self.stored(sent["body"]["planId"])["recipient"]["memoFlag"]["required"], False)
        # Bitget's two documented forms of the same flag are the same flag.
        self.reset()
        self.set_venue(
            "bitget",
            lambda f: (
                bitget_chain(f, "TON").update(needTag="true"),
                f[bitget_address_key("TON")]["data"].update(tag="0042"),
            ),
        )
        host = self.card_host(["approve"])
        body = self.prepare_on(host, "bybit", "bitget", "25", network="TON")
        self.set_venue("bitget", lambda f: bitget_chain(f, "TON").update(needTag=True))
        result = self.confirm(host, body["planId"])
        self.assertEqual(result["status"], "sent", result)
        # Bitget's documented "false" with no tag still verifies.
        self.reset()
        self.fresh_host()
        self.set_venue("bitget", lambda f: bitget_chain(f, "TON").update(needTag="false"))
        body, is_error = self.address("bitget", "TON")
        self.assertFalse(is_error, body)


class BinanceBusyTests(RepairCase):
    """Binance busy=true holds the lookup, prepare and both rechecks, with or without depositMin."""

    def test_busy_holds_lookup_and_prepare(self):
        for name, row in (("no depositMin", {}), ("depositMin 0.01", {"depositMin": "0.01"})):
            with self.subTest(case=name):
                self.reset()
                self.set_venue("binance", lambda f, r=row: binance_bsc_row(f).update(busy=True, **r))
                self.fresh_host()
                body, is_error = self.address("binance", "BEP20")
                self.assertTrue(is_error, body)
                self.assertEqual(body["error"], "DESTINATION_BUSY", body)
                self.assertIsNone(body["address"])
                plan = self.ask("okx", "binance", "25", network="BEP20")
                self.assertEqual(self.hold_codes(plan), ["DESTINATION_BUSY"], plan)
        self.assertEqual(self.dispatches(), [])

    def test_busy_around_the_card(self):
        self.boundary(
            "okx",
            "binance",
            lambda: self.set_venue(
                "binance", lambda f: binance_bsc_row(f).update(depositMin="0.01", busy=True)
            ),
            inner="DESTINATION_BUSY",
            reason="DESTINATION_RECHECK_FAILED",
            setup=lambda: self.set_venue("binance", lambda f: binance_bsc_row(f).update(depositMin="0.01")),
            amount="25",
            network="BEP20",
        )

    def test_not_busy_with_a_minimum_still_plans(self):
        self.set_venue("binance", lambda f: binance_bsc_row(f).update(depositMin="0.01", busy=False))
        self.fresh_host()
        self.assertEqual(self.ask("okx", "binance", "25", network="BEP20").get("status"), "ready")


class CoinArgumentTests(RepairCase):
    """Both public tools that take a coin refuse a non-string one before any read."""

    def test_non_string_coins_are_refused_before_any_read(self):
        for value in (["USDT"], [["usdt"]], [], None, 5, {"coin": "USDT"}, True):
            for tool, args in (
                ("fundkit_deposit_address", {"exchange": "kucoin", "network": "BEP20"}),
                ("fundkit_transfer_prepare", {"from": "okx", "to": "binance", "amount": "25"}),
            ):
                with self.subTest(tool=tool, coin=value):
                    before = len(self.calls())
                    body, is_error, _ = self.host_t3.tool_full(tool, {**args, "coin": value}, timeout=60)
                    self.assertTrue(is_error, body)
                    self.assertEqual(body["error"], "UNSUPPORTED_COIN", body)
                    self.assertIn("Nothing was read or sent", body["message"])
                    self.assertEqual(len(self.calls()), before)
        self.assertEqual(self.dispatches(), [])

    def test_supported_and_unsupported_strings(self):
        for coin in ("USDT", "usdt", " Usdt "):
            with self.subTest(coin=coin):
                body, is_error, _ = self.host_t3.tool_full(
                    "fundkit_deposit_address",
                    {"exchange": "kucoin", "network": "BEP20", "coin": coin},
                    timeout=120,
                )
                self.assertFalse(is_error, body)
        body, is_error, _ = self.host_t3.tool_full(
            "fundkit_deposit_address", {"exchange": "kucoin", "network": "BEP20"}, timeout=120
        )
        self.assertFalse(is_error, body)
        body, is_error, _ = self.host_t3.tool_full(
            "fundkit_transfer_prepare",
            {"from": "okx", "to": "binance", "amount": "25", "coin": "USDC"},
            timeout=60,
        )
        self.assertEqual(body["error"], "UNSUPPORTED_COIN", body)
