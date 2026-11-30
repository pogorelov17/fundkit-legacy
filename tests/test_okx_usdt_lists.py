"""Round 21: OKX's two USDT-scoped lists are validated whole before a chain or a selected row is looked up.

`GET /api/v5/asset/currencies?ccy=USDT` and the raw `GET /api/v5/asset/deposit-address?ccy=USDT` answer
one row per chain of the one currency asked for. Every member of either list must be an object whose
`ccy` is exactly the string "USDT"; a member that is not an object (`null`, `0`, `false`, `""`, a
string, a list) or names another, absent, padded, differently cased or non-string currency holds,
wherever it stands in the list: the currency list `BAD_RESPONSE`, the raw address list `WRONG_COIN`.
No member is skipped. A held lookup shows no address and no QR, and nothing is ever sent. A valid
multichain answer (four chains, an unselected row, a USDT chain fundkit does not route) still verifies,
sends once, and keeps every chain, contract, memo and selected-row check.

The raw address read is independent of the gated read (here a separate fixture; with the pinned parser,
tests/test_real_ccxt_mcp.py, the second answer of the same endpoint), and the destination's fresh
currency facts are read again after a valid recipient. Everything is synthetic.
"""

from __future__ import annotations

import copy
import json

from tests.native_support import params_key
from tests.test_unified_agreement import OKX_RAW, AgreementCase
from tests.venue_fixtures import IDS, okx_address_row, okx_currency_row, recipient_of

OKX_CURRENCIES = params_key("call_implicit_get", "privateGetAssetCurrencies", {"ccy": "USDT"})
CODES = ("TRC20", "BEP20", "ERC20", "TON")

# Members that are not an object, or not exactly a USDT row. `bsc` is a well-formed BEP20 row of the list
# being changed, so a foreign currency is offered with the chain fundkit is looking up.
NOT_OBJECTS = {"null": None, "zero": 0, "false": False, "empty string": "", "string USDT": "USDT", "list": []}


def foreign(bsc: dict) -> dict:
    """Members that are objects but not exactly USDT, each otherwise a copy of the BEP20 row."""
    without = {key: value for key, value in bsc.items() if key != "ccy"}
    return {
        "BTC row": {**bsc, "ccy": "BTC"},
        "ccy absent": without,
        "ccy null": {**bsc, "ccy": None},
        "ccy lower case": {**bsc, "ccy": "usdt"},
        "ccy padded": {**bsc, "ccy": " USDT"},
        "ccy a list": {**bsc, "ccy": ["USDT"]},
        "row in a list": [bsc],
    }


def members(bsc: dict) -> dict:
    return {**NOT_OBJECTS, **foreign(bsc)}


def place(rows: list, member, where: str) -> list:
    return [copy.deepcopy(member), *rows] if where == "first" else [*rows, copy.deepcopy(member)]


class OkxUsdtListTests(AgreementCase):
    def currencies(self, member, where: str) -> None:
        def change(f):
            f[OKX_CURRENCIES]["data"] = place(f[OKX_CURRENCIES]["data"], member, where)

        self.set_venue("okx", change)

    def raw(self, member, where: str) -> None:
        def change(f):
            f[OKX_RAW]["data"] = place(f[OKX_RAW]["data"], member, where)

        self.set_venue("okx", change)

    def held_lookup(self, code: str, error: str, detail: str) -> None:
        """A held lookup carries no address, no QR and no image, and does not name the recipient."""
        self.fresh_host()
        self.drain_terminals()
        body, is_error, result = self.host_t3.tool_full(
            "fundkit_deposit_address", {"exchange": "okx", "network": code}, timeout=120
        )
        self.assertTrue(is_error, body)
        self.assertEqual(body["error"], error, body)
        self.assertIn(detail, body["message"], body)
        self.assertIsNone(body.get("address"), body)
        self.assertIsNone(body.get("qr"), body)
        self.assertEqual([item for item in result["content"] if item["type"] != "text"], [], result)
        self.assertNotIn(recipient_of("okx", code)[0], json.dumps(result), result)

    def okx_currency_reads(self) -> int:
        okx = [c["args"] for c in self.calls() if c["args"].get("exchange") == "okx"]
        return len([args for args in okx if args.get("method") == "privateGetAssetCurrencies"])

    # ------------------------------------------------------------------------------------- currencies
    def test_an_invalid_currency_member_holds_lookup_and_prepare_in_either_order(self):
        for name, member in members(okx_currency_row("BEP20")).items():
            for where in ("first", "last"):
                with self.subTest(member=name, where=where):
                    self.reset()
                    self.currencies(member, where)
                    self.held_lookup("BEP20", "BAD_RESPONSE", "currency list")
                    self.prepare_holds("bybit", "okx", "BEP20", "BAD_RESPONSE", detail="currency list")
        self.assert_nothing_sent()

    def test_fresh_destination_facts_after_a_valid_recipient_hold(self):
        """The recipient reads a valid list; the destination's own fresh read carries the bad member."""
        for name, member in NOT_OBJECTS.items():
            for where in ("first", "last"):
                with self.subTest(member=name, where=where):
                    self.reset()

                    def change(f, member=member, where=where):
                        valid = copy.deepcopy(f[OKX_CURRENCIES])
                        bad = copy.deepcopy(valid)
                        bad["data"] = place(bad["data"], member, where)
                        f[OKX_CURRENCIES] = {"__sequence": [valid, bad]}

                    self.set_venue("okx", change)
                    self.fresh_host()
                    before = self.okx_currency_reads()
                    self.prepare_holds("bybit", "okx", "BEP20", "BAD_RESPONSE", detail="currency list")
                    # One read for the recipient (valid), the next for the destination's facts.
                    self.assertEqual(self.okx_currency_reads() - before, 2)
        self.assert_nothing_sent()

    # ---------------------------------------------------------------------------------- raw addresses
    def test_an_invalid_raw_address_member_holds_lookup_and_prepare_in_either_order(self):
        """The gated read is valid; only the independent raw read carries the bad member."""
        for name, member in members(okx_address_row("BEP20")).items():
            for where in ("first", "last"):
                with self.subTest(member=name, where=where):
                    self.reset()
                    self.raw(member, where)
                    self.held_lookup("BEP20", "WRONG_COIN", "OKX address row")
                    self.prepare_holds("bybit", "okx", "BEP20", "WRONG_COIN", detail="OKX address row")
        self.assert_nothing_sent()

    # ---------------------------------------------------------------------------- around the card
    def test_an_invalid_member_around_the_card_sends_nothing(self):
        for name, apply, inner in (
            ("currency list", lambda: self.currencies(None, "first"), "BAD_RESPONSE"),
            ("raw address list", lambda: self.raw(None, "last"), "WRONG_COIN"),
        ):
            with self.subTest(list=name):
                self.boundary(
                    "bybit",
                    "okx",
                    apply,
                    inner=inner,
                    reason="DESTINATION_RECHECK_FAILED",
                    network="BEP20",
                )
        self.assertEqual(self.dispatches(), [])

    # ---------------------------------------------------------------------------------------- controls
    def test_a_valid_multichain_answer_verifies_on_every_chain(self):
        """Controls: the default four chains (plus an unselected BEP20 row), and the same with a USDT chain
        fundkit does not route, verify on every chain and prepare ready."""
        polygon_currency = {**okx_currency_row("BEP20"), "chain": "USDT-Polygon"}
        polygon_address = {**okx_address_row("BEP20"), "chain": "USDT-Polygon", "addr": "0x" + "7" * 40}

        def extra(f):
            f[OKX_CURRENCIES]["data"].append(polygon_currency)
            f[OKX_RAW]["data"].insert(0, polygon_address)

        for name, change in (("default", None), ("with an unrouted USDT chain", extra)):
            self.reset()
            if change:
                self.set_venue("okx", change)
            for code in CODES:
                with self.subTest(answer=name, network=code):
                    body = self.verifies("okx", code)
                    self.assertEqual(body["network"]["venueId"], IDS["okx"][code])
            with self.subTest(answer=name, case="prepare"):
                self.fresh_host()
                body = self.prepare("bybit", "okx", network="BEP20")
                self.assertEqual(body.get("status"), "ready", body)
        self.assert_nothing_sent()

    def test_a_valid_multichain_answer_sends_once(self):
        sent = self.sends("bybit", "okx", network="BEP20")
        self.assertEqual(sent["result"]["status"], "sent")
        self.assertEqual(len(self.dispatches()), 1)
