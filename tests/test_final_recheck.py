"""The last checks before a withdrawal leaves: fresh, shared, and failing closed.

Each class reproduces one review finding of round 10 through the public tools
(fundkit_deposit_address, fundkit_transfer_prepare, fundkit_transfer_confirm) on the synthetic
ccxt-mcp, with the eligible fixtures of tests/venue_fixtures.py:

- MEXC's account flag canDeposit (A1);
- OKX's withdrawal fields (burningFeeRate, maxWd) changed while the card is open (A2, A3);
- a destination deposit cap (KuCoin maxDeposit, OKX depQuotaFixed) changed while the card is open (A4);
- OKX's depQuotaFixed missing or not a string (A5);
- the source key's state (MEXC apiKeyInfo FROZEN, a failed read) changed while the card is open (A6);
- a read failure (rate limit) before the card or after the approval: a definite not-sent, no second
  card, no withdrawal, a consistent retry and a broker that keeps working (S1);
- every source's withdrawals and every destination's deposits switched off while the card is open
  (the shared recheck on all eight venues).

Nothing is sent unless a case approves a card on purpose and expects it; no case uses a real account
or key.
"""

from __future__ import annotations

from tests.native_support import fee_key, params_key
from tests.test_evidence_binding import BindingTestCase
from tests.test_venues import AMOUNT, OKX_CURRENCIES
from tests.venue_fixtures import (
    IDS,
    MEXC_KEY_INFO,
    WHITEBIT_ASSETS,
    WHITEBIT_FEES,
    kucoin_currency_key,
    mexc_key_info,
)

MEXC_ACCOUNT = params_key("call_implicit_get", "spotPrivateGetAccount")
GATE_CHAINS = params_key("call_implicit_get", "publicWalletGetCurrencyChains", {"currency": "USDT"})
RATE_LIMITED = {"code": "RATE_LIMITED", "message": "Too Many Requests"}


def okx_row(fixtures: dict, code: str = "BEP20") -> dict:
    return next(row for row in fixtures[OKX_CURRENCIES]["data"] if row["chain"] == IDS["okx"][code])


def kucoin_row(fixtures: dict, code: str = "BEP20") -> dict:
    chains = fixtures[kucoin_currency_key()]["data"]["chains"]
    return next(row for row in chains if row["chainId"] == IDS["kucoin"][code])


# Where each venue's USDT network rows sit in its fixtures, and the field that names the network.
ROW_LISTS = {
    "binance": (lambda f: f[fee_key()]["info"]["networkList"], "network"),
    "bybit": (lambda f: f[fee_key()]["info"]["chains"], "chain"),
    "okx": (lambda f: f[OKX_CURRENCIES]["data"], "chain"),
    "bitget": (lambda f: f[fee_key()]["info"]["chains"], "chain"),
    "gate": (lambda f: f[GATE_CHAINS], "chain"),
    "kucoin": (lambda f: f[kucoin_currency_key()]["data"]["chains"], "chainId"),
    "mexc": (lambda f: f[fee_key()]["info"]["networkList"], "netWork"),
}


def network_row(venue: str, fixtures: dict, code: str) -> dict:
    """The venue's USDT row for one network in its network data (the fixture the adapter reads)."""
    venue_id = IDS[venue][code]
    if venue == "whitebit":
        return fixtures[WHITEBIT_FEES][f"USDT ({venue_id})"]
    rows, field = ROW_LISTS[venue]
    return next(row for row in rows(fixtures) if row[field] == venue_id)


# Withdrawals or deposits switched off in each venue's own documented flag.
WITHDRAWALS_OFF = {
    "binance": {"withdrawEnable": False},
    "bybit": {"chainWithdraw": "0"},
    "okx": {"canWd": False},
    "bitget": {"withdrawable": "false"},
    "gate": {"is_withdraw_disabled": 1},
    "kucoin": {"isWithdrawEnabled": False},
    "mexc": {"withdrawEnable": False},
    "whitebit": {"is_api_withdrawal": False},
}
DEPOSITS_OFF = {
    "binance": {"depositEnable": False},
    "bybit": {"chainDeposit": "0"},
    "okx": {"canDep": False},
    "bitget": {"rechargeable": "false"},
    "gate": {"is_deposit_disabled": 1},
    "kucoin": {"isDepositEnabled": False},
    "mexc": {"depositEnable": False},
    "whitebit": {"is_depositable": False},
}
# Bitget sources plan TON (Bitget BEP20 outbound holds); every other route here plans BEP20.
SOURCE_NETWORK = {"bitget": "TON"}


class FinalRecheckCase(BindingTestCase):
    def prepared(self, source: str, destination: str, decisions, *, network: str = "BEP20", amount=AMOUNT):
        self.host_t3.close()
        host = self.host_t3 = self.t3(decisions=decisions)
        body, _, _ = host.tool_full(
            "fundkit_transfer_prepare",
            {"from": source, "to": destination, "amount": amount, "network": network},
            timeout=120,
        )
        self.assertEqual(body.get("status"), "ready", body)
        return host, body

    def confirm_changing(self, source: str, destination: str, change, **options) -> tuple[dict, object]:
        def while_open(_params):
            change()
            return "approve"

        host, body = self.prepared(source, destination, [while_open], **options)
        return self.confirm(host, body["planId"]), host

    def assert_not_sent(self, result: dict, host, *, reason: str, when: str, cards: int, inner: str) -> None:
        self.assertEqual(len(host.cards), cards, result)
        self.assertEqual((result["status"], result.get("reason")), ("not-sent", reason), result)
        self.assertEqual(result.get("when"), when, result)
        self.assertIn(inner, result.get("detail", ""), result)
        self.assertFalse(result["sent"], result)

    def hold_codes(self, body: dict) -> list[str]:
        return [reason["code"] for reason in body.get("reasons", [])]


class MexcAccountDepositFlagTests(FinalRecheckCase):
    """A1: MEXC's account flag canDeposit (GET /api/v3/account) binds as well as the network flag."""

    def account(self, **fields) -> None:
        self.set_venue("mexc", lambda f: f[MEXC_ACCOUNT].update(fields))

    def test_account_that_cannot_deposit_is_no_recipient(self):
        for name, value, code in (
            ("false", False, "DEPOSIT_DISABLED"),
            ("missing", None, "ACCOUNT_DEPOSIT_UNKNOWN"),
            ("a string", "true", "ACCOUNT_DEPOSIT_UNKNOWN"),
        ):
            with self.subTest(canDeposit=name):
                self.reset()
                if value is None:
                    self.set_venue("mexc", lambda f: f[MEXC_ACCOUNT].pop("canDeposit"))
                else:
                    self.account(canDeposit=value)
                self.fresh_host()
                body, is_error = self.address("mexc", "BEP20")
                self.assertTrue(is_error, body)
                self.assertEqual(body["error"], code, body)
                self.assertIsNone(body["address"], body)
                plan = self.prepare("okx", "mexc", network="BEP20")
                self.assertEqual(plan.get("status"), "hold", plan)
                self.assertEqual(self.hold_codes(plan), [code], plan)
        self.assertEqual(self.dispatches(), [])

    def test_account_flag_turned_off_while_the_card_is_open_sends_nothing(self):
        result, host = self.confirm_changing("okx", "mexc", lambda: self.account(canDeposit=False))
        self.assert_not_sent(
            result,
            host,
            reason="DESTINATION_RECHECK_FAILED",
            when="after the approval",
            cards=1,
            inner="DEPOSIT_DISABLED",
        )
        self.assertEqual(self.dispatches(), [])

    def test_account_that_can_deposit_still_plans(self):
        body, is_error = self.address("mexc", "BEP20")
        self.assertFalse(is_error, body)
        self.assertEqual(self.prepare("okx", "mexc", network="BEP20")["status"], "ready")


class OkxWithdrawalFieldsRecheckTests(FinalRecheckCase):
    """A2, A3: the whole OKX source evaluation runs again after the approval, not only the quota."""

    def row(self, **fields) -> None:
        self.set_venue("okx", lambda f: okx_row(f).update(fields))

    def test_fee_rate_or_maximum_changed_while_the_card_is_open_sends_nothing(self):
        for name, fields, inner in (
            ("burningFeeRate 0.1", {"burningFeeRate": "0.1"}, "FEE_NOT_EXACT"),
            ("maxWd 1", {"maxWd": "1"}, "ABOVE_WITHDRAW_MAX"),
            ("minWd 100", {"minWd": "100"}, "BELOW_WITHDRAW_MIN"),
        ):
            with self.subTest(case=name):
                self.reset()
                result, host = self.confirm_changing(
                    "okx", "binance", lambda fields=fields: self.row(**fields)
                )
                self.assert_not_sent(
                    result,
                    host,
                    reason="SOURCE_RECHECK_FAILED",
                    when="after the approval",
                    cards=1,
                    inner=inner,
                )
        self.assertEqual(self.dispatches(), [])

    def test_changed_before_the_card_shows_no_card(self):
        for fields, inner in (
            ({"burningFeeRate": "0.1"}, "FEE_NOT_EXACT"),
            ({"maxWd": "1"}, "ABOVE_WITHDRAW_MAX"),
        ):
            with self.subTest(fields=fields):
                self.reset()
                host, body = self.prepared("okx", "binance", ["approve"])
                self.row(**fields)
                result = self.confirm(host, body["planId"])
                self.assert_not_sent(
                    result, host, reason="SOURCE_RECHECK_FAILED", when="before the card", cards=0, inner=inner
                )
        self.assertEqual(self.dispatches(), [])


class DestinationCapRecheckTests(FinalRecheckCase):
    """A4 / S3: a destination's deposit cap is read again after the approval against the largest
    possible credit, on every destination (KuCoin maxDeposit, OKX depQuotaFixed)."""

    def test_cap_that_appears_while_the_card_is_open_sends_nothing(self):
        cases = {
            "KuCoin maxDeposit 1": (
                "okx",
                "kucoin",
                lambda: self.set_venue("kucoin", lambda f: kucoin_row(f).update(maxDeposit="1")),
                "ABOVE_DEPOSIT_MAX",
            ),
            "OKX depQuotaFixed 10": (
                "binance",
                "okx",
                lambda: self.set_venue("okx", lambda f: okx_row(f).update(depQuotaFixed="10")),
                "INBOUND_CAP",
            ),
        }
        for name, (source, destination, change, inner) in cases.items():
            with self.subTest(case=name):
                self.reset()
                result, host = self.confirm_changing(source, destination, change)
                self.assert_not_sent(
                    result,
                    host,
                    reason="DESTINATION_RECHECK_FAILED",
                    when="after the approval",
                    cards=1,
                    inner=inner,
                )
        self.assertEqual(self.dispatches(), [])

    def test_cap_above_the_largest_credit_still_sends_once(self):
        result, host = self.confirm_changing(
            "okx",
            "kucoin",
            lambda: self.set_venue("kucoin", lambda f: kucoin_row(f).update(maxDeposit="1000")),
        )
        self.assertEqual(result["status"], "sent", result)
        self.assertEqual(len(self.dispatches()), 1)
        self.assertEqual(len(host.cards), 1)


class OkxDepositQuotaFieldTests(FinalRecheckCase):
    """A5: only the documented empty depQuotaFixed ("" = no limit) qualifies; missing or another
    type is not "no limit"."""

    def test_missing_or_unreadable_deposit_quota_holds(self):
        for name, change in (
            ("missing", lambda row: row.pop("depQuotaFixed")),
            ("null", lambda row: row.update(depQuotaFixed=None)),
            ("a number", lambda row: row.update(depQuotaFixed=0)),
        ):
            with self.subTest(depQuotaFixed=name):
                self.reset()
                self.set_venue("okx", lambda f, change=change: change(okx_row(f)))
                self.fresh_host()
                body, is_error = self.address("okx", "BEP20")
                self.assertTrue(is_error, body)
                self.assertEqual(body["error"], "INBOUND_CAP_UNREADABLE", body)
                plan = self.prepare("binance", "okx", network="BEP20")
                self.assertEqual(plan.get("status"), "hold", plan)
                self.assertEqual(self.hold_codes(plan), ["INBOUND_CAP_UNREADABLE"], plan)
        self.assertEqual(self.dispatches(), [])

    def test_empty_deposit_quota_still_qualifies(self):
        body, is_error = self.address("okx", "BEP20")
        self.assertFalse(is_error, body)
        self.assertEqual(self.prepare("binance", "okx", network="BEP20")["status"], "ready")


class SourceKeyRecheckTests(FinalRecheckCase):
    """A6: the source key's state is read again after the approval, right before the withdrawal."""

    def test_key_state_changed_while_the_card_is_open_sends_nothing(self):
        cases = {
            "apiKeyInfo FROZEN": (
                lambda: self.set_venue(
                    "mexc", lambda f: f.update({MEXC_KEY_INFO: mexc_key_info(status="FROZEN")})
                ),
                "SOURCE_KEY_CANNOT_WITHDRAW",
            ),
            "apiKeyInfo read fails": (
                lambda: self.set_venue(
                    "mexc",
                    lambda f: f.update(
                        {MEXC_KEY_INFO: {"__error": {"code": "RATE_LIMITED", "message": "slow"}}}
                    ),
                ),
                "SOURCE_KEY_RIGHT_UNKNOWN",
            ),
            "account canWithdraw false": (
                lambda: self.set_venue("mexc", lambda f: f[MEXC_ACCOUNT].update(canWithdraw=False)),
                "SOURCE_KEY_CANNOT_WITHDRAW",
            ),
            "key check read fails": (
                lambda: self.set_venue(
                    "mexc",
                    lambda f: f.update(
                        {MEXC_ACCOUNT: {"__error": {"code": "NETWORK_ERROR", "message": "reset"}}}
                    ),
                ),
                "NETWORK_ERROR",
            ),
        }
        for name, (change, inner) in cases.items():
            with self.subTest(case=name):
                self.reset()
                result, host = self.confirm_changing("mexc", "okx", change)
                self.assert_not_sent(
                    result,
                    host,
                    reason="SOURCE_RECHECK_FAILED",
                    when="after the approval",
                    cards=1,
                    inner=inner,
                )
        self.assertEqual(self.dispatches(), [])

    def test_unchanged_key_still_sends_once(self):
        result, host = self.confirm_changing("mexc", "okx", lambda: None)
        self.assertEqual(result["status"], "sent", result)
        self.assertEqual(len(self.dispatches()), 1)
        self.assertEqual(len(host.cards), 1)


class PreDispatchReadFailureTests(FinalRecheckCase):
    """S1: a read that fails before the withdrawal is submitted (OKX rate limit on asset/currencies or
    asset/balances) is a definite not-sent, before the card and after the approval alike."""

    def rate_limit(self, key: str) -> None:
        self.set_venue("okx", lambda f: f.update({key: {"__error": dict(RATE_LIMITED)}}))

    def assert_consistent_retry(self, host, plan_id: str, cards: int) -> None:
        again, is_error, _ = host.tool_full("fundkit_transfer_confirm", {"planId": plan_id}, timeout=120)
        self.assertFalse(is_error, again)
        self.assertTrue(again.get("duplicate"), again)
        self.assertEqual((again["status"], again["reason"]), ("not-sent", "SOURCE_RECHECK_FAILED"), again)
        self.assertEqual(len(host.cards), cards, again)
        status, is_error, _ = host.tool_full("fundkit_transfer_status", {"planId": plan_id}, timeout=60)
        self.assertFalse(is_error, status)
        self.assertEqual(status["result"]["status"], "not-sent", status)

    def assert_broker_usable(self, host) -> None:
        self.reset()
        body, _, _ = host.tool_full(
            "fundkit_transfer_prepare",
            {"from": "okx", "to": "binance", "amount": AMOUNT, "network": "BEP20"},
            timeout=120,
        )
        self.assertEqual(body.get("status"), "ready", body)

    def test_rate_limit_before_the_card(self):
        funding = params_key("call_implicit_get", "privateGetAssetBalances", {"ccy": "USDT"})
        for key in (OKX_CURRENCIES, funding):
            with self.subTest(read=key):
                self.reset()
                host, body = self.prepared("okx", "binance", ["approve"])
                self.rate_limit(key)
                result, is_error, _ = host.tool_full(
                    "fundkit_transfer_confirm", {"planId": body["planId"]}, timeout=120
                )
                self.assertFalse(is_error, result)
                self.assert_not_sent(
                    result,
                    host,
                    reason="SOURCE_RECHECK_FAILED",
                    when="before the card",
                    cards=0,
                    inner="RATE_LIMITED",
                )
                self.assert_consistent_retry(host, body["planId"], 0)
                self.assert_broker_usable(host)
        self.assertEqual(self.dispatches(), [])

    def test_rate_limit_after_the_approval(self):
        funding = params_key("call_implicit_get", "privateGetAssetBalances", {"ccy": "USDT"})
        for key in (OKX_CURRENCIES, funding):
            with self.subTest(read=key):
                self.reset()
                result, host = self.confirm_changing("okx", "binance", lambda key=key: self.rate_limit(key))
                self.assert_not_sent(
                    result,
                    host,
                    reason="SOURCE_RECHECK_FAILED",
                    when="after the approval",
                    cards=1,
                    inner="RATE_LIMITED",
                )
                plan_id = result["planId"]
                self.assert_consistent_retry(host, plan_id, 1)
                self.assert_broker_usable(host)
        self.assertEqual(self.dispatches(), [])


class SharedRecheckAllVenuesTests(FinalRecheckCase):
    """The same recheck on every venue: withdrawals switched off at the source, or deposits switched
    off at the destination, while the card is open send nothing."""

    def test_withdrawals_switched_off_on_any_source_send_nothing(self):
        for source, fields in WITHDRAWALS_OFF.items():
            destination = "binance" if source != "binance" else "okx"
            code = SOURCE_NETWORK.get(source, "BEP20")
            with self.subTest(source=source):
                self.reset()
                result, host = self.confirm_changing(
                    source,
                    destination,
                    lambda source=source, fields=fields, code=code: self.set_venue(
                        source, lambda f: network_row(source, f, code).update(fields)
                    ),
                    network=code,
                )
                self.assert_not_sent(
                    result,
                    host,
                    reason="SOURCE_RECHECK_FAILED",
                    when="after the approval",
                    cards=1,
                    inner="WITHDRAW_DISABLED",
                )
        self.assertEqual(self.dispatches(), [])

    def test_deposits_switched_off_on_any_destination_send_nothing(self):
        for destination, fields in DEPOSITS_OFF.items():
            source = "okx" if destination != "okx" else "binance"
            with self.subTest(destination=destination):
                self.reset()
                result, host = self.confirm_changing(
                    source,
                    destination,
                    lambda destination=destination, fields=fields: self.set_venue(
                        destination, lambda f: network_row(destination, f, "BEP20").update(fields)
                    ),
                )
                self.assert_not_sent(
                    result,
                    host,
                    reason="DESTINATION_RECHECK_FAILED",
                    when="after the approval",
                    cards=1,
                    inner="DEPOSIT_DISABLED",
                )
        self.assertEqual(self.dispatches(), [])


GATE_STATUS = params_key("call_implicit_get", "privateWalletGetWithdrawStatus", {"currency": "USDT"})


def drop(row: dict, field: str) -> None:
    row.pop(field)


def destination_for(source: str) -> str:
    return "okx" if source == "binance" else "binance"


# A withdrawal limit or fee rate the venue always answers, missing from its answer, is not "no limit"
# or "no fee": only the value each venue documents for none qualifies (OKX `burningFeeRate` "" in its
# example, Bybit `withdrawMax` "-1"). Fields a venue documents as optional (KuCoin `maxWithdraw`,
# WhiteBIT's fee-row `max_amount`) are in test_documented_fields instead. Each case: the source, how
# its answer changes, the hold.
SOURCE_FIELDS_ABSENT = {
    "Binance withdrawMax missing": (
        "binance",
        lambda f: drop(network_row("binance", f, "BEP20"), "withdrawMax"),
    ),
    "Bybit withdrawMax missing": ("bybit", lambda f: drop(network_row("bybit", f, "BEP20"), "withdrawMax")),
    "Bybit withdrawPercentageFee missing": (
        "bybit",
        lambda f: drop(network_row("bybit", f, "BEP20"), "withdrawPercentageFee"),
    ),
    "OKX maxWd missing": ("okx", lambda f: drop(okx_row(f), "maxWd")),
    "OKX maxWd empty": ("okx", lambda f: okx_row(f).update(maxWd="")),
    "OKX maxWd null": ("okx", lambda f: okx_row(f).update(maxWd=None)),
    "OKX burningFeeRate missing": ("okx", lambda f: drop(okx_row(f), "burningFeeRate")),
    "OKX burningFeeRate null": ("okx", lambda f: okx_row(f).update(burningFeeRate=None)),
    "KuCoin withdrawFeeRate missing": ("kucoin", lambda f: drop(kucoin_row(f), "withdrawFeeRate")),
    "MEXC withdrawMax missing": ("mexc", lambda f: drop(network_row("mexc", f, "BEP20"), "withdrawMax")),
    "Gate withdraw_eachtime_limit missing": (
        "gate",
        lambda f: drop(f[GATE_STATUS][0], "withdraw_eachtime_limit"),
    ),
    "Gate withdraw_day_limit_remain missing": (
        "gate",
        lambda f: drop(f[GATE_STATUS][0], "withdraw_day_limit_remain"),
    ),
    "WhiteBIT withdraw.fixed missing": (
        "whitebit",
        lambda f: drop(network_row("whitebit", f, "BEP20")["withdraw"], "fixed"),
    ),
}


class SourceLimitPresenceTests(FinalRecheckCase):
    """A3: a dropped withdrawal maximum or fee rate holds at prepare and, while the card is open, sends
    nothing; the documented values for none still plan."""

    def test_absent_limit_or_fee_rate_holds_the_prepare(self):
        for name, (source, change) in SOURCE_FIELDS_ABSENT.items():
            with self.subTest(case=name):
                self.reset()
                self.set_venue(source, change)
                self.fresh_host()
                plan = self.prepare(source, destination_for(source), network="BEP20")
                self.assertEqual(plan.get("status"), "hold", plan)
                self.assertEqual(self.hold_codes(plan), ["SOURCE_FIELDS"], plan)
        self.assertEqual(self.dispatches(), [])

    def test_limit_or_fee_rate_dropped_while_the_card_is_open_sends_nothing(self):
        for name, (source, change) in SOURCE_FIELDS_ABSENT.items():
            with self.subTest(case=name):
                self.reset()
                result, host = self.confirm_changing(
                    source,
                    destination_for(source),
                    lambda source=source, change=change: self.set_venue(source, change),
                )
                self.assert_not_sent(
                    result,
                    host,
                    reason="SOURCE_RECHECK_FAILED",
                    when="after the approval",
                    cards=1,
                    inner="SOURCE_FIELDS",
                )
        self.assertEqual(self.dispatches(), [])

    def test_documented_none_values_still_plan(self):
        for name, (source, change) in {
            "OKX burningFeeRate empty (OKX's example)": (
                "okx",
                lambda f: okx_row(f).update(burningFeeRate=""),
            ),
            "OKX burningFeeRate 0": ("okx", lambda f: okx_row(f).update(burningFeeRate="0")),
            "KuCoin maxWithdraw null (KuCoin's example)": (
                "kucoin",
                lambda f: kucoin_row(f).update(maxWithdraw=None),
            ),
        }.items():
            with self.subTest(case=name):
                self.reset()
                self.set_venue(source, change)
                self.fresh_host()
                self.assertEqual(self.prepare(source, "binance", network="BEP20").get("status"), "ready")


class SourceKeyBeforeTheCardTests(FinalRecheckCase):
    """S1: a key check that fails to read before the card is a source read like any other: the same
    definite not-sent (SOURCE_RECHECK_FAILED, before the card) with no card, a consistent retry and a
    broker that keeps working. A key the read shows unable to withdraw keeps its own code, as before."""

    def test_key_read_failure_before_the_card_shows_no_card(self):
        cases = {
            "key check rate limited": (
                {MEXC_ACCOUNT: {"__error": dict(RATE_LIMITED)}},
                ("SOURCE_RECHECK_FAILED", "RATE_LIMITED"),
            ),
            "key check network error": (
                {MEXC_ACCOUNT: {"__error": {"code": "NETWORK_ERROR", "message": "reset"}}},
                ("SOURCE_RECHECK_FAILED", "NETWORK_ERROR"),
            ),
            "apiKeyInfo FROZEN (shown, not a failed read)": (
                {MEXC_KEY_INFO: mexc_key_info(status="FROZEN")},
                ("SOURCE_KEY_CANNOT_WITHDRAW", "no withdrawal right"),
            ),
        }
        for name, (answers, (reason, inner)) in cases.items():
            with self.subTest(case=name):
                self.reset()
                host, body = self.prepared("mexc", "okx", ["approve"])
                self.set_venue("mexc", lambda f, answers=answers: f.update(answers))
                result = self.confirm(host, body["planId"])
                self.assertEqual(len(host.cards), 0, result)
                self.assertEqual((result["status"], result.get("reason")), ("not-sent", reason), result)
                self.assertIn(inner, result.get("detail", ""), result)
                self.assertFalse(result["sent"], result)
                if reason == "SOURCE_RECHECK_FAILED":
                    self.assertEqual(result.get("when"), "before the card", result)
                again, is_error, _ = host.tool_full(
                    "fundkit_transfer_confirm", {"planId": body["planId"]}, timeout=120
                )
                self.assertFalse(is_error, again)
                self.assertTrue(again.get("duplicate"), again)
                self.assertEqual(again["reason"], reason, again)
                self.assertEqual(len(host.cards), 0, again)
                self.reset()
                ready, _, _ = host.tool_full(
                    "fundkit_transfer_prepare",
                    {"from": "mexc", "to": "okx", "amount": AMOUNT, "network": "BEP20"},
                    timeout=120,
                )
                self.assertEqual(ready.get("status"), "ready", ready)
        self.assertEqual(self.dispatches(), [])


# A destination field the answer always carries, missing, is not "none". KuCoin `maxDeposit` is
# optional in KuCoin's schema and WhiteBIT's `required.maxAmount` is no crypto credit cap, so neither is
# here any more (test_documented_fields covers both); an unreadable cap value still holds.
DESTINATION_CAP_ABSENT = {
    "KuCoin maxDeposit not a decimal": ("kucoin", lambda f: kucoin_row(f).update(maxDeposit="x")),
    "WhiteBIT network deposit maximum not a decimal": (
        "whitebit",
        lambda f: f[WHITEBIT_ASSETS]["USDT"]["limits"]["deposit"]["BEP20"].update(max="x"),
    ),
}


class DestinationCapPresenceTests(FinalRecheckCase):
    """A4 / S3: a per-deposit cap field that disappears holds the prepare and, while the card is open,
    sends nothing. (A per-deposit cap bounds a transfer's credit, not the address itself, so the address
    tool does not read it.)"""

    def test_absent_cap_holds_the_prepare(self):
        for name, (destination, change) in DESTINATION_CAP_ABSENT.items():
            with self.subTest(case=name):
                self.reset()
                self.set_venue(destination, change)
                self.fresh_host()
                plan = self.prepare("okx", destination, network="BEP20")
                self.assertEqual(plan.get("status"), "hold", plan)
                self.assertEqual(self.hold_codes(plan), ["DESTINATION_FIELD_UNREADABLE"], plan)
        self.assertEqual(self.dispatches(), [])

    def test_cap_dropped_while_the_card_is_open_sends_nothing(self):
        for name, (destination, change) in DESTINATION_CAP_ABSENT.items():
            with self.subTest(case=name):
                self.reset()
                result, host = self.confirm_changing(
                    "okx",
                    destination,
                    lambda destination=destination, change=change: self.set_venue(destination, change),
                )
                self.assert_not_sent(
                    result,
                    host,
                    reason="DESTINATION_RECHECK_FAILED",
                    when="after the approval",
                    cards=1,
                    inner="DESTINATION_FIELD_UNREADABLE",
                )
        self.assertEqual(self.dispatches(), [])
