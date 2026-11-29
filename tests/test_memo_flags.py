"""Round 13 (finding 4): a memo is "none" only on the evidence each venue documents.

- OKX: `needTag` is a Boolean ("Whether tag/memo information is required for withdrawal"); the address
  row's `tag`, `memo`, `pmtId` and `addrEx` "will not be returned if the currency does not require" them,
  so a returned one that is empty is a missing memo;
- Bitget: the coin row's `needTag` ("true"/"false" on the live public row); `tag: null` is none;
- Gate: `is_tag` 0 or 1 on `currency_chains` (1 on the live TON row); `payment_id` "" is none.

A missing flag or a value outside the documented ones holds `MEMO_FLAG_UNKNOWN` (address and prepare,
and after the approval), a flagged memo that is empty holds `MEMO_REQUIRED_MISSING`, and a valid memo is
kept exactly (leading zeros included). Every case runs through fundkit_deposit_address,
fundkit_transfer_prepare and fundkit_transfer_confirm on the synthetic ccxt-mcp; nothing is sent unless a
case approves on purpose.
"""

from __future__ import annotations

import json

from tests.native_support import fee_key, params_key
from tests.test_final_recheck import GATE_CHAINS, FinalRecheckCase, okx_row
from tests.venue_fixtures import (
    CODES,
    IDS,
    bitget_address_key,
    gate_address_row,
    gate_set_addresses,
    okx_address_row,
    okx_gated,
)

OKX_RAW = params_key("call_implicit_get", "privateGetAssetDepositAddress", {"ccy": "USDT"})


def bitget_chain(f: dict, code: str) -> dict:
    return next(row for row in f[fee_key()]["info"]["chains"] if row["chain"] == IDS["bitget"][code])


def gate_chain(f: dict, code: str) -> dict:
    return next(row for row in f[GATE_CHAINS] if row["chain"] == IDS["gate"][code])


def okx_set_row(f: dict, code: str, **fields) -> None:
    """Replace OKX's address row for the chain (raw and ccxt's parse of it), memo fields included."""
    row = okx_address_row(code)
    for name in ("tag", "memo", "pmtId", "addrEx"):
        row.pop(name, None)
    row.update(fields)
    rows = f[OKX_RAW]["data"]
    index = next(i for i, item in enumerate(rows) if item["chain"] == row["chain"] and item["selected"])
    rows[index] = row
    okx_gated(f, code, row)


def gate_set_memo(f: dict, code: str, value: str) -> None:
    rows = [gate_address_row(c, **({"payment_id": value} if c == code else {})) for c in CODES]
    gate_set_addresses(f, rows)


class MemoFlagCase(FinalRecheckCase):
    def both(self, venue: str, change, code: str, expected: str | None, memo: str | None = None) -> None:
        self.reset()
        self.set_venue(venue, change)
        self.fresh_host()
        body, is_error = self.address(venue, code)
        plan = self.prepare("bybit", venue, network=code)
        if expected is None:
            self.assertFalse(is_error, body)
            self.assertEqual(body["memo"]["value"], memo, body)
            self.assertEqual(plan.get("status"), "ready", plan)
            stored = self.stored(plan["planId"])
            self.assertEqual(stored["recipient"]["memo"], memo)
            self.assertEqual(stored["args"].get("tag"), memo)
        else:
            self.assertTrue(is_error, body)
            self.assertEqual(body["error"], expected, body)
            self.assertIsNone(body["address"], body)
            self.assertEqual(plan.get("status"), "hold", plan)
            self.assertEqual(self.hold_codes(plan), [expected], plan)

    def stored(self, plan_id: str) -> dict:
        return json.loads((self.home / f".local/state/fundkit/plans/{plan_id}.json").read_text())


class OkxMemoTests(MemoFlagCase):
    def test_need_tag_must_be_a_boolean(self):
        for code in ("BEP20", "TON"):
            for name, change in (
                ("missing", lambda f, c=code: okx_row(f, c).pop("needTag")),
                ("null", lambda f, c=code: okx_row(f, c).update(needTag=None)),
                ("string false", lambda f, c=code: okx_row(f, c).update(needTag="false")),
                ("zero", lambda f, c=code: okx_row(f, c).update(needTag=0)),
            ):
                with self.subTest(network=code, needTag=name):
                    self.both("okx", change, code, "MEMO_FLAG_UNKNOWN")
        self.assertEqual(self.dispatches(), [])

    def test_a_returned_memo_field_that_is_empty_is_a_missing_memo(self):
        for code, fields in (
            ("TON", {"addrEx": {"comment": ""}}),
            ("TON", {"memo": ""}),
            ("BEP20", {"tag": ""}),
            ("TON", {"pmtId": ""}),
        ):
            with self.subTest(network=code, fields=fields):
                self.both(
                    "okx", lambda f, c=code, x=fields: okx_set_row(f, c, **x), code, "MEMO_REQUIRED_MISSING"
                )
        self.assertEqual(self.dispatches(), [])

    def test_flag_true_without_a_memo_field_holds_and_valid_memos_are_kept(self):
        self.both(
            "okx",
            lambda f: (okx_row(f, "TON").update(needTag=True), okx_set_row(f, "TON")),
            "TON",
            "MEMO_REQUIRED_MISSING",
        )
        for need in (True, False):
            with self.subTest(needTag=need):
                self.both(
                    "okx",
                    lambda f, n=need: (
                        okx_row(f, "TON").update(needTag=n),
                        okx_set_row(f, "TON", addrEx={"comment": "0012"}),
                    ),
                    "TON",
                    None,
                    "0012",
                )

    def test_need_tag_dropped_while_the_card_is_open_sends_nothing(self):
        result, host = self.confirm_changing(
            "bybit",
            "okx",
            lambda: self.set_venue("okx", lambda f: okx_row(f, "TON").pop("needTag")),
            network="TON",
        )
        self.assert_not_sent(
            result,
            host,
            reason="DESTINATION_RECHECK_FAILED",
            when="after the approval",
            cards=1,
            inner="MEMO_FLAG_UNKNOWN",
        )
        self.assertEqual(self.dispatches(), [])


class BitgetMemoTests(MemoFlagCase):
    def test_need_tag_must_be_documented(self):
        for code in ("TON", "BEP20"):
            for name, value in (
                ("missing", ...),
                ("null", None),
                ("upper", "FALSE"),
                ("one", 1),
                ("empty", ""),
            ):
                with self.subTest(network=code, needTag=name):

                    def change(f, c=code, v=value):
                        if v is ...:
                            bitget_chain(f, c).pop("needTag")
                        else:
                            bitget_chain(f, c)["needTag"] = v

                    self.both("bitget", change, code, "MEMO_FLAG_UNKNOWN")
        self.assertEqual(self.dispatches(), [])

    def test_flagged_tag_must_be_there_and_valid_tags_are_kept(self):
        for tag in (None, ""):
            with self.subTest(tag=tag):
                self.both(
                    "bitget",
                    lambda f, t=tag: (
                        bitget_chain(f, "TON").update(needTag="true"),
                        f[bitget_address_key("TON")]["data"].update(tag=t),
                    ),
                    "TON",
                    "MEMO_REQUIRED_MISSING",
                )
        for need in ("true", "false"):
            with self.subTest(needTag=need):
                self.both(
                    "bitget",
                    lambda f, n=need: (
                        bitget_chain(f, "TON").update(needTag=n),
                        f[bitget_address_key("TON")]["data"].update(tag="0042"),
                    ),
                    "TON",
                    None,
                    "0042",
                )

    def test_documented_no_tag_still_verifies(self):
        # The live public TON row says needTag "false" and Bitget's example answers tag null.
        self.both("bitget", lambda f: bitget_chain(f, "TON").update(needTag="false"), "TON", None, None)


class GateMemoTests(MemoFlagCase):
    def test_is_tag_must_be_documented(self):
        for code in ("TON", "BEP20"):
            for name, value in (
                ("missing", ...),
                ("null", None),
                ("string", "1"),
                ("true", True),
                ("zero string", "0"),
            ):
                with self.subTest(network=code, is_tag=name):

                    def change(f, c=code, v=value):
                        if v is ...:
                            gate_chain(f, c).pop("is_tag")
                        else:
                            gate_chain(f, c)["is_tag"] = v

                    self.both("gate", change, code, "MEMO_FLAG_UNKNOWN")
        self.assertEqual(self.dispatches(), [])

    def test_flagged_memo_must_be_there_and_valid_memos_are_kept(self):
        self.both("gate", lambda f: gate_set_memo(f, "TON", ""), "TON", "MEMO_REQUIRED_MISSING")
        self.both("gate", lambda f: gate_set_memo(f, "TON", "000777"), "TON", None, "000777")

    def test_is_tag_dropped_while_the_card_is_open_sends_nothing(self):
        result, host = self.confirm_changing(
            "bybit",
            "gate",
            lambda: self.set_venue("gate", lambda f: gate_chain(f, "TON").pop("is_tag")),
            network="TON",
        )
        self.assert_not_sent(
            result,
            host,
            reason="DESTINATION_RECHECK_FAILED",
            when="after the approval",
            cards=1,
            inner="MEMO_FLAG_UNKNOWN",
        )
        self.assertEqual(self.dispatches(), [])
