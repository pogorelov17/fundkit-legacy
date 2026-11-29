"""Round 12: an explicit amount meaning, and KuCoin's unknown deposit fee on a source-debit plan only.

`fundkit_transfer_prepare` takes `amountType`:
- `withdraw` (the default, unchanged): `amount` is the withdrawal's own amount argument;
- `debit`: `amount` is the most that may leave the source wallet, fees included;
- `credit`: `amount` is the least that must arrive on the destination.

Into KuCoin, whose live public USDT chains carry no `depositFeeRate` (tests/live_public_rows.json, read
2026-11-29: the field is omitted; 2026-11-25: `null`), only a `debit` plan is prepared, with the
verified address, network, the source's fee and debit, and the deposit fee and credit marked unknown
everywhere (prepare result, stored plan, card, status, result). A `withdraw` or `credit` amount there
holds. Nothing else is loosened: a known KuCoin rate, a malformed or tier fee, another venue's
unknown fee, KuCoin's published minimum and cap (on the deposit amount, before KuCoin's fee) and every
unrelated hold behave as before. Each case runs through the public tools on the synthetic ccxt-mcp; no
case uses a real account or key, and nothing is sent unless a case approves a card on purpose.
"""

from __future__ import annotations

import json
import os
from decimal import ROUND_CEILING, Decimal
from pathlib import Path

from tests.native_support import params_key
from tests.test_documented_fields import LIVE, SOURCE_HOLDS, live_public_fixtures
from tests.test_final_recheck import FinalRecheckCase, kucoin_row, network_row
from tests.venue_fixtures import CODES, VENUES, address, kucoin_currency_key, memo


def rate_fee(rate: str, amount: Decimal) -> Decimal:
    """A rate fee rounded up to fundkit's 1e-12 units."""
    return (Decimal(rate) * amount).quantize(Decimal("1e-12"), rounding=ROUND_CEILING)


RU_NOTICE = "Комиссия KuCoin неизвестна. Сумма зачисления не подтверждена."
EN_NOTICE = "KuCoin deposit fee unknown. The credited amount is not confirmed."
SOURCES = tuple(venue for venue in VENUES if venue != "kucoin")
FEE_MODELS = {"bybit": "on top", "whitebit": "included"}  # every other source: unconfirmed
DEBIT = "40"


def fee_model(source: str) -> str:
    return FEE_MODELS.get(source, "unconfirmed")


def kucoin_rates(fixtures: dict, variant: str) -> None:
    """KuCoin's chains without a deposit fee rate: omitted (live 2026-11-29), null (2026-11-25) or ""."""
    for row in fixtures["kucoin"][kucoin_currency_key()]["data"]["chains"]:
        row.pop("depositTierFee", None)
        if variant == "omitted":
            row.pop("depositFeeRate", None)
        else:
            row["depositFeeRate"] = None if variant == "null" else ""
            row["depositTierFee"] = None


class AmountCase(FinalRecheckCase):
    def ask(
        self, source: str, destination: str, amount: str, amount_type: str | None = None, **extra
    ) -> dict:
        args = {"amount": amount, **extra}
        if amount_type is not None:
            args["amountType"] = amount_type
        return self.prepare(source, destination, **args)

    def stored(self, plan_id: str) -> dict:
        return json.loads((self.home / f".local/state/fundkit/plans/{plan_id}.json").read_text())

    def assert_debit_arithmetic(self, stored: dict, ceiling: str, model: str) -> None:
        """The withdrawal amount and debit follow the source's own fee model, inside the ceiling."""
        fee = Decimal(stored["fee"]["value"])
        amount = Decimal(stored["amount"])
        debit = (Decimal(stored["debit"]["min"]), Decimal(stored["debit"]["max"]))
        ceiling = Decimal(ceiling)
        self.assertEqual(stored["fee"]["model"], model, stored["fee"])
        self.assertEqual(stored["requested"], {"type": "debit", "value": str(ceiling)}, stored["requested"])
        self.assertLessEqual(debit[1], ceiling)
        if model == "on top":
            self.assertEqual(debit, (amount + fee, amount + fee))
        elif model == "included":
            self.assertEqual(debit, (amount, amount))
        else:
            self.assertEqual(debit, (amount, amount + fee))
        self.assertGreater(amount, 0)


class KucoinUnknownFeeLiveRowsTests(AmountCase):
    """All seven sources into KuCoin on its recorded live public rows (the rate omitted, null or "")."""

    def setUp(self) -> None:
        super().setUp()
        self.fixtures = live_public_fixtures()
        self.write_fixtures()
        self.fresh_host()

    def use(self, variant: str) -> None:
        kucoin_rates(self.fixtures, variant)
        self.write_fixtures()
        self.fresh_host()

    def test_live_row_omits_the_rate(self):
        for row in LIVE["kucoin"]["chains"]:
            self.assertNotIn("depositFeeRate", row)
            self.assertNotIn("depositTierFee", row)

    def test_seven_sources_plan_a_source_debit_with_the_credit_unknown(self):
        for variant in ("omitted", "null", "empty"):
            self.use(variant)
            for source in SOURCES:
                with self.subTest(variant=variant, source=source):
                    body = self.ask(source, "kucoin", DEBIT, "debit")
                    self.assertEqual(body.get("status"), "ready", body)
                    self.assertEqual(body["operatorInputs"]["perTransfer"], [])
                    notice = body["depositFeeNotice"]
                    self.assertTrue(notice["ru"].startswith(RU_NOTICE), notice)
                    self.assertTrue(notice["en"].startswith(EN_NOTICE), notice)
                    plan = body["plan"]
                    self.assertEqual(plan["credit"], "unknown (KuCoin deposit fee unknown)", plan)
                    self.assertEqual(plan["depositFee"], "unknown", plan)
                    self.assertEqual(plan["depositFeeNotice"], notice)
                    self.assertEqual(plan["amountType"], "debit")
                    self.assertIn(RU_NOTICE, body["next"]["how"])
                    stored = self.stored(body["planId"])
                    self.assert_debit_arithmetic(stored, DEBIT, fee_model(source))
                    self.assertEqual(
                        stored["credit"], {"status": "unknown", "min": None, "max": None}, stored
                    )
                    self.assertEqual(stored["destination"]["depositFee"]["status"], "unknown")
                    self.assertIsNone(stored["destination"]["depositFee"]["expected"])
                    self.assertEqual(stored["depositFeeNotice"], notice)
                    code = stored["network"]["code"]
                    self.assertEqual(stored["recipient"]["address"], address("kucoin", code))
                    self.assertEqual(stored["recipient"]["memo"], memo("kucoin", code))
                    # The exact debit, the source's fee and the verified route, in both languages.
                    debit = plan["debit"]
                    for text in (notice["ru"], notice["en"]):
                        self.assertIn(debit, text)
                        self.assertIn(stored["fee"]["value"], text)
                        self.assertIn(stored["recipient"]["address"], text)
                        self.assertIn(stored["network"]["label"], text)
                    # On-chain: what reaches KuCoin's address before KuCoin's own fee.
                    amount, fee = Decimal(stored["amount"]), Decimal(stored["fee"]["value"])
                    low = amount if fee_model(source) == "on top" else amount - fee
                    high = amount - fee if fee_model(source) == "included" else amount
                    self.assertEqual(
                        (Decimal(stored["onChain"]["min"]), Decimal(stored["onChain"]["max"])), (low, high)
                    )
        self.assertEqual(self.dispatches(), [])

    def test_a_withdrawal_amount_or_a_credit_target_still_holds(self):
        for variant in ("omitted", "null", "empty"):
            self.use(variant)
            for source in SOURCES:
                for amount_type in (None, "withdraw", "credit"):
                    with self.subTest(variant=variant, source=source, amountType=amount_type):
                        body = self.ask(source, "kucoin", "25", amount_type)
                        self.assertEqual(body.get("status"), "hold", body)
                        codes = {reason["network"]: reason["code"] for reason in body["reasons"]}
                        expected = dict.fromkeys(CODES, "DEPOSIT_FEE_UNKNOWN")
                        expected.update(SOURCE_HOLDS.get(source, {}))
                        self.assertEqual(codes, expected, body)
                        detail = next(
                            r["detail"] for r in body["reasons"] if r["code"] == "DEPOSIT_FEE_UNKNOWN"
                        )
                        self.assertIn("depositFeeRate", detail)
                        self.assertIn('amountType "debit"', detail)
                        for wording in ("supply", "per-plan", "deposit page", "operator", "user"):
                            self.assertNotIn(wording, detail, detail)
        self.assertEqual(self.dispatches(), [])

    def test_published_minimum_binds_the_deposit_amount(self):
        # KuCoin's live depositMinSize (1 on TRC20 and ERC20, 0.1 on BEP20 and TON) binds the deposit amount
        # that reaches the address (before KuCoin's own fee), whatever that fee turns out to be.
        self.use("omitted")
        trc = kucoin_row(self.fixtures["kucoin"], "TRC20")
        self.assertEqual(trc["depositMinSize"], "1")
        trc["depositMinSize"] = "40.000001"
        self.write_fixtures()
        self.fresh_host()
        for source in SOURCES:
            with self.subTest(source=source):
                body = self.ask(source, "kucoin", DEBIT, "debit", network="TRC20")
                self.assertEqual(self.hold_codes(body), ["BELOW_DEPOSIT_MIN"], body)
                self.assertIn("before KuCoin's deposit fee", body["reasons"][0]["detail"])
        self.assertEqual(self.dispatches(), [])


class SourceDebitSemanticsTests(AmountCase):
    """`debit` on the synthetic fixtures (known fees): the debit stays within the ceiling per fee model."""

    def test_every_source_model(self):
        for source, destination in (
            ("bybit", "binance"),  # on top
            ("whitebit", "binance"),  # included
            ("okx", "binance"),
            ("binance", "bybit"),
            ("bitget", "okx"),
            ("gate", "mexc"),
            ("kucoin", "gate"),
            ("mexc", "kucoin"),
        ):
            with self.subTest(source=source):
                network = "TON" if source == "bitget" else "BEP20"
                body = self.ask(source, destination, DEBIT, "debit", network=network)
                self.assertEqual(body.get("status"), "ready", body)
                stored = self.stored(body["planId"])
                self.assert_debit_arithmetic(stored, DEBIT, fee_model(source))
                self.assertNotIn("depositFeeNotice", body)
                self.assertEqual(stored["credit"]["status"], "estimated")
                self.assertEqual(body["plan"]["amountType"], "debit")
        self.assertEqual(self.dispatches(), [])

    def test_on_top_debit_is_exact_and_included_debit_is_the_amount(self):
        body = self.ask("bybit", "binance", DEBIT, "debit", network="BEP20")
        stored = self.stored(body["planId"])
        fee = Decimal(stored["fee"]["value"])
        self.assertEqual(Decimal(stored["amount"]), Decimal(DEBIT) - fee)
        self.assertEqual(body["plan"]["debit"], DEBIT)
        body = self.ask("whitebit", "binance", DEBIT, "debit", network="BEP20")
        stored = self.stored(body["planId"])
        self.assertEqual(stored["amount"], DEBIT)
        self.assertEqual(body["plan"]["debit"], DEBIT)
        self.assertEqual(stored["args"]["amount"], 40)

    def test_debit_rounds_down_to_the_source_step_never_above_the_ceiling(self):
        body = self.ask("okx", "binance", "40.0000000001", "debit", network="BEP20")
        self.assertEqual(body.get("status"), "ready", body)
        stored = self.stored(body["planId"])
        self.assertLessEqual(Decimal(stored["debit"]["max"]), Decimal("40.0000000001"))
        self.assertEqual(stored["requested"]["value"], "40.0000000001")

    def test_debit_at_or_below_the_fee_holds(self):
        fee = Decimal(network_row("okx", self.fixtures["okx"], "BEP20")["fee"])
        body = self.ask("okx", "binance", str(fee), "debit", network="BEP20")
        self.assertEqual(body.get("status"), "hold", body)
        self.assertEqual(self.hold_codes(body), ["DEBIT_BELOW_FEE"], body)

    def test_debit_above_the_balance_holds(self):
        body = self.ask("okx", "binance", "100000000", "debit", network="BEP20")
        self.assertEqual(body.get("status"), "hold", body)
        self.assertIn(self.hold_codes(body)[0], {"INSUFFICIENT_BALANCE", "ABOVE_WITHDRAW_MAX"}, body)

    def test_known_kucoin_rate_gives_a_known_credit_on_a_debit(self):
        self.set_venue("kucoin", lambda f: kucoin_row(f, "BEP20").update(depositFeeRate="0.001"))
        self.fresh_host()
        body = self.ask("okx", "kucoin", DEBIT, "debit", network="BEP20")
        self.assertEqual(body.get("status"), "ready", body)
        self.assertNotIn("depositFeeNotice", body)
        stored = self.stored(body["planId"])
        self.assertEqual(stored["credit"]["status"], "estimated")
        amount = Decimal(stored["amount"])
        fee = Decimal(stored["fee"]["value"])
        # Round 14: the fee is charged on the incoming deposit, so the worst credit is the fee-included
        # scenario's: (W - f) less KuCoin's fee on W - f, the smaller end of the expected fee range.
        deposit_fee = Decimal(stored["destination"]["depositFee"]["expected"]["min"])
        self.assertGreater(deposit_fee, 0)
        self.assertEqual(deposit_fee, rate_fee("0.001", amount - fee))
        self.assertEqual(Decimal(stored["credit"]["min"]), amount - fee - deposit_fee)

    def test_legacy_amount_is_the_withdrawal_amount(self):
        for amount_type in (None, "withdraw"):
            with self.subTest(amountType=amount_type):
                body = self.ask("okx", "binance", "25", amount_type, network="BEP20")
                stored = self.stored(body["planId"])
                self.assertEqual(stored["amount"], "25")
                self.assertEqual(stored["requested"], {"type": "withdraw", "value": "25"})
                self.assertEqual(body["plan"]["amount"], "25 USDT")

    def test_unknown_amount_type_is_refused_before_any_read(self):
        before = len(self.calls())
        body, is_error, _ = self.host_t3.tool_full(
            "fundkit_transfer_prepare",
            {"from": "okx", "to": "kucoin", "amount": "25", "amountType": "net"},
            timeout=60,
        )
        self.assertTrue(is_error, body)
        self.assertEqual(body["error"], "AMOUNT_TYPE_INVALID", body)
        self.assertEqual(len(self.calls()), before)


class TargetCreditTests(AmountCase):
    """`credit` with a known deposit fee: the smallest step-aligned amount whose conservative credit
    reaches the target."""

    def test_targets_are_reached_by_the_conservative_credit(self):
        for source, destination in (("bybit", "binance"), ("okx", "binance"), ("whitebit", "okx")):
            with self.subTest(source=source):
                body = self.ask(source, destination, "30", "credit", network="BEP20")
                self.assertEqual(body.get("status"), "ready", body)
                stored = self.stored(body["planId"])
                self.assertGreaterEqual(Decimal(stored["credit"]["min"]), Decimal("30"))
                self.assertEqual(stored["requested"], {"type": "credit", "value": "30"})

    def test_rate_fee_target_is_minimal(self):
        self.set_venue("kucoin", lambda f: kucoin_row(f, "BEP20").update(depositFeeRate="0.001"))
        self.fresh_host()
        body = self.ask("okx", "kucoin", "30", "credit", network="BEP20")
        self.assertEqual(body.get("status"), "ready", body)
        stored = self.stored(body["planId"])
        self.assertGreaterEqual(Decimal(stored["credit"]["min"]), Decimal("30"))
        self.assertLess(Decimal(stored["credit"]["min"]), Decimal("30.1"))

    def test_target_credit_into_an_unknown_kucoin_fee_holds(self):
        self.set_venue("kucoin", lambda f: kucoin_rates({"kucoin": f}, "omitted"))
        self.fresh_host()
        body = self.ask("okx", "kucoin", "30", "credit", network="BEP20")
        self.assertEqual(self.hold_codes(body), ["DEPOSIT_FEE_UNKNOWN"], body)
        self.assertIn("cannot be confirmed", body["reasons"][0]["detail"])


class KucoinUnknownFeeStrictTests(AmountCase):
    """A debit into KuCoin is planned only for an unknown rate; nothing else is loosened."""

    def unknown(self) -> None:
        self.set_venue("kucoin", lambda f: kucoin_rates({"kucoin": f}, "omitted"))

    def case(self, change, expected: str, source: str = "okx", network: str = "BEP20") -> dict:
        self.reset()
        self.unknown()
        self.set_venue("kucoin", change)
        self.fresh_host()
        body = self.ask(source, "kucoin", DEBIT, "debit", network=network)
        self.assertEqual(self.hold_codes(body), [expected], body)
        return body

    def test_malformed_or_tier_fees_and_unrelated_holds_keep_their_codes(self):
        cases = {
            "rate text": ("DEPOSIT_FEE_UNKNOWN", lambda f: kucoin_row(f).update(depositFeeRate="abc")),
            "rate negative": ("DEPOSIT_FEE_UNKNOWN", lambda f: kucoin_row(f).update(depositFeeRate="-0.1")),
            "rate a list": ("DEPOSIT_FEE_UNKNOWN", lambda f: kucoin_row(f).update(depositFeeRate=[])),
            "rate a number": ("DEPOSIT_FEE_UNKNOWN", lambda f: kucoin_row(f).update(depositFeeRate=0)),
            "tier fee": (
                "DEPOSIT_FEE_UNKNOWN",
                lambda f: kucoin_row(f).update(depositTierFee=[{"fee": "1"}]),
            ),
            "deposits off": ("DEPOSIT_DISABLED", lambda f: kucoin_row(f).update(isDepositEnabled=False)),
            "needTag missing": ("MEMO_FLAG_UNKNOWN", lambda f: kucoin_row(f).pop("needTag")),
            "minimum malformed": (
                "DESTINATION_MINIMUM_UNREADABLE",
                lambda f: kucoin_row(f).update(depositMinSize="abc"),
            ),
            "cap malformed": ("DESTINATION_FIELD_UNREADABLE", lambda f: kucoin_row(f).update(maxDeposit="x")),
            "cap below the deposit": ("ABOVE_DEPOSIT_MAX", lambda f: kucoin_row(f).update(maxDeposit="39.9")),
            "minimum above the deposit": (
                "BELOW_DEPOSIT_MIN",
                lambda f: kucoin_row(f).update(depositMinSize="40"),
            ),
        }
        for name, (code, change) in cases.items():
            with self.subTest(case=name):
                body = self.case(change, code)
                if name in ("cap below the deposit", "minimum above the deposit"):
                    self.assertIn("before KuCoin's deposit fee", body["reasons"][0]["detail"])
        self.assertEqual(self.dispatches(), [])

    def test_minimum_and_cap_are_inclusive_on_the_deposit_amount(self):
        self.unknown()
        # OKX (unconfirmed model): the deposit reaching KuCoin is 40 - f to 40 - f + f.
        fee = Decimal(network_row("okx", self.fixtures["okx"], "BEP20")["fee"])
        low, high = Decimal(DEBIT) - 2 * fee, Decimal(DEBIT) - fee
        self.set_venue(
            "kucoin", lambda f: kucoin_row(f).update(depositMinSize=str(low), maxDeposit=str(high))
        )
        self.fresh_host()
        body = self.ask("okx", "kucoin", DEBIT, "debit", network="BEP20")
        self.assertEqual(body.get("status"), "ready", body)
        stored = self.stored(body["planId"])
        self.assertEqual((stored["onChain"]["min"], stored["onChain"]["max"]), (str(low), str(high)))

    def test_another_venues_unknown_fee_still_holds_on_a_debit(self):
        status = params_key("call_implicit_get", "privateWalletGetWithdrawStatus", {"currency": "USDT"})
        self.set_venue("gate", lambda f: f[status][0].pop("deposit"))
        self.fresh_host()
        body = self.ask("okx", "gate", DEBIT, "debit", network="BEP20")
        self.assertEqual(self.hold_codes(body), ["DEPOSIT_FEE_UNKNOWN"], body)
        self.assertNotIn("amountType", body["reasons"][0]["detail"])
        self.assertEqual(self.dispatches(), [])


class KucoinUnknownFeeConfirmTests(AmountCase):
    """The one card, the result and the status say the credit is unknown; a fee or minimum that changes
    while the card is open sends nothing."""

    def setUp(self) -> None:
        super().setUp()
        self.set_venue("kucoin", lambda f: kucoin_rates({"kucoin": f}, "omitted"))
        self.fresh_host()

    def prepared_debit(self, decisions, source: str = "bybit", network: str = "BEP20"):
        self.host_t3.close()
        host = self.host_t3 = self.t3(decisions=decisions)
        body, _, _ = host.tool_full(
            "fundkit_transfer_prepare",
            {"from": source, "to": "kucoin", "amount": DEBIT, "amountType": "debit", "network": network},
            timeout=120,
        )
        self.assertEqual(body.get("status"), "ready", body)
        return host, body

    def test_card_result_and_status_say_the_credit_is_unknown(self):
        host, body = self.prepared_debit(["approve"])
        result = self.confirm(host, body["planId"])
        self.assertEqual(result["status"], "sent", result)
        self.assertEqual(len(host.cards), 1)
        card = host.cards[0]["message"]
        self.assertIn(EN_NOTICE, card)
        self.assertIn(RU_NOTICE, card)
        self.assertIn("Arrives: unknown (KuCoin deposit fee unknown)", card)
        self.assertIn(f"Requested: at most {DEBIT} USDT leaves the source (source debit)", card)
        self.assertNotIn("Arrives: 0", card)
        self.assertEqual(result["credit"]["status"], "unknown", result)
        self.assertFalse(result["credit"]["confirmed"], result)
        self.assertIn("deposit record", result["credit"]["confirmedBy"])
        self.assertIn("not confirmed", result["onward"])
        self.assertEqual(len(self.dispatches()), 1)
        status, _, _ = host.tool_full("fundkit_transfer_status", {"planId": body["planId"]})
        self.assertEqual(status["plan"]["credit"], "unknown (KuCoin deposit fee unknown)")
        self.assertEqual(status["plan"]["depositFeeNotice"]["ru"], body["depositFeeNotice"]["ru"])
        self.assertEqual(status["credit"]["status"], "unknown")
        self.assertFalse(status["credit"]["confirmed"])

    def test_known_fee_result_is_estimated_not_confirmed(self):
        self.reset()
        self.fresh_host()
        host, body = self.prepared_debit(["approve"])
        result = self.confirm(host, body["planId"])
        self.assertEqual(result["status"], "sent", result)
        self.assertEqual(result["credit"]["status"], "estimated", result)
        self.assertFalse(result["credit"]["confirmed"])
        self.assertNotIn(RU_NOTICE, host.cards[0]["message"])

    def test_fee_that_becomes_known_while_the_card_is_open_sends_nothing(self):
        for rate in ("0", "0.001"):
            with self.subTest(rate=rate):
                self.reset()
                self.set_venue("kucoin", lambda f: kucoin_rates({"kucoin": f}, "omitted"))

                def change(rate=rate):
                    self.set_venue("kucoin", lambda f: kucoin_row(f).update(depositFeeRate=rate))

                def while_open(_params, change=change):
                    change()
                    return "approve"

                host, body = self.prepared_debit([while_open])
                result = self.confirm(host, body["planId"])
                self.assert_not_sent(
                    result,
                    host,
                    reason="DESTINATION_RECHECK_FAILED",
                    when="after the approval",
                    cards=1,
                    inner="deposit fee",
                )
        self.assertEqual(self.dispatches(), [])

    def test_changes_before_the_card_send_nothing(self):
        changes = {
            "rate known": lambda f: kucoin_row(f).update(depositFeeRate="0"),
            "tier fee": lambda f: kucoin_row(f).update(depositTierFee=[{"fee": "1"}]),
            "minimum raised": lambda f: kucoin_row(f).update(depositMinSize="40"),
            "cap appears": lambda f: kucoin_row(f).update(maxDeposit="1"),
        }
        for name, change in changes.items():
            with self.subTest(case=name):
                self.reset()
                self.set_venue("kucoin", lambda f: kucoin_rates({"kucoin": f}, "omitted"))
                host, body = self.prepared_debit([])
                self.set_venue("kucoin", change)
                result = self.confirm(host, body["planId"])
                self.assertEqual(
                    (result["status"], result["reason"]), ("not-sent", "DESTINATION_RECHECK_FAILED")
                )
                self.assertEqual(result["when"], "before the card", result)
                self.assertEqual(host.cards, [])
        self.assertEqual(self.dispatches(), [])

    def test_source_fee_change_sends_nothing(self):
        def while_open(_params):
            self.set_venue("bybit", lambda f: network_row("bybit", f, "BEP20").update(withdrawFee="0.5"))
            return "approve"

        host, body = self.prepared_debit([while_open])
        result = self.confirm(host, body["planId"])
        self.assert_not_sent(
            result,
            host,
            reason="SOURCE_RECHECK_FAILED",
            when="after the approval",
            cards=1,
            inner="FEE_CHANGED",
        )

    def test_a_tampered_plan_that_claims_a_credit_is_refused(self):
        host, body = self.prepared_debit(["approve"])
        path = self.home / f".local/state/fundkit/plans/{body['planId']}.json"
        stored = json.loads(path.read_text())
        stored["credit"] = {"status": "estimated", "min": "39", "max": "39"}
        path.write_text(json.dumps(stored))
        result, _, _ = host.tool_full("fundkit_transfer_confirm", {"planId": body["planId"]}, timeout=60)
        self.assertEqual(result["error"], "PLAN_TAMPERED", result)
        self.assertEqual(self.dispatches(), [])


class SourceDebitMatrixTests(AmountCase):
    """The 56 directed pairs and 32 addresses with `amountType: "debit"`, on the venues' live public
    rows (KuCoin's rate omitted) and on the synthetic rows. No pair rests on a per-transfer value."""

    def run_matrix(self, label: str) -> dict:
        addresses = {}
        for venue in VENUES:
            for code in CODES:
                body, is_error = self.address(venue, code)
                addresses[f"{venue}/{code}"] = body.get("error") if is_error else body["status"]
                if not is_error:
                    self.assertEqual(body["operatorInputs"]["perTransfer"], [])
        self.assertEqual(addresses, dict.fromkeys(addresses, "verified"), addresses)
        self.assertEqual(len(addresses), 32)
        pairs = {}
        for source in VENUES:
            for destination in VENUES:
                if source == destination:
                    continue
                body = self.ask(source, destination, DEBIT, "debit")
                key = f"{source}->{destination}"
                if body.get("status") == "ready":
                    stored = self.stored(body["planId"])
                    pairs[key] = {
                        "status": "ready",
                        "network": stored["network"]["code"],
                        "amount": stored["amount"],
                        "debit": body["plan"]["debit"],
                        "credit": body["plan"]["credit"],
                    }
                    with self.subTest(pair=key):
                        self.assertEqual(body["operatorInputs"]["perTransfer"], [])
                        self.assert_debit_arithmetic(stored, DEBIT, fee_model(source))
                else:
                    pairs[key] = {r["network"]: r["code"] for r in body.get("reasons", [])} or body
        self.assertEqual(len(pairs), 56)
        held = {key: value for key, value in pairs.items() if value.get("status") != "ready"}
        self.assertEqual(held, {}, held)
        self.assertEqual(self.dispatches(), [])
        out = os.environ.get("FUNDKIT_MATRIX_OUT")
        if out:
            path = Path(out)
            current = json.loads(path.read_text()) if path.exists() else {}
            current[label] = {"addresses": addresses, "pairs": pairs}
            path.write_text(json.dumps(current, indent=1))
        return pairs

    def test_live_public_rows_debit_matrix(self):
        self.fixtures = live_public_fixtures()
        self.write_fixtures()
        self.fresh_host()
        pairs = self.run_matrix("livePublicDebit")
        into = {key: value for key, value in pairs.items() if key.endswith("->kucoin")}
        self.assertEqual(len(into), 7)
        for key, value in into.items():
            self.assertEqual(value["credit"], "unknown (KuCoin deposit fee unknown)", key)
        others = {key: value for key, value in pairs.items() if not key.endswith("->kucoin")}
        self.assertTrue(all(not value["credit"].startswith("unknown") for value in others.values()))

    def test_synthetic_rows_debit_matrix(self):
        pairs = self.run_matrix("syntheticDebit")
        self.assertTrue(all(not value["credit"].startswith("unknown") for value in pairs.values()))
