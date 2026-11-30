"""Operator evidence bound to the connected key, imported by the operator, never shared by accounts.

The evidence files (WhiteBIT; Gate's key line) are format version 2: each account record carries a
`binding` with the non-secret key fingerprint the session computes from the credentials it actually
holds (`fundkit evidence fingerprint <venue>`), the roles it may serve and the account it describes
(Gate: the user ID its key check shows, verified). A file is used only after the operator imported
that exact file into the running session from a terminal (`fundkit evidence import <venue>`); a file
changed since, a legacy unbound file, another key (a rotated key or another account) or another
account ID holds. Everything goes through the public tools and the plan dispatch.

The second part is WhiteBIT's withdrawable USDT, read live by the session (typed reads of POST
/api/v4/main-account/balance and /withdrawable-balance) in the shapes WhiteBIT documents:
`availableBalanceStable` is a stable-coin equivalent, never taken as USDT, and is bounded in USDT
without a rate; nothing about the amount comes from the evidence file.

Set FUNDKIT_MATRIX_OUT=<file> to keep the per-scenario matrices as JSON.
"""

from __future__ import annotations

import hashlib
import json
import os
import socket
import subprocess
from pathlib import Path

from tests.native_support import BINANCE_BSC, BINANCE_TON, BINANCE_TON_MEMO, BINANCE_TRX
from tests.support import DOPPLER_CONFIG, FUNDKIT, NODE, synthetic
from tests.test_venues import AMOUNT, VenueTestCase
from tests.venue_fixtures import (
    VENUES,
    WHITEBIT_DOCUMENTED_WITHDRAWABLE,
    WHITEBIT_MAIN,
    WHITEBIT_WITHDRAWABLE,
    address,
    doppler_fingerprint,
    evidence_file,
    gate_evidence,
    key_fingerprint,
    legacy_evidence,
    memo,
    whitebit_account,
    whitebit_evidence,
    whitebit_main,
    whitebit_withdrawable,
    write_evidence,
)


def outcome(body: dict) -> str:
    """ready (native), conditional (ready on operator evidence), manual (hold with a manual route), held."""
    if body.get("status") == "ready":
        return "ready" if body["readiness"] == "native" else "conditional"
    if any(reason.get("manual") for reason in body.get("reasons", [])):
        return "manual"
    return "held"


class BindingTestCase(VenueTestCase):
    def new_key(self, exchange: str, tag: str) -> str:
        """Point the session's Doppler config at another API key of `exchange` (rotation or account B)."""
        value = synthetic(f"{exchange}-{tag}")
        self.doppler.config[f"{exchange.upper()}_APIKEY"] = value
        self.fresh_host()
        return value

    def reasons(self, body: dict) -> list[tuple[str, str | None]]:
        return [(reason["code"], reason.get("evidence")) for reason in body.get("reasons", [])]

    def address_calls(self) -> int:
        return len(self.whitebit_calls("fetchDepositAddress"))

    def confirm(self, host, plan_id: str) -> dict:
        self.drain_terminals()
        result, _, _ = host.tool_full("fundkit_transfer_confirm", {"planId": plan_id}, timeout=120)
        return result


class EvidenceImportDisplayTests(BindingTestCase):
    """S4: before the operator types the code, the import shows every material fact fundkit would take
    as true, and never a credential or an escape sequence."""

    def test_import_shows_the_material_facts_and_scrubs_secrets(self):
        entries = [
            {"network": "BEP20", "address": address("okx", "BEP20")},
            {"network": "TON", "address": address("okx", "TON"), "memo": "0048"},
        ]
        api_key = DOPPLER_CONFIG["WHITEBIT_APIKEY"]

        def change(record):
            record["key"]["addressAllowlist"] = {"enabled": True, "entries": entries}
            record["key"]["apiSecret"] = "do-not-print-this-secret-value"
            record["entity"]["source"] = api_key  # the API key pasted where a source belongs
            record["contracts"][0]["source"] = "explorer \u001b[31mred\u001b[0m \u202eevil"
            record["note"] = "free text fundkit does not read"

        self.set_evidence("whitebit", change, imported=False)
        text = self.import_evidence("whitebit")
        pin = self.evidence["whitebit"]["accounts"][0]["contracts"][0]
        for expected in (
            "entity: WhiteBIT.com, jurisdiction UA",
            "key: withdraw true",
            "withdrawal allowlist: on, 2 entries",
            f"BEP20 {address('okx', 'BEP20')}",
            f"TON {address('okx', 'TON')} memo 0048",
            f"{pin['network']} {pin['direction']}: {pin['contract']}, explorer https://",
            "contracts: 8 pin(s)",
            "not read by fundkit (values not shown): note",
            "accounts[0].key.apiSecret looks like a credential",
            "[redacted: this is the API key the session holds]",
        ):
            self.assertIn(expected, text)
        self.assertNotIn("do-not-print-this-secret-value", text)
        self.assertNotIn(api_key, text)
        self.assertNotIn("\u001b[31m", text)
        self.assertNotIn("\u202e", text)
        self.assertIn("Imported for this session", text)

    def test_gate_import_shows_the_key_right_and_account(self):
        self.set_evidence("gate", lambda d: d["key"].update(withdraw=False), imported=False)
        text = self.import_evidence("gate")
        self.assertIn("key: withdraw false (Gate API key management page", text)
        self.assertIn("account Gate, id 1667201533", text)


class EvidenceBindingTests(BindingTestCase):
    def test_fingerprint_command_names_the_connected_keys_without_their_values(self):
        for venue in ("whitebit", "gate"):
            with self.subTest(venue=venue):
                result = self.run_cli("evidence", "fingerprint", venue, timeout=30)
                self.assertEqual(result.returncode, 0, result.stderr)
                self.assertIn(doppler_fingerprint(venue), result.stdout)
                self.assertIn("doppler", result.stdout)
                key = DOPPLER_CONFIG[f"{venue.upper()}_APIKEY"]
                self.assertNotIn(key, result.stdout + result.stderr)
                self.assertNotIn(hashlib.sha256(key.encode()).hexdigest(), result.stdout)
        self.assert_nothing_sent()

    def test_whitebit_account_b_cannot_use_account_a_evidence(self):
        # Key A: the evidence is bound to it, so both public tools work.
        body, is_error = self.address("whitebit", "BEP20")
        self.assertFalse(is_error, body)
        self.assertEqual({item["boundTo"] for item in body["conditions"]}, {doppler_fingerprint("whitebit")})
        self.assertEqual(self.prepare("whitebit", "okx", network="BEP20")["status"], "ready")
        self.assertEqual(self.prepare("okx", "whitebit", network="BEP20")["status"], "ready")

        # Account B's key in the same session, the same file: nothing of A's evidence applies.
        key_b = self.new_key("whitebit", "account-b")
        fingerprint_b = key_fingerprint("whitebit", key_b)
        before = self.address_calls()
        body, is_error = self.address("whitebit", "BEP20")
        self.assertTrue(is_error, body)
        self.assertEqual(body["error"], "OPERATOR_EVIDENCE_BINDING_MISMATCH", body)
        self.assertIn(fingerprint_b, body["message"])
        self.assertIn(doppler_fingerprint("whitebit"), body["message"])
        self.assertIn("fundkit evidence import whitebit", body["message"])
        self.assertEqual(self.address_calls(), before, "no address read (it may create one) on a mismatch")
        source = self.prepare("whitebit", "okx", network="BEP20")
        self.assertEqual(source["status"], "hold", source)
        self.assertEqual(
            self.reasons(source), [("SOURCE_KEY_RIGHT_UNKNOWN", "OPERATOR_EVIDENCE_BINDING_MISMATCH")]
        )
        destination = self.prepare("okx", "whitebit", network="BEP20")
        self.assertEqual(destination["status"], "hold", destination)
        self.assertEqual(
            [reason["code"] for reason in destination["reasons"]], ["OPERATOR_EVIDENCE_BINDING_MISMATCH"]
        )
        self.assertEqual(self.address_calls(), before)
        for text in (json.dumps(body), json.dumps(source), json.dumps(destination)):
            self.assertNotIn(key_b, text)

        # The operator checks account B's facts and adds its own bound record, then imports the file.
        self.set_evidence(
            "whitebit",
            lambda d: d["accounts"].append(whitebit_account(fingerprint=fingerprint_b)),
            whole=True,
        )
        body, is_error = self.address("whitebit", "BEP20")
        self.assertFalse(is_error, body)
        self.assertEqual({item["boundTo"] for item in body["conditions"]}, {fingerprint_b})
        self.assertEqual(self.prepare("whitebit", "okx", network="BEP20")["status"], "ready")
        self.assert_nothing_sent()

    def test_gate_rotated_key_and_another_account(self):
        ready = self.prepare("gate", "binance", network="BEP20")
        self.assertEqual((ready["status"], ready["readiness"]), ("ready", "conditional"), ready)
        self.assertEqual(ready["conditions"][0]["boundTo"], doppler_fingerprint("gate"))
        self.assertEqual(ready["conditions"][0]["identity"], "verified")

        # Rotation: a new key of the same account (same Gate user ID) is not the bound key.
        rotated = self.new_key("gate", "rotated")
        held = self.prepare("gate", "binance", network="BEP20")
        self.assertEqual(
            self.reasons(held), [("SOURCE_KEY_RIGHT_UNKNOWN", "OPERATOR_EVIDENCE_BINDING_MISMATCH")]
        )
        self.assertIn(key_fingerprint("gate", rotated), held["reasons"][0]["detail"])
        self.set_evidence(
            "gate", lambda d: d["binding"].update(keyFingerprint=key_fingerprint("gate", rotated))
        )
        self.fresh_host()
        self.assertEqual(self.prepare("gate", "binance", network="BEP20")["status"], "ready")

        # Account B: its own key, bound by fingerprint, but the record names account A's user ID.
        key_b = self.new_key("gate", "account-b")
        self.set_account_uid_for_key("gate", key_b, "UID-GATE-B")
        self.set_evidence(
            "gate", lambda d: d["binding"].update(keyFingerprint=key_fingerprint("gate", key_b))
        )
        self.fresh_host()
        held = self.prepare("gate", "binance", network="BEP20")
        self.assertEqual(self.reasons(held), [("SOURCE_KEY_RIGHT_UNKNOWN", "OPERATOR_EVIDENCE_SCOPE")])
        self.assertNotIn("UID-GATE-B", json.dumps(held))
        self.set_evidence("gate", lambda d: d["binding"]["account"].update(id="UID-GATE-B"))
        self.fresh_host()
        self.assertEqual(self.prepare("gate", "binance", network="BEP20")["status"], "ready")
        self.assert_nothing_sent()

    def test_gate_record_must_name_the_verified_account(self):
        self.set_evidence("gate", lambda d: d["binding"]["account"].pop("id"))
        body = self.prepare("gate", "binance", network="BEP20")
        self.assertEqual(body["status"], "hold", body)
        self.assertEqual(self.reasons(body), [("SOURCE_KEY_RIGHT_UNKNOWN", "OPERATOR_EVIDENCE_INVALID")])
        self.assert_nothing_sent()

    def test_role_scope(self):
        self.set_evidence("whitebit", lambda d: d["binding"].update(roles=["deposit-only"]))
        body = self.prepare("whitebit", "okx", network="BEP20")
        self.assertEqual(self.reasons(body), [("SOURCE_KEY_RIGHT_UNKNOWN", "OPERATOR_EVIDENCE_SCOPE")])
        self.assertEqual(self.prepare("okx", "whitebit", network="BEP20")["status"], "ready")
        self.set_evidence("whitebit", lambda d: d["binding"].update(roles=["source"]))
        self.fresh_host()
        body, is_error = self.address("whitebit", "BEP20")
        self.assertEqual((is_error, body.get("error")), (True, "OPERATOR_EVIDENCE_SCOPE"), body)
        self.assert_nothing_sent()

    def test_unimported_or_changed_file_is_not_trusted(self):
        # The file changes after the import (by anyone): the session does not use it.
        self.set_evidence("whitebit", lambda d: d["entity"].update(source="edited"), imported=False)
        before = self.address_calls()
        body, is_error = self.address("whitebit", "BEP20")
        self.assertEqual((is_error, body.get("error")), (True, "OPERATOR_EVIDENCE_NOT_IMPORTED"), body)
        self.assertIn("fundkit evidence import whitebit", body["message"])
        self.assertEqual(self.address_calls(), before)
        held = self.prepare("whitebit", "okx", network="BEP20")
        self.assertEqual(self.reasons(held), [("SOURCE_KEY_RIGHT_UNKNOWN", "OPERATOR_EVIDENCE_NOT_IMPORTED")])
        self.set_evidence("gate", lambda d: d["key"].update(source="edited"), imported=False)
        held = self.prepare("gate", "binance", network="BEP20")
        self.assertEqual(self.reasons(held), [("SOURCE_KEY_RIGHT_UNKNOWN", "OPERATOR_EVIDENCE_NOT_IMPORTED")])
        # The operator imports the edited file: it is used.
        self.import_evidence("whitebit")
        self.import_evidence("gate")
        self.assertFalse(self.address("whitebit", "BEP20")[1])
        self.assertEqual(self.prepare("gate", "binance", network="BEP20")["status"], "ready")
        self.assert_nothing_sent()

    def test_legacy_unbound_file_holds_with_the_migration(self):
        write_evidence(self.home, "whitebit", legacy_evidence("whitebit"))
        text = self.import_evidence("whitebit", expect=False)
        self.assertIn("version 2", text)
        body, is_error = self.address("whitebit", "BEP20")
        self.assertEqual((is_error, body.get("error")), (True, "OPERATOR_EVIDENCE_UNBOUND"), body)
        for step in (
            "fundkit evidence fingerprint whitebit",
            "fundkit evidence import whitebit",
            "version 2",
        ):
            self.assertIn(step, body["message"])
        # Before credentials: the legacy file is refused locally.
        self.assertEqual(self.prepare("okx", "whitebit")["reasons"][0]["code"], "OPERATOR_EVIDENCE_UNBOUND")
        write_evidence(self.home, "gate", legacy_evidence("gate"))
        held = self.prepare("gate", "binance", network="BEP20")
        self.assertEqual(self.reasons(held), [("SOURCE_KEY_RIGHT_UNKNOWN", "OPERATOR_EVIDENCE_UNBOUND")])
        self.assert_nothing_sent()

    def test_only_the_operators_terminal_imports(self):
        tools = self.host_t3.request("tools/list", {})["result"]["tools"]
        self.assertFalse([tool["name"] for tool in tools if "evidence" in tool["name"]])
        self.set_evidence("whitebit", lambda d: d["entity"].update(source="edited"), imported=False)
        path = evidence_file(self.home, "whitebit")
        digest = hashlib.sha256(path.read_bytes()).hexdigest()

        # A wrong code imports nothing.
        text = self.import_evidence("whitebit", expect=False, answer="00000000")
        self.assertIn("nothing was imported", text)
        # No terminal (stdin, a pipe): refused.
        result = subprocess.run(
            [NODE, str(FUNDKIT), "evidence", "import", "whitebit"],
            env=self.env,
            input="whatever\n",
            capture_output=True,
            text=True,
            timeout=30,
            check=False,
            start_new_session=True,
        )
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("terminal", result.stderr)
        # A host broker (an attached control client) cannot import, even with the right digest.
        with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as sock:
            sock.connect(str(self.run_dir / "session.sock"))
            reader = sock.makefile("r")
            sock.sendall(b'{"t":"hello","id":1,"host":"agent"}\n')
            self.assertEqual(json.loads(reader.readline())["t"], "hello")
            message = {"t": "evidence-import", "id": 2, "venue": "whitebit", "digest": digest}
            sock.sendall((json.dumps(message) + "\n").encode())
            reply = json.loads(reader.readline())
            self.assertEqual((reply["t"], reply["code"]), ("error", "BAD_REQUEST"), reply)
        body, is_error = self.address("whitebit", "BEP20")
        self.assertEqual((is_error, body.get("error")), (True, "OPERATOR_EVIDENCE_NOT_IMPORTED"), body)
        self.assert_nothing_sent()


class BoundDispatchTests(BindingTestCase):
    """Before the withdrawal: the key and the evidence it is bound to are checked again."""

    def test_rotated_source_key_sends_nothing(self):
        self.host_t3.close()
        host = self.t3(decisions=["approve"] * 3)
        for source, destination in (("whitebit", "binance"), ("gate", "binance"), ("okx", "binance")):
            with self.subTest(route=(source, destination)):
                self.doppler.config.update(DOPPLER_CONFIG)
                body, _, _ = host.tool_full(
                    "fundkit_transfer_prepare",
                    {"from": source, "to": destination, "amount": AMOUNT, "network": "BEP20"},
                    timeout=120,
                )
                self.assertEqual(body.get("status"), "ready", body)
                self.doppler.config[f"{source.upper()}_APIKEY"] = synthetic(f"{source}-rotated")
                result = self.confirm(host, body["planId"])
                self.assertEqual(
                    (result["status"], result["reason"]), ("not-sent", "CREDENTIALS_CHANGED"), result
                )
                self.assertEqual(host.cards, [])
        self.assertEqual(self.dispatches(), [])

    def test_destination_evidence_rebound_or_unimported_sends_nothing(self):
        cases = {
            "rebound to another key": (
                "OPERATOR_EVIDENCE_BINDING_MISMATCH",
                lambda: self.set_evidence(
                    "whitebit",
                    lambda d: d["binding"].update(keyFingerprint=key_fingerprint("whitebit", "x" * 16)),
                ),
            ),
            "changed and not imported": (
                "OPERATOR_EVIDENCE_NOT_IMPORTED",
                lambda: self.set_evidence(
                    "whitebit", lambda d: d["entity"].update(source="edited"), imported=False
                ),
            ),
        }
        self.host_t3.close()
        host = self.t3(decisions=["approve"] * len(cases))
        for name, (reason, change) in cases.items():
            with self.subTest(case=name):
                self.reset()
                body, _, _ = host.tool_full(
                    "fundkit_transfer_prepare",
                    {"from": "okx", "to": "whitebit", "amount": AMOUNT, "network": "BEP20"},
                    timeout=120,
                )
                self.assertEqual(body.get("status"), "ready", body)
                change()
                result = self.confirm(host, body["planId"])
                self.assertEqual((result["status"], result["reason"]), ("not-sent", reason), result)
                self.assertEqual(host.cards, [])
        self.assertEqual(self.dispatches(), [])

    def test_bound_plans_send_once(self):
        routes = [("whitebit", "binance"), ("gate", "whitebit"), ("okx", "whitebit")]
        self.host_t3.close()
        host = self.t3(decisions=["approve"] * len(routes))
        for source, destination in routes:
            with self.subTest(route=(source, destination)):
                body, _, _ = host.tool_full(
                    "fundkit_transfer_prepare",
                    {"from": source, "to": destination, "amount": AMOUNT, "network": "BEP20"},
                    timeout=120,
                )
                self.assertEqual(body.get("status"), "ready", body)
                result = self.confirm(host, body["planId"])
                self.assertEqual(result["status"], "sent", result)
        self.assertEqual(len(self.dispatches()), len(routes))


class WhiteBitWithdrawableTests(BindingTestCase):
    """WhiteBIT as source: the withdrawable USDT read live in WhiteBIT's documented shapes."""

    def set_answers(self, *, withdrawable: dict | None = None, main: dict | None = None) -> None:
        def change(fixtures):
            if withdrawable is not None:
                fixtures[WHITEBIT_WITHDRAWABLE] = withdrawable
            if main is not None:
                fixtures[WHITEBIT_MAIN] = main

        self.set_venue("whitebit", change)
        self.fresh_host()

    def test_documented_example_plans_a_provable_amount_automatically(self):
        self.set_answers(withdrawable=dict(WHITEBIT_DOCUMENTED_WITHDRAWABLE), main=whitebit_main("300"))
        body = self.prepare("whitebit", "okx", network="BEP20")
        self.assertEqual(body["status"], "ready", body)
        self.assertEqual(outcome(body), "conditional")
        self.assertEqual(body["operatorInputs"]["perTransfer"], [])
        self.assertNotIn("withdrawable", {item["fact"] for item in body["conditions"]})
        self.assertTrue(body["plan"]["withdrawable"].startswith("206.550640348154 USDT proven withdrawable"))
        self.assert_nothing_sent()

    def test_free_usdt_is_bounded_by_assets_and_the_main_balance_less_pending(self):
        self.set_answers(withdrawable=whitebit_withdrawable(usdt="600"))
        body = self.prepare("whitebit", "okx", network="BEP20")
        self.assertEqual(body["plan"]["available"], "600 USDT in main")
        # assets.USDT may count the trade balance too: the main balance less its pending part bounds it.
        self.set_answers(withdrawable=whitebit_withdrawable(usdt="900"))
        body = self.prepare("whitebit", "okx", network="BEP20")
        self.assertEqual(body["plan"]["available"], "812.44 USDT in main")
        self.set_answers(main=whitebit_main("812.44", "12.44"))
        body = self.prepare("whitebit", "okx", network="BEP20")
        self.assertEqual(body["plan"]["available"], "800 USDT in main")
        self.set_answers(withdrawable=whitebit_withdrawable(usdt="0"))
        self.assertEqual(
            self.prepare("whitebit", "okx", network="BEP20")["reasons"][0]["code"], "INSUFFICIENT_BALANCE"
        )
        self.assert_nothing_sent()

    def test_documented_fields_are_required_as_documented(self):
        cases = {
            "no assets": lambda r: r.pop("assets"),
            "lockedBalanceStable missing": lambda r: r.pop("lockedBalanceStable"),
            "number instead of string": lambda r: r.update(totalBalanceStable=5000),
            "negative available": lambda r: r.update(availableBalanceStable="-1"),
            "assets.USDT a number": lambda r: r["assets"].update(USDT=500),
        }
        for name, change in cases.items():
            with self.subTest(case=name):
                answer = whitebit_withdrawable()
                change(answer)
                self.set_answers(withdrawable=answer)
                body = self.prepare("whitebit", "okx", network="BEP20")
                self.assertEqual(body["reasons"][0]["code"], "WITHDRAWABLE_UNREADABLE", body)
        self.assert_nothing_sent()


class ScenarioMatrixTests(BindingTestCase):
    """All 56 pairs through fundkit_transfer_prepare, once per evidence scenario."""

    def matrix(self) -> dict:
        self.fresh_host()
        rows = {}
        for source in VENUES:
            for destination in VENUES:
                if source != destination:
                    body = self.prepare(source, destination)
                    rows[f"{source}->{destination}"] = {
                        "outcome": outcome(body),
                        "perTransfer": len(body.get("operatorInputs", {}).get("perTransfer", [])),
                        "codes": sorted({reason["code"] for reason in body.get("reasons", [])})
                        if body.get("status") != "ready"
                        else [],
                    }
        return rows

    @staticmethod
    def counts(rows: dict) -> dict:
        result = {"ready": 0, "conditional": 0, "manual": 0, "held": 0}
        for row in rows.values():
            result[row["outcome"]] += 1
        return result

    def test_scenarios(self):
        whitebit_pairs = {f"{s}->{d}" for s in VENUES for d in VENUES if s != d and "whitebit" in (s, d)}
        gate_sources = {f"gate->{d}" for d in VENUES if d not in ("gate", "whitebit")}
        scenarios = {}

        evidence_file(self.home, "whitebit").unlink()
        evidence_file(self.home, "gate").unlink()
        scenarios["no evidence files"] = self.matrix()

        # Written again (another time stamp, so another file than the one imported in setUp).
        self.evidence = {"whitebit": whitebit_evidence(age=120), "gate": gate_evidence(age=120)}
        for venue, data in self.evidence.items():
            write_evidence(self.home, venue, data)
        scenarios["evidence written, not imported"] = self.matrix()

        self.import_evidence("whitebit")
        self.import_evidence("gate")
        scenarios["imported; WhiteBIT nothing held back"] = self.matrix()

        # WhiteBIT's documented example (deposits held back), on a main balance of 300 USDT.
        self.set_venue(
            "whitebit",
            lambda f: f.update(
                {
                    WHITEBIT_WITHDRAWABLE: dict(WHITEBIT_DOCUMENTED_WITHDRAWABLE),
                    WHITEBIT_MAIN: whitebit_main("300"),
                }
            ),
        )
        scenarios["imported; WhiteBIT's documented example (partially locked)"] = self.matrix()

        self.set_venue(
            "whitebit",
            lambda f: f.update(
                {
                    WHITEBIT_WITHDRAWABLE: {
                        **WHITEBIT_DOCUMENTED_WITHDRAWABLE,
                        "assets": {"ETH": "0.1", "USDT": "0"},
                    }
                }
            ),
        )
        scenarios["imported; WhiteBIT USDT fully held back"] = self.matrix()

        self.set_venue(
            "whitebit",
            lambda f: f.update(
                {WHITEBIT_WITHDRAWABLE: {"__error": {"code": "NETWORK_ERROR", "message": "down"}}}
            ),
        )
        scenarios["imported; WhiteBIT withdrawable read unavailable"] = self.matrix()
        self.set_venue("whitebit", lambda f: f.update({WHITEBIT_WITHDRAWABLE: whitebit_withdrawable()}))

        # WhiteBIT's account allowlist on (a one-time setting): every destination's addresses listed
        # once, or none of them.
        entries = [
            {
                "network": code,
                "address": address(venue, code),
                **({"memo": memo(venue, code)} if memo(venue, code) else {}),
            }
            for venue in VENUES
            if venue not in ("whitebit", "binance")
            for code in ("TRC20", "BEP20", "ERC20", "TON")
        ] + [
            {"network": "BEP20", "address": BINANCE_BSC},
            {"network": "ERC20", "address": BINANCE_BSC},
            {"network": "TRC20", "address": BINANCE_TRX},
            {"network": "TON", "address": BINANCE_TON, "memo": BINANCE_TON_MEMO},
        ]
        self.set_evidence(
            "whitebit", lambda d: d["key"].update(addressAllowlist={"enabled": True, "entries": entries})
        )
        scenarios["imported; WhiteBIT allowlist on, every destination listed"] = self.matrix()
        self.set_evidence(
            "whitebit", lambda d: d["key"].update(addressAllowlist={"enabled": True, "entries": []})
        )
        scenarios["imported; WhiteBIT allowlist on, nothing listed"] = self.matrix()
        self.set_evidence("whitebit", lambda d: d["key"].update(addressAllowlist={"enabled": False}))

        self.doppler.config["WHITEBIT_APIKEY"] = synthetic("whitebit-account-b")
        self.doppler.config["GATE_APIKEY"] = synthetic("gate-account-b")
        scenarios["account B keys with account A's evidence"] = self.matrix()

        expected = {
            "no evidence files": {"ready": 36, "conditional": 0, "manual": 0, "held": 20},
            "evidence written, not imported": {"ready": 36, "conditional": 0, "manual": 0, "held": 20},
            "imported; WhiteBIT nothing held back": {"ready": 36, "conditional": 20, "manual": 0, "held": 0},
            "imported; WhiteBIT's documented example (partially locked)": {
                "ready": 36,
                "conditional": 20,
                "manual": 0,
                "held": 0,
            },
            "imported; WhiteBIT USDT fully held back": {
                "ready": 36,
                "conditional": 13,
                "manual": 0,
                "held": 7,
            },
            "imported; WhiteBIT withdrawable read unavailable": {
                "ready": 36,
                "conditional": 13,
                "manual": 0,
                "held": 7,
            },
            "imported; WhiteBIT allowlist on, every destination listed": {
                "ready": 36,
                "conditional": 20,
                "manual": 0,
                "held": 0,
            },
            "imported; WhiteBIT allowlist on, nothing listed": {
                "ready": 36,
                "conditional": 13,
                "manual": 0,
                "held": 7,
            },
            "account B keys with account A's evidence": {
                "ready": 36,
                "conditional": 0,
                "manual": 0,
                "held": 20,
            },
        }
        for name, rows in scenarios.items():
            with self.subTest(scenario=name):
                self.assertEqual(len(rows), 56)
                self.assertEqual(self.counts(rows), expected[name], rows)
                affected = {key for key, row in rows.items() if row["outcome"] != "ready"}
                self.assertLessEqual(affected, whitebit_pairs | gate_sources)
        whitebit_sources = {f"whitebit->{d}" for d in VENUES if d != "whitebit"}
        for name, code in {
            "imported; WhiteBIT USDT fully held back": "INSUFFICIENT_BALANCE",
            "imported; WhiteBIT withdrawable read unavailable": "WITHDRAWABLE_UNREADABLE",
            "imported; WhiteBIT allowlist on, nothing listed": "RECIPIENT_NOT_ALLOWLISTED",
        }.items():
            held = {k for k, r in scenarios[name].items() if r["outcome"] == "held"}
            self.assertEqual(held, whitebit_sources, name)
            self.assertEqual({tuple(scenarios[name][k]["codes"]) for k in held}, {(code,)}, name)
        # No ready pair, in any scenario, rests on a per-transfer value typed by the operator.
        for name, rows in scenarios.items():
            self.assertEqual({r["perTransfer"] for r in rows.values()}, {0}, name)
        self.assert_nothing_sent()
        out = os.environ.get("FUNDKIT_MATRIX_OUT")
        if out:
            path = Path(out)
            current = json.loads(path.read_text()) if path.exists() else {}
            current["scenarios"] = {
                name: {"counts": self.counts(rows), "pairs": rows} for name, rows in scenarios.items()
            }
            path.write_text(json.dumps(current, indent=1))
