"""Round 11: each venue field read the way its own reference documents it, through the public tools.

Each class reproduces one review finding through fundkit_deposit_address, fundkit_transfer_prepare
and fundkit_transfer_confirm on the synthetic ccxt-mcp (tests/venue_fixtures.py), including a change
while the card is open:

- MEXC key and account facts are read again on every address and prepare in the same host;
- Bybit's per-chain `withdrawMax` ("-1 indicates no limit") replaces the deprecated `remainAmount`;
- WhiteBIT's public network limits (`limits`), its public and private deposit fees reconciled, an
  optional flex `max_fee` / fee-row `max_amount`, and the private `required.maxAmount` that WhiteBIT
  says crediting a crypto deposit does not check;
- KuCoin's optional `maxDeposit` (Lightning only) and `maxWithdraw`, its required `needTag`, the TON
  memo, and a deposit-fee hold that asks nobody for a value;
- Gate's saved-address book read across all its pages;
- Bitget's `extraWithdrawFee` and `withdrawStep` never taken as zero when missing;
- MEXC's undocumented `withdrawIntegerMultiple` never read as a decimal-places count alone;
- the 56 pairs on the venues' live public rows (tests/live_public_rows.json) next to the synthetic ones.

Nothing is sent unless a case approves a card on purpose and expects it; no case uses a real account
or key.
"""

from __future__ import annotations

import copy
import json
import os
from pathlib import Path

from tests.native_support import fee_key, params_key
from tests.test_final_recheck import (
    GATE_CHAINS,
    MEXC_ACCOUNT,
    FinalRecheckCase,
    kucoin_row,
    network_row,
)
from tests.venue_fixtures import (
    CODES,
    IDS,
    MEXC_KEY_INFO,
    VENUES,
    WHITEBIT_ASSETS,
    WHITEBIT_FEES,
    all_venue_fixtures,
    gate_filler_rows,
    gate_saved_pages,
    gate_saved_row,
    kucoin_address_key,
    kucoin_currency_key,
    kucoin_quota,
    kucoin_quota_key,
    memo,
    mexc_key_info,
    whitebit_address_key,
)

LIVE = json.loads((Path(__file__).parent / "live_public_rows.json").read_text())


def drop(row: dict, field: str) -> None:
    row.pop(field)


class MexcFreshKeyFactsTests(FinalRecheckCase):
    """MEXC's key check carries account state (canDeposit, canWithdraw) and the key's own status
    (apiKeyInfo): it is read again on every address and every prepare in the same host, never reused."""

    def account(self, **fields) -> None:
        self.set_venue("mexc", lambda f: f[MEXC_ACCOUNT].update(fields))

    def key_checks(self) -> int:
        return sum(
            1
            for call in self.calls("call_implicit_get")
            if call["args"].get("exchange") == "mexc"
            and call["args"].get("method") == "spotPrivateGetAccount"
        )

    def test_address_in_the_same_host_reads_the_account_again(self):
        body, is_error = self.address("mexc", "BEP20")
        self.assertFalse(is_error, body)
        before = self.key_checks()
        self.account(canDeposit=False)
        body, is_error = self.address("mexc", "BEP20")
        self.assertTrue(is_error, body)
        self.assertEqual(body["error"], "DEPOSIT_DISABLED", body)
        self.assertIsNone(body["address"], body)
        self.assertEqual(self.key_checks(), before + 1)

    def test_prepare_in_the_same_host_reads_the_destination_account_again(self):
        self.assertEqual(self.prepare("okx", "mexc", network="BEP20").get("status"), "ready")
        self.account(canDeposit=False)
        plan = self.prepare("okx", "mexc", network="BEP20")
        self.assertEqual(plan.get("status"), "hold", plan)
        self.assertEqual(self.hold_codes(plan), ["DEPOSIT_DISABLED"], plan)
        self.assertEqual(self.dispatches(), [])

    def test_prepare_in_the_same_host_reads_the_source_key_again(self):
        for name, change, code in (
            ("canWithdraw false", lambda: self.account(canWithdraw=False), "SOURCE_KEY_CANNOT_WITHDRAW"),
            (
                "apiKeyInfo FROZEN",
                lambda: self.set_venue(
                    "mexc", lambda f: f.update({MEXC_KEY_INFO: mexc_key_info(status="FROZEN")})
                ),
                "SOURCE_KEY_CANNOT_WITHDRAW",
            ),
            (
                "apiKeyInfo NORMAL (undocumented)",
                lambda: self.set_venue(
                    "mexc", lambda f: f.update({MEXC_KEY_INFO: mexc_key_info(status="NORMAL")})
                ),
                "SOURCE_KEY_RIGHT_UNKNOWN",
            ),
        ):
            with self.subTest(case=name):
                self.reset()
                self.fresh_host()
                self.assertEqual(self.prepare("mexc", "okx", network="BEP20").get("status"), "ready")
                change()
                plan = self.prepare("mexc", "okx", network="BEP20")
                self.assertEqual(plan.get("status"), "hold", plan)
                self.assertEqual(self.hold_codes(plan), [code], plan)
        self.assertEqual(self.dispatches(), [])

    def test_final_checks_in_the_same_host_read_the_account_again(self):
        # An earlier prepare in this host read the account; the final checks never reuse it.
        self.assertEqual(self.prepare("okx", "mexc", network="BEP20").get("status"), "ready")
        host, body = self.prepared("okx", "mexc", ["approve"])
        self.account(canDeposit=False)
        result = self.confirm(host, body["planId"])
        self.assert_not_sent(
            result,
            host,
            reason="DESTINATION_RECHECK_FAILED",
            when="before the card",
            cards=0,
            inner="DEPOSIT_DISABLED",
        )
        self.reset()
        result, host = self.confirm_changing("mexc", "okx", lambda: self.account(canWithdraw=False))
        self.assertEqual(len(host.cards), 1, result)
        self.assertEqual(result["status"], "not-sent", result)
        self.assertIn("SOURCE_KEY_CANNOT_WITHDRAW", json.dumps(result), result)
        self.assertEqual(self.dispatches(), [])


class BybitWithdrawMaxTests(FinalRecheckCase):
    """Bybit's per-chain `withdrawMax` ("-1 indicates no limit") bounds the amount; `remainAmount`
    ("Deprecated field, please ignore") is not read."""

    def chain(self, code: str = "BEP20", **fields) -> None:
        self.set_venue("bybit", lambda f: network_row("bybit", f, code).update(fields))

    def test_no_limit_plans_without_the_deprecated_field(self):
        for name, change in (
            ("remainAmount missing", lambda f: f[fee_key()]["info"].pop("remainAmount", None)),
            ("remainAmount 0", lambda f: f[fee_key()]["info"].update(remainAmount="0")),
            ("another chain capped at 1", lambda f: network_row("bybit", f, "TRC20").update(withdrawMax="1")),
        ):
            with self.subTest(case=name):
                self.reset()
                self.set_venue("bybit", change)
                self.fresh_host()
                self.assertEqual(self.prepare("bybit", "okx", network="BEP20").get("status"), "ready")

    def test_per_chain_maximum_binds(self):
        for name, value, code in (
            ("below the amount", "20", "ABOVE_WITHDRAW_MAX"),
            ("missing", None, "SOURCE_FIELDS"),
            ("not a decimal", "unlimited", "SOURCE_FIELDS"),
            ("empty", "", "SOURCE_FIELDS"),
            ("another negative", "-2", "SOURCE_FIELDS"),
        ):
            with self.subTest(case=name):
                self.reset()
                if value is None:
                    self.set_venue("bybit", lambda f: drop(network_row("bybit", f, "BEP20"), "withdrawMax"))
                else:
                    self.chain(withdrawMax=value)
                self.fresh_host()
                plan = self.prepare("bybit", "okx", network="BEP20")
                self.assertEqual(plan.get("status"), "hold", plan)
                self.assertEqual(self.hold_codes(plan), [code], plan)
        self.reset()
        self.chain(withdrawMax="25")
        self.fresh_host()
        self.assertEqual(self.prepare("bybit", "okx", network="BEP20").get("status"), "ready")
        self.assertEqual(self.dispatches(), [])

    def test_maximum_lowered_or_dropped_while_the_card_is_open_sends_nothing(self):
        for name, change, inner in (
            ("lowered to 20", lambda: self.chain(withdrawMax="20"), "ABOVE_WITHDRAW_MAX"),
            (
                "dropped",
                lambda: self.set_venue(
                    "bybit", lambda f: drop(network_row("bybit", f, "BEP20"), "withdrawMax")
                ),
                "SOURCE_FIELDS",
            ),
        ):
            with self.subTest(case=name):
                self.reset()
                result, host = self.confirm_changing("bybit", "okx", change)
                self.assert_not_sent(
                    result,
                    host,
                    reason="SOURCE_RECHECK_FAILED",
                    when="after the approval",
                    cards=1,
                    inner=inner,
                )
        self.assertEqual(self.dispatches(), [])


def wb_required(f: dict, code: str = "BEP20") -> dict:
    return f[whitebit_address_key(code)]["info"]["required"]


def wb_row(f: dict, code: str = "BEP20") -> dict:
    return f[WHITEBIT_FEES][f"USDT ({IDS['whitebit'][code]})"]


def wb_asset(f: dict) -> dict:
    return f[WHITEBIT_ASSETS]["USDT"]


class WhiteBitDepositFactsTests(FinalRecheckCase):
    """WhiteBIT as destination: the public network limits and both deposit fee sources, reconciled."""

    def held(self, code: str, change) -> None:
        self.reset()
        self.set_venue("whitebit", change)
        self.fresh_host()
        plan = self.prepare("okx", "whitebit", network="BEP20")
        self.assertEqual(plan.get("status"), "hold", plan)
        self.assertEqual(self.hold_codes(plan), [code], plan)

    def ready(self, change) -> dict:
        self.reset()
        self.set_venue("whitebit", change)
        self.fresh_host()
        plan = self.prepare("okx", "whitebit", network="BEP20")
        self.assertEqual(plan.get("status"), "ready", plan)
        return plan

    def test_private_maximum_is_not_a_crypto_credit_cap(self):
        # "Maximum deposit amount. Crediting a crypto deposit does not check this maximum."
        for name, change in (
            ("maxAmount 10", lambda f: wb_required(f).update(maxAmount="10")),
            ("maxAmount missing", lambda f: drop(wb_required(f), "maxAmount")),
        ):
            with self.subTest(case=name):
                self.ready(change)

    def test_public_network_and_asset_maxima_bind_the_credit(self):
        for name, change in (
            (
                "limits.deposit max 10",
                lambda f: wb_asset(f)["limits"]["deposit"]["BEP20"].update(max="10"),
            ),
            ("fee row deposit.max_amount 10", lambda f: wb_row(f)["deposit"].update(max_amount="10")),
            ("asset max_deposit 10", lambda f: wb_asset(f).update(max_deposit="10")),
        ):
            with self.subTest(case=name):
                self.held("ABOVE_DEPOSIT_MAX", change)
        for name, change in (
            (
                "limits.deposit max 1000",
                lambda f: wb_asset(f)["limits"]["deposit"]["BEP20"].update(max="1000"),
            ),
            ("fee row deposit.max_amount absent", lambda f: drop(wb_row(f)["deposit"], "max_amount")),
            ("no limits object", lambda f: drop(wb_asset(f), "limits")),
        ):
            with self.subTest(case=name):
                self.ready(change)

    def test_public_and_private_fees_are_reconciled(self):
        self.held("READS_DISAGREE", lambda f: wb_row(f)["deposit"].update(fixed="0.5"))
        self.held("READS_DISAGREE", lambda f: wb_required(f).update(fixedFee="0.5"))
        plan = self.ready(
            lambda f: (wb_row(f)["deposit"].update(fixed="0.5"), wb_required(f).update(fixedFee="0.5"))
        )
        # OKX sends 25 with a 0.02 fee of unconfirmed model; WhiteBIT keeps its 0.5 fixed fee.
        self.assertEqual(plan["plan"]["credit"], "24.48\u201324.5", plan)
        for name, code, change in (
            ("private fixedFee missing", "DEPOSIT_FEE_UNKNOWN", lambda f: drop(wb_required(f), "fixedFee")),
            ("private fixedFee null", "DEPOSIT_FEE_UNKNOWN", lambda f: wb_required(f).update(fixedFee=None)),
            ("public fixed missing", "DEPOSIT_FEE_UNKNOWN", lambda f: drop(wb_row(f)["deposit"], "fixed")),
            ("public flex missing", "DEPOSIT_FEE_UNKNOWN", lambda f: drop(wb_row(f)["deposit"], "flex")),
            ("public deposit object missing", "DEPOSIT_FEE_UNKNOWN", lambda f: drop(wb_row(f), "deposit")),
            ("private flexFee missing", "DEPOSIT_FEE_UNKNOWN", lambda f: drop(wb_required(f), "flexFee")),
            (
                "public flex percent",
                "DEPOSIT_FEE_UNKNOWN",
                lambda f: wb_row(f)["deposit"].update(flex={"percent": "0.1", "min_fee": "0"}),
            ),
            (
                "private flex percent",
                "DEPOSIT_FEE_UNKNOWN",
                lambda f: wb_required(f).update(flexFee={"percent": "0.1", "minFee": "0", "maxFee": "0"}),
            ),
            ("public flex a string", "DEPOSIT_FEE_UNKNOWN", lambda f: wb_row(f)["deposit"].update(flex="0")),
            ("public flex a list", "DEPOSIT_FEE_UNKNOWN", lambda f: wb_row(f)["deposit"].update(flex=[])),
            ("public flex empty", "DEPOSIT_FEE_UNKNOWN", lambda f: wb_row(f)["deposit"].update(flex={})),
            (
                "private flex without percent",
                "DEPOSIT_FEE_UNKNOWN",
                lambda f: wb_required(f).update(flexFee={"minFee": "0", "maxFee": "0"}),
            ),
            (
                "private flex percent not a decimal",
                "DEPOSIT_FEE_UNKNOWN",
                lambda f: wb_required(f).update(flexFee={"percent": "x", "minFee": "0"}),
            ),
        ):
            with self.subTest(case=name):
                self.held(code, change)
        # The flex maximum is optional in both answers.
        self.ready(
            lambda f: (
                wb_row(f)["deposit"].update(flex={"percent": "0", "min_fee": "0"}),
                wb_required(f).update(flexFee={"percent": "0", "minFee": "0"}),
            )
        )
        self.assertEqual(self.dispatches(), [])

    def test_every_published_minimum_must_agree(self):
        self.held("READS_DISAGREE", lambda f: wb_asset(f)["limits"]["deposit"]["BEP20"].update(min="30"))
        self.held(
            "BELOW_DEPOSIT_MIN",
            lambda f: (
                wb_asset(f)["limits"]["deposit"]["BEP20"].update(min="30"),
                wb_row(f)["deposit"].update(min_amount="30"),
                wb_required(f).update(minAmount="30"),
            ),
        )
        # Without network limits, the currency-level min_deposit is the public minimum.
        self.held(
            "READS_DISAGREE", lambda f: (drop(wb_asset(f), "limits"), wb_asset(f).update(min_deposit="2"))
        )

    def test_public_fee_or_limit_changed_while_the_card_is_open_sends_nothing(self):
        for name, change, inner in (
            (
                "public fixed fee appears",
                lambda: self.set_venue("whitebit", lambda f: wb_row(f)["deposit"].update(fixed="1")),
                "READS_DISAGREE",
            ),
            (
                "network maximum appears",
                lambda: self.set_venue(
                    "whitebit", lambda f: wb_asset(f)["limits"]["deposit"]["BEP20"].update(max="10")
                ),
                "ABOVE_DEPOSIT_MAX",
            ),
            (
                "private flex fee malformed",
                lambda: self.set_venue("whitebit", lambda f: wb_required(f).update(flexFee="0")),
                "DEPOSIT_FEE_UNKNOWN",
            ),
        ):
            with self.subTest(case=name):
                self.reset()
                result, host = self.confirm_changing("okx", "whitebit", change)
                self.assert_not_sent(
                    result,
                    host,
                    reason="DESTINATION_RECHECK_FAILED",
                    when="after the approval",
                    cards=1,
                    inner=inner,
                )
        self.assertEqual(self.dispatches(), [])


class WhiteBitWithdrawFactsTests(FinalRecheckCase):
    """WhiteBIT as source: the public network limits bind; the fee row's max_amount is optional."""

    def plan(self, change) -> dict:
        self.reset()
        self.set_venue("whitebit", change)
        self.fresh_host()
        return self.prepare("whitebit", "okx", network="BEP20")

    def test_public_limits_bind(self):
        for name, change, code in (
            (
                "limits.withdraw max 20",
                lambda f: wb_asset(f)["limits"]["withdraw"]["BEP20"].update(max="20"),
                "ABOVE_WITHDRAW_MAX",
            ),
            ("asset max_withdraw 20", lambda f: wb_asset(f).update(max_withdraw="20"), "ABOVE_WITHDRAW_MAX"),
            (
                "limits.withdraw min 30",
                lambda f: wb_asset(f)["limits"]["withdraw"]["BEP20"].update(min="30"),
                "BELOW_WITHDRAW_MIN",
            ),
            ("withdraw.fixed missing", lambda f: drop(wb_row(f)["withdraw"], "fixed"), "SOURCE_FIELDS"),
            ("withdraw.flex missing", lambda f: drop(wb_row(f)["withdraw"], "flex"), "SOURCE_FIELDS"),
            ("withdraw.flex a string", lambda f: wb_row(f)["withdraw"].update(flex="0"), "SOURCE_FIELDS"),
            ("withdraw.flex empty", lambda f: wb_row(f)["withdraw"].update(flex={}), "SOURCE_FIELDS"),
            (
                "withdraw.flex percent",
                lambda f: wb_row(f)["withdraw"].update(flex={"percent": "0.1", "min_fee": "0"}),
                "FEE_NOT_EXACT",
            ),
            ("withdraw object missing", lambda f: drop(wb_row(f), "withdraw"), "SOURCE_FIELDS"),
            (
                "no minimum anywhere",
                lambda f: (
                    drop(wb_row(f)["withdraw"], "min_amount"),
                    drop(wb_asset(f), "limits"),
                    drop(wb_asset(f), "min_withdraw"),
                ),
                "SOURCE_FIELDS",
            ),
        ):
            with self.subTest(case=name):
                body = self.plan(change)
                self.assertEqual(body.get("status"), "hold", body)
                self.assertEqual(self.hold_codes(body), [code], body)
        self.assertEqual(self.dispatches(), [])

    def test_documented_optional_values_plan(self):
        for name, change in (
            ("fee row max_amount absent", lambda f: drop(wb_row(f)["withdraw"], "max_amount")),
            (
                "limits.withdraw max 1000",
                lambda f: wb_asset(f)["limits"]["withdraw"]["BEP20"].update(max="1000"),
            ),
            (
                "flex without max_fee",
                lambda f: wb_row(f)["withdraw"].update(flex={"percent": "0", "min_fee": "0"}),
            ),
        ):
            with self.subTest(case=name):
                body = self.plan(change)
                self.assertEqual(body.get("status"), "ready", body)
        body = self.plan(lambda f: wb_row(f)["withdraw"].update(fixed=None))
        self.assertEqual(body.get("status"), "ready", body)
        self.assertEqual(body["plan"]["fee"], "0 USDT (included)", body)

    def test_network_maximum_appearing_while_the_card_is_open_sends_nothing(self):
        result, host = self.confirm_changing(
            "whitebit",
            "okx",
            lambda: self.set_venue(
                "whitebit", lambda f: wb_asset(f)["limits"]["withdraw"]["BEP20"].update(max="20")
            ),
        )
        self.assert_not_sent(
            result,
            host,
            reason="SOURCE_RECHECK_FAILED",
            when="after the approval",
            cards=1,
            inner="ABOVE_WITHDRAW_MAX",
        )
        self.assertEqual(self.dispatches(), [])


class KucoinDocumentedFieldsTests(FinalRecheckCase):
    """KuCoin's v3 currency schema: `needTag` is required; `maxWithdraw` and `maxDeposit` ("only
    applicable to Lightning Network") are optional."""

    def chain(self, change, code: str = "BEP20") -> None:
        self.set_venue("kucoin", lambda f: change(kucoin_row(f, code)))
        self.fresh_host()

    def test_optional_maxima(self):
        for name, change, source, destination in (
            ("maxDeposit missing", lambda row: drop(row, "maxDeposit"), "okx", "kucoin"),
            ("maxWithdraw missing", lambda row: drop(row, "maxWithdraw"), "kucoin", "okx"),
        ):
            with self.subTest(case=name):
                self.reset()
                self.chain(change)
                self.assertEqual(self.prepare(source, destination, network="BEP20").get("status"), "ready")
        for name, change, source, destination, code in (
            ("maxDeposit 1", lambda row: row.update(maxDeposit="1"), "okx", "kucoin", "ABOVE_DEPOSIT_MAX"),
            (
                "maxWithdraw 20 (a number)",
                lambda row: row.update(maxWithdraw=20),
                "kucoin",
                "okx",
                "ABOVE_WITHDRAW_MAX",
            ),
            (
                "maxWithdraw not a decimal",
                lambda row: row.update(maxWithdraw="x"),
                "kucoin",
                "okx",
                "SOURCE_FIELDS",
            ),
        ):
            with self.subTest(case=name):
                self.reset()
                self.chain(change)
                plan = self.prepare(source, destination, network="BEP20")
                self.assertEqual(plan.get("status"), "hold", plan)
                self.assertEqual(self.hold_codes(plan), [code], plan)
        self.assertEqual(self.dispatches(), [])

    def test_missing_or_non_boolean_needtag_is_not_false(self):
        for code in ("BEP20", "TON"):
            for name, change in (
                ("missing", lambda row: drop(row, "needTag")),
                ("null", lambda row: row.update(needTag=None)),
                ("a string", lambda row: row.update(needTag="false")),
            ):
                with self.subTest(network=code, needTag=name):
                    self.reset()
                    self.chain(change, code)
                    body, is_error = self.address("kucoin", code)
                    self.assertTrue(is_error, body)
                    self.assertEqual(body["error"], "MEMO_FLAG_UNKNOWN", body)
                    self.assertIsNone(body["address"], body)
                    plan = self.prepare("okx", "kucoin", network=code)
                    self.assertEqual(self.hold_codes(plan), ["MEMO_FLAG_UNKNOWN"], plan)
        self.assertEqual(self.dispatches(), [])

    def test_ton_memo_as_the_live_row_requires_it(self):
        live_ton = next(row for row in LIVE["kucoin"]["chains"] if row["chainId"] == "ton")
        self.assertIs(live_ton["needTag"], True)
        self.chain(lambda row: row.update(needTag=live_ton["needTag"]), "TON")
        body, is_error = self.address("kucoin", "TON")
        self.assertFalse(is_error, body)
        self.assertEqual(body["memo"], {**body["memo"], "required": True, "value": memo("kucoin", "TON")})
        self.reset()
        self.set_venue("kucoin", lambda f: f[kucoin_address_key("TON")]["data"][0].update(memo=""))
        self.fresh_host()
        body, is_error = self.address("kucoin", "TON")
        self.assertTrue(is_error, body)
        self.assertEqual(body["error"], "MEMO_REQUIRED_MISSING", body)

    def test_deposit_fee_hold_asks_nobody_for_a_value(self):
        self.set_venue(
            "kucoin",
            lambda f: [
                (row.pop("depositFeeRate", None), row.pop("depositTierFee", None))
                for row in f[kucoin_currency_key()]["data"]["chains"]
            ],
        )
        self.fresh_host()
        plan = self.prepare("okx", "kucoin", network="BEP20")
        self.assertEqual(self.hold_codes(plan), ["DEPOSIT_FEE_UNKNOWN"], plan)
        detail = plan["reasons"][0]["detail"]
        for wording in ("supply", "per-plan", "one plan", "deposit page", "operator", "user"):
            self.assertNotIn(wording, detail, detail)
        self.assertIn("depositFeeRate", detail, detail)
        self.assertNotIn("manual", plan["reasons"][0], plan)
        self.assertEqual(self.dispatches(), [])


class GateSavedAddressPageTests(FinalRecheckCase):
    """Gate's saved-address book is read across every page (limit 100), at prepare and at every recheck."""

    def pages(self, pages: list, code: str = "BEP20") -> None:
        self.set_venue("gate", lambda f: gate_saved_pages(f, code, pages))
        self.fresh_host()

    def saved_reads(self) -> list[dict]:
        return [
            call["args"]["params"]
            for call in self.calls("call_implicit_get")
            if call["args"].get("method") == "privateWalletGetSavedAddress"
        ]

    def test_recipient_only_on_a_later_page_is_found(self):
        okx = gate_saved_row("okx", "BEP20")
        self.pages([gate_filler_rows("BEP20", 100), gate_filler_rows("BEP20", 100, start=100), [okx]])
        body = self.prepare("gate", "okx", network="BEP20")
        self.assertEqual(body.get("status"), "ready", body)
        pages = [params["page"] for params in self.saved_reads()]
        self.assertEqual(pages[-3:], ["1", "2", "3"], self.saved_reads())
        self.assertEqual({params["limit"] for params in self.saved_reads()}, {"100"})
        self.assertEqual(self.dispatches(), [])

    def test_last_full_page_then_an_empty_one(self):
        okx = gate_saved_row("okx", "BEP20")
        self.pages([[okx, *gate_filler_rows("BEP20", 99)], []])
        self.assertEqual(self.prepare("gate", "okx", network="BEP20").get("status"), "ready")
        self.assertEqual([p["page"] for p in self.saved_reads()][-2:], ["1", "2"])

    def test_pages_that_do_not_prove_one_verified_entry_hold(self):
        okx = gate_saved_row("okx", "BEP20")
        filler = gate_filler_rows("BEP20", 100)
        cases = {
            "on page 1 and again on page 2": ([[okx, *filler[:99]], [okx]], "AMBIGUOUS_ROWS"),
            "verified on page 1, unverified on page 2": (
                [[okx, *filler[:99]], [{**okx, "verified": "0"}]],
                "AMBIGUOUS_ROWS",
            ),
            "page 2 fails": (
                [filler, {"__error": {"code": "RATE_LIMITED", "message": "x"}}],
                "WHITELIST_UNREADABLE",
            ),
            "page 2 not a list": ([filler, {"rows": [okx]}], "WHITELIST_UNREADABLE"),
            "only an unverified entry on page 2": (
                [filler, [{**okx, "verified": "0"}]],
                "RECIPIENT_NOT_VERIFIED",
            ),
            "not on any page": (
                [filler, gate_filler_rows("BEP20", 3, start=100)],
                "RECIPIENT_NOT_WHITELISTED",
            ),
        }
        for name, (pages, code) in cases.items():
            with self.subTest(case=name):
                self.reset()
                self.pages(pages)
                body = self.prepare("gate", "okx", network="BEP20")
                self.assertEqual(body.get("status"), "hold", body)
                self.assertEqual(self.hold_codes(body), [code], body)
        self.assertEqual(self.dispatches(), [])

    def test_endless_book_holds(self):
        # Every page answers a full page of other entries: the book is never shown complete.
        self.set_venue(
            "gate",
            lambda f: (
                gate_saved_pages(f, "BEP20", []),
                f.update(
                    {
                        params_key("call_implicit_get", "privateWalletGetSavedAddress"): gate_filler_rows(
                            "BEP20", 100
                        )
                    }
                ),
            ),
        )
        self.fresh_host()
        body = self.prepare("gate", "okx", network="BEP20")
        self.assertEqual(self.hold_codes(body), ["WHITELIST_UNREADABLE"], body)
        self.assertEqual(self.dispatches(), [])

    def test_book_changed_while_the_card_is_open(self):
        okx = gate_saved_row("okx", "BEP20")
        filler = gate_filler_rows("BEP20", 100)
        for name, after, outcome in (
            ("moved to page 2, still once", [filler, [okx]], "sent"),
            ("duplicated on page 2", [[okx, *filler[:99]], [okx]], "AMBIGUOUS_ROWS"),
            ("removed from page 2", [filler, []], "RECIPIENT_NOT_WHITELISTED"),
        ):
            with self.subTest(case=name):
                self.reset()
                result, host = self.confirm_changing(
                    "gate",
                    "okx",
                    lambda after=after: self.set_venue("gate", lambda f: gate_saved_pages(f, "BEP20", after)),
                )
                if outcome == "sent":
                    self.assertEqual(result["status"], "sent", result)
                else:
                    self.assert_not_sent(
                        result,
                        host,
                        reason="SOURCE_RECHECK_FAILED",
                        when="after the approval",
                        cards=1,
                        inner=outcome,
                    )
        self.assertEqual(len(self.dispatches()), 1)


class BitgetFeeAndStepPresenceTests(FinalRecheckCase):
    """Bitget's `extraWithdrawFee` and `withdrawStep` are coin-row fields: missing is not zero."""

    def test_missing_fields_hold_and_documented_zero_plans(self):
        for field in ("extraWithdrawFee", "withdrawStep"):
            with self.subTest(missing=field):
                self.reset()
                self.set_venue("bitget", lambda f, field=field: drop(network_row("bitget", f, "TON"), field))
                self.fresh_host()
                plan = self.prepare("bitget", "okx", network="TON")
                self.assertEqual(plan.get("status"), "hold", plan)
                self.assertEqual(self.hold_codes(plan), ["SOURCE_FIELDS"], plan)
            with self.subTest(dropped_while_open=field):
                self.reset()
                result, host = self.confirm_changing(
                    "bitget",
                    "okx",
                    lambda field=field: self.set_venue(
                        "bitget", lambda f: drop(network_row("bitget", f, "TON"), field)
                    ),
                    network="TON",
                )
                self.assert_not_sent(
                    result,
                    host,
                    reason="SOURCE_RECHECK_FAILED",
                    when="after the approval",
                    cards=1,
                    inner="SOURCE_FIELDS",
                )
        self.reset()
        self.fresh_host()
        self.assertEqual(self.prepare("bitget", "okx", network="TON").get("status"), "ready")
        self.assertEqual(self.dispatches(), [])


class MexcIncrementTests(FinalRecheckCase):
    """MEXC's reference names `withdrawIntegerMultiple` "Withdraw amount increment" (response table, read
    2026-11-29) but not its encoding. A value is used only where the amount fits every encoding of it: a
    multiple of the value, and, for a whole number, also that many decimal places at most."""

    def multiple(self, value) -> dict:
        self.reset()
        self.set_venue(
            "mexc", lambda f: network_row("mexc", f, "BEP20").update(withdrawIntegerMultiple=value)
        )
        self.fresh_host()
        return self.prepare("mexc", "okx", network="BEP20")

    def test_amount_must_fit_every_reading(self):
        for value in ("0.000001", "1", "5", "25"):
            with self.subTest(value=value):
                self.assertEqual(self.multiple(value).get("status"), "ready")
        for value, code in (
            ("2", "AMOUNT_STEP"),
            ("8", "AMOUNT_STEP"),
            ("0.3", "AMOUNT_STEP"),
            ("0", "SOURCE_FIELDS"),
            (None, "SOURCE_FIELDS"),
            ("1e-6", "SOURCE_FIELDS"),
        ):
            with self.subTest(value=value):
                plan = self.multiple(value)
                self.assertEqual(plan.get("status"), "hold", plan)
                self.assertEqual(self.hold_codes(plan), [code], plan)
                detail = plan["reasons"][0]["detail"]
                self.assertNotIn("decimal places", detail.split("not its encoding")[0], detail)
        plan = self.multiple("8")
        # Round 14: the meaning is documented ("withdraw amount increment"), the encoding is not.
        self.assertIn("withdraw amount increment but not its encoding", plan["reasons"][0]["detail"], plan)
        self.assertEqual(self.dispatches(), [])


# ------------------------------------------------------------------ live public rows


def live_public_fixtures() -> dict:
    """All eight venues with every keyless public row replaced by the venue's live answer of
    tests/live_public_rows.json (KuCoin, Gate, Bitget, WhiteBIT; the other venues publish their USDT
    network data only to signed reads). The signed answers stay synthetic, shaped to agree with the
    live public ones where a venue repeats a public value in a signed read."""
    fixtures = all_venue_fixtures()
    kucoin = fixtures["kucoin"]
    chains = copy.deepcopy(
        [row for row in LIVE["kucoin"]["chains"] if row["chainId"] in IDS["kucoin"].values()]
    )
    kucoin[kucoin_currency_key()]["data"]["chains"] = chains
    for code in CODES:
        row = next(item for item in chains if item["chainId"] == IDS["kucoin"][code])
        kucoin[kucoin_quota_key(code)]["data"] = kucoin_quota(
            code,
            withdrawMinFee=row["withdrawalMinFee"],
            withdrawMinSize=row["withdrawalMinSize"],
            precision=row["withdrawPrecision"],
            chain=row["chainName"],
        )
    gate = fixtures["gate"]
    gate[GATE_CHAINS] = copy.deepcopy(
        [row for row in LIVE["gate"]["chains"] if row["chain"] in IDS["gate"].values()]
    )
    bitget = fixtures["bitget"]
    bitget[fee_key()]["info"]["chains"] = copy.deepcopy(
        [row for row in LIVE["bitget"]["chains"] if row["chain"] in IDS["bitget"].values()]
    )
    whitebit = fixtures["whitebit"]
    whitebit[WHITEBIT_ASSETS]["USDT"] = copy.deepcopy(LIVE["whitebit"]["assets"]["USDT"])
    whitebit[WHITEBIT_FEES] = copy.deepcopy(
        {
            f"USDT ({IDS['whitebit'][c]})": LIVE["whitebit"]["fee"][f"USDT ({IDS['whitebit'][c]})"]
            for c in CODES
        }
    )
    for code in CODES:
        required = whitebit[whitebit_address_key(code)]["info"]["required"]
        # The signed address answer repeats the public deposit minimum and fee (WhiteBIT's example shape).
        required["minAmount"] = LIVE["whitebit"]["fee"][f"USDT ({IDS['whitebit'][code]})"]["deposit"][
            "min_amount"
        ]
    return fixtures


# The pairs that hold on the live public rows, and why (recorded in tests/live_public_rows.json):
# KuCoin's live USDT chains carry no depositFeeRate (and no depositTierFee), so KuCoin's deposit fee is
# not shown on any chain and the 7 pairs into KuCoin hold DEPOSIT_FEE_UNKNOWN; its address still verifies.
LIVE_RESIDUAL = {f"{source}->kucoin" for source in VENUES if source != "kucoin"}
# A source's own holds on its live public row, whatever the destination (each source still plans to
# every other destination on its other networks).
SOURCE_HOLDS = {"bitget": {"BEP20": "OUTBOUND_CHAIN_UNVERIFIED"}, "gate": {"TON": "WITHDRAW_DISABLED"}}


class LivePublicRowsMatrixTests(FinalRecheckCase):
    """The 56 directed pairs and 32 addresses on the venues' live public rows, next to the synthetic
    matrix (test_venues.VenueMatrixTests, 56/56): which pairs the live public data alone holds."""

    def setUp(self) -> None:
        super().setUp()
        self.fixtures = live_public_fixtures()
        self.write_fixtures()
        self.fresh_host()

    def test_live_public_rows_matrix(self):
        addresses = {}
        for venue in VENUES:
            for code in CODES:
                body, is_error = self.address(venue, code)
                addresses[f"{venue}/{code}"] = body.get("error") if is_error else body["status"]
        self.assertEqual(addresses, dict.fromkeys(addresses, "verified"), addresses)
        self.assertEqual(len(addresses), 32)
        pairs = {}
        for source in VENUES:
            for destination in VENUES:
                if source == destination:
                    continue
                body = self.prepare(source, destination)
                pairs[f"{source}->{destination}"] = (
                    body["status"]
                    if body.get("status") == "ready"
                    else {reason["network"]: reason["code"] for reason in body.get("reasons", [])}
                )
        self.assertEqual(len(pairs), 56)
        held = {key: value for key, value in pairs.items() if value != "ready"}
        self.assertEqual(set(held), LIVE_RESIDUAL, held)
        for pair, reasons in held.items():
            # Every network the source could send on holds on KuCoin's deposit fee; the others hold
            # on the source's own live row (Bitget BEP20 outbound, Gate TON withdrawals off).
            expected = dict.fromkeys(CODES, "DEPOSIT_FEE_UNKNOWN")
            expected.update(SOURCE_HOLDS.get(pair.split("->")[0], {}))
            self.assertEqual(reasons, expected, pair)
        self.assertEqual(sum(value == "ready" for value in pairs.values()), 49)
        self.record_live(addresses, pairs)
        self.assertEqual(self.dispatches(), [])

    def record_live(self, addresses: dict, pairs: dict) -> None:
        out = os.environ.get("FUNDKIT_MATRIX_OUT")
        if not out:
            return
        path = Path(out)
        current = json.loads(path.read_text()) if path.exists() else {}
        current["livePublic"] = {"addresses": addresses, "pairs": pairs, "rows": LIVE["readAt"]}
        path.write_text(json.dumps(current, indent=1))
