"""Round 22: OKX operator messages never reflect untrusted text.

Two diagnostics carried text from outside fundkit into a public result:

- the round-21 member validators of `asset/currencies?ccy=USDT` (`BAD_RESPONSE`) and the raw
  `asset/deposit-address?ccy=USDT` (`WRONG_COIN`) quoted a member's string `ccy`;
- a cold OKX profile whose ccxt market load fails turns the key check (`call_implicit_get
  privateGetAccountConfig`) into a ccxt-mcp `INTERNAL_ERROR` whose message is ccxt's own exception text,
  which can name the content of the member it failed on.

Each keeps its code and says which list or read, which member and which field or kind, in text fundkit
builds itself. A synthetic marker and the fixture recipient are planted in the untrusted text, and the
whole serialized public result must name neither. Held lookups show no address, no QR and no image;
held prepares have no plan and `dispatch: none`; nothing is ever written. Everything is synthetic.
"""

from __future__ import annotations

import copy
import json

from tests.native_support import params_key
from tests.test_okx_usdt_lists import OKX_CURRENCIES, place
from tests.test_unified_agreement import OKX_RAW, AgreementCase
from tests.test_venues import AMOUNT
from tests.venue_fixtures import okx_address_row, okx_currency_row, recipient_of

OKX_CONFIG = params_key("call_implicit_get", "privateGetAccountConfig")
MARKER = "FUNDKIT-SYNTHETIC-MARKER-22"
RECIPIENT = recipient_of("okx", "BEP20")[0]
# Untrusted text that names the marker and the recipient, with characters a careless quote would keep.
PLANTED = f'{MARKER} "{RECIPIENT}"\n'
# ccxt's own exception text on a cold profile (pinned 4.5.85 throws this kind of TypeError in its parser).
CCXT_TEXT = f"Cannot use 'in' operator to search for 'ccy' in {PLANTED}"


def planted_members(row: dict) -> dict:
    """Members whose only untrusted content is the planted text, in each place a member can carry it."""
    return {
        "ccy names the marker": {**row, "ccy": PLANTED},
        "ccy is the recipient": {**row, "ccy": RECIPIENT},
        "ccy is USDT and the marker": {**row, "ccy": f"USDT {MARKER}"},
        "member is the marker": PLANTED,
        "ccy is a list of the marker": {**row, "ccy": [PLANTED]},
        "ccy is an object of the marker": {**row, "ccy": {MARKER: RECIPIENT}},
    }


class SafeTextCase(AgreementCase):
    def assert_untainted(self, result: dict) -> None:
        """No text of the whole serialized public result names the marker, the recipient or ccxt's text."""
        text = json.dumps(result)
        for planted in (MARKER, RECIPIENT, "Cannot use", "operator to search"):
            self.assertNotIn(planted, text, result)

    def lookup(self) -> tuple[dict, bool, dict]:
        self.drain_terminals()
        return self.host_t3.tool_full(
            "fundkit_deposit_address", {"exchange": "okx", "network": "BEP20"}, timeout=120
        )

    def prepare_full(self, source: str = "bybit", destination: str = "okx") -> tuple[dict, bool, dict]:
        self.drain_terminals()
        return self.host_t3.tool_full(
            "fundkit_transfer_prepare",
            {"from": source, "to": destination, "amount": AMOUNT, "network": "BEP20"},
            timeout=120,
        )

    def held_lookup(self, error: str, *fragments: str) -> dict:
        """Text only: an error with no address, no QR and no image, naming none of the planted text."""
        body, is_error, result = self.lookup()
        self.assertTrue(is_error, body)
        self.assertEqual(body["error"], error, body)
        for fragment in fragments:
            self.assertIn(fragment, body["message"], body)
        self.assertIsNone(body.get("address"), body)
        self.assertIsNone(body.get("qr"), body)
        self.assertEqual([item["type"] for item in result["content"]], ["text"], result)
        self.assert_untainted(result)
        return body

    def held_prepare(self, result: tuple[dict, bool, dict]) -> dict:
        body, _, whole = result
        self.assertEqual((body.get("status"), body.get("dispatch")), ("hold", "none"), body)
        self.assertNotIn("planId", body, body)
        self.assertNotIn("plan", body, body)
        self.assert_untainted(whole)
        return body

    def plan_files(self) -> list:
        plans = self.home / ".local/state/fundkit/plans"
        return sorted(plans.iterdir()) if plans.exists() else []

    def valid_lookup(self) -> dict:
        body, is_error, result = self.lookup()
        self.assertFalse(is_error, body)
        self.assertEqual((body["status"], body["address"]), ("verified", RECIPIENT), body)
        self.assertTrue(body["qr"]["verified"], body)
        self.assertEqual([item["type"] for item in result["content"]], ["text", "image"], result)
        return body


# ------------------------------------------------------------------------------------- warm validators
class WarmValidatorTextTests(SafeTextCase):
    def test_a_currency_member_holds_without_reflecting_its_content(self):
        for name, member in planted_members(okx_currency_row("BEP20")).items():
            for where, index in (("first", 1), ("last", 5)):
                with self.subTest(member=name, where=where):
                    self.reset()

                    def change(f, member=member, where=where):
                        f[OKX_CURRENCIES]["data"] = place(f[OKX_CURRENCIES]["data"], member, where)

                    self.set_venue("okx", change)
                    self.fresh_host()
                    field = ["ccy"] if "ccy" in name else []
                    body = self.held_lookup(
                        "BAD_RESPONSE", "OKX currency list", f"member {index} of 5", *field
                    )
                    held = self.held_prepare(self.prepare_full())
                    self.assertEqual(self.hold_codes(held), ["BAD_RESPONSE"], held)
                    self.assertEqual(held["reasons"][0]["detail"], body["message"], held)
        self.assertEqual(self.plan_files(), [])
        self.assert_nothing_sent()

    def test_a_raw_address_member_holds_without_reflecting_its_content(self):
        """The gated read stays valid; only the independent raw read carries the planted member."""
        for name, member in planted_members(okx_address_row("BEP20")).items():
            for where, index in (("first", 1), ("last", 6)):
                with self.subTest(member=name, where=where):
                    self.reset()

                    def change(f, member=member, where=where):
                        f[OKX_RAW]["data"] = place(f[OKX_RAW]["data"], member, where)

                    self.set_venue("okx", change)
                    self.fresh_host()
                    field = ["ccy"] if "ccy" in name else []
                    body = self.held_lookup("WRONG_COIN", "OKX address row", f"member {index} of 6", *field)
                    held = self.held_prepare(self.prepare_full())
                    self.assertEqual(self.hold_codes(held), ["WRONG_COIN"], held)
                    self.assertEqual(held["reasons"][0]["detail"], body["message"], held)
        self.assertEqual(self.plan_files(), [])
        self.assert_nothing_sent()

    def test_the_messages_name_the_list_the_member_and_the_field_kind(self):
        row = okx_currency_row("BEP20")
        cases = (
            ({**row, "ccy": PLANTED}, "member 1 of 5 has a ccy string that is not exactly USDT"),
            (PLANTED, "member 1 of 5 is a string, not an object"),
            ({**row, "ccy": [PLANTED]}, "member 1 of 5 has ccy a list, not a string"),
            ({key: value for key, value in row.items() if key != "ccy"}, "member 1 of 5 has no ccy"),
        )
        for member, detail in cases:
            with self.subTest(detail=detail):
                self.reset()
                self.set_venue(
                    "okx", lambda f, m=member: f[OKX_CURRENCIES]["data"].insert(0, copy.deepcopy(m))
                )
                self.fresh_host()
                body = self.held_lookup("BAD_RESPONSE")
                self.assertEqual(body["message"], f"the OKX currency list is not all USDT rows: {detail}")
        self.assert_nothing_sent()


# ----------------------------------------------------------------------------- cold account config
class ColdAccountConfigCase(SafeTextCase):
    def cold(self) -> None:
        """ccxt-mcp's own envelope for a non-ccxt exception (errors.js toErrorEnvelope) at the key check."""
        self.set_venue(
            "okx",
            lambda f: f.__setitem__(
                OKX_CONFIG,
                {
                    "__error": {
                        "code": "INTERNAL_ERROR",
                        "type": "TypeError",
                        "message": CCXT_TEXT,
                        "hint": f"this is a ccxt-mcp bug or environment problem {MARKER}",
                        "exchange": "okx",
                    }
                },
            ),
        )

    def assert_safe_text(self, message: str) -> None:
        self.assertIn("OKX account config read (privateGetAccountConfig)", message)
        self.assertIn("INTERNAL_ERROR", message)


class ColdLookupTests(ColdAccountConfigCase):
    def test_a_cold_lookup_is_text_only_with_local_text_and_recovers(self):
        self.cold()
        self.fresh_host()
        first = self.held_lookup("INTERNAL_ERROR")
        self.assert_safe_text(first["message"])
        self.assertFalse(first["hold"], first)
        # The same host again, still cold: the same local text.
        again = self.held_lookup("INTERNAL_ERROR")
        self.assertEqual(again["message"], first["message"])
        # Valid data restored, the same host: the key check is read again and the address verifies.
        self.reset()
        self.valid_lookup()
        # A fresh host verifies too.
        self.fresh_host()
        self.valid_lookup()
        self.assertEqual(self.plan_files(), [])
        self.assert_nothing_sent()


class ColdPrepareTests(ColdAccountConfigCase):
    def test_a_cold_destination_prepare_holds_with_local_text_and_recovers(self):
        self.cold()
        self.fresh_host()
        first = self.held_prepare(self.prepare_full())
        self.assertEqual(first["error"], "INTERNAL_ERROR", first)
        self.assert_safe_text(first["message"])
        again = self.held_prepare(self.prepare_full())
        self.assertEqual(again["message"], first["message"])
        self.assertEqual(self.plan_files(), [])
        self.reset()
        body, _, _ = self.prepare_full()
        self.assertEqual(body.get("status"), "ready", body)
        self.fresh_host()
        body, _, _ = self.prepare_full()
        self.assertEqual(body.get("status"), "ready", body)
        self.assert_nothing_sent()

    def test_a_cold_source_prepare_holds_with_local_text(self):
        self.cold()
        self.fresh_host()
        for _ in range(2):
            body = self.held_prepare(self.prepare_full("okx", "mexc"))
            self.assertEqual(body["error"], "INTERNAL_ERROR", body)
            self.assert_safe_text(body["message"])
        self.assertEqual(self.plan_files(), [])
        self.reset()
        body, _, _ = self.prepare_full("okx", "mexc")
        self.assertEqual(body.get("status"), "ready", body)
        self.assert_nothing_sent()
