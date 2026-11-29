"""Round 15, finding 3: Gate's gated address read (ccxt fetchDepositAddress) is a cross-check that
always holds when it fails, with one narrow exception.

ccxt 4.5.85 parses every entry of Gate's `multichain_addresses` with checkAddress, so a single entry
Gate marks `obtain_failed` 1 (an address not obtained, usually empty) makes the parse fail for every
chain, with ccxt's InvalidAddress, which the pinned ccxt-mcp 0.1.3 answers as
`{"code": "EXCHANGE_ERROR", "type": "InvalidAddress", "message": "gate address is invalid or has less
than 1 characters: \"<address>\""}`, or "gate address is undefined" for a missing, null or empty
address (ccxt reads it with safeString). Only that answer, naming exactly the first entry ccxt rejects,
where that entry is another row marked explicitly `obtain_failed` 1 (or "1"), lets the raw row stand
alone. A timeout, an unavailable venue, an authentication failure, any other error, another message, or
a rejected entry whose marker is missing or anything but 1 holds with the read's own code.

tests/test_real_ccxt_mcp.py (RealVenueTests) runs the same exception through the pinned parser.
Everything here is synthetic; nothing reaches a venue.
"""

from __future__ import annotations

import json
import subprocess

from tests.native_support import params_key
from tests.support import NODE, ROOT
from tests.test_venues import VenueTestCase
from tests.venue_fixtures import CODES, address, gate_address_row, gate_set_addresses


def pinned(address_text: str | None) -> dict:
    """ccxt-mcp 0.1.3's answer to ccxt 4.5.85's InvalidAddress for that entry's address: ccxt reads it
    with safeString, so a missing, null or empty address is "undefined" (checked on the pinned ccxt)."""
    message = (
        "gate address is undefined"
        if address_text in (None, "")
        else f'gate address is invalid or has less than 1 characters: "{address_text}"'
    )
    return {"code": "EXCHANGE_ERROR", "type": "InvalidAddress", "message": message}


def gated_error(fixtures: dict, error: dict) -> None:
    for code in CODES:
        fixtures[params_key("call_read_method", "fetchDepositAddress", {"network": code})] = {
            "__error": error
        }


def failed_row(**fields) -> dict:
    """Another chain's entry Gate could not obtain."""
    return {**gate_address_row("TRC20"), "address": "", "obtain_failed": 1, **fields}


class GateCrossCheckTests(VenueTestCase):
    def use(self, rows: list[dict], error: dict) -> None:
        def change(f):
            gate_set_addresses(f, rows)
            gated_error(f, error)

        self.reset()
        self.set_venue("gate", change)
        self.fresh_host()

    def all_rows(self, *extra) -> list[dict]:
        return [gate_address_row(code) for code in CODES] + list(extra)

    def test_pinned_rejection_of_another_failed_row_leaves_the_raw_row(self):
        for marker in (1, "1"):
            with self.subTest(obtain_failed=marker):
                self.use(self.all_rows(failed_row(obtain_failed=marker)), pinned(""))
                body, is_error = self.address("gate", "BEP20")
                self.assertFalse(is_error, body)
                self.assertEqual(body["address"], address("gate", "BEP20"))
                self.assertNotIn("fetchDepositAddress", body["source"]["reads"])
                prepared = self.prepare("okx", "gate", network="BEP20")
                self.assertEqual(prepared.get("status"), "ready", prepared)
        self.assert_nothing_sent()

    def test_every_other_failure_holds(self):
        rows = self.all_rows(failed_row())
        cases = {
            "timeout": (
                rows,
                {"code": "TIMEOUT", "type": "RequestTimeout", "message": "gate GET timed out"},
                "TIMEOUT",
            ),
            "unavailable": (
                rows,
                {"code": "EXCHANGE_UNAVAILABLE", "type": "NetworkError", "message": "gate ECONNRESET"},
                "EXCHANGE_UNAVAILABLE",
            ),
            "auth": (
                rows,
                {"code": "AUTH_FAILED", "type": "AuthenticationError", "message": "x"},
                "AUTH_FAILED",
            ),
            "other exchange error": (rows, {"code": "EXCHANGE_ERROR", "message": "boom"}, "EXCHANGE_ERROR"),
            "internal error": (
                rows,
                {"code": "INTERNAL_ERROR", "type": "TypeError", "message": "x"},
                "INTERNAL_ERROR",
            ),
            "round-14 wording": (
                rows,
                {"code": "INVALID_ADDRESS", "message": "gate address is invalid"},
                "INVALID_ADDRESS",
            ),
            "InvalidAddress without a type": (
                rows,
                {"code": "EXCHANGE_ERROR", "message": pinned("")["message"]},
                "EXCHANGE_ERROR",
            ),
            "another address in the message": (rows, pinned("0xdeadbeef 1"), "EXCHANGE_ERROR"),
            "a prefix of the message": (
                rows,
                {**pinned(""), "message": pinned("")["message"] + " and more"},
                "EXCHANGE_ERROR",
            ),
            "no failed row": (self.all_rows(), pinned(""), "EXCHANGE_ERROR"),
            "failed row marker 2": (self.all_rows(failed_row(obtain_failed=2)), pinned(""), "EXCHANGE_ERROR"),
            "failed row marker missing": (
                self.all_rows({k: v for k, v in failed_row().items() if k != "obtain_failed"}),
                pinned(""),
                "EXCHANGE_ERROR",
            ),
            "failed row marker null": (
                self.all_rows(failed_row(obtain_failed=None)),
                pinned(""),
                "EXCHANGE_ERROR",
            ),
            "failed row marker true": (
                self.all_rows(failed_row(obtain_failed=True)),
                pinned(""),
                "EXCHANGE_ERROR",
            ),
            "failed row marker '01'": (
                self.all_rows(failed_row(obtain_failed="01")),
                pinned(""),
                "EXCHANGE_ERROR",
            ),
            # ccxt rejects the first invalid entry in list order: an unmarked one before the failed one.
            "an unmarked invalid entry first": (
                [gate_address_row("TRC20", address="", obtain_failed=0)]
                + [gate_address_row(code) for code in CODES if code != "TRC20"]
                + [failed_row()],
                pinned(""),
                "EXCHANGE_ERROR",
            ),
        }
        for name, (case_rows, error, code) in cases.items():
            with self.subTest(case=name):
                self.use(case_rows, error)
                body, is_error = self.address("gate", "BEP20")
                self.assertTrue(is_error, body)
                self.assertEqual(body["error"], code, body)
                self.assertIsNone(body["address"])
                prepared = self.prepare("okx", "gate", network="BEP20")
                self.assertEqual(prepared.get("status"), "hold", prepared)
        self.assert_nothing_sent()


class GateRejectionRecognizerTests(VenueTestCase):
    """The recognizer itself, with errors as the broker's reader raises them (PROFILE_ERROR: no answer)."""

    def recognized(self, error: dict, rows: list, entry_index: int) -> bool:
        script = (
            "import { gateFailedRowRejection } from './lib/venues/gate.mjs';"
            "const [error, rows, index] = JSON.parse(process.argv[1]);"
            "const raised = Object.assign(new Error('x'), error);"
            "console.log(JSON.stringify(gateFailedRowRejection(raised, rows, rows[index])));"
        )
        run = subprocess.run(
            [NODE, "--input-type=module", "-e", script, json.dumps([error, rows, entry_index])],
            cwd=ROOT,
            capture_output=True,
            text=True,
            check=True,
        )
        return json.loads(run.stdout)

    def test_only_the_pinned_rejection_of_a_marked_row(self):
        rows = [gate_address_row(code) for code in CODES] + [failed_row()]
        venue = {"type": "InvalidAddress", "venueMessage": pinned("")["message"]}
        self.assertTrue(self.recognized({"code": "EXCHANGE_ERROR", **venue}, rows, 1))
        for code in ("PROFILE_ERROR", "TIMEOUT", "EXCHANGE_UNAVAILABLE", "AUTH_FAILED", "READ_FAILED"):
            with self.subTest(code=code):
                self.assertFalse(self.recognized({"code": code, **venue}, rows, 1))
        # The rejected entry is the chosen one (an eligible row ccxt would also reject): never.
        chosen = [gate_address_row("BEP20", address="", obtain_failed=1)]
        self.assertFalse(self.recognized({"code": "EXCHANGE_ERROR", **venue}, chosen, 0))
        # An entry that is not an object, or an address that is not a string, is not recognized.
        self.assertFalse(self.recognized({"code": "EXCHANGE_ERROR", **venue}, [*rows, "x"], 1))
        odd = [*rows[:-1], failed_row(address=5)]
        self.assertFalse(self.recognized({"code": "EXCHANGE_ERROR", **venue}, odd, 1))
        # A missing address is "undefined" too; a visible bad address carries ccxt's other message.
        gone = [*rows[:-1], {k: v for k, v in failed_row().items() if k != "address"}]
        self.assertTrue(self.recognized({"code": "EXCHANGE_ERROR", **venue}, gone, 1))
        spaced = [*rows[:-1], failed_row(address="x y")]
        self.assertFalse(self.recognized({"code": "EXCHANGE_ERROR", **venue}, spaced, 1))
        message = 'gate address is invalid or has less than 1 characters: "x y"'
        visible = {"code": "EXCHANGE_ERROR", "type": "InvalidAddress", "venueMessage": message}
        self.assertTrue(self.recognized(visible, spaced, 1))
