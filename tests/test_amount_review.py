"""Round 13 (findings 2, 3, 5, 6, 7): amounts, arguments and precision, through the public tools.

- KuCoin's published thresholds bind the deposit that reaches its address, before its deposit fee,
  also when the fee rate is known: a 40 USDT Bybit debit deposits 39.7, KuCoin's 1 % fee leaves a 39.303
  credit, and a 39.5 cap holds at prepare and after the approval; the minimum binds the same amount; on
  every amount meaning (withdraw, debit, credit) and every source fee model (on top, included,
  unconfirmed);
- public arguments must match the tool schema before any read: an `amountType` that is null, a list or
  a nested list, an unknown property (`amount_type`) or a non-string value is refused, an absent one is
  the default; a stored plan whose amount meaning is not a valid one is not sent;
- the automatic network is the cheapest by the request's own intent (total cost of a withdrawal, the
  largest credit for a debit, the smallest debit for a target), known before unknown, ties in a fixed
  order;
- a target credit is solved exactly (KuCoin rate 0.9, target 10: withdrawal 100), never given up after
  a number of rounds;
- a decimal-places count (Bybit `minAccuracy`, KuCoin `withdrawPrecision`, Gate `decimal`) must be a
  documented integer form: null, "", booleans, lists, "4.0", "1e1" and other coercions hold.

Nothing is sent unless a case approves a card on purpose; no case uses a real account or key.
"""

from __future__ import annotations

import json
import subprocess
from decimal import ROUND_CEILING, Decimal

from tests.support import NODE, ROOT
from tests.test_final_recheck import GATE_CHAINS, kucoin_row, network_row
from tests.test_source_debit import AmountCase

# Source -> (fee model, BEP20 fee) on the synthetic fixtures.
MODELS = {"bybit": ("on top", "0.3"), "whitebit": ("included", "0.05"), "okx": ("unconfirmed", "0.02")}
MODES = {"withdraw": "39.7", "debit": "40", "credit": "39"}
U = Decimal("0.000001")


def rate_fee(rate: str, amount: Decimal) -> Decimal:
    """KuCoin's deposit fee for a rate, rounded up to fundkit's 1e-12 units."""
    return (Decimal(rate) * amount).quantize(Decimal("1e-12"), rounding=ROUND_CEILING)


class KucoinThresholdsKnownRateTests(AmountCase):
    """Finding 2: thresholds on the deposit before KuCoin's fee, also with a known rate."""

    def rate(self, rate: str = "0.01", **row) -> None:
        self.reset()
        self.set_venue("kucoin", lambda f: kucoin_row(f, "BEP20").update(depositFeeRate=rate, **row))
        self.fresh_host()

    def test_the_reported_case_holds_at_prepare(self):
        self.rate(maxDeposit="39.5")
        body = self.ask("bybit", "kucoin", "40", "debit", network="BEP20")
        self.assertEqual(self.hold_codes(body), ["ABOVE_DEPOSIT_MAX"], body)
        self.assertIn("39.7", body["reasons"][0]["detail"])
        self.assertIn("before KuCoin's deposit fee", body["reasons"][0]["detail"])
        self.assertEqual(self.dispatches(), [])

    def test_the_reported_case_holds_when_the_cap_appears_while_the_card_is_open(self):
        for when, decisions in (("after the approval", "open"), ("before the card", "before")):
            with self.subTest(when=when):
                self.rate()
                change = lambda: self.set_venue(  # noqa: E731
                    "kucoin", lambda f: kucoin_row(f, "BEP20").update(maxDeposit="39.5")
                )

                def while_open(_params, change=change):
                    change()
                    return "approve"

                self.host_t3.close()
                host = self.host_t3 = self.t3(decisions=[while_open] if decisions == "open" else [])
                body, _, _ = host.tool_full(
                    "fundkit_transfer_prepare",
                    {
                        "from": "bybit",
                        "to": "kucoin",
                        "amount": "40",
                        "amountType": "debit",
                        "network": "BEP20",
                    },
                    timeout=120,
                )
                self.assertEqual(body.get("status"), "ready", body)
                stored = self.stored(body["planId"])
                self.assertEqual(stored["onChain"], {"min": "39.7", "max": "39.7"})
                self.assertEqual(stored["credit"]["min"], "39.303")
                if decisions == "before":
                    change()
                result = self.confirm(host, body["planId"])
                self.assert_not_sent(
                    result,
                    host,
                    reason="DESTINATION_RECHECK_FAILED",
                    when=when,
                    cards=1 if decisions == "open" else 0,
                    inner="ABOVE_DEPOSIT_MAX",
                )
        self.assertEqual(self.dispatches(), [])

    def test_minimum_and_cap_bind_the_deposit_on_every_mode_and_fee_model(self):
        for source, (model, _fee) in MODELS.items():
            for mode, value in MODES.items():
                with self.subTest(source=source, mode=mode):
                    self.rate()
                    body = self.ask(source, "kucoin", value, mode, network="BEP20")
                    self.assertEqual(body.get("status"), "ready", body)
                    stored = self.stored(body["planId"])
                    self.assertEqual(stored["fee"]["model"], model)
                    low, high = Decimal(stored["onChain"]["min"]), Decimal(stored["onChain"]["max"])
                    credit = Decimal(stored["credit"]["min"])
                    self.assertLess(credit, low)  # the known 1 % fee comes after the deposit
                    for row, expected in (
                        ({"maxDeposit": str(high)}, None),
                        ({"maxDeposit": str(high - U)}, "ABOVE_DEPOSIT_MAX"),
                        ({"depositMinSize": str(low)}, None),
                        ({"depositMinSize": str(low + U)}, "BELOW_DEPOSIT_MIN"),
                    ):
                        self.rate(**row)
                        again = self.ask(source, "kucoin", value, mode, network="BEP20")
                        if expected is None:
                            self.assertEqual(again.get("status"), "ready", (row, again))
                        else:
                            self.assertEqual(self.hold_codes(again), [expected], (row, again))
                            self.assertIn("before KuCoin's deposit fee", again["reasons"][0]["detail"])
        self.assertEqual(self.dispatches(), [])

    def test_a_credit_still_must_be_positive_after_a_known_fee(self):
        self.rate("1")
        body = self.ask("bybit", "kucoin", "39.7", "withdraw", network="BEP20")
        self.assertEqual(self.hold_codes(body), ["CREDIT_NOT_POSITIVE"], body)


class PublicArgumentsTests(AmountCase):
    """Finding 3: the public arguments match the schema before any read."""

    def call(self, tool: str, args) -> tuple[dict, bool, int]:
        before = len(self.calls())
        body, is_error, _ = self.host_t3.tool_full(tool, args, timeout=60)
        return body, is_error, len(self.calls()) - before

    def test_invalid_amount_meanings_are_refused_before_any_read(self):
        base = {"from": "okx", "to": "kucoin", "amount": "25"}
        for name, value in (
            ("null", None),
            ("list", ["debit"]),
            ("nested list", [["debit"]]),
            ("upper case", "DEBIT"),
            ("number", 1),
            ("object", {"type": "debit"}),
            ("empty", ""),
        ):
            with self.subTest(amountType=name):
                body, is_error, reads = self.call("fundkit_transfer_prepare", {**base, "amountType": value})
                self.assertTrue(is_error, body)
                self.assertEqual(body["error"], "AMOUNT_TYPE_INVALID", body)
                self.assertIn("Nothing was read or sent", body["message"])
                self.assertEqual(reads, 0)
        self.assertEqual(self.dispatches(), [])

    def test_unknown_or_mistyped_arguments_are_refused_before_any_read(self):
        prepare = {"from": "okx", "to": "binance", "amount": "25"}
        cases = [
            ("fundkit_transfer_prepare", {**prepare, "amount_type": "debit"}, "amount_type"),
            ("fundkit_transfer_prepare", {**prepare, "amounttype": "debit"}, "amounttype"),
            ("fundkit_transfer_prepare", {**prepare, "amount": 25}, "amount"),
            ("fundkit_transfer_prepare", {**prepare, "amount": ["25"]}, "amount"),
            ("fundkit_transfer_prepare", {**prepare, "network": None}, "network"),
            ("fundkit_transfer_prepare", {**prepare, "network": ["BEP20"]}, "network"),
            ("fundkit_transfer_prepare", {**prepare, "from": ["okx"]}, "from"),
            ("fundkit_transfer_prepare", {**prepare, "credentials": None}, "credentials"),
            ("fundkit_transfer_prepare", ["okx", "binance", "25"], None),
            ("fundkit_deposit_address", {"exchange": "kucoin", "network": "BEP20", "memo": "x"}, "memo"),
            ("fundkit_deposit_address", {"exchange": "kucoin", "network": None}, "network"),
            ("fundkit_deposit_address", {"exchange": ["kucoin"], "network": "BEP20"}, "exchange"),
            ("fundkit_transfer_confirm", {"planId": "x", "approve": True}, "approve"),
            ("fundkit_transfer_confirm", {"planId": ["x"]}, "planId"),
            ("fundkit_transfer_status", {"planId": "x", "extra": 1}, "extra"),
        ]
        for tool, args, field in cases:
            with self.subTest(tool=tool, args=args):
                body, is_error, reads = self.call(tool, args)
                self.assertTrue(is_error, body)
                self.assertEqual(body["error"], "ARGS_INVALID", body)
                if field:
                    self.assertIn(field, body["message"])
                self.assertEqual(reads, 0)
        self.assertEqual(self.dispatches(), [])

    def test_supported_inputs_keep_working(self):
        for args in (
            {"from": "okx", "to": "binance", "amount": "25", "network": "BEP20"},
            {"from": "OKX", "to": "Binance", "amount": "25", "network": "bsc", "coin": "usdt"},
            {"from": "okx", "to": "binance", "amount": "25", "amountType": "withdraw", "network": "BEP20"},
        ):
            with self.subTest(args=args):
                body, _, _ = self.host_t3.tool_full("fundkit_transfer_prepare", args, timeout=120)
                self.assertEqual(body.get("status"), "ready", body)
                self.assertEqual(
                    self.stored(body["planId"])["requested"], {"type": "withdraw", "value": "25"}
                )
        body, is_error, _ = self.host_t3.tool_full(
            "fundkit_deposit_address", {"exchange": "kucoin", "network": "BEP20", "coin": "USDT"}, timeout=120
        )
        self.assertFalse(is_error, body)
        for coin in ("USDC", 5):
            body, is_error, _ = self.host_t3.tool_full(
                "fundkit_deposit_address",
                {"exchange": "kucoin", "network": "BEP20", "coin": coin},
                timeout=60,
            )
            self.assertEqual(body["error"], "UNSUPPORTED_COIN", body)

    def stored_plan_case(self, change) -> dict:
        self.host_t3.close()
        host = self.host_t3 = self.t3(decisions=["approve"])
        body, _, _ = host.tool_full(
            "fundkit_transfer_prepare",
            {"from": "okx", "to": "binance", "amount": "25", "network": "BEP20"},
            timeout=120,
        )
        self.assertEqual(body.get("status"), "ready", body)
        path = self.home / f".local/state/fundkit/plans/{body['planId']}.json"
        stored = json.loads(path.read_text())
        change(stored)
        # Re-seal the hash as a writer of the plan directory could: only the field checks remain.
        stored.pop("hash")
        seal = self.node_hash(stored)
        stored["hash"] = seal
        path.write_text(json.dumps(stored))
        result, _, _ = host.tool_full("fundkit_transfer_confirm", {"planId": body["planId"]}, timeout=120)
        return result

    def node_hash(self, body: dict) -> str:
        script = "import { hashOf } from './lib/plans.mjs';console.log(hashOf(JSON.parse(process.argv[1])));"
        run = subprocess.run(
            [NODE, "--input-type=module", "-e", script, json.dumps(body)],
            cwd=ROOT,
            capture_output=True,
            text=True,
            check=True,
            timeout=30,
        )
        return run.stdout.strip()

    def test_stored_plans_with_an_invalid_amount_meaning_are_not_sent(self):
        cases = {
            "type a list": lambda s: s.update(requested={"type": ["debit"], "value": "25"}),
            "type null": lambda s: s.update(requested={"type": None, "value": "25"}),
            "type unknown": lambda s: s.update(requested={"type": "net", "value": "25"}),
            "value not exact": lambda s: s.update(requested={"type": "withdraw", "value": 25}),
            "withdraw not the amount": lambda s: s.update(requested={"type": "withdraw", "value": "26"}),
            "credit target not reached": lambda s: s.update(requested={"type": "credit", "value": "30"}),
            "requested null": lambda s: s.update(requested=None),
        }
        for name, change in cases.items():
            with self.subTest(case=name):
                result = self.stored_plan_case(change)
                self.assertEqual(
                    (result.get("status"), result.get("reason")), ("not-sent", "PLAN_FIELDS"), result
                )
                self.assertFalse(result["sent"], result)
        self.assertEqual(self.dispatches(), [])


class NetworkChoiceTests(AmountCase):
    """Finding 5: the automatic network is the cheapest by the request's intent."""

    def rates(self, **by_code) -> None:
        self.reset()

        def change(f):
            for code, rate in by_code.items():
                if rate is None:
                    row = kucoin_row(f, code)
                    row.pop("depositFeeRate", None)
                    row["depositTierFee"] = None
                else:
                    kucoin_row(f, code)["depositFeeRate"] = rate

        self.set_venue("kucoin", change)
        self.fresh_host()

    def chosen(self, amount: str, amount_type: str | None) -> tuple[str, dict]:
        body = self.ask("bybit", "kucoin", amount, amount_type)
        self.assertEqual(body.get("status"), "ready", body)
        return self.stored(body["planId"])["network"]["code"], body

    def test_the_reported_case_prefers_the_lower_total_cost(self):
        # BEP20: fee 0.3 plus KuCoin's 10 % of 36.7 = 3.97 in all; TRC20: fee 1 and no deposit fee.
        self.rates(BEP20="0.1", TON="0.1", ERC20="0", TRC20="0")
        code, body = self.chosen("36.7", None)
        self.assertEqual(code, "TRC20", body)
        selection = body["selection"]
        self.assertEqual(selection["basis"], "smallest largest total cost")
        costs = {item["network"]: item for item in selection["candidates"]}
        self.assertEqual(costs["BEP20"]["cost"], "3.97")
        self.assertEqual(costs["TRC20"]["cost"], "1")

    def test_each_amount_meaning_compares_its_own_figure(self):
        self.rates(BEP20="0.1", TON="0.1", ERC20="0", TRC20="0")
        for amount, amount_type, basis in (
            ("40", "debit", "largest guaranteed credit"),
            ("30", "credit", "smallest largest debit"),
            ("36.7", "withdraw", "smallest largest total cost"),
        ):
            with self.subTest(amountType=amount_type):
                code, body = self.chosen(amount, amount_type)
                self.assertEqual(code, "TRC20", body)
                self.assertEqual(body["selection"]["basis"], basis)

    def test_ties_are_broken_in_a_fixed_network_order(self):
        # Every rate 0: BEP20 and TON both cost Bybit's 0.3; BEP20 comes first in fundkit's order.
        self.rates(BEP20="0", TON="0", ERC20="0", TRC20="0")
        for _ in range(3):
            code, body = self.chosen("25", None)
            self.assertEqual(code, "BEP20", body)
            tied = [item for item in body["selection"]["candidates"] if item["cost"] == "0.3"]
            self.assertEqual([item["network"] for item in tied], ["BEP20", "TON"])

    def test_unknown_costs_are_never_ranked_as_cheaper(self):
        # BEP20's KuCoin fee unknown, the others known: a known route is chosen, and the unknown one is
        # listed as unknown.
        self.rates(BEP20=None, TON="0", ERC20="0", TRC20="0")
        code, body = self.chosen("40", "debit")
        self.assertEqual(code, "TON", body)
        costs = {item["network"]: item for item in body["selection"]["candidates"]}
        self.assertEqual(costs["BEP20"]["credit"], "unknown")
        self.assertIn("unknown", body["selection"]["note"])
        self.assertNotIn("depositFeeNotice", body)

    def test_all_unknown_compares_the_deposit_before_the_fee_and_says_so(self):
        self.rates(BEP20=None, TON=None, ERC20=None, TRC20=None)
        code, body = self.chosen("40", "debit")
        self.assertEqual(code, "BEP20", body)  # 39.7 reaches the address on BEP20 and TON; BEP20 first
        self.assertEqual(body["selection"]["basis"], "largest deposit before the destination's unknown fee")
        self.assertIn("depositFeeNotice", body)


class CreditSolverTests(AmountCase):
    """Finding 6: a target credit is solved exactly on its whole domain."""

    def rate(self, rate: str) -> None:
        self.reset()
        self.set_venue("kucoin", lambda f: kucoin_row(f, "BEP20").update(depositFeeRate=rate))
        self.fresh_host()

    def test_the_reported_case_finds_the_withdrawal(self):
        self.rate("0.9")
        # Round 14 (arbitrated): KuCoin's rate applies to the incoming deposit, so N* = 10 / 0.1 = 100 and
        # W = 100 plus the source fee wherever it may be included (WhiteBIT 0.05, OKX 0.02).
        for source, expected in (("bybit", "100"), ("whitebit", "100.05"), ("okx", "100.02")):
            with self.subTest(source=source):
                body = self.ask(source, "kucoin", "10", "credit", network="BEP20")
                self.assertEqual(body.get("status"), "ready", body)
                stored = self.stored(body["planId"])
                self.assertEqual(stored["amount"], expected)
                self.assertEqual(Decimal(stored["credit"]["min"]), Decimal("10"))

    def test_the_withdrawal_is_the_smallest_on_the_step(self):
        for rate, target in (("0.3", "10"), ("0.5", "7.123457"), ("0.75", "3"), ("0.001", "30")):
            with self.subTest(rate=rate, target=target):
                self.rate(rate)
                body = self.ask("bybit", "kucoin", target, "credit", network="BEP20")
                self.assertEqual(body.get("status"), "ready", body)
                amount = Decimal(self.stored(body["planId"])["amount"])
                step = Decimal("0.0001")  # Bybit minAccuracy 4

                def credit(w: Decimal, rate=rate) -> Decimal:
                    return w - rate_fee(rate, w)

                self.assertGreaterEqual(credit(amount), Decimal(target))
                self.assertLess(credit(amount - step), Decimal(target))
                self.assertEqual(amount % step, 0)

    def test_a_rate_of_one_or_more_never_reaches_a_target(self):
        for rate in ("1", "1.5"):
            with self.subTest(rate=rate):
                self.rate(rate)
                body = self.ask("bybit", "kucoin", "10", "credit", network="BEP20")
                self.assertEqual(self.hold_codes(body), ["TARGET_UNREACHABLE"], body)

    def test_a_target_beyond_the_balance_holds_on_the_balance(self):
        self.rate("0.999999")
        body = self.ask("bybit", "kucoin", "10", "credit", network="BEP20")
        self.assertIn(self.hold_codes(body)[0], {"INSUFFICIENT_BALANCE", "ABOVE_WITHDRAW_MAX"}, body)


class DecimalPlacesTests(AmountCase):
    """Finding 7: a decimal-places count is a documented integer, never a coercion."""

    BAD = (None, "", " 4", "4 ", "4.0", "1e1", "0x4", "-1", "13", "04", True, [], ["4"], 4.5, -1, 13)

    def test_bybit_min_accuracy(self):
        for value in self.BAD:
            with self.subTest(minAccuracy=value):
                self.reset()
                self.set_venue(
                    "bybit", lambda f, v=value: network_row("bybit", f, "BEP20").update(minAccuracy=v)
                )
                self.fresh_host()
                body = self.ask("bybit", "binance", "25", None, network="BEP20")
                self.assertEqual(self.hold_codes(body), ["SOURCE_FIELDS"], body)
        for value in ("4", 4, "0", 0):
            with self.subTest(minAccuracy=value):
                self.reset()
                self.set_venue(
                    "bybit", lambda f, v=value: network_row("bybit", f, "BEP20").update(minAccuracy=v)
                )
                self.fresh_host()
                body = self.ask("bybit", "binance", "25", None, network="BEP20")
                self.assertEqual(body.get("status"), "ready", body)
        self.reset()
        self.set_venue("bybit", lambda f: network_row("bybit", f, "BEP20").pop("minAccuracy"))
        self.fresh_host()
        self.assertEqual(
            self.hold_codes(self.ask("bybit", "binance", "25", None, network="BEP20")), ["SOURCE_FIELDS"]
        )

    def test_kucoin_and_gate_places(self):
        for venue, change in (
            ("kucoin", lambda f, v: kucoin_row(f, "BEP20").update(withdrawPrecision=v)),
            ("gate", lambda f, v: next(r for r in f[GATE_CHAINS] if r["chain"] == "BSC").update(decimal=v)),
        ):
            for value in (None, "", True, [], "6.0", "1e1"):
                with self.subTest(venue=venue, value=value):
                    self.reset()
                    self.set_venue(venue, lambda f, v=value, change=change: change(f, v))
                    self.fresh_host()
                    body = self.ask(venue, "binance", "25", None, network="BEP20")
                    self.assertEqual(self.hold_codes(body), ["SOURCE_FIELDS"], body)
