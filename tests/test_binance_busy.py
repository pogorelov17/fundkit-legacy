"""Round 15, finding 5: Binance's `busy` as its reference shows it.

Binance's "All Coins' Information" (GET /sapi/v1/capital/config/getall) documents `busy` only through
its response example, as a JSON boolean on every network row (`"busy": false`). So only `false` shows a
network that is not busy: `true` holds `DESTINATION_BUSY`, and a missing field or any other value (the
string "true" or "false", 0, 1, null, an object) shows nothing about it and holds
`DESTINATION_FIELD_UNREADABLE`, at the address read, at prepare and in both rechecks. Everything is
synthetic; nothing reaches a venue.
"""

from __future__ import annotations

from tests.test_contract_repair import RepairCase
from tests.test_native import binance_bsc_row

MALFORMED = {
    "missing": None,
    "string true": "true",
    "string false": "false",
    "zero": 0,
    "one": 1,
    "null": "null",
    "object": {},
}


def set_busy(fixtures: dict, name: str) -> None:
    row = binance_bsc_row(fixtures)
    if name == "missing":
        row.pop("busy", None)
    elif name == "null":
        row["busy"] = None
    else:
        row["busy"] = MALFORMED[name]


class BinanceBusySchemaTests(RepairCase):
    def test_only_false_shows_a_network_that_is_not_busy(self):
        for name in MALFORMED:
            with self.subTest(busy=name):
                self.reset()
                self.set_venue("binance", lambda f, n=name: set_busy(f, n))
                self.fresh_host()
                body, is_error = self.address("binance", "BEP20")
                self.assertTrue(is_error, body)
                self.assertEqual(body["error"], "DESTINATION_FIELD_UNREADABLE", body)
                self.assertIsNone(body["address"])
                plan = self.ask("okx", "binance", "25", network="BEP20")
                self.assertEqual(self.hold_codes(plan), ["DESTINATION_FIELD_UNREADABLE"], plan)
        self.reset()
        self.set_venue("binance", lambda f: binance_bsc_row(f).update(busy=False))
        self.fresh_host()
        body, is_error = self.address("binance", "BEP20")
        self.assertFalse(is_error, body)
        self.assertEqual(self.ask("okx", "binance", "25", network="BEP20").get("status"), "ready")
        self.assertEqual(self.dispatches(), [])

    def test_malformed_busy_around_the_card(self):
        self.boundary(
            "okx",
            "binance",
            lambda: self.set_venue("binance", lambda f: set_busy(f, "string false")),
            inner="DESTINATION_FIELD_UNREADABLE",
            reason="DESTINATION_RECHECK_FAILED",
            amount="25",
            network="BEP20",
        )

    def test_false_sends_once(self):
        self.sends("okx", "binance", "25", network="BEP20")
        self.assertEqual(len(self.dispatches()), 1)
