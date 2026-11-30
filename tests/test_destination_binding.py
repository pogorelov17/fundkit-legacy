"""Round 16, item 2: every destination profile a plan's recheck opens runs with the key the plan was
prepared with.

The session binds a plan to the fingerprints of the keys its two profiles read with. The source's
single-use profile was checked against its fingerprint when it started; the destination recheck opened
its profile with `viaPlan` and reused or started one with whatever key the session held then. After the
destination profile exited (a reconnection) and its key was rotated in Doppler, the recheck read the
destination with the new key, and the plan went out when the address it showed was unchanged. Now a
destination profile opened for a plan is refused (CREDENTIALS_CHANGED) unless it runs with the registered
destination fingerprint, checked before any venue read and before the card, also while the card is open.

Everything is synthetic (the fake ccxt-mcp, a mock Doppler and a simulated T3 host); nothing reaches a
venue.
"""

from __future__ import annotations

import os
import signal
import time

from tests.support import DOPPLER_CONFIG, sha256, synthetic, wait_for
from tests.test_contract_repair import RepairCase

DESTINATION = "binance"
DESTINATION_ALIAS = "binance-dst"
KEY = "BINANCE_APIKEY"


class DestinationKeyBindingTests(RepairCase):
    def setUp(self) -> None:
        super().setUp()
        self.doppler.config.update(DOPPLER_CONFIG)
        self.fresh_host()

    def reconnect(self) -> None:
        """The destination profile exits, so the next recheck starts a fresh one."""
        pid = self.starts()[DESTINATION_ALIAS]["pid"]
        os.kill(pid, signal.SIGTERM)
        wait_for(lambda: not self.alive(pid), what="the destination profile to exit")
        time.sleep(0.5)

    def rotate(self) -> str:
        value = synthetic("binance-rotated")
        self.doppler.config[KEY] = value
        return value

    def started_with(self, value: str) -> list[dict]:
        return [
            event
            for event in self.events("start")
            if event["alias"].startswith("binance") and event["envHashes"].get(KEY) == sha256(value)
        ]

    def test_a_rotated_destination_key_on_a_fresh_profile_sends_nothing(self):
        rotated: dict = {}

        def change() -> None:
            self.reconnect()
            rotated["value"] = self.rotate()

        self.boundary(
            "okx",
            DESTINATION,
            change,
            inner="CREDENTIALS_CHANGED",
            reason="DESTINATION_RECHECK_FAILED",
            setup=lambda: self.doppler.config.update(DOPPLER_CONFIG),
            network="BEP20",
        )
        # Refused before the profile started: no read was made with the rotated key.
        self.assertEqual(self.started_with(rotated["value"]), [])
        self.assertEqual(self.dispatches(), [])

    def test_a_reconnection_with_the_same_key_still_sends(self):
        for when in ("before the card", "after the approval"):
            with self.subTest(when=when):
                self.reset()
                self.doppler.config.update(DOPPLER_CONFIG)
                self.fresh_host()
                before = len(self.dispatches())

                def while_open(_params):
                    self.reconnect()
                    return "approve"

                host = self.card_host([while_open] if when == "after the approval" else ["approve"])
                body = self.prepare_on(host, "okx", DESTINATION, network="BEP20")
                starts = len(self.events("start"))
                if when == "before the card":
                    self.reconnect()
                result = self.confirm(host, body["planId"])
                self.assertEqual(result["status"], "sent", result)
                self.assertEqual(len(host.cards), 1)
                self.assertEqual(len(self.dispatches()), before + 1)
                # A fresh destination profile really started for the recheck.
                fresh = [e for e in self.events("start")[starts:] if e["alias"] == DESTINATION_ALIAS]
                self.assertEqual(len(fresh), 1, fresh)

    def test_an_unchanged_destination_profile_sends(self):
        sent = self.sends("okx", DESTINATION, network="BEP20")
        self.assertEqual(sent["result"]["status"], "sent")
        self.assertEqual(len(self.dispatches()), 1)

    def test_a_rotated_source_key_still_sends_nothing(self):
        # The source invariant: the plan's single-use source profile never starts with another key.
        host = self.card_host(["approve"])
        body = self.prepare_on(host, "okx", DESTINATION, network="BEP20")
        self.doppler.config["OKX_APIKEY"] = synthetic("okx-rotated")
        result = self.confirm(host, body["planId"])
        self.assertEqual((result["status"], result["reason"]), ("not-sent", "CREDENTIALS_CHANGED"), result)
        self.assertEqual(host.cards, [])
        self.assertEqual(self.dispatches(), [])
