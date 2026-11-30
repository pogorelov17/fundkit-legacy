"""The pinned ccxt-mcp 0.1.3 behind the session, with no network.

Run inside a network namespace with loopback up, pointing at an installed pinned server:

    FUNDKIT_REAL_CCXT_MCP=<APP_DIR>/node_modules/ccxt-mcp/js/server.js unshare -rn \\
      sh -c 'ip link set lo up && python3 -I -m unittest discover -s tests -t . -p test_real_ccxt_mcp.py'

tests/real_ccxt_recorder.mjs replaces ccxt's transport with a recorder, so nothing is sent.
"""

from __future__ import annotations

import copy
import hashlib
import itertools
import json
import os
import subprocess
import threading
import unittest
import urllib.parse
from decimal import Decimal
from pathlib import Path

from tests import real_venue_answers
from tests.native_support import T3Host, choose, resume, submit_card, t3_secret_file
from tests.support import (
    DOPPLER_CONFIG,
    EXCHANGES,
    NODE,
    PASSPHRASES,
    ROOT,
    TOKEN,
    SessionTestCase,
    doppler_names,
    key_check,
    sha256,
    wait_for,
    withdraw_args,
)
from tests.test_manual import MANUAL
from tests.test_native import NOTICE
from tests.venue_fixtures import (
    CONTRACTS,
    IDS,
    gate_evidence,
    gate_filler_rows,
    whitebit_asset,
    whitebit_evidence,
    whitebit_fee_row,
    write_evidence,
)
from tests.venue_fixtures import address as venue_address
from tests.venue_fixtures import memo as venue_memo

REAL_SERVER = os.environ.get("FUNDKIT_REAL_CCXT_MCP")
RECORDER = ROOT / "tests" / "real_ccxt_recorder.mjs"
UIDS = {"okx": "UID-REAL-OKX", "bybit": "UID-REAL-BYBIT"}
# The real T3 thread: 10 USDT from Bybit (fee 0.15 on top) to Binance on BSC.
TEN_TO_BINANCE = {"from": "bybit", "to": "binance", "amount": "10", "network": "BSC"}
_EVM = "0x1B6C0D8D0Af0A3a0B6f6E4e5BC6A7F2d3c4E5F60"
_TRON = "TJRabPrwbZy45sbavfcjinPJC18kjpRTv8"
_TON = "UQBBzOKPcIAx1O8WAbNSNcekQmrPN9sicdjiPXPhpeHqnNoN"
# Binance's documented raw address rows on four chains (synthetic explorer pages; only
# `https://bscscan.com/token/` appears in Binance's docs example).
# code: (Binance id, Bybit id, contract, contractAddressUrl, list `coin`, address, memo, explorer url)
BINANCE_SPACE_CHAINS = {
    "TRC20": (
        "TRX",
        "TRX",
        "TR7NHqjeKQxGTCi8q8ZY4pL8otSzgjLj6t",
        "https://tronscan.org/#/token20/",
        "TRX",
        _TRON,
        "",
        f"https://tronscan.org/#/address/{_TRON}",
    ),
    "BEP20": (
        "BSC",
        "BSC",
        "0x55d398326f99059ff775485246999027b3197955",
        "https://bscscan.com/token/",
        "ETH",
        _EVM,
        "",
        f"https://bscscan.com/address/{_EVM}",
    ),
    "ERC20": (
        "ETH",
        "ETH",
        "0xdac17f958d2ee523a2206206994597c13d831ec7",
        "https://etherscan.io/token/",
        "ETH",
        _EVM,
        "",
        f"https://etherscan.io/address/{_EVM}",
    ),
    "TON": (
        "TON",
        "TON",
        "EQCxE6mUtQJKFnGfaROTKOt1lZbDiiX1kCixRv7Nw2Id_sDs",
        "https://tonviewer.com/",
        "TONMAIN",
        _TON,
        "000123",
        f"https://tonviewer.com/{_TON}",
    ),
}
# The recorder's Bybit coin list (tests/real_ccxt_recorder.mjs), for tests that override one field.
BYBIT_COIN_INFO = {
    "retCode": 0,
    "retMsg": "OK",
    "result": {
        "rows": [
            {
                "name": "USDT",
                "coin": "USDT",
                "remainAmount": "1000000",
                "chains": [
                    {
                        "chainType": "BSC (BEP20)",
                        "confirmation": "15",
                        "withdrawFee": "0.15",
                        "depositMin": "1",
                        "withdrawMin": "10",
                        "chain": "BSC",
                        "chainDeposit": "1",
                        "chainWithdraw": "1",
                        "minAccuracy": "4",
                        "withdrawPercentageFee": "0",
                        "contractAddress": "0x55d398326f99059ff775485246999027b3197955",
                        "withdrawMax": "-1",
                    }
                ],
            }
        ]
    },
}


def recorder_pids() -> list[int]:
    pids = []
    for entry in Path("/proc").iterdir():
        if not entry.name.isdigit():
            continue
        try:
            argv = (entry / "cmdline").read_bytes().split(b"\0")
        except OSError:
            continue
        if str(RECORDER).encode() in argv:
            pids.append(int(entry.name))
    return pids


def read_environ(pid: int) -> dict[str, str]:
    raw = Path(f"/proc/{pid}/environ").read_bytes().split(b"\0")
    return dict(item.decode().split("=", 1) for item in raw if b"=" in item)


@unittest.skipUnless(REAL_SERVER, "set FUNDKIT_REAL_CCXT_MCP=<APP_DIR>/node_modules/ccxt-mcp/js/server.js")
class RealCcxtMcpTests(SessionTestCase):
    def setUp(self):
        super().setUp()
        app = Path(REAL_SERVER).parents[3]
        paths = {
            "ccxtEntry": str(app / "node_modules" / "ccxt" / "js" / "ccxt.js"),
            "serverEntry": REAL_SERVER,
        }
        (self.home / "real-ccxt-paths.json").write_text(json.dumps(paths))
        self.env["FUNDKIT_CCXT_MCP"] = str(RECORDER)
        self.env["XDG_CACHE_HOME"] = str(self.home / ".cache")

    def wire(self) -> list[dict]:
        path = self.home / "wire.jsonl"
        if not path.exists():
            return []
        with path.open() as stream:
            return [json.loads(line) for line in stream]

    def assert_each_process_has_only_its_own_credentials(self):
        pids = recorder_pids()
        self.assertEqual(len(pids), 2)
        for pid in pids:
            environ = read_environ(pid)
            exchange = "OKX" if "OKX_APIKEY" in environ else "BYBIT"
            expected = {"PATH", "HOME", "LANG", "XDG_CACHE_HOME", "CCXT_MCP_CONFIG"}
            expected |= {f"{exchange}_APIKEY", f"{exchange}_SECRET"}
            if exchange == "OKX":
                expected.add("OKX_PASSWORD")
            self.assertEqual(set(environ), expected)
            self.assertNotIn(TOKEN, "".join(environ.values()))
            self.assertNotIn("HOST-ENV-OKX", "".join(environ.values()))
            self.assertEqual(environ[f"{exchange}_APIKEY"], DOPPLER_CONFIG[f"{exchange}_APIKEY"])
            if exchange == "OKX":
                self.assertEqual(environ["OKX_PASSWORD"], PASSPHRASES["okx"])

    def assert_step_zero(self, host):
        arguments = {"alias": "okx-src", "tool": "get_safety_status", "arguments": {}}
        status, is_error = host.tool("fundkit_read", arguments)
        self.assertFalse(is_error, status)
        status = status["data"]
        self.assertEqual((status["version"], status["ccxtVersion"]), ("0.1.3", "4.5.84"))
        self.assertEqual(status["configProblems"], [])
        self.assertTrue(status["elicitationSupported"])
        self.assertTrue(status["configPath"].endswith("/profiles/okx-src/config.json"))
        arguments = {"alias": "bybit-dst", "tool": "list_accounts", "arguments": {}}
        accounts, is_error = host.tool("fundkit_read", arguments)
        self.assertFalse(is_error, accounts)

    def assert_key_checks_sign_with_own_keys_and_keep_no_uid(self, host):
        host.tool("fundkit_read", key_check("bybit", "bybit-dst"), timeout=120)
        host.tool("fundkit_read", key_check("okx", "okx-src"), timeout=120)
        signed = [request for request in self.wire() if request["signed"]]
        keys = {"bybit": sha256(DOPPLER_CONFIG["BYBIT_APIKEY"]), "okx": sha256(DOPPLER_CONFIG["OKX_APIKEY"])}
        self.assertEqual({request["id"] for request in signed}, {"bybit", "okx"}, signed)
        self.assertTrue(all(request["keyHash"] == keys[request["id"]] for request in signed), signed)
        # The real results name a UID among the key metadata; the session keeps only "checked".
        status = self.run_cli("status").stdout
        checked = {profile["alias"]: profile["keyChecked"] for profile in json.loads(status)["profiles"]}
        self.assertEqual(checked, {"okx-src": True, "bybit-dst": True})
        for uid in UIDS.values():
            self.assertNotIn(uid, status)

    def assert_money_moves_need_the_form_and_stay_dry(self, host):
        write = {"alias": "okx-src", "tool": "withdraw", "arguments": withdraw_args("okx-src", 5)}
        host.form_answer = "decline"
        body, _ = host.tool("fundkit_write", write, timeout=120)
        self.assertEqual(len(host.forms), 1, body)
        self.assertIn("CONFIRM_DECLINED", json.dumps(body))
        host.form_answer = "accept"
        body, _ = host.tool("fundkit_write", write, timeout=120)
        self.assertEqual(len(host.forms), 2, body)
        self.assertIn("dryRun", json.dumps(body))
        self.assertFalse([request for request in self.wire() if request["method"] != "GET"])
        body, _ = host.tool(
            "fundkit_write", dict(write, arguments=withdraw_args("okx-src", 300)), timeout=120
        )
        self.assertIn("TRANSFER_VALUE_CAP", json.dumps(body))  # cap 10 without --writes; no form
        self.assertEqual(len(host.forms), 2)
        denied = dict(write, alias="bybit-dst", arguments=withdraw_args("bybit-dst", 5))
        body, _ = host.tool("fundkit_write", denied)
        self.assertEqual(body["error"], "ROLE_DENIED")

    def pinned_ccxt_ids(self) -> list[str]:
        entry = Path(json.loads((self.home / "real-ccxt-paths.json").read_text())["ccxtEntry"])
        script = (
            f"const c = await import({json.dumps(entry.as_uri())});"
            "console.log(JSON.stringify(Object.keys(c.exchanges)));"
        )
        result = subprocess.run(
            [NODE, "--input-type=module", "-e", script],
            capture_output=True,
            text=True,
            timeout=60,
            check=True,
        )
        return json.loads(result.stdout)

    def test_every_other_ccxt_venue_is_refused_before_secrets_or_a_server(self):
        catalog = self.pinned_ccxt_ids()
        self.assertLessEqual(set(EXCHANGES), set(catalog))
        unlisted = sorted(set(catalog) - set(EXCHANGES))
        self.assertIn("hyperliquid", unlisted)  # watch-only: never a fundkit session profile
        # External registrations: Doppler names exist for every venue fundkit does not list.
        for venue in unlisted:
            for name in doppler_names(venue):
                self.doppler.config[name] = f"SYNTH-{name}"
        self.session("--writes", "--max-transfer", "300")
        host = self.host()
        for venue in unlisted:
            with self.subTest(venue=venue):
                for role in ("source", "deposit-only", "settlement"):
                    body, is_error = host.tool("fundkit_connect", {"exchange": venue, "role": role})
                    self.assertTrue(is_error)
                    self.assertEqual(body["error"], "UNKNOWN_EXCHANGE")
                alias = f"{venue}-src"
                body, is_error = host.tool(
                    "fundkit_write", {"alias": alias, "tool": "withdraw", "arguments": withdraw_args(alias)}
                )
                self.assertEqual((is_error, body["error"]), (True, "UNKNOWN_ALIAS"))
        self.assertEqual(self.doppler.secret_requests(), [])
        self.assertEqual(recorder_pids(), [])
        self.assertEqual(self.wire(), [])

    def test_real_server_end_to_end(self):
        terminal = self.session("--passphrase", "okx", passphrases={"okx": PASSPHRASES["okx"]})
        host = self.host()
        for exchange, role in [("okx", "source"), ("bybit", "deposit-only")]:
            body, is_error = host.tool("fundkit_connect", {"exchange": exchange, "role": role})
            self.assertFalse(is_error, body)
            self.assertEqual(body["server"]["name"], "ccxt-mcp")

        self.assert_each_process_has_only_its_own_credentials()
        self.assert_step_zero(host)
        self.assert_key_checks_sign_with_own_keys_and_keep_no_uid(host)
        self.assert_money_moves_need_the_form_and_stay_dry(host)

        self.assert_no_leaks(host.all_text(), terminal.text)
        self.assert_no_files_with_secrets()
        host.close()
        self.assertEqual(terminal.wait(), 0)
        wait_for(lambda: not recorder_pids(), what="real servers to stop")


def canonical(value) -> str:
    """lib/plans.mjs canonicalJson, for ASCII-only plans."""
    if isinstance(value, list):
        return "[" + ",".join(canonical(item) for item in value) + "]"
    if isinstance(value, dict):
        return "{" + ",".join(f"{json.dumps(key)}:{canonical(value[key])}" for key in sorted(value)) + "}"
    return json.dumps(value)


def digest(value) -> str:
    return hashlib.sha256(canonical(value).encode()).hexdigest()


@unittest.skipUnless(REAL_SERVER, "set FUNDKIT_REAL_CCXT_MCP=<APP_DIR>/node_modules/ccxt-mcp/js/server.js")
class RealPlanFormTests(RealCcxtMcpTests):
    """The plan card against the real server's own form, on a T3-shaped host; nothing leaves."""

    test_real_server_end_to_end = None

    def unlock_from_card(self) -> None:
        path = t3_secret_file(self.tmp, TOKEN)
        result = subprocess.run(
            [NODE, str(ROOT / "bin" / "fundkit.mjs"), "unlock", "--token-file", str(path)],
            env=self.env,
            capture_output=True,
            text=True,
            timeout=60,
            check=False,
        )
        self.assertIn('"ok":true', result.stdout, result.stdout + result.stderr)
        self.addCleanup(lambda: self.run_cli("stop"))

    # WhiteBIT's signed reads are POSTs that the recorder answers; they move nothing.
    WHITEBIT_READS = (
        "/api/v4/main-account/address",
        "/api/v4/main-account/balance",
        "/api/v4/main-account/withdrawable-balance",
    )

    def posts(self) -> list[dict]:
        return [
            request
            for request in self.wire()
            if request["method"] != "GET"
            and not (request["id"] == "whitebit" and request["path"] in self.WHITEBIT_READS)
        ]

    def test_real_form_is_matched_and_shown_once_and_nothing_leaves(self):
        self.unlock_from_card()

        recipient = "0x1B6C0D8D0Af0A3a0B6f6E4e5BC6A7F2d3c4E5F60"
        for decision in ("decline", "approve"):
            with self.subTest(decision=decision):
                host = T3Host(self.host_env, decisions=[decision])
                self.hosts.append(host)
                # A plan prepared from live reads: every plan is evaluated again before its card, the way
                # prepare evaluated it (a hand-written plan record no longer reaches a card).
                plan, _, _ = host.tool_full("fundkit_transfer_prepare", TEN_TO_BINANCE, timeout=120)
                self.assertEqual(plan["status"], "ready", plan)
                plan_id = plan["planId"]
                body, _, _ = host.tool_full("fundkit_transfer_confirm", {"planId": plan_id}, timeout=120)
                # The real server's form matched the plan and became exactly one card.
                self.assertEqual(host.auto_cancelled, [])
                self.assertEqual(len(host.cards), 1, body)
                self.assertIn(plan_id, host.cards[0]["message"])
                self.assertIn(recipient, host.cards[0]["message"])
                posts = [request for request in self.wire() if request["method"] != "GET"]
                if decision == "decline":
                    self.assertEqual((body["status"], body["reason"]), ("not-sent", "CONFIRM_DECLINED"))
                    self.assertEqual(posts, [])
                else:
                    # Approved: the real server passed its gate and built the withdrawal; the recorder
                    # refused it, so nothing left this machine.
                    self.assertEqual(
                        [(p["id"], p["method"], p["path"]) for p in posts],
                        [("bybit", "POST", "/v5/asset/withdraw/create")],
                    )
                    # The recorder fails the request like a network error after dispatch: the real
                    # server reports UNKNOWN_OUTCOME, and the plan can never be sent again.
                    self.assertEqual((body["status"], body["reason"]), ("unknown", "UNKNOWN_OUTCOME"), body)
                    again, _, _ = host.tool_full("fundkit_transfer_confirm", {"planId": plan_id})
                    self.assertTrue(again["duplicate"])
                    self.assertEqual(len([p for p in self.wire() if p["method"] != "GET"]), 1)
                host.close()
        self.assert_no_files_with_secrets()

    def test_real_binance_address_reads_parse_and_send_only_gets(self):
        self.unlock_from_card()
        host = T3Host(self.host_env)
        self.hosts.append(host)
        body, is_error, _ = host.tool_full(
            "fundkit_deposit_address", {"exchange": "binance", "network": "BSC"}, timeout=120
        )
        self.assertFalse(is_error, body)
        self.assertEqual(body["address"], "0x1B6C0D8D0Af0A3a0B6f6E4e5BC6A7F2d3c4E5F60")
        self.assertEqual((body["network"]["code"], body["network"]["venueId"]), ("BEP20", "BSC"))
        self.assertEqual(body["memo"]["value"], None)
        self.assertTrue(body["qr"]["verified"])
        wire = self.wire()
        self.assertEqual({request["method"] for request in wire}, {"GET"})
        signed = {request["path"] for request in wire if request["signed"]}
        for expected in (
            "/sapi/v1/account/apiRestrictions",
            "/sapi/v1/capital/config/getall",
            "/sapi/v1/capital/deposit/address",
            "/sapi/v1/capital/deposit/address/list",
        ):
            self.assertIn(expected, signed)
        key = sha256(DOPPLER_CONFIG["BINANCE_APIKEY"])
        self.assertTrue(all(request["keyHash"] == key for request in wire if request["signed"]))
        self.assert_no_files_with_secrets()

    def test_real_manual_cards_sign_each_venue_with_its_own_key_and_send_nothing(self):
        # No Doppler at all: the operator chose manual entry. The pinned server signs every Bybit
        # request with the Bybit key and every Binance request with the Binance key from the cards.
        host = T3Host(self.env, decisions=["cancel"])
        self.hosts.append(host)
        self.addCleanup(lambda: self.run_cli("stop"))
        body, is_error, _ = host.tool_full("fundkit_transfer_prepare", TEN_TO_BINANCE, timeout=120)
        self.assertTrue(is_error)
        self.assertEqual(body["missing"], ["bybit", "binance"])
        chosen, is_error = choose(host, body, "manual")
        self.assertFalse(is_error, chosen)
        labels = []
        while chosen.get("status") == "secret-needed":
            step = chosen["secretStep"]
            labels.append(step["request"]["label"])
            venue, field = step["request"]["label"].split(" ", 1)
            value = MANUAL[venue.lower()][{"API key": "apiKey", "API secret": "secret"}[field]]
            chosen, is_error, path = submit_card(host, self.tmp, step, value)
            self.assertFalse(is_error, chosen)
            self.assertFalse(path.exists())
        self.assertEqual(
            labels, ["Bybit API key", "Bybit API secret", "Binance API key", "Binance API secret"]
        )
        plan, is_error, _ = resume(host, chosen)
        self.assertFalse(is_error, plan)
        self.assertEqual(plan["status"], "ready", plan)
        self.assertEqual(plan["plan"]["recipient"], "0x1B6C0D8D0Af0A3a0B6f6E4e5BC6A7F2d3c4E5F60")

        result, _, _ = host.tool_full("fundkit_transfer_confirm", {"planId": plan["planId"]}, timeout=180)
        self.assertEqual((result["status"], result["sent"]), ("not-sent", False), result)
        self.assertEqual(len(host.cards), 1)
        self.assertEqual(self.posts(), [], "zero withdrawal writes")
        self.assertEqual(self.doppler.requests, [])

        wire = [request for request in self.wire() if request["signed"]]
        self.assertEqual({request["id"] for request in wire}, {"bybit", "binance"})
        expected = {venue: sha256(MANUAL[venue]["apiKey"]) for venue in ("bybit", "binance")}
        for request in wire:
            self.assertEqual(request["keyHash"], expected[request["id"]], request)
        doppler_hashes = {sha256(value) for value in DOPPLER_CONFIG.values()}
        self.assertFalse({request["keyHash"] for request in wire} & doppler_hashes)
        self.assert_no_files_with_secrets()

    # ------------------------------------------------------------ Binance's unknown deposit minimum

    def getall_reads(self) -> int:
        return len(
            [r for r in self.wire() if r["id"] == "binance" and r["path"] == "/sapi/v1/capital/config/getall"]
        )

    def test_real_bybit_ten_plus_fee_to_binance_reaches_the_card_and_cancel_sends_nothing(self):
        self.unlock_from_card()
        host = T3Host(self.host_env, decisions=["cancel"])
        self.hosts.append(host)
        body, is_error, _ = host.tool_full("fundkit_transfer_prepare", TEN_TO_BINANCE, timeout=180)
        self.assertFalse(is_error, body)
        self.assertEqual(body["status"], "ready", body)
        plan = body["plan"]
        self.assertEqual(plan["fee"], "0.15 USDT (on top)")
        self.assertEqual((plan["amount"], plan["debit"], plan["credit"]), ("10 USDT", "10.15", "10"))
        self.assertEqual(plan["available"], "812.44 USDT in funding")
        self.assertEqual(plan["recipient"], "0x1B6C0D8D0Af0A3a0B6f6E4e5BC6A7F2d3c4E5F60")
        self.assertEqual(plan["destinationMinimum"], "unknown")
        self.assertEqual((body["minimumNotice"], plan["destinationMinimumBasis"]), (NOTICE, NOTICE))
        self.assertIn(NOTICE, body["next"]["how"])
        self.assertEqual((host.cards, self.posts()), ([], []), "the notice comes before any card or write")
        reads = self.getall_reads()

        result, _, _ = host.tool_full("fundkit_transfer_confirm", {"planId": body["planId"]}, timeout=180)
        self.assertEqual((result["status"], result["sent"]), ("not-sent", False), result)
        self.assertEqual(host.auto_cancelled, [])
        self.assertEqual(len(host.cards), 1)
        card = host.cards[0]["message"]
        self.assertIn(body["planId"], card)
        self.assertIn(f"\n{NOTICE}\n", card)
        self.assertGreater(self.getall_reads(), reads, "Binance is read again before the card")
        self.assertEqual(self.posts(), [], "zero withdrawal writes")
        again, _, _ = host.tool_full("fundkit_transfer_confirm", {"planId": body["planId"]})
        self.assertTrue(again["duplicate"])
        self.assertEqual(self.posts(), [])
        self.assert_no_files_with_secrets()

    def test_real_bybit_withdraw_max_is_read_per_chain(self):
        """Bybit's chains[].withdrawMax ("-1 indicates no limit") on the real parser; the deprecated
        remainAmount is not read."""
        self.unlock_from_card()
        host = T3Host(self.host_env)
        self.hosts.append(host)
        for name, change, expected in (
            ("-1, remainAmount absent", lambda rows: rows[0].pop("remainAmount"), ("ready", None)),
            ("-1, remainAmount 0", lambda rows: rows[0].update(remainAmount="0"), ("ready", None)),
            (
                "5 on BSC",
                lambda rows: rows[0]["chains"][0].update(withdrawMax="5"),
                ("hold", "ABOVE_WITHDRAW_MAX"),
            ),
            (
                "missing on BSC",
                lambda rows: rows[0]["chains"][0].pop("withdrawMax"),
                ("hold", "SOURCE_FIELDS"),
            ),
        ):
            with self.subTest(case=name):
                bybit = json.loads(json.dumps(BYBIT_COIN_INFO))
                change(bybit["result"]["rows"])
                (self.home / "recorder-overrides.json").write_text(
                    json.dumps({"/v5/asset/coin/query-info": bybit})
                )
                body, _, _ = host.tool_full("fundkit_transfer_prepare", TEN_TO_BINANCE, timeout=180)
                codes = [reason["code"] for reason in body.get("reasons", [])]
                self.assertEqual((body.get("status"), codes[0] if codes else None), expected, body)
        self.assertEqual(self.posts(), [], "zero withdrawal writes")

    def test_real_sub_one_plan_reaches_one_card_with_the_notice_and_cancel_sends_nothing(self):
        self.unlock_from_card()
        # Bybit's real-thread row with a withdrawal minimum below 1, so 0.5 USDT clears the source.
        bybit = json.loads(json.dumps(BYBIT_COIN_INFO))
        bybit["result"]["rows"][0]["chains"][0]["withdrawMin"] = "0.0001"
        (self.home / "recorder-overrides.json").write_text(json.dumps({"/v5/asset/coin/query-info": bybit}))
        seen = []

        def at_card(params):
            seen.append((params["message"], len(self.posts())))
            return "cancel"

        host = T3Host(self.host_env, decisions=[at_card])
        self.hosts.append(host)
        body, is_error, _ = host.tool_full(
            "fundkit_transfer_prepare", {**TEN_TO_BINANCE, "amount": "0.5"}, timeout=180
        )
        self.assertFalse(is_error, body)
        self.assertEqual(body["status"], "ready", body)
        self.assertEqual((body["plan"]["credit"], body["minimumNotice"]), ("0.5", NOTICE))
        result, _, _ = host.tool_full("fundkit_transfer_confirm", {"planId": body["planId"]}, timeout=180)
        self.assertEqual((result["status"], result["sent"]), ("not-sent", False), result)
        self.assertEqual(len(seen), 1)
        message, posts_at_card = seen[0]
        self.assertIn(NOTICE, message)
        self.assertIn("Amount (withdrawal amount): 0.5 USDT", message)
        self.assertEqual(posts_at_card, 0)
        self.assertEqual(self.posts(), [], "zero withdrawal writes")
        self.assert_no_files_with_secrets()

    def test_real_usdc_request_is_refused_with_zero_reads_and_writes(self):
        self.unlock_from_card()
        host = T3Host(self.host_env, decisions=["approve"])
        self.hosts.append(host)
        for name, args in (
            ("fundkit_transfer_prepare", {**TEN_TO_BINANCE, "coin": "USDC"}),
            ("fundkit_deposit_address", {"exchange": "binance", "network": "BSC", "coin": "USDC"}),
        ):
            with self.subTest(name=name):
                body, is_error, _ = host.tool_full(name, args, timeout=120)
                self.assertTrue(is_error, body)
                self.assertEqual(body["error"], "UNSUPPORTED_COIN", body)
        # No profile was started, so the real server built no request at all.
        self.assertEqual(recorder_pids(), [])
        self.assertEqual(self.wire(), [])
        self.assertEqual((host.forms, host.cards), ([], []))
        # The same session still serves the USDT request, which asks the venues for USDT only.
        body, is_error, _ = host.tool_full("fundkit_transfer_prepare", TEN_TO_BINANCE, timeout=180)
        self.assertFalse(is_error, body)
        self.assertEqual(body["status"], "ready", body)
        coins = {request["coin"] for request in self.wire() if request["coin"]}
        self.assertEqual(coins, {"USDT"}, self.wire())
        self.assertEqual(self.posts(), [], "zero withdrawal writes")
        self.assert_no_files_with_secrets()

    def test_real_minimum_known_after_the_approval_sends_nothing(self):
        self.unlock_from_card()
        row = {
            "network": "BSC",
            "coin": "USDT",
            "name": "BNB Smart Chain (BEP20)",
            "contractAddress": "0x55d398326f99059ff775485246999027b3197955",
            # The recorder's own BSC row has it too: the explorer origin is evidence for the chain.
            "contractAddressUrl": "https://bscscan.com/token/",
            "depositEnable": True,
            "withdrawEnable": True,
            "busy": False,
            "withdrawFee": "0.29",
            "withdrawMin": "10",
            "withdrawMax": "9999999",
            "withdrawIntegerMultiple": "0.00000001",
            "isDefault": False,
            "depositMin": "20",
        }
        overrides = {
            "/sapi/v1/capital/config/getall": [{"coin": "USDT", "name": "TetherUS", "networkList": [row]}]
        }

        def minimum_appears_then_approve(_params):
            (self.home / "recorder-overrides.json").write_text(json.dumps(overrides))
            return "approve"

        host = T3Host(self.host_env, decisions=[minimum_appears_then_approve])
        self.hosts.append(host)
        body, _, _ = host.tool_full("fundkit_transfer_prepare", TEN_TO_BINANCE, timeout=180)
        self.assertEqual(body["status"], "ready", body)
        result, _, _ = host.tool_full("fundkit_transfer_confirm", {"planId": body["planId"]}, timeout=180)
        self.assertEqual(
            (result["status"], result["reason"]), ("not-sent", "DESTINATION_RECHECK_FAILED"), result
        )
        self.assertIn("20 USDT (venue)", result["detail"])
        self.assertEqual(len(host.cards), 1)
        self.assertEqual(self.posts(), [], "zero withdrawal writes")
        self.assert_no_files_with_secrets()

    # ------------------------------------------------------------ Binance's address space

    def binance_space_answers(self, contract_urls: dict | None = None, reverse: bool = False):
        """Recorder answers for Binance's documented raw rows and a Bybit source on four chains.

        Returns (network_list, answer): `answer(code, url=None)` gives the overrides for one chain.
        `contract_urls` replaces networks' `contractAddressUrl` by Binance id; `reverse` reverses
        the networkList order (ccxt 4.5.85's url-to-network match is last-match-wins).
        """
        network_list = []
        bybit = json.loads(json.dumps(BYBIT_COIN_INFO))
        template = bybit["result"]["rows"][0]["chains"][0]
        bybit_chains = []
        for code, (binance_id, bybit_id, contract, contract_url, *_rest) in BINANCE_SPACE_CHAINS.items():
            network_list.append(
                {
                    "network": binance_id,
                    "coin": "USDT",
                    "name": code,
                    "contractAddress": contract,
                    "contractAddressUrl": (contract_urls or {}).get(binance_id, contract_url),
                    "depositEnable": True,
                    "withdrawEnable": True,
                    "busy": False,
                    "withdrawFee": "1",
                    "withdrawMin": "10",
                    "withdrawMax": "9999999",
                    "withdrawIntegerMultiple": "0.000001",
                    "isDefault": code == "BEP20",
                }
            )
            bybit_chains.append(
                {**template, "chain": bybit_id, "chainType": code, "contractAddress": contract}
            )
        if reverse:
            network_list.reverse()
        bybit["result"]["rows"][0]["chains"] = bybit_chains
        base = {
            "/sapi/v1/capital/config/getall": [
                {"coin": "USDT", "name": "TetherUS", "networkList": network_list}
            ],
            "/v5/asset/coin/query-info": bybit,
        }

        def answer(code: str, url: str | None = None) -> dict:
            _, _, _, _, space, address, memo, chain_url = BINANCE_SPACE_CHAINS[code]
            return {
                **base,
                "/sapi/v1/capital/deposit/address": {
                    "address": address,
                    "coin": space,
                    "tag": memo,
                    "url": url or chain_url,
                },
                "/sapi/v1/capital/deposit/address/list": [
                    {"coin": space, "address": address, "tag": memo, "isDefault": 1},
                    {
                        "coin": space,
                        "address": "0x9999999999999999999999999999999999999999",
                        "tag": "",
                        "isDefault": 0,
                    },
                ],
            }

        return network_list, answer

    def binance_address_requests(self) -> list[tuple[str, str | None, str | None]]:
        return [
            (request["path"], request["coin"], request["network"])
            for request in self.wire()
            if request["id"] == "binance" and request["path"].startswith("/sapi/v1/capital/deposit/address")
        ]

    def test_real_binance_address_space_rows_parse_and_plan_on_all_four_chains(self):
        """Binance's documented raw rows (`coin` = address space) through the pinned ccxt parser.

        The raw rows say TRX, ETH, ETH and TONMAIN, as on the live prepare that held WRONG_COIN.
        Each explorer `url` has the origin of that chain's `contractAddressUrl` (synthetic values),
        which is how ccxt derives the unified network. A BSC request answered with an Ethereum URL
        (distinct origins) still holds WRONG_CHAIN: the shared EVM address does not decide the chain.
        Both address requests ask for USDT on the requested network.
        """
        _, answer = self.binance_space_answers()
        overrides = self.home / "recorder-overrides.json"
        overrides.write_text(json.dumps(answer("BEP20")))
        self.unlock_from_card()
        host = T3Host(self.host_env)
        self.hosts.append(host)
        for code, (binance_id, _, _, _, _, address, memo, _) in BINANCE_SPACE_CHAINS.items():
            with self.subTest(code=code):
                overrides.write_text(json.dumps(answer(code)))
                before = len(self.binance_address_requests())
                body, is_error, _ = host.tool_full(
                    "fundkit_transfer_prepare", {**TEN_TO_BINANCE, "network": code}, timeout=180
                )
                self.assertFalse(is_error, body)
                self.assertEqual(body["status"], "ready", body)
                self.assertEqual((body["plan"]["recipient"], body["plan"]["memo"]), (address, memo or "none"))
                self.assertTrue(body["plan"]["network"].endswith(f"Binance {binance_id}"), body["plan"])
                shown, is_error, _ = host.tool_full(
                    "fundkit_deposit_address", {"exchange": "binance", "network": code}, timeout=120
                )
                self.assertFalse(is_error, shown)
                self.assertEqual((shown["address"], shown["memo"]["value"]), (address, memo or None))
                requests = self.binance_address_requests()[before:]
                self.assertEqual(
                    set(requests),
                    {
                        ("/sapi/v1/capital/deposit/address", "USDT", binance_id),
                        ("/sapi/v1/capital/deposit/address/list", "USDT", binance_id),
                    },
                    requests,
                )
        # Exact chain on BEP20: the same shared address with an Ethereum explorer URL is not BSC.
        evm_url = BINANCE_SPACE_CHAINS["ERC20"][7]
        overrides.write_text(json.dumps(answer("BEP20", url=evm_url)))
        body, _, _ = host.tool_full("fundkit_transfer_prepare", TEN_TO_BINANCE, timeout=180)
        self.assertEqual(
            (body["status"], [r["code"] for r in body["reasons"]]), ("hold", ["WRONG_CHAIN"]), body
        )
        self.assertIn("ERC20, not BEP20", body["reasons"][0]["detail"])
        self.assertEqual((host.cards, self.posts()), ([], []), "prepare and the address read write nothing")
        coins = {request["coin"] for request in self.wire() if request["coin"]}
        self.assertEqual(coins, {"USDT"}, "every read asked the venues for USDT")
        self.assert_no_files_with_secrets()

    def assert_shared_explorer_origin_holds(self, reverse: bool, expected: dict[str, str]) -> None:
        """BSC and Ethereum share the explorer origin in Binance's networkList (synthetic).

        ccxt 4.5.85 keeps the last network whose contractAddressUrl matches, so its unified
        network depends on the list order: in one order it passes ccxt's own check, and only
        fundkit's origin check against the whole networkList holds. Both orders must hold.
        """
        bsc_url = BINANCE_SPACE_CHAINS["BEP20"][3]
        shared = {"BSC": bsc_url, "ETH": bsc_url}
        network_list, answer = self.binance_space_answers(contract_urls=shared, reverse=reverse)
        order = [row["network"] for row in network_list if row["network"] in shared]
        self.assertEqual(order, ["ETH", "BSC"] if reverse else ["BSC", "ETH"])
        bsc_address_url = BINANCE_SPACE_CHAINS["BEP20"][7]
        overrides = self.home / "recorder-overrides.json"
        overrides.write_text(json.dumps(answer("BEP20", url=bsc_address_url)))
        self.unlock_from_card()
        host = T3Host(self.host_env)
        self.hosts.append(host)
        for code, code_expected in expected.items():
            with self.subTest(code=code, order=order):
                overrides.write_text(json.dumps(answer(code, url=bsc_address_url)))
                body, is_error, _ = host.tool_full(
                    "fundkit_transfer_prepare", {**TEN_TO_BINANCE, "network": code}, timeout=180
                )
                self.assertFalse(is_error, body)
                self.assertEqual(body["status"], "hold", body)
                self.assertEqual([r["code"] for r in body["reasons"]], [code_expected], body)
                shown, is_error, _ = host.tool_full(
                    "fundkit_deposit_address", {"exchange": "binance", "network": code}, timeout=120
                )
                self.assertTrue(is_error, shown)
                self.assertEqual((shown["error"], shown["address"]), (code_expected, None), shown)
        self.assertEqual((host.cards, self.posts()), ([], []))
        self.assert_no_files_with_secrets()

    def test_real_binance_shared_explorer_origin_holds_with_bsc_listed_first(self):
        # ccxt picks ETH (last): BEP20 fails ccxt's unified network, ERC20 only fundkit's origin check.
        self.assert_shared_explorer_origin_holds(False, {"BEP20": "WRONG_CHAIN", "ERC20": "AMBIGUOUS_ROWS"})

    def test_real_binance_shared_explorer_origin_holds_with_eth_listed_first(self):
        # ccxt picks BSC (last): ERC20 fails ccxt's unified network, BEP20 only fundkit's origin check.
        self.assert_shared_explorer_origin_holds(True, {"BEP20": "AMBIGUOUS_ROWS", "ERC20": "WRONG_CHAIN"})

    def test_real_binance_list_row_must_agree_with_the_single_address_read(self):
        """Round 17, ruling 5 (pinned controls): ccxt derives Binance's unified address from the
        single-address answer, so the unified-vs-raw conflict is fake-only (tests/test_unified_agreement.py).
        Through the pinned parser the raw list row must still agree with that answer field by field, and the
        message names the field: another address holds on the address, another tag on the tag; the
        unchanged rows plan."""
        _, answer = self.binance_space_answers()
        overrides = self.home / "recorder-overrides.json"
        base = answer("BEP20")
        overrides.write_text(json.dumps(base))
        self.unlock_from_card()
        host = T3Host(self.host_env)
        self.hosts.append(host)
        other = "0x" + "ab" * 20
        for name, change, field, absent in (
            ("another address", {"address": other}, "address", "tag"),
            ("another tag", {"tag": "12345"}, "tag", "address"),
        ):
            with self.subTest(case=name):
                changed = copy.deepcopy(base)
                changed["/sapi/v1/capital/deposit/address/list"][0].update(change)
                overrides.write_text(json.dumps(changed))
                shown, is_error, _ = host.tool_full(
                    "fundkit_deposit_address", {"exchange": "binance", "network": "BEP20"}, timeout=120
                )
                self.assertTrue(is_error, shown)
                self.assertEqual((shown["error"], shown["address"]), ("READS_DISAGREE", None), shown)
                self.assertIn(field, shown["message"], shown)
                self.assertNotIn(absent, shown["message"], shown)
                body, _, _ = host.tool_full("fundkit_transfer_prepare", TEN_TO_BINANCE, timeout=180)
                self.assertEqual([r["code"] for r in body.get("reasons", [])], ["READS_DISAGREE"], body)
        overrides.write_text(json.dumps(base))
        body, _, _ = host.tool_full("fundkit_transfer_prepare", TEN_TO_BINANCE, timeout=180)
        self.assertEqual(body["status"], "ready", body)
        self.assertEqual((host.cards, self.posts()), ([], []))


if __name__ == "__main__":
    unittest.main()


class RealVenueTests(RealCcxtMcpTests):
    """OKX, Bitget, Gate, KuCoin, MEXC and WhiteBIT through the pinned ccxt 4.5.85.

    One operator session with the three passphrases typed and the Gate and WhiteBIT provisioning
    reads allowed, plus the operator's local evidence files (WhiteBIT; Gate's key line). The venues
    answer from tests/real_venue_answers.py; the recorder answers GETs and WhiteBIT's two signed read
    POSTs only and refuses every other request, so a withdrawal ccxt builds after one approved card
    is recorded and never sent.
    """

    test_real_server_end_to_end = None
    test_every_other_ccxt_venue_is_refused_before_secrets_or_a_server = None

    def setUp(self):
        super().setUp()
        (self.home / "recorder-venues.json").write_text(json.dumps(real_venue_answers.all_answers()))
        self.session(
            "--keep",
            "--passphrase",
            "okx,bitget,kucoin",
            "--allow-provisioning",
            "gate,whitebit",
            passphrases=PASSPHRASES,
        )
        # The recorder's Gate key check answers user_id 1 (tests/real_venue_answers.py).
        evidence = {"whitebit": whitebit_evidence(), "gate": gate_evidence(account_id="1")}
        for venue, data in evidence.items():
            write_evidence(self.home, venue, data)
            self.import_evidence(venue)
        self.addCleanup(lambda: self.run_cli("stop"))

    def set_answer(self, venue: str, path: str, answer) -> None:
        answers = json.loads((self.home / "recorder-venues.json").read_text())
        answers[venue][path] = answer
        (self.home / "recorder-venues.json").write_text(json.dumps(answers))

    def host(self, decisions=None) -> T3Host:
        host = T3Host(self.host_env, decisions=decisions)
        self.hosts.append(host)
        return host

    def requests_of(self, venue: str, path: str) -> list[dict]:
        return [line for line in self.wire() if line["id"] == venue and line["path"] == path]

    def test_real_venue_addresses_parse_and_send_only_gets(self):
        # venue, network, the address path and the exact query fundkit's read sends
        cases = [
            ("okx", "BEP20", "/api/v5/asset/deposit-address", {"ccy": "USDT"}),
            ("okx", "TON", "/api/v5/asset/deposit-address", {"ccy": "USDT"}),
            ("bitget", "TON", "/api/v3/account/deposit-address", {"coin": "USDT", "chain": "TON"}),
            ("bitget", "BEP20", "/api/v3/account/deposit-address", {"coin": "USDT", "chain": "BEP20"}),
            ("gate", "BEP20", "/api/v4/wallet/deposit_address", {"currency": "USDT"}),
            ("gate", "TON", "/api/v4/wallet/deposit_address", {"currency": "USDT"}),
            ("kucoin", "BEP20", "/api/v3/deposit-addresses", {"currency": "USDT", "chain": "bsc"}),
            (
                "mexc",
                "BEP20",
                "/api/v3/capital/deposit/address",
                {"coin": "USDT", "network": "BNB Smart Chain(BEP20)"},
            ),
            ("mexc", "TON", "/api/v3/capital/deposit/address", {"coin": "USDT", "network": "Toncoin(TON)"}),
            ("whitebit", "BEP20", "/api/v4/main-account/address", {}),
            ("whitebit", "TON", "/api/v4/main-account/address", {}),
        ]
        host = self.host()
        for venue, code, path, query in cases:
            with self.subTest(venue=venue, network=code):
                if venue == "bitget":
                    self.set_answer("bitget", path, real_venue_answers.bitget_deposit_address(code))
                if venue == "mexc":
                    self.set_answer("mexc", path, real_venue_answers.mexc(code)[path])
                if venue == "whitebit":
                    key = f"POST {path}"
                    self.set_answer("whitebit", key, real_venue_answers.whitebit(code)[key])
                before = len(self.requests_of(venue, path))
                body, is_error, _ = host.tool_full(
                    "fundkit_deposit_address", {"exchange": venue, "network": code}, timeout=180
                )
                self.assertFalse(is_error, body)
                self.assertEqual(body["status"], "verified")
                self.assertEqual(body["address"], venue_address(venue, code))
                self.assertEqual(body["memo"]["value"], venue_memo(venue, code))
                self.assertEqual(body["network"]["venueId"], IDS[venue][code])
                sent = self.requests_of(venue, path)[before:]
                self.assertTrue(sent, f"no {path} request")
                self.assertEqual(
                    {tuple(sorted(line["query"].items())) for line in sent}, {tuple(sorted(query.items()))}
                )
                self.assertEqual(body["verification"], "conditional" if venue == "whitebit" else "native")
                if venue == "whitebit":
                    # The signed POST asks for USDT on exactly the requested network.
                    built = json.loads(sent[-1]["body"])
                    self.assertEqual((built["ticker"], built["network"]), ("USDT", code))
                    self.assertEqual(built["request"], path)
        wire = self.wire()
        posts = {(line["id"], line["method"], line["path"]) for line in wire if line["method"] != "GET"}
        self.assertEqual(posts, {("whitebit", "POST", "/api/v4/main-account/address")})
        # MEXC apiKeyInfo asked about the profile's own key (recorded only as its hash).
        info = self.requests_of("mexc", "/api/v3/apiKeyInfo")
        self.assertTrue(info)
        own = "sha256:" + sha256(DOPPLER_CONFIG["MEXC_APIKEY"])
        self.assertEqual({line["query"]["accessKey"] for line in info}, {own})
        for venue in ("okx", "bitget", "gate", "kucoin", "mexc", "whitebit"):
            key = sha256(DOPPLER_CONFIG[f"{venue.upper()}_APIKEY"])
            signed = [line for line in wire if line["id"] == venue and line["signed"]]
            self.assertTrue(signed, venue)
            self.assertTrue(all(line["keyHash"] == key for line in signed), venue)
        self.assert_no_files_with_secrets()

    def test_real_withdrawals_carry_each_venues_own_chain_id_and_nothing_leaves(self):
        bsc = "0x1B6C0D8D0Af0A3a0B6f6E4e5BC6A7F2d3c4E5F60"  # the recorder's Binance BSC address
        # source, destination, network, withdrawal path, the fields ccxt built (body or query)
        cases = [
            (
                "okx",
                "binance",
                "BEP20",
                "/api/v5/asset/withdrawal",
                {"ccy": "USDT", "chain": "USDT-BSC", "amt": "25", "fee": "0.02", "toAddr": bsc},
            ),
            (
                "gate",
                "binance",
                "BEP20",
                "/api/v4/withdrawals",
                {"currency": "USDT", "chain": "BSC", "amount": "25", "address": bsc},
            ),
            (
                "kucoin",
                "binance",
                "BEP20",
                "/api/v3/withdrawals",
                {"currency": "USDT", "chain": "bsc", "amount": 25, "toAddress": bsc},
            ),
            (
                "mexc",
                "binance",
                "BEP20",
                "/api/v3/capital/withdraw",
                {"coin": "USDT", "netWork": "BSC", "amount": "25", "address": bsc},
            ),
            (
                "whitebit",
                "binance",
                "BEP20",
                "/api/v4/main-account/withdraw",
                {"ticker": "USDT", "network": "BEP20", "amount": "25", "address": bsc},
            ),
            (
                "bitget",
                "okx",
                "TON",
                "/api/v3/account/withdrawal",
                {
                    "coin": "USDT",
                    "chain": "TON",
                    "size": "25",
                    "transferType": "on_chain",
                    "accountType": "funding",
                    "address": venue_address("okx", "TON"),
                    "tag": venue_memo("okx", "TON"),
                },
            ),
        ]
        host = self.host(decisions=["approve"] * len(cases))
        for source, destination, code, path, fields in cases:
            with self.subTest(source=source):
                cards = len(host.cards)
                posts_before = len(self.posts())
                body, is_error, _ = host.tool_full(
                    "fundkit_transfer_prepare",
                    {"from": source, "to": destination, "amount": "25", "network": code},
                    timeout=240,
                )
                self.assertFalse(is_error, body)
                self.assertEqual(body["status"], "ready", body)
                self.assertEqual(len(self.posts()), posts_before)  # preparing writes nothing
                result, _, _ = host.tool_full(
                    "fundkit_transfer_confirm", {"planId": body["planId"]}, timeout=240
                )
                self.assertEqual(len(host.cards), cards + 1, result)
                posts = [line for line in self.posts()[posts_before:] if line["id"] == source]
                self.assertEqual([line["path"] for line in posts], [path], result)
                built = json.loads(posts[0]["body"]) if posts[0]["body"] else posts[0]["query"]
                for field, value in fields.items():
                    self.assertEqual(built.get(field), value, (field, built))
                if source == "whitebit":
                    # fundkit's uniqueId goes out with the request, and the unknown outcome names the
                    # read-only reconciliation by that id.
                    unique = "fundkit" + body["planId"].replace("-", "")
                    self.assertEqual(built["uniqueId"], unique)
                    self.assertEqual(result["reconcile"]["uniqueId"], unique)
                    self.assertEqual(result["reconcile"]["read"]["arguments"]["params"], {"uniqueId": unique})
                    self.assertEqual(body["readiness"], "conditional")
                    self.assertEqual(body["operatorInputs"]["perTransfer"], [])
                    self.assert_whitebit_typed_reads(body, posts_before)
                # The recorder refused the request like a lost connection: never sent, never again.
                self.assertEqual((result["status"], result["reason"]), ("unknown", "UNKNOWN_OUTCOME"), result)
                again, _, _ = host.tool_full("fundkit_transfer_confirm", {"planId": body["planId"]})
                self.assertTrue(again["duplicate"])
                self.assertEqual(len([line for line in self.posts() if line["id"] == source]), 1)
        self.assert_no_files_with_secrets()

    # WhiteBIT's signed reads are POSTs that the recorder answers; they move nothing.
    WHITEBIT_READS = (
        "/api/v4/main-account/address",
        "/api/v4/main-account/balance",
        "/api/v4/main-account/withdrawable-balance",
    )

    def posts(self) -> list[dict]:
        return [
            request
            for request in self.wire()
            if request["method"] != "GET"
            and not (request["id"] == "whitebit" and request["path"] in self.WHITEBIT_READS)
        ]

    def assert_whitebit_typed_reads(self, body: dict, posts_before: int) -> None:
        """The withdrawable USDT came from the real pinned signer, on the same key, host and nonce."""
        wire = [line for line in self.wire() if line["id"] == "whitebit"]
        signed = [line for line in wire if line["method"] == "POST"]
        reads = [line for line in signed if line["path"] in self.WHITEBIT_READS[1:]]
        # Prepare: main balance, withdrawable balance, main balance; confirm: the same before the card
        # and after the approval. No ticker and no other field: the documented untickered answer.
        self.assertEqual(
            [line["path"].rsplit("/", 1)[1] for line in reads],
            ["balance", "withdrawable-balance", "balance"] * 3,
        )
        for line in reads:
            built = json.loads(line["body"])
            self.assertEqual(set(built), {"request", "nonce", "nonceWindow"}, built)
            self.assertEqual(built["request"], line["path"])
            self.assertIs(built["nonceWindow"], False)
        # One key for every signed WhiteBIT request, and strictly increasing nonces in wire order.
        key = sha256(DOPPLER_CONFIG["WHITEBIT_APIKEY"])
        self.assertEqual({line["keyHash"] for line in signed}, {key})
        nonces = [int(json.loads(line["body"])["nonce"]) for line in signed]
        self.assertEqual(nonces, sorted(set(nonces)), nonces)
        # Never the trade account, never ccxt's fetchBalance for the amount.
        self.assertNotIn("/api/v4/trade-account/balance", {line["path"] for line in wire})
        # WhiteBIT's documented example on 300 USDT: the proven bound, read from the real answers.
        self.assertTrue(body["plan"]["withdrawable"].startswith("206.550640348154 USDT"), body["plan"])

    def test_real_whitebit_signed_requests_of_one_key_take_turns_across_profiles(self):
        """One WhiteBIT key on two profiles at once (a source and a deposit-only profile, each its own
        process and ccxt instance): their signed requests never overlap and the nonces strictly increase
        in the order WhiteBIT would receive them."""
        # The deposit-only profile's address read is slow enough to span the source's typed reads, which
        # start about a second later (tests/real_ccxt_recorder.mjs delays the answers).
        (self.home / "recorder-delays.json").write_text(
            json.dumps(
                {
                    "whitebit": {
                        "POST /api/v4/main-account/address": 3000,
                        "POST /api/v4/main-account/balance": 300,
                        "POST /api/v4/main-account/withdrawable-balance": 300,
                    }
                }
            )
        )
        hosts = [self.host(), self.host()]
        results: dict = {}

        def run(name, host, tool, arguments):
            results[name] = host.tool_full(tool, arguments, timeout=120)[0]

        calls = [
            (
                "prepare",
                hosts[0],
                "fundkit_transfer_prepare",
                {"from": "whitebit", "to": "okx", "amount": "25", "network": "BEP20"},
            ),
            ("address", hosts[1], "fundkit_deposit_address", {"exchange": "whitebit", "network": "BEP20"}),
        ]
        threads = [threading.Thread(target=run, args=call) for call in calls]
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join(150)
        self.assertEqual(results["prepare"].get("status"), "ready", results["prepare"])
        self.assertEqual(results["address"].get("status"), "verified", results["address"])
        times = [
            json.loads(line)
            for line in (self.home / "wire-times.jsonl").read_text().splitlines()
            if line.strip()
        ]
        signed = sorted(
            (item for item in times if item["id"] == "whitebit" and item["signed"]),
            key=lambda item: (item["start"], item["end"]),
        )
        # Both profiles signed: the source's three typed reads and the deposit-only address read.
        self.assertEqual(len({item["pid"] for item in signed}), 2, signed)
        self.assertEqual(
            sorted(item["path"].rsplit("/", 1)[1] for item in signed),
            ["address", "balance", "balance", "withdrawable-balance"],
        )
        for before, after in itertools.pairwise(signed):
            self.assertGreaterEqual(after["start"], before["end"], (before, after))
        nonces = [item["nonce"] for item in signed]
        self.assertEqual(nonces, sorted(set(nonces)), nonces)
        self.assertEqual(self.posts(), [])

    def test_real_whitebit_signs_above_the_session_floor(self):
        """The host signs a WhiteBIT request above the nonce floor the session hands it, reports the
        nonce it used, and signs nothing when no turn is granted."""
        app = Path(REAL_SERVER).parents[3]
        script = r"""
const ccxt = await import(%(ccxt)s);
const { orderSigned } = await import(%(host)s);
const exchange = new ccxt.whitebit({ apiKey: 'synthetic-key', secret: 'synthetic-secret' });
const sent = [];
exchange.fetch = async (url, method, headers, body) => {
  sent.push(Number(JSON.parse(body).nonce));
  return {};
};
const floor = Date.now() + 1e9;
const done = [];
let refuse = false;
orderSigned(exchange, {
  take: async () => { if (refuse) throw new Error('no turn'); return floor; },
  done: (nonce) => done.push(nonce),
});
await exchange.request('main-account/balance', ['v4', 'private'], 'POST', {});
await exchange.request('main-account/balance', ['v4', 'private'], 'POST', {});
refuse = true;
let refused = null;
try {
  await exchange.request('main-account/balance', ['v4', 'private'], 'POST', {});
} catch (error) {
  refused = error.message;
}
process.stdout.write(JSON.stringify({ floor, sent, done, refused }));
"""
        source = script % {
            "ccxt": json.dumps((app / "node_modules" / "ccxt" / "js" / "ccxt.js").as_uri()),
            "host": json.dumps((ROOT / "lib" / "session" / "ccxt-host.mjs").as_uri()),
        }
        result = subprocess.run(
            [NODE, "--input-type=module", "-e", source],
            capture_output=True,
            text=True,
            timeout=60,
            check=False,
        )
        self.assertEqual(result.returncode, 0, result.stderr)
        body = json.loads(result.stdout)
        floor = body["floor"]
        self.assertEqual(body["sent"], [floor + 1, floor + 2])
        self.assertEqual(body["done"], [floor + 1, floor + 2])
        self.assertEqual(body["refused"], "no turn")

    def test_real_bitget_unified_account_plans_both_ways_on_the_documented_wire(self):
        """Bitget UTA: the v3 key, mode, address and funding reads go out as Bitget documents them, both
        directions plan, and no classic (v2) private endpoint is asked."""
        host = self.host()
        for source, destination in (("bitget", "okx"), ("okx", "bitget")):
            with self.subTest(route=(source, destination)):
                body, is_error, _ = host.tool_full(
                    "fundkit_transfer_prepare",
                    {"from": source, "to": destination, "amount": "25", "network": "TON"},
                    timeout=240,
                )
                self.assertFalse(is_error, body)
                self.assertEqual(body["status"], "ready", body)
        self.assertEqual(body["plan"]["recipient"], venue_address("bitget", "TON"))
        wire = [line for line in self.wire() if line["id"] == "bitget"]
        signed = {(line["method"], line["path"]) for line in wire if line["signed"]}
        self.assertEqual(
            signed,
            {
                ("GET", "/api/v3/account/info"),
                ("GET", "/api/v3/account/settings"),
                ("GET", "/api/v3/account/deposit-address"),
                ("GET", "/api/v3/account/funding-assets"),
            },
        )
        self.assertEqual(
            [line["query"] for line in self.requests_of("bitget", "/api/v3/account/deposit-address")],
            [{"coin": "USDT", "chain": "TON"}],
        )
        self.assertIn(
            {"coin": "USDT"},
            [line["query"] for line in self.requests_of("bitget", "/api/v3/account/funding-assets")],
        )
        self.assertFalse(
            [
                line
                for line in wire
                if line["path"].startswith(("/api/v2/spot/account", "/api/v2/spot/wallet"))
            ]
        )
        self.assertEqual(self.posts(), [])

    def test_real_bitget_failed_mode_read_is_never_classic(self):
        """Pinned ccxt reads any failed settings call as classic (handleUTAAndParams); fundkit does not."""
        self.set_answer(
            "bitget",
            "/api/v3/account/settings",
            {
                "__throw": "ExchangeError",
                "message": 'bitget {"code":"40084","msg":"You are in Classic Account mode, and the Unified '
                'Account API is not supported at this time"}',
            },
        )
        host = self.host()
        for source, destination in (("bitget", "okx"), ("okx", "bitget")):
            with self.subTest(route=(source, destination)):
                body, _, _ = host.tool_full(
                    "fundkit_transfer_prepare",
                    {"from": source, "to": destination, "amount": "25", "network": "TON"},
                    timeout=240,
                )
                self.assertEqual(body["status"], "hold", body)
                self.assertEqual([r["code"] for r in body["reasons"]], ["ACCOUNT_MODE_UNREADABLE"], body)
        self.assertFalse(self.requests_of("bitget", "/api/v3/account/deposit-address"))
        self.assertEqual(self.posts(), [])

    def okx_plan(self, decisions):
        host = self.host(decisions=decisions)
        body, is_error, _ = host.tool_full(
            "fundkit_transfer_prepare",
            {"from": "okx", "to": "binance", "amount": "25", "network": "BEP20"},
            timeout=240,
        )
        self.assertFalse(is_error, body)
        self.assertEqual(body["status"], "ready", body)
        return host, body

    def test_real_okx_quota_is_read_again_before_the_withdrawal(self):
        host, body = self.okx_plan(["approve"])
        start = len(self.wire())
        result, _, _ = host.tool_full("fundkit_transfer_confirm", {"planId": body["planId"]}, timeout=240)
        self.assertEqual((result["status"], result["reason"]), ("unknown", "UNKNOWN_OUTCOME"), result)
        okx = [line for line in self.wire()[start:] if line["id"] == "okx"]
        order = [(line["method"], line["path"]) for line in okx]
        post = order.index(("POST", "/api/v5/asset/withdrawal"))
        before = order[:post]
        # Read twice (before the card, after the approval) in the plan profile, all before the POST.
        self.assertEqual(before.count(("GET", "/api/v5/asset/asset-valuation")), 2, order)
        self.assertGreaterEqual(before.count(("GET", "/api/v5/asset/currencies")), 2, order)
        self.assertIn(
            {"ccy": "USD"},
            [line["query"] for line in okx[:post] if line["path"] == "/api/v5/asset/asset-valuation"],
        )
        self.assertEqual(order[post + 1 :], [])

    def test_real_okx_quota_used_while_the_card_is_open_sends_nothing(self):
        def while_open(_params):
            answer = real_venue_answers.okx()["/api/v5/asset/currencies"]
            for row in answer["data"]:
                row["usedWdQuota"] = "1"
            self.set_answer("okx", "/api/v5/asset/currencies", answer)
            return "approve"

        host, body = self.okx_plan([while_open])
        result, _, _ = host.tool_full("fundkit_transfer_confirm", {"planId": body["planId"]}, timeout=240)
        self.assertEqual((result["status"], result["reason"]), ("not-sent", "SOURCE_RECHECK_FAILED"), result)
        self.assertEqual(result["when"], "after the approval", result)
        self.assertTrue(result["detail"].startswith("WITHDRAW_QUOTA_CHANGED"), result)
        self.assertEqual(len(host.cards), 1)
        self.assertEqual(self.posts(), [])

    # Round 18: the funding wallet's free USDT comes from a third fresh, scoped asset/balances snapshot.
    OKX_BALANCES = "/api/v5/asset/balances"

    @staticmethod
    def okx_funding_row(bal: str, avail: str, tag: str) -> dict:
        return {
            "code": "0",
            "msg": tag,
            "data": [{"ccy": "USDT", "bal": bal, "frozenBal": "0", "availBal": avail}],
        }

    def okx_third(self, third: dict, *, evaluations: int, tag: str) -> None:
        """Each source evaluation answers two healthy 812.44/812.44 rows (the valuation bracket), then
        `third`; the recorder keys by path, so a fourth or unscoped read would take the next item."""
        healthy = self.okx_funding_row(real_venue_answers.FREE, real_venue_answers.FREE, tag)
        self.set_answer("okx", self.OKX_BALANCES, {"__sequence": [healthy, healthy, third] * evaluations})

    def okx_balance_queries(self, start: int) -> list[dict]:
        return [line["query"] for line in self.requests_of("okx", self.OKX_BALANCES)[start:]]

    def test_real_okx_contradictory_third_snapshot_holds_at_prepare(self):
        host = self.host()
        start = len(self.requests_of("okx", self.OKX_BALANCES))
        self.okx_third(
            self.okx_funding_row("1", real_venue_answers.FREE, "prepare"), evaluations=1, tag="prepare"
        )
        body, is_error, _ = host.tool_full(
            "fundkit_transfer_prepare",
            {"from": "okx", "to": "binance", "amount": "25", "network": "BEP20"},
            timeout=240,
        )
        self.assertFalse(is_error, body)
        self.assertEqual(body["status"], "hold", body)
        self.assertEqual([reason["code"] for reason in body["reasons"]], ["WITHDRAW_QUOTA_UNREADABLE"], body)
        self.assertIn(f"availBal {real_venue_answers.FREE} above bal 1", body["reasons"][0]["detail"], body)
        # Exactly three reads, each fundkit's own scoped one: no unified (unscoped) fetchBalance.
        self.assertEqual(self.okx_balance_queries(start), [{"ccy": "USDT"}] * 3)
        self.assertEqual(self.posts(), [])

    def okx_third_around_the_card(self, bal: str, avail: str, *, inner: str, detail: str | None = None):
        """The third snapshot turns to (bal, avail) before the card (no card), then, on a fresh plan,
        while the card is open (one card): never sent, every read scoped, nothing past the third."""

        def change(tag):
            self.okx_third(self.okx_funding_row(bal, avail, tag), evaluations=1, tag=tag)

        self.okx_change_around_the_card(change, inner=inner, detail=detail, reads=3)

    def okx_change_around_the_card(self, change, *, inner: str, detail: str | None, reads: int):
        """`change(tag)` applied before the card (no card), then, on a fresh plan, while the card is open
        (one card): never sent; the failing evaluation makes `reads` scoped asset/balances reads."""
        route = {"from": "okx", "to": "binance", "amount": "25", "network": "BEP20"}

        def while_open(_params):
            change("after")
            return "approve"

        # One host for both cases: only the case after the approval reaches a card.
        host = self.host(decisions=[while_open])
        try:
            for when in ("before the card", "after the approval"):
                with self.subTest(when=when):
                    self.restore_answers()
                    cards = len(host.cards)
                    body, is_error, _ = host.tool_full("fundkit_transfer_prepare", route, timeout=240)
                    self.assertFalse(is_error, body)
                    self.assertEqual(body["status"], "ready", body)
                    self.assertEqual(
                        body["plan"]["available"], f"{real_venue_answers.FREE} USDT in funding", body["plan"]
                    )
                    if when == "before the card":
                        change("before")
                    start = len(self.requests_of("okx", self.OKX_BALANCES))
                    result, is_error, _ = host.tool_full(
                        "fundkit_transfer_confirm", {"planId": body["planId"]}, timeout=240
                    )
                    self.assertFalse(is_error, result)
                    self.assertEqual(
                        (result["status"], result["reason"]), ("not-sent", "SOURCE_RECHECK_FAILED"), result
                    )
                    self.assertEqual(result["when"], when, result)
                    self.assertTrue(result["detail"].startswith(inner), result)
                    if detail:
                        self.assertIn(detail, result["detail"], result)
                    self.assertEqual(len(host.cards) - cards, 0 if when == "before the card" else 1)
                    # Before the card: one evaluation; after the approval: the healthy recheck before the
                    # card, then the failing one. Every read scoped, none after the failing one.
                    self.assertEqual(
                        self.okx_balance_queries(start),
                        [{"ccy": "USDT"}] * (reads if when == "before the card" else 3 + reads),
                    )
            self.assertEqual(self.posts(), [])
        finally:
            # Closed even when a case fails, so a later call (another observation) can connect.
            host.close()

    def test_real_okx_contradictory_third_snapshot_around_the_card_sends_nothing(self):
        self.okx_third_around_the_card(
            "1",
            real_venue_answers.FREE,
            inner="WITHDRAW_QUOTA_UNREADABLE",
            detail=f"availBal {real_venue_answers.FREE} above bal 1",
        )

    def test_real_okx_valid_third_snapshot_is_shown_and_covers_the_debit(self):
        self.okx_third(self.okx_funding_row("50", "50", "50/50"), evaluations=3, tag="50/50")
        start = len(self.requests_of("okx", self.OKX_BALANCES))
        host, body = self.okx_plan(["approve"])
        self.assertEqual(body["plan"]["available"], "50 USDT in funding", body["plan"])
        # OKX's fee model is unconfirmed: the debit is 25 or 25 + 0.02.
        self.assertEqual(body["plan"]["debit"], "25\u201325.02", body["plan"])
        result, _, _ = host.tool_full("fundkit_transfer_confirm", {"planId": body["planId"]}, timeout=240)
        # Both rechecks passed: the recorder refused the one withdrawal ccxt built (nothing is sent).
        self.assertEqual((result["status"], result["reason"]), ("unknown", "UNKNOWN_OUTCOME"), result)
        self.assertEqual(len(host.cards), 1)
        self.assertEqual(self.okx_balance_queries(start), [{"ccy": "USDT"}] * 9)
        withdrawals = [line for line in self.posts() if line["path"] == "/api/v5/asset/withdrawal"]
        self.assertEqual(len(withdrawals), 1, self.posts())

    def test_real_okx_short_third_snapshot_is_insufficient_at_every_boundary(self):
        host = self.host()
        self.okx_third(self.okx_funding_row("1", "1", "1/1 prepare"), evaluations=1, tag="1/1 prepare")
        body, _, _ = host.tool_full(
            "fundkit_transfer_prepare",
            {"from": "okx", "to": "binance", "amount": "25", "network": "BEP20"},
            timeout=240,
        )
        self.assertEqual(body["status"], "hold", body)
        self.assertEqual([reason["code"] for reason in body["reasons"]], ["INSUFFICIENT_BALANCE"], body)
        self.assertIn("funding 1", body["reasons"][0]["detail"], body)
        self.assertEqual(self.posts(), [])
        host.close()
        self.okx_third_around_the_card("1", "1", inner="INSUFFICIENT_BALANCE", detail="funding 1")

    def test_real_okx_malformed_and_empty_third_snapshots(self):
        row = self.okx_funding_row(real_venue_answers.FREE, real_venue_answers.FREE, "")["data"][0]
        cases = {
            "availBal not a decimal": (
                {"code": "0", "data": [{**row, "availBal": "812.44x"}]},
                "WITHDRAW_QUOTA_UNREADABLE",
            ),
            "error code": (
                {"code": "50011", "msg": "Too Many Requests", "data": []},
                "WITHDRAW_QUOTA_UNREADABLE",
            ),
            "two USDT rows": ({"code": "0", "data": [row, row]}, "WITHDRAW_QUOTA_UNREADABLE"),
            # The documented empty answer: no USDT row is no USDT.
            "empty": ({"code": "0", "msg": "", "data": []}, "INSUFFICIENT_BALANCE"),
        }
        host = self.host()
        for name, (third, code) in cases.items():
            with self.subTest(case=name):
                start = len(self.requests_of("okx", self.OKX_BALANCES))
                self.okx_third({**third, "msg": name}, evaluations=1, tag=name)
                body, _, _ = host.tool_full(
                    "fundkit_transfer_prepare",
                    {"from": "okx", "to": "binance", "amount": "25", "network": "BEP20"},
                    timeout=240,
                )
                self.assertEqual(body["status"], "hold", body)
                self.assertEqual([reason["code"] for reason in body["reasons"]], [code], body)
                self.assertEqual(self.okx_balance_queries(start), [{"ccy": "USDT"}] * 3)
        self.assertEqual(self.posts(), [])

    # Round 19: every asset/balances snapshot is validated whole; no row is filtered away.
    def okx_with_companion(self, observation: int, tag: str, *, first: bool = False) -> None:
        """Valid 812.44 brackets and a valid fresh 50/50 third, with the unlabeled companion row beside
        the USDT row of `observation` (1 and 2 bracket the valuation, 3 is the wallet)."""
        free = real_venue_answers.FREE
        companion = {"bal": "1", "availBal": "1"}  # no ccy
        evaluation = [
            self.okx_funding_row(free, free, tag),
            self.okx_funding_row(free, free, tag),
            self.okx_funding_row("50", "50", tag),
        ]
        answer = evaluation[observation - 1]
        answer["data"] = [companion, *answer["data"]] if first else [*answer["data"], companion]
        self.set_answer("okx", self.OKX_BALANCES, {"__sequence": evaluation})

    def okx_prepare_25(self, host) -> dict:
        body, is_error, _ = host.tool_full(
            "fundkit_transfer_prepare",
            {"from": "okx", "to": "binance", "amount": "25", "network": "BEP20"},
            timeout=240,
        )
        self.assertFalse(is_error, body)
        return body

    def test_real_okx_unlabeled_companion_row_holds_in_every_observation(self):
        host = self.host()
        for observation, first in ((1, False), (2, False), (3, False), (3, True)):
            with self.subTest(observation=observation, companion_first=first):
                start = len(self.requests_of("okx", self.OKX_BALANCES))
                self.okx_with_companion(observation, f"obs {observation}", first=first)
                body = self.okx_prepare_25(host)
                self.assertEqual(body["status"], "hold", body)
                self.assertEqual([r["code"] for r in body["reasons"]], ["WITHDRAW_QUOTA_UNREADABLE"], body)
                self.assertIn("2 rows", body["reasons"][0]["detail"], body)
                # The evaluation stops at the snapshot that holds; every read scoped.
                self.assertEqual(self.okx_balance_queries(start), [{"ccy": "USDT"}] * observation)
        self.assertEqual(self.posts(), [])

    def test_real_okx_unlabeled_companion_row_around_the_card_sends_nothing(self):
        for observation in (1, 2, 3):
            with self.subTest(observation=observation):
                self.okx_change_around_the_card(
                    lambda tag, observation=observation: self.okx_with_companion(observation, tag),
                    inner="WITHDRAW_QUOTA_UNREADABLE",
                    detail="2 rows",
                    reads=observation,
                )
        self.assertEqual(self.posts(), [])

    def test_real_okx_third_snapshot_shapes(self):
        usdt = self.okx_funding_row("50", "50", "")["data"][0]
        btc = {"ccy": "BTC", "bal": "1", "availBal": "1"}
        cases = {
            "BTC row after": ([usdt, btc], "WITHDRAW_QUOTA_UNREADABLE"),
            "null row before": ([None, usdt], "WITHDRAW_QUOTA_UNREADABLE"),
            "BTC alone": ([{**btc, "bal": "50", "availBal": "50"}], "WITHDRAW_QUOTA_UNREADABLE"),
            "ccy absent": ([{"bal": "50", "availBal": "50"}], "WITHDRAW_QUOTA_UNREADABLE"),
            "ccy padded": ([{**usdt, "ccy": " USDT"}], "WITHDRAW_QUOTA_UNREADABLE"),
            "ccy lower case": ([{**usdt, "ccy": "usdt"}], "WITHDRAW_QUOTA_UNREADABLE"),
            "ccy a number": ([{**usdt, "ccy": 1}], "WITHDRAW_QUOTA_UNREADABLE"),
            "row not an object": (["USDT"], "WITHDRAW_QUOTA_UNREADABLE"),
            "contradictory": (
                [{**usdt, "bal": "1", "availBal": real_venue_answers.FREE}],
                "WITHDRAW_QUOTA_UNREADABLE",
            ),
            "short 1/1": ([{**usdt, "bal": "1", "availBal": "1"}], "INSUFFICIENT_BALANCE"),
            # A valid row with unused fields is its figure, shown against the 812.44 brackets.
            "fresh, unused fields": ([{**usdt, "uTime": "1764300000000", "note": None}], "ready"),
        }
        host = self.host()
        for name, (data, expected) in cases.items():
            with self.subTest(case=name):
                start = len(self.requests_of("okx", self.OKX_BALANCES))
                self.okx_third({"code": "0", "msg": name, "data": data}, evaluations=1, tag=name)
                body = self.okx_prepare_25(host)
                if expected == "ready":
                    self.assertEqual(body["status"], "ready", body)
                    self.assertEqual(body["plan"]["available"], "50 USDT in funding", body["plan"])
                    self.assertIn(f"availBal {real_venue_answers.FREE}", body["plan"]["withdrawQuota"])
                else:
                    self.assertEqual(body["status"], "hold", body)
                    self.assertEqual([r["code"] for r in body["reasons"]], [expected], body)
                self.assertEqual(self.okx_balance_queries(start), [{"ccy": "USDT"}] * 3)
        self.assertEqual(self.posts(), [])

    # Round 20: asset-valuation?ccy=USD must answer exactly one usable aggregate.
    OKX_VALUATION = "/api/v5/asset/asset-valuation"

    @staticmethod
    def okx_aggregate(funding: str) -> dict:
        return {
            "details": {"classic": "0", "earn": "0", "funding": funding, "trading": "0"},
            "totalBal": funding,
            "ts": "1764300000000",
        }

    def okx_arbiter(self, valuation, *, trading: dict | None = None) -> None:
        """The arbiter's figures: 100 USDT in funding, 50.00 USD quota, 0.00 used; `valuation` is the
        `data` list of a successful asset-valuation answer, or a whole answer (a dict)."""
        self.set_answer(
            "okx", "/api/v5/asset/currencies", self.okx_currencies(wdQuota="50.00", usedWdQuota="0.00")
        )
        self.set_answer("okx", self.OKX_BALANCES, self.okx_funding_row("100", "100", "arbiter"))
        answer = valuation if isinstance(valuation, dict) else {"code": "0", "msg": "", "data": valuation}
        self.set_answer("okx", self.OKX_VALUATION, answer)
        if trading is not None:
            self.set_answer("okx", "/api/v5/account/balance", trading)

    def okx_withdrawal_posts(self) -> list[dict]:
        return [line for line in self.posts() if line["path"] == "/api/v5/asset/withdrawal"]

    def test_real_okx_valuation_aggregates_and_controls_at_prepare(self):
        hundred, three = self.okx_aggregate("100.00"), self.okx_aggregate("300.00")
        trading = {
            "code": "0",
            "msg": "",
            "data": [{"details": [{"ccy": "USDT", "eq": "100.00", "eqUsd": "100.00"}], "totalEq": "100.00"}],
        }
        cases = {
            "conflict 100 then 300": ([hundred, three], None, "WITHDRAW_QUOTA_UNREADABLE"),
            "conflict 300 then 100": ([three, hundred], None, "WITHDRAW_QUOTA_UNREADABLE"),
            "conflict 300 then 100 with trading": ([three, hundred], trading, "WITHDRAW_QUOTA_UNREADABLE"),
            "identical pair": ([hundred, hundred], None, "WITHDRAW_QUOTA_UNREADABLE"),
            "null companion before": ([None, hundred], None, "WITHDRAW_QUOTA_UNREADABLE"),
            "malformed companion after": ([hundred, {"details": {}}], None, "WITHDRAW_QUOTA_UNREADABLE"),
            "empty": ([], None, "WITHDRAW_QUOTA_UNREADABLE"),
            "failed read": (
                {"__throw": "ExchangeError", "message": "okx 50000 valuation"},
                trading,
                "WITHDRAW_QUOTA_UNREADABLE",
            ),
            "valid 100 (control)": ([hundred], None, ("ready", "49.475252474752 USDT")),
            "valid 300 (control)": ([three], None, "WITHDRAW_QUOTA_UNPROVEN"),
            "valid 300 with trading 100.00 (control)": ([three], trading, ("ready", "49.9700049995 USDT")),
        }
        host = self.host()
        try:
            for name, (valuation, extra, expected) in cases.items():
                with self.subTest(case=name):
                    self.restore_answers()
                    self.okx_arbiter(valuation, trading=extra)
                    body = self.okx_prepare_25(host)
                    if isinstance(expected, tuple):
                        self.assertEqual(body["status"], "ready", body)
                        self.assertIn(expected[1], body["plan"]["withdrawQuota"], body["plan"])
                    else:
                        self.assertEqual(body["status"], "hold", body)
                        self.assertEqual([r["code"] for r in body["reasons"]], [expected], body)
        finally:
            host.close()
        self.restore_answers()
        self.assertEqual(self.posts(), [])

    def test_real_okx_conflicting_aggregates_around_the_card_send_nothing(self):
        """The arbiter's two same-timestamp aggregates (100.00, 300.00), in either order, after a plan made
        on the valid 100.00 aggregate alone: before the card (no card) and after the approval (one card),
        not-sent with the inner WITHDRAW_QUOTA_UNREADABLE and no withdrawal POST."""
        hundred, three = self.okx_aggregate("100.00"), self.okx_aggregate("300.00")
        for order in ([hundred, three], [three, hundred]):
            label = "100 then 300" if order[0] is hundred else "300 then 100"

            def while_open(_params, order=order):
                self.okx_arbiter(order)
                return "approve"

            host = self.host(decisions=[while_open])
            try:
                for when in ("before the card", "after the approval"):
                    with self.subTest(order=label, when=when):
                        self.restore_answers()
                        self.okx_arbiter([hundred])
                        cards = len(host.cards)
                        posts = len(self.okx_withdrawal_posts())
                        body = self.okx_prepare_25(host)
                        self.assertEqual(body["status"], "ready", body)
                        self.assertIn("49.475252474752 USDT", body["plan"]["withdrawQuota"], body["plan"])
                        if when == "before the card":
                            self.okx_arbiter(order)
                        result, is_error, _ = host.tool_full(
                            "fundkit_transfer_confirm", {"planId": body["planId"]}, timeout=240
                        )
                        self.assertFalse(is_error, result)
                        outcome = (result["status"], result.get("reason"))
                        self.assertEqual(outcome, ("not-sent", "SOURCE_RECHECK_FAILED"), result)
                        self.assertEqual(result["when"], when, result)
                        self.assertTrue(result["detail"].startswith("WITHDRAW_QUOTA_UNREADABLE"), result)
                        self.assertIn("asset-valuation", result["detail"], result)
                        self.assertEqual(len(host.cards) - cards, 0 if when == "before the card" else 1)
                        self.assertEqual(len(self.okx_withdrawal_posts()), posts)
            finally:
                host.close()
        self.restore_answers()
        self.assertEqual(self.okx_withdrawal_posts(), [])
        self.assertEqual(self.posts(), [])

    def test_real_bitget_bep20_withdrawal_is_never_built(self):
        host = self.host()
        body, _, _ = host.tool_full(
            "fundkit_transfer_prepare",
            {"from": "bitget", "to": "okx", "amount": "25", "network": "BEP20"},
            timeout=240,
        )
        self.assertEqual(body["status"], "hold", body)
        self.assertEqual([reason["code"] for reason in body["reasons"]], ["OUTBOUND_CHAIN_UNVERIFIED"])
        self.assertEqual(self.posts(), [])

    def test_real_whitebit_long_public_lists_are_narrowed_before_serialization(self):
        """600 other currencies (about 206 KB of fee rows) around the USDT rows: both directions plan."""
        assets = {"USDT": whitebit_asset()}
        fees = {f"USDT ({code})": whitebit_fee_row(code) for code in ("TRC20", "BEP20", "ERC20", "TON")}
        for index in range(600):
            ticker = f"TKN{index:04d}"
            assets[ticker] = whitebit_asset(name=f"Token {index}")
            fees[f"{ticker} (ERC20)"] = whitebit_fee_row("ERC20", ticker=ticker, name=f"Token {index}")
        # The USDT rows last, after every other currency, in both lists.
        assets = dict(sorted(assets.items(), key=lambda item: item[0] == "USDT"))
        fees = dict(sorted(fees.items(), key=lambda item: item[0].startswith("USDT (")))
        self.assertGreater(len(json.dumps(fees)), 200_000)
        self.set_answer("whitebit", "/api/v4/public/assets", assets)
        self.set_answer("whitebit", "/api/v4/public/fee", fees)
        host = self.host()
        for source, destination in (("whitebit", "binance"), ("okx", "whitebit")):
            with self.subTest(route=(source, destination)):
                body, is_error, _ = host.tool_full(
                    "fundkit_transfer_prepare",
                    {"from": source, "to": destination, "amount": "25", "network": "BEP20"},
                    timeout=240,
                )
                self.assertFalse(is_error, body)
                self.assertEqual(body["status"], "ready", body)
        address, is_error, _ = host.tool_full(
            "fundkit_deposit_address", {"exchange": "whitebit", "network": "BEP20"}, timeout=240
        )
        self.assertFalse(is_error, address)
        self.assertEqual(address["status"], "verified", address)
        # The full lists were read from WhiteBIT (plain GETs); nothing was written.
        self.assertTrue(self.requests_of("whitebit", "/api/v4/public/fee"))
        self.assertTrue(self.requests_of("whitebit", "/api/v4/public/assets"))
        self.assertEqual(self.posts(), [])

    def test_real_new_source_reads_go_out_with_their_documented_parameters(self):
        """OKX valuation, KuCoin withdrawal quota and Gate saved addresses: plain signed GETs, scoped."""
        host = self.host()
        for source in ("okx", "kucoin", "gate"):
            with self.subTest(source=source):
                body, is_error, _ = host.tool_full(
                    "fundkit_transfer_prepare",
                    {"from": source, "to": "binance", "amount": "25", "network": "BEP20"},
                    timeout=240,
                )
                self.assertFalse(is_error, body)
                self.assertEqual(body["status"], "ready", body)
        expected = [
            ("okx", "/api/v5/asset/asset-valuation", {"ccy": "USD"}),
            ("okx", "/api/v5/asset/balances", {"ccy": "USDT"}),
            ("okx", "/api/v5/account/balance", {"ccy": "USDT"}),
            ("kucoin", "/api/v1/withdrawals/quotas", {"currency": "USDT", "chain": "bsc"}),
            (
                "gate",
                "/api/v4/wallet/saved_address",
                {"currency": "USDT", "chain": "BSC", "limit": "100", "page": "1"},
            ),
        ]
        for venue, path, query in expected:
            with self.subTest(path=path):
                lines = self.requests_of(venue, path)
                self.assertTrue(lines, path)
                self.assertEqual({line["method"] for line in lines}, {"GET"})
                # fundkit's own scoped read (ccxt's fetchBalance also reads asset/balances unscoped).
                self.assertIn(query, [line["query"] for line in lines])
        self.assertEqual(self.posts(), [])

    def test_real_gate_saved_address_book_is_read_across_its_pages(self):
        """Gate answers at most 100 saved addresses per page: the recipient on page 2 is found, and the
        same entry on two pages holds."""
        saved = real_venue_answers.gate()["/api/v4/wallet/saved_address"]
        binance = next(row for row in saved if row["chain"] == "BSC" and row["name"] == "binance BEP20")
        filler = gate_filler_rows("BEP20", 100)
        host = self.host()
        for name, pages, expected in (
            ("recipient only on page 2", {"1": filler, "2": saved}, ("ready", None)),
            (
                "recipient on page 1 and page 2",
                {"1": [binance, *filler[:99]], "2": saved},
                ("hold", "AMBIGUOUS_ROWS"),
            ),
        ):
            with self.subTest(case=name):
                self.set_answer(
                    "gate", "/api/v4/wallet/saved_address", {"__byQuery": "page", "answers": pages}
                )
                before = len(self.requests_of("gate", "/api/v4/wallet/saved_address"))
                body, _, _ = host.tool_full(
                    "fundkit_transfer_prepare",
                    {"from": "gate", "to": "binance", "amount": "25", "network": "BEP20"},
                    timeout=240,
                )
                codes = [reason["code"] for reason in body.get("reasons", [])]
                self.assertEqual((body.get("status"), codes[0] if codes else None), expected, body)
                lines = self.requests_of("gate", "/api/v4/wallet/saved_address")[before:]
                self.assertEqual(
                    [line["query"] for line in lines][:2],
                    [
                        {"currency": "USDT", "chain": "BSC", "limit": "100", "page": page}
                        for page in ("1", "2")
                    ],
                )
                self.assertEqual({line["method"] for line in lines}, {"GET"})
        self.assertEqual(self.posts(), [])

    def test_real_gate_parser_rejection_of_a_failed_row_is_the_only_cross_check_exception(self):
        """Round 15: the pinned parser's rejection of another entry Gate marks obtain_failed "1" lets the
        raw row stand alone; the same rejection of an entry without that marker holds."""
        path = "/api/v4/wallet/deposit_address"
        base = real_venue_answers.gate()[path]
        failed = {**base["multichain_addresses"][0], "chain": "TRX", "address": "", "obtain_failed": "1"}
        unmarked = {key: value for key, value in failed.items() if key != "obtain_failed"}
        host = self.host()
        for name, extra, verified in (
            ('marked "1"', failed, True),
            ("marker missing", unmarked, False),
            ('marked "0"', {**failed, "obtain_failed": "0"}, False),
        ):
            with self.subTest(case=name):
                rows = [row for row in base["multichain_addresses"] if row["chain"] != "TRX"] + [extra]
                self.set_answer("gate", path, {**base, "multichain_addresses": rows})
                body, is_error, _ = host.tool_full(
                    "fundkit_deposit_address", {"exchange": "gate", "network": "BEP20"}, timeout=180
                )
                if verified:
                    self.assertFalse(is_error, body)
                    self.assertEqual(body["address"], venue_address("gate", "BEP20"))
                    self.assertNotIn("fetchDepositAddress", body["source"]["reads"])
                else:
                    self.assertTrue(is_error, body)
                    self.assertEqual(body["error"], "EXCHANGE_ERROR", body)
                    self.assertIn("gate address is undefined", body["message"], body)
                    self.assertIsNone(body["address"])
        self.assertEqual(self.posts(), [])

    # ----------------------------------------------------------------- the shared final recheck

    def restore_answers(self) -> None:
        (self.home / "recorder-venues.json").write_text(json.dumps(real_venue_answers.all_answers()))

    def okx_currencies(self, **fields) -> dict:
        answer = real_venue_answers.okx()["/api/v5/asset/currencies"]
        for row in answer["data"]:
            if row["chain"] == "USDT-BSC":
                row.update(fields)
        return answer

    def test_real_read_failures_before_the_withdrawal_are_a_definite_not_sent(self):
        """A rate-limited OKX read before the card or after the approval: not-sent, no second card,
        no POST, the same answer on a retry, and the broker keeps serving."""
        rate_limited = {"__throw": "RateLimitExceeded", "message": "okx 50011 Too Many Requests"}
        paths = ("/api/v5/asset/currencies", "/api/v5/asset/balances")

        def failing(path):
            def while_open(_params):
                self.set_answer("okx", path, rate_limited)
                return "approve"

            return while_open

        # One host for every case (its cards are consumed only by the cases that reach a card).
        host = self.host(decisions=[failing(path) for path in paths])
        route = {"from": "okx", "to": "binance", "amount": "25", "network": "BEP20"}
        for path in paths:
            for when in ("before the card", "after the approval"):
                with self.subTest(path=path, when=when):
                    self.restore_answers()
                    cards = len(host.cards)
                    body, _, _ = host.tool_full("fundkit_transfer_prepare", route, timeout=240)
                    self.assertEqual(body.get("status"), "ready", body)
                    if when == "before the card":
                        self.set_answer("okx", path, rate_limited)
                    result, is_error, _ = host.tool_full(
                        "fundkit_transfer_confirm", {"planId": body["planId"]}, timeout=240
                    )
                    self.assertFalse(is_error, result)
                    self.assertEqual(
                        (result["status"], result["reason"]), ("not-sent", "SOURCE_RECHECK_FAILED"), result
                    )
                    self.assertEqual(result["when"], when, result)
                    self.assertTrue(result["detail"].startswith("RATE_LIMITED"), result)
                    shown = 0 if when == "before the card" else 1
                    self.assertEqual(len(host.cards) - cards, shown)
                    again, _, _ = host.tool_full(
                        "fundkit_transfer_confirm", {"planId": body["planId"]}, timeout=240
                    )
                    self.assertEqual((again["status"], again.get("duplicate")), ("not-sent", True), again)
                    self.assertEqual(len(host.cards) - cards, shown)
                    # The broker still serves the host: a new plan prepares once the venue answers again.
                    self.restore_answers()
                    fresh, _, _ = host.tool_full("fundkit_transfer_prepare", route, timeout=240)
                    self.assertEqual(fresh.get("status"), "ready", fresh)
        self.assertEqual(self.posts(), [])

    def test_real_dropped_limits_while_the_card_is_open_send_nothing(self):
        """A withdrawal maximum, fee rate or deposit cap the venue's answer stops carrying is not "none":
        on the real parser, dropped while the card is open, nothing is sent (on d073c01 the withdrawal POST
        was built)."""
        okx_no_max = self.okx_currencies()
        okx_no_rate = self.okx_currencies()
        for row in okx_no_max["data"]:
            if row["chain"] == "USDT-BSC":
                row.pop("maxWd")
        for row in okx_no_rate["data"]:
            if row["chain"] == "USDT-BSC":
                row.pop("burningFeeRate")
        kucoin_currency = real_venue_answers.kucoin()["/api/v3/currencies/USDT"]
        for chain in kucoin_currency["data"]["chains"]:
            chain.pop("needTag", None)
        whitebit_assets = real_venue_answers.whitebit()["/api/v4/public/assets"]
        whitebit_assets["USDT"]["limits"]["deposit"]["BEP20"]["max"] = "10"
        cases = {
            "OKX maxWd dropped": (
                "okx",
                "binance",
                ("okx", "/api/v5/asset/currencies", okx_no_max),
                "SOURCE_RECHECK_FAILED",
            ),
            "OKX burningFeeRate dropped": (
                "okx",
                "binance",
                ("okx", "/api/v5/asset/currencies", okx_no_rate),
                "SOURCE_RECHECK_FAILED",
            ),
            "KuCoin needTag dropped": (
                "okx",
                "kucoin",
                ("kucoin", "/api/v3/currencies/USDT", kucoin_currency),
                "DESTINATION_RECHECK_FAILED",
            ),
            "WhiteBIT network deposit maximum 10 appears": (
                "okx",
                "whitebit",
                ("whitebit", "/api/v4/public/assets", whitebit_assets),
                "DESTINATION_RECHECK_FAILED",
            ),
        }
        inner_of = {
            "KuCoin needTag dropped": "MEMO_FLAG_UNKNOWN",
            "WhiteBIT network deposit maximum 10 appears": "ABOVE_DEPOSIT_MAX",
        }

        def changing(venue, path, answer):
            def while_open(_params):
                self.set_answer(venue, path, answer)
                return "approve"

            return while_open

        host = self.host(decisions=[changing(*change) for _, _, change, _ in cases.values()])
        for name, (source, destination, _, reason) in cases.items():
            with self.subTest(case=name):
                self.restore_answers()
                cards = len(host.cards)
                body, _, _ = host.tool_full(
                    "fundkit_transfer_prepare",
                    {"from": source, "to": destination, "amount": "25", "network": "BEP20"},
                    timeout=240,
                )
                self.assertEqual(body.get("status"), "ready", body)
                result, _, _ = host.tool_full(
                    "fundkit_transfer_confirm", {"planId": body["planId"]}, timeout=240
                )
                self.assertEqual((result["status"], result["reason"]), ("not-sent", reason), result)
                self.assertEqual(result["when"], "after the approval", result)
                inner = inner_of.get(name, "SOURCE_FIELDS")
                self.assertIn(f"{inner}: ", result["detail"], result)
                self.assertEqual(len(host.cards) - cards, 1)
        self.assertEqual(self.posts(), [])

    def test_real_key_check_failure_before_the_card_is_a_source_recheck_failure(self):
        """The MEXC key check rate-limited between the prepare and the confirm: SOURCE_RECHECK_FAILED
        before the card, no card, no POST, the same answer again, and the next prepare is ready."""
        rate_limited = {"__throw": "RateLimitExceeded", "message": "mexc 429 Too Many Requests"}
        host = self.host(decisions=[])
        route = {"from": "mexc", "to": "okx", "amount": "25", "network": "BEP20"}
        self.restore_answers()
        body, _, _ = host.tool_full("fundkit_transfer_prepare", route, timeout=240)
        self.assertEqual(body.get("status"), "ready", body)
        self.set_answer("mexc", "/api/v3/account", rate_limited)
        result, is_error, _ = host.tool_full(
            "fundkit_transfer_confirm", {"planId": body["planId"]}, timeout=240
        )
        self.assertFalse(is_error, result)
        self.assertEqual((result["status"], result["reason"]), ("not-sent", "SOURCE_RECHECK_FAILED"), result)
        self.assertEqual(result["when"], "before the card", result)
        self.assertTrue(result["detail"].startswith("RATE_LIMITED"), result)
        again, _, _ = host.tool_full("fundkit_transfer_confirm", {"planId": body["planId"]}, timeout=240)
        self.assertEqual((again["status"], again.get("duplicate")), ("not-sent", True), again)
        self.assertEqual(host.cards, [])
        self.restore_answers()
        fresh, _, _ = host.tool_full("fundkit_transfer_prepare", route, timeout=240)
        self.assertEqual(fresh.get("status"), "ready", fresh)
        self.assertEqual(self.posts(), [])

    def test_real_changes_while_the_card_is_open_send_nothing(self):
        mexc_frozen = {**real_venue_answers.mexc()["/api/v3/apiKeyInfo"], "status": "FROZEN"}
        mexc_account = {**real_venue_answers.mexc()["/api/v3/account"], "canDeposit": False}
        kucoin_currency = real_venue_answers.kucoin()["/api/v3/currencies/USDT"]
        for chain in kucoin_currency["data"]["chains"]:
            chain["maxDeposit"] = "1"
        cases = {
            "OKX burningFeeRate 0.1": (
                "okx",
                "binance",
                ("okx", "/api/v5/asset/currencies", self.okx_currencies(burningFeeRate="0.1")),
                ("SOURCE_RECHECK_FAILED", "FEE_NOT_EXACT"),
            ),
            "OKX maxWd 1": (
                "okx",
                "binance",
                ("okx", "/api/v5/asset/currencies", self.okx_currencies(maxWd="1")),
                ("SOURCE_RECHECK_FAILED", "ABOVE_WITHDRAW_MAX"),
            ),
            "MEXC key FROZEN": (
                "mexc",
                "okx",
                ("mexc", "/api/v3/apiKeyInfo", mexc_frozen),
                ("SOURCE_RECHECK_FAILED", "SOURCE_KEY_CANNOT_WITHDRAW"),
            ),
            "KuCoin maxDeposit 1": (
                "okx",
                "kucoin",
                ("kucoin", "/api/v3/currencies/USDT", kucoin_currency),
                ("DESTINATION_RECHECK_FAILED", "ABOVE_DEPOSIT_MAX"),
            ),
            "MEXC canDeposit false": (
                "okx",
                "mexc",
                ("mexc", "/api/v3/account", mexc_account),
                ("DESTINATION_RECHECK_FAILED", "DEPOSIT_DISABLED"),
            ),
        }

        def changing(venue, path, answer):
            def while_open(_params):
                self.set_answer(venue, path, answer)
                return "approve"

            return while_open

        decisions = [changing(*change) for _, _, change, _ in cases.values()] + ["approve"]
        host = self.host(decisions=decisions)
        for name, (source, destination, _, (reason, inner)) in cases.items():
            with self.subTest(case=name):
                self.restore_answers()
                cards = len(host.cards)
                body, _, _ = host.tool_full(
                    "fundkit_transfer_prepare",
                    {"from": source, "to": destination, "amount": "25", "network": "BEP20"},
                    timeout=240,
                )
                self.assertEqual(body.get("status"), "ready", body)
                result, _, _ = host.tool_full(
                    "fundkit_transfer_confirm", {"planId": body["planId"]}, timeout=240
                )
                self.assertEqual((result["status"], result["reason"]), ("not-sent", reason), result)
                self.assertEqual(result["when"], "after the approval", result)
                self.assertIn(inner, result["detail"], result)
                self.assertEqual(len(host.cards) - cards, 1)
        self.assertEqual(self.posts(), [])
        # Unchanged, the same route still reaches the withdrawal, which the recorder refuses: that is an
        # unknown outcome, never reported as not-sent.
        self.restore_answers()
        body, _, _ = host.tool_full(
            "fundkit_transfer_prepare",
            {"from": "okx", "to": "kucoin", "amount": "25", "network": "BEP20"},
            timeout=240,
        )
        self.assertEqual(body.get("status"), "ready", body)
        result, _, _ = host.tool_full("fundkit_transfer_confirm", {"planId": body["planId"]}, timeout=240)
        self.assertEqual((result["status"], result["reason"]), ("unknown", "UNKNOWN_OUTCOME"), result)
        self.assertEqual(
            [(line["method"], line["path"]) for line in self.posts()], [("POST", "/api/v5/asset/withdrawal")]
        )

    def test_real_source_debit_into_kucoin_with_its_fee_unknown_builds_each_withdrawal_in_the_ceiling(self):
        """KuCoin's chains as on its live public read (no depositFeeRate, no depositTierFee): from each of
        the seven sources, a 40 USDT source debit reaches one card that says the KuCoin fee and credit
        are unknown, and ccxt builds the withdrawal for the amount the source's own fee model allows
        inside 40 (the recorder refuses it: never sent). A withdrawal amount still holds there."""
        ru = "Комиссия KuCoin неизвестна. Сумма зачисления не подтверждена."
        answers = real_venue_answers.all_answers()
        for path in ("/api/v3/currencies/USDT", "/api/v3/currencies"):
            data = answers["kucoin"][path]["data"]
            for currency in data if isinstance(data, list) else [data]:
                for chain in currency["chains"]:
                    chain.pop("depositFeeRate", None)
                    chain.pop("depositTierFee", None)
        # Binance as a source needs its spot wallet (GET /api/v3/account, Binance's documented shape).
        answers["binance"] = {
            "/api/v3/account": {
                "canTrade": True,
                "canWithdraw": True,
                "canDeposit": True,
                "updateTime": 1764400000000,
                "accountType": "SPOT",
                "balances": [{"asset": "USDT", "free": "300", "locked": "0"}],
                "permissions": ["SPOT"],
            }
        }
        (self.home / "recorder-venues.json").write_text(json.dumps(answers))
        # source, network, withdrawal path, the field ccxt puts the amount in, the source's fee model
        cases = [
            ("okx", "BEP20", "/api/v5/asset/withdrawal", "amt", "unconfirmed"),
            ("gate", "BEP20", "/api/v4/withdrawals", "amount", "unconfirmed"),
            ("mexc", "BEP20", "/api/v3/capital/withdraw", "amount", "unconfirmed"),
            ("whitebit", "BEP20", "/api/v4/main-account/withdraw", "amount", "included"),
            ("bitget", "TON", "/api/v3/account/withdrawal", "size", "unconfirmed"),
            ("bybit", "BEP20", "/v5/asset/withdraw/create", "amount", "on top"),
            ("binance", "BEP20", "/sapi/v1/capital/withdraw/apply", "amount", "unconfirmed"),
        ]
        host = self.host(decisions=["approve"] * len(cases))
        for source, code, path, field, model in cases:
            with self.subTest(source=source):
                # KuCoin's address answer for the case's chain (the recorder answers by path).
                address_path = "/api/v3/deposit-addresses"
                self.set_answer("kucoin", address_path, real_venue_answers.kucoin(code)[address_path])
                held, _, _ = host.tool_full(
                    "fundkit_transfer_prepare",
                    {"from": source, "to": "kucoin", "amount": "40", "network": code},
                    timeout=240,
                )
                self.assertEqual([r["code"] for r in held.get("reasons", [])], ["DEPOSIT_FEE_UNKNOWN"], held)
                posts_before = len(self.posts())
                body, is_error, _ = host.tool_full(
                    "fundkit_transfer_prepare",
                    {"from": source, "to": "kucoin", "amount": "40", "amountType": "debit", "network": code},
                    timeout=240,
                )
                self.assertFalse(is_error, body)
                self.assertEqual(body.get("status"), "ready", body)
                self.assertTrue(body["depositFeeNotice"]["ru"].startswith(ru), body)
                plan_file = self.home / f".local/state/fundkit/plans/{body['planId']}.json"
                stored = json.loads(plan_file.read_text())
                fee, amount = Decimal(stored["fee"]["value"]), Decimal(stored["amount"])
                self.assertEqual(stored["fee"]["model"], model)
                self.assertEqual(amount, Decimal("40") if model == "included" else Decimal("40") - fee)
                self.assertEqual(stored["credit"], {"status": "unknown", "min": None, "max": None})
                cards = len(host.cards)
                result, _, _ = host.tool_full(
                    "fundkit_transfer_confirm", {"planId": body["planId"]}, timeout=240
                )
                self.assertEqual(len(host.cards), cards + 1, result)
                card = host.cards[-1]["message"]
                self.assertIn(ru, card)
                self.assertIn("Arrives: unknown (KuCoin deposit fee unknown)", card)
                own = [line for line in self.posts()[posts_before:] if line["id"] == source]
                # Binance's funding-wallet read is a POST too (refused here, so that wallet is unreadable).
                reads = {"/sapi/v1/asset/get-funding-asset"} if source == "binance" else set()
                self.assertEqual({line["path"] for line in own} - reads, {path}, result)
                posts = [line for line in own if line["path"] == path]
                self.assertEqual(len(posts), 1, result)
                body_text = posts[0]["body"]
                if not body_text:
                    built = posts[0]["query"]
                elif body_text.startswith("{"):
                    built = json.loads(body_text)
                else:  # Binance signs a form-encoded body
                    built = dict(urllib.parse.parse_qsl(body_text))
                self.assertEqual(Decimal(str(built[field])), amount, built)
                self.assertIn(venue_address("kucoin", code), json.dumps(built))
                self.assertEqual((result["status"], result["reason"]), ("unknown", "UNKNOWN_OUTCOME"), result)
                self.assertEqual(result["credit"]["status"], "unknown", result)
        self.assert_no_files_with_secrets()

    def test_real_kucoin_cap_binds_the_deposit_before_a_known_fee(self):
        """Round 13: KuCoin's maxDeposit binds the deposit reaching its address before its fee, also with
        a known rate. A 40 USDT OKX debit with KuCoin's BEP20 rate 0.01: a cap just under the largest
        deposit appearing while the card is open sends nothing (the credit after the fee is below the cap,
        and before the fix the withdrawal POST was built); the same cap at prepare holds."""
        answers = real_venue_answers.all_answers()
        for chain in answers["kucoin"]["/api/v3/currencies/USDT"]["data"]["chains"]:
            if chain["chainId"] == "bsc":
                chain["depositFeeRate"] = "0.01"
                chain["depositTierFee"] = None
        (self.home / "recorder-venues.json").write_text(json.dumps(answers))
        capped = copy.deepcopy(answers["kucoin"]["/api/v3/currencies/USDT"])
        plan_box = {}

        def cap_appears(_params):
            stored = json.loads(plan_box["file"].read_text())
            high = Decimal(stored["onChain"]["max"])
            self.assertLess(Decimal(stored["credit"]["max"]), high - Decimal("0.000001"))
            for chain in capped["data"]["chains"]:
                if chain["chainId"] == "bsc":
                    chain["maxDeposit"] = str(high - Decimal("0.000001"))
            self.set_answer("kucoin", "/api/v3/currencies/USDT", capped)
            return "approve"

        host = self.host(decisions=[cap_appears])
        args = {"from": "okx", "to": "kucoin", "amount": "40", "amountType": "debit", "network": "BEP20"}
        body, _, _ = host.tool_full("fundkit_transfer_prepare", args, timeout=240)
        self.assertEqual(body.get("status"), "ready", body)
        plan_box["file"] = self.home / f".local/state/fundkit/plans/{body['planId']}.json"
        result, _, _ = host.tool_full("fundkit_transfer_confirm", {"planId": body["planId"]}, timeout=240)
        self.assertEqual(
            (result["status"], result["reason"]), ("not-sent", "DESTINATION_RECHECK_FAILED"), result
        )
        self.assertEqual(result["when"], "after the approval", result)
        self.assertIn("ABOVE_DEPOSIT_MAX: ", result["detail"], result)
        self.assertEqual(len(host.cards), 1)
        self.assertEqual(self.posts(), [])
        held, _, _ = host.tool_full("fundkit_transfer_prepare", args, timeout=240)
        self.assertEqual([r["code"] for r in held.get("reasons", [])], ["ABOVE_DEPOSIT_MAX"], held)
        self.assertEqual(self.posts(), [])

    def test_real_malformed_arguments_reach_no_venue(self):
        """Round 13: an amountType that is null or a list, or a misspelt amount_type, is refused before any
        request reaches a venue on the real parser."""
        host = self.host(decisions=[])
        before = len(self.wire())
        for args, code in (
            ({"from": "okx", "to": "kucoin", "amount": "40", "amountType": None}, "AMOUNT_TYPE_INVALID"),
            ({"from": "okx", "to": "kucoin", "amount": "40", "amountType": ["debit"]}, "AMOUNT_TYPE_INVALID"),
            ({"from": "okx", "to": "kucoin", "amount": "40", "amount_type": "debit"}, "ARGS_INVALID"),
        ):
            with self.subTest(args=args):
                body, is_error, _ = host.tool_full("fundkit_transfer_prepare", args, timeout=120)
                self.assertTrue(is_error, body)
                self.assertEqual(body["error"], code, body)
        self.assertEqual(len(self.wire()), before)

    # ----------------------------------------------------------------- round 17 (pinned parser)

    def real_lookup(self, host, venue: str, code: str) -> tuple[dict, bool]:
        body, is_error, _ = host.tool_full(
            "fundkit_deposit_address", {"exchange": venue, "network": code}, timeout=180
        )
        return body, is_error

    def real_prepare(self, host, source: str, destination: str, network: str = "BEP20") -> dict:
        body, is_error, _ = host.tool_full(
            "fundkit_transfer_prepare",
            {"from": source, "to": destination, "amount": "25", "network": network},
            timeout=240,
        )
        self.assertFalse(is_error, body)
        return body

    def test_real_okx_funding_snapshot_keeps_available_within_the_balance(self):
        """Ruling 1: an asset/balances snapshot with availBal above bal proves no availability, no quota."""
        path = "/api/v5/asset/balances"
        base = real_venue_answers.okx()[path]
        free = real_venue_answers.FREE
        host = self.host()
        for name, bal, avail, status in (
            ("availBal above bal", "812.43", "812.44", "hold"),
            ("equal (control)", free, free, "ready"),
            ("below (control)", "900", free, "ready"),
        ):
            with self.subTest(case=name):
                row = {**base["data"][0], "bal": bal, "availBal": avail}
                self.set_answer("okx", path, {**base, "data": [row]})
                body = self.real_prepare(host, "okx", "binance")
                self.assertEqual(body["status"], status, body)
                if status == "hold":
                    self.assertEqual(
                        [r["code"] for r in body["reasons"]], ["WITHDRAW_QUOTA_UNREADABLE"], body
                    )
                    self.assertIn(f"availBal {avail} above bal {bal}", body["reasons"][0]["detail"], body)
        self.restore_answers()
        self.assertEqual(self.posts(), [])

    def test_real_kucoin_quota_chain_names_the_selected_chain(self):
        """Ruling 2: the quota's chain and currencies' chainName, both nonblank strings, exactly equal."""
        path = "/api/v1/withdrawals/quotas"
        host = self.host()
        before = len(self.requests_of("kucoin", path))
        for name, change, expected in (
            ("chain absent", lambda quota: quota.pop("chain"), "SOURCE_FIELDS"),
            ("chain null", lambda quota: quota.update(chain=None), "SOURCE_FIELDS"),
            ("chain blank", lambda quota: quota.update(chain=" "), "SOURCE_FIELDS"),
            ("another chain", lambda quota: quota.update(chain="ERC20"), "WRONG_CHAIN"),
            ("bsc named BEP20 (control)", lambda quota: None, None),
        ):
            with self.subTest(case=name):
                answer = real_venue_answers.kucoin()[path]
                change(answer["data"])
                self.set_answer("kucoin", path, answer)
                body = self.real_prepare(host, "kucoin", "binance")
                if expected:
                    self.assertEqual([r["code"] for r in body.get("reasons", [])], [expected], body)
                else:
                    self.assertEqual(body["status"], "ready", body)
        quota_reads = self.requests_of("kucoin", path)[before:]
        self.assertTrue(quota_reads)
        self.assertEqual(
            {tuple(sorted(r["query"].items())) for r in quota_reads},
            {(("chain", "bsc"), ("currency", "USDT"))},
        )
        self.restore_answers()
        self.assertEqual(self.posts(), [])

    def test_real_okx_gated_row_carries_the_chains_contract_suffix(self):
        """Ruling 3: the gated read (first) and the raw read (second) are two answers of deposit-address; each
        selected BEP20 row must end the BSC contract. BEP20 and ERC20 share one address and verify."""
        path = "/api/v5/asset/deposit-address"
        base = real_venue_answers.okx()[path]

        def answer(ct_addr):
            data = copy.deepcopy(base)
            for row in data["data"]:
                if row["chain"] == "USDT-BSC":
                    if ct_addr is None:
                        row.pop("ctAddr")
                    else:
                        row["ctAddr"] = ct_addr
            return data

        good, wrong, missing = answer(CONTRACTS["BEP20"][-6:]), answer(CONTRACTS["ERC20"][-6:]), answer(None)
        host = self.host()
        for name, first, second, where in (
            ("gated row with the ERC20 suffix", wrong, good, "gated"),
            ("gated row without ctAddr", missing, good, "gated"),
            ("raw row with the ERC20 suffix", good, wrong, "address row"),
            ("raw row without ctAddr", good, missing, "address row"),
        ):
            with self.subTest(case=name):
                self.set_answer("okx", path, {"__sequence": [first, second]})
                body, is_error = self.real_lookup(host, "okx", "BEP20")
                self.assertTrue(is_error, body)
                self.assertEqual(body["error"], "CONTRACT_MISMATCH", body)
                self.assertIn("ctAddr", body["message"], body)
                self.assertIn(where, body["message"], body)
        self.set_answer("okx", path, base)
        self.assertEqual(venue_address("okx", "BEP20"), venue_address("okx", "ERC20"))
        for code in ("BEP20", "ERC20"):
            with self.subTest(case="shared address", network=code):
                body, is_error = self.real_lookup(host, "okx", code)
                self.assertFalse(is_error, body)
                self.assertEqual(body["address"], venue_address("okx", code))
        self.assertEqual(self.posts(), [])

    def test_real_gate_gated_rows_payment_id_is_read_as_strictly_as_the_raw_rows(self):
        """Ruling 4: Gate's raw read (first) and the gated read (second) answer the same endpoint; the gated
        read's own row must carry payment_id as a string equal to the raw row's. The pinned parser leaves the
        unified tag null for a raw "" (no claim); the exact TON memo verifies."""
        path = "/api/v4/wallet/deposit_address"
        base = real_venue_answers.gate()[path]

        def answer(code, value):
            data = copy.deepcopy(base)
            for row in data["multichain_addresses"]:
                if row["chain"] == IDS["gate"][code]:
                    row["payment_id"] = value
            return data

        ton = venue_memo("gate", "TON")
        host = self.host()
        for code, name, value in (
            ("BEP20", "null", None),
            ("BEP20", "a number", 0),
            ("BEP20", "a memo", "12345"),
            ("TON", "padded", f" {ton}"),
            ("TON", "another memo", "1029384757"),
        ):
            with self.subTest(network=code, case=name):
                self.set_answer("gate", path, {"__sequence": [base, answer(code, value)]})
                body, is_error = self.real_lookup(host, "gate", code)
                self.assertTrue(is_error, body)
                self.assertEqual(body["error"], "READS_DISAGREE", body)
                self.assertIn("payment_id", body["message"], body)
        self.set_answer("gate", path, base)
        for code in ("BEP20", "TON"):
            with self.subTest(case="control", network=code):
                body, is_error = self.real_lookup(host, "gate", code)
                self.assertFalse(is_error, body)
                self.assertIn("fetchDepositAddress", body["source"]["reads"])
                self.assertEqual(body["memo"]["value"], venue_memo("gate", code))
        self.assertEqual(self.posts(), [])

    def test_real_unified_fields_follow_the_raw_rows(self):
        """Ruling 5 (pinned controls): the pinned parser builds OKX's unified tag and WhiteBIT's unified
        fields from the raw answer, so the explicit unified conflicts are fake-only. Pinned: an OKX memo that
        differs between the two reads holds on the memo; WhiteBIT's unset unified network verifies;
        WhiteBIT's raw memo "" holds although the pinned unified tag is null; the unchanged answers verify."""
        okx_path = "/api/v5/asset/deposit-address"
        base = real_venue_answers.okx()[okx_path]
        other = copy.deepcopy(base)
        for row in other["data"]:
            if row["chain"] == "USDT-TON":
                row["addrEx"] = {"comment": "7654322"}
        host = self.host()
        self.set_answer("okx", okx_path, {"__sequence": [other, base]})
        body, is_error = self.real_lookup(host, "okx", "TON")
        self.assertTrue(is_error, body)
        self.assertEqual(body["error"], "READS_DISAGREE", body)
        self.assertIn("memo", body["message"], body)
        self.assertNotIn("address", body["message"], body)
        self.set_answer("okx", okx_path, base)
        body, is_error = self.real_lookup(host, "okx", "TON")
        self.assertFalse(is_error, body)
        self.assertEqual(body["memo"]["value"], venue_memo("okx", "TON"))
        key = "POST /api/v4/main-account/address"
        for code, change, error in (
            ("BEP20", None, None),
            ("TON", None, None),
            ("BEP20", "", "MEMO_REQUIRED_MISSING"),
        ):
            with self.subTest(venue="whitebit", network=code, memo=change):
                answer = real_venue_answers.whitebit(code)[key]
                if change is not None:
                    answer["account"]["memo"] = change
                self.set_answer("whitebit", key, answer)
                body, is_error = self.real_lookup(host, "whitebit", code)
                if error:
                    self.assertTrue(is_error, body)
                    self.assertEqual(body["error"], error, body)
                else:
                    self.assertFalse(is_error, body)
                    self.assertEqual(body["memo"]["value"], venue_memo("whitebit", code))
        self.restore_answers()
        self.assertEqual(self.posts(), [])

    # ----------------------------------------------------------------- round 21 (USDT-scoped lists)

    def okx_list_with(self, path: str, member, where: str, tag: str) -> dict:
        """OKX's answer at `path` with one more member, first or last (`msg` makes each answer distinct)."""
        answer = copy.deepcopy(real_venue_answers.okx()[path])
        rows = answer["data"]
        answer["data"] = (
            [copy.deepcopy(member), *rows] if where == "first" else [*rows, copy.deepcopy(member)]
        )
        answer["msg"] = tag
        return answer

    def okx_list_holds(self, host, error: str, detail: str) -> None:
        """A held lookup has no address, no QR and no image; the inbound prepare holds; no card."""
        body, is_error, result = host.tool_full(
            "fundkit_deposit_address", {"exchange": "okx", "network": "BEP20"}, timeout=180
        )
        self.assertTrue(is_error, body)
        self.assertEqual(body["error"], error, body)
        self.assertIn(detail, body["message"], body)
        self.assertIsNone(body.get("address"), body)
        self.assertIsNone(body.get("qr"), body)
        self.assertEqual([item for item in result["content"] if item["type"] != "text"], [], result)
        self.assertNotIn(venue_address("okx", "BEP20"), json.dumps(result), result)

    def okx_inbound_holds(self, host, error: str, detail: str) -> None:
        body = self.real_prepare(host, "mexc", "okx")
        self.assertEqual(body["status"], "hold", body)
        self.assertEqual([r["code"] for r in body["reasons"]], [error], body)
        self.assertIn(detail, body["reasons"][0]["detail"], body)

    def okx_list_members(self, row: dict) -> dict:
        without = {key: value for key, value in row.items() if key != "ccy"}
        return {
            "null": None,
            "zero": 0,
            "false": False,
            "empty string": "",
            "string USDT": "USDT",
            "BTC row": {**row, "ccy": "BTC"},
            "ccy absent": without,
            "ccy lower case": {**row, "ccy": "usdt"},
        }

    def test_real_okx_currency_list_members_must_all_be_usdt_rows(self):
        """Round 21: every asset/currencies member is an object with ccy exactly USDT, wherever it stands; at
        the lookup, at the inbound prepare, and in the destination's fresh facts after a valid recipient."""
        path = "/api/v5/asset/currencies"
        bsc = next(row for row in real_venue_answers.okx()[path]["data"] if row["chain"] == "USDT-BSC")
        host = self.host()
        # ccxt's own market load reads this endpoint once per profile, before fundkit's first read (see
        # test_real_okx_cold_profile_with_a_non_object_currency_member_shows_nothing); a verified lookup
        # loads it first, so each case below reaches fundkit's own reads.
        body, is_error = self.real_lookup(host, "okx", "BEP20")
        self.assertFalse(is_error, body)
        for name, member in self.okx_list_members(bsc).items():
            for where in ("first", "last"):
                with self.subTest(member=name, where=where):
                    tag = f"currencies {name} {where}"
                    self.set_answer("okx", path, self.okx_list_with(path, member, where, tag))
                    self.okx_list_holds(host, "BAD_RESPONSE", "currency list")
                    self.okx_inbound_holds(host, "BAD_RESPONSE", "currency list")
                    # The recipient reads a valid list; the destination's own fresh read carries the member.
                    valid = {**real_venue_answers.okx()[path], "msg": f"valid {tag}"}
                    bad = self.okx_list_with(path, member, where, f"fresh {tag}")
                    self.set_answer("okx", path, {"__sequence": [valid, bad]})
                    before = len(self.requests_of("okx", path))
                    self.okx_inbound_holds(host, "BAD_RESPONSE", "currency list")
                    self.assertEqual(len(self.requests_of("okx", path)) - before, 2)
        self.restore_answers()
        self.assertEqual(self.posts(), [])

    def test_real_okx_raw_address_members_must_all_be_usdt_rows(self):
        """Round 21: the gated read (first) answers the valid list; the independent raw read (second) carries
        a member that is not exactly a USDT row, first or last: WRONG_COIN at the lookup and the prepare."""
        path = "/api/v5/asset/deposit-address"
        base = real_venue_answers.okx()[path]
        bsc = next(row for row in base["data"] if row["chain"] == "USDT-BSC")
        host = self.host()
        for name, member in self.okx_list_members(bsc).items():
            for where in ("first", "last"):
                with self.subTest(member=name, where=where):
                    for step, check in (("lookup", self.okx_list_holds), ("prepare", self.okx_inbound_holds)):
                        tag = f"raw {name} {where} {step}"
                        valid = {**base, "msg": f"gated {tag}"}
                        self.set_answer(
                            "okx", path, {"__sequence": [valid, self.okx_list_with(path, member, where, tag)]}
                        )
                        before = len(self.requests_of("okx", path))
                        check(host, "WRONG_COIN", "OKX address row")
                        self.assertEqual(len(self.requests_of("okx", path)) - before, 2)
        self.restore_answers()
        self.assertEqual(self.posts(), [])

    def test_real_okx_valid_multichain_lists_verify(self):
        """Controls: four chains (plus an unrouted USDT chain in both lists) verify on every chain, with
        BEP20 and ERC20 sharing one address, and the inbound prepare is ready."""
        currencies, addresses = "/api/v5/asset/currencies", "/api/v5/asset/deposit-address"
        host = self.host()
        for name in ("default", "with an unrouted USDT chain"):
            self.restore_answers()
            if name != "default":
                answers = real_venue_answers.okx()
                polygon = {**answers[currencies]["data"][1], "chain": "USDT-Polygon"}
                self.set_answer(
                    "okx",
                    currencies,
                    {**answers[currencies], "data": [polygon, *answers[currencies]["data"]]},
                )
                row = {**answers[addresses]["data"][1], "chain": "USDT-Polygon", "addr": "0x" + "7" * 40}
                self.set_answer(
                    "okx", addresses, {**answers[addresses], "data": [*answers[addresses]["data"], row]}
                )
            for code in ("TRC20", "BEP20", "ERC20", "TON"):
                with self.subTest(answer=name, network=code):
                    body, is_error = self.real_lookup(host, "okx", code)
                    self.assertFalse(is_error, body)
                    self.assertEqual(body["status"], "verified", body)
                    self.assertEqual(body["address"], venue_address("okx", code))
            with self.subTest(answer=name, case="prepare"):
                body = self.real_prepare(host, "mexc", "okx")
                self.assertEqual(body["status"], "ready", body)
        self.restore_answers()
        self.assertEqual(self.posts(), [])

    def test_real_okx_cold_profile_with_a_non_object_currency_member_shows_nothing(self):
        """Observed pinned behaviour, not fundkit's check: on a fresh profile, ccxt 4.5.85 loads its markets
        and currencies from asset/currencies before fundkit's first read, and its parser throws on a member
        that is not an object. The lookup is an error with no address, no QR and no image, the prepare holds
        with no plan, nothing is sent, and a new host with the valid list verifies again."""
        path = "/api/v5/asset/currencies"

        def on_a_fresh_host(call):
            host = self.host()
            try:
                return call(host)
            finally:
                host.close()

        def lookup(host):
            return host.tool_full(
                "fundkit_deposit_address", {"exchange": "okx", "network": "BEP20"}, timeout=180
            )

        for where in ("first", "last"):
            with self.subTest(where=where):
                self.set_answer("okx", path, self.okx_list_with(path, None, where, f"cold {where}"))
                body, is_error, result = on_a_fresh_host(lookup)
                self.assertTrue(is_error, body)
                self.assertIsNone(body.get("address"), body)
                self.assertIsNone(body.get("qr"), body)
                self.assertEqual([item for item in result["content"] if item["type"] != "text"], [], result)
                self.assertNotIn(venue_address("okx", "BEP20"), json.dumps(result), result)
                body, _, _ = on_a_fresh_host(
                    lambda host: host.tool_full(
                        "fundkit_transfer_prepare",
                        {"from": "mexc", "to": "okx", "amount": "25", "network": "BEP20"},
                        timeout=240,
                    )
                )
                self.assertEqual((body.get("status"), body.get("dispatch")), ("hold", "none"), body)
                self.assertNotIn("planId", body, body)
                self.restore_answers()
                body, is_error, _ = on_a_fresh_host(lookup)
                self.assertFalse(is_error, body)
                self.assertEqual(body["address"], venue_address("okx", "BEP20"))
        self.assertEqual(self.posts(), [])

    # ----------------------------------------------------------------- round 22 (operator text)

    OKX_MARKER = "FUNDKIT-SYNTHETIC-MARKER-22"

    def okx_planted(self) -> str:
        """Untrusted text naming the marker and the fixture recipient."""
        return f'{self.OKX_MARKER} "{venue_address("okx", "BEP20")}"'

    def assert_untainted(self, result: dict) -> None:
        """The whole serialized public result names neither the marker, the recipient nor ccxt's text."""
        text = json.dumps(result)
        for planted in (self.OKX_MARKER, venue_address("okx", "BEP20"), "Cannot use", "operator to search"):
            self.assertNotIn(planted, text, result)

    def okx_text_only_lookup(self, host, error: str) -> dict:
        body, is_error, result = host.tool_full(
            "fundkit_deposit_address", {"exchange": "okx", "network": "BEP20"}, timeout=180
        )
        self.assertTrue(is_error, body)
        self.assertEqual(body["error"], error, body)
        self.assertIsNone(body.get("address"), body)
        self.assertIsNone(body.get("qr"), body)
        self.assertEqual([item["type"] for item in result["content"]], ["text"], result)
        self.assert_untainted(result)
        return body

    def okx_held_prepare(self, host) -> dict:
        body, _, result = host.tool_full(
            "fundkit_transfer_prepare",
            {"from": "mexc", "to": "okx", "amount": "25", "network": "BEP20"},
            timeout=240,
        )
        self.assertEqual((body.get("status"), body.get("dispatch")), ("hold", "none"), body)
        self.assertNotIn("planId", body, body)
        self.assert_untainted(result)
        return body

    def okx_valid_lookup(self, host) -> None:
        body, is_error, result = host.tool_full(
            "fundkit_deposit_address", {"exchange": "okx", "network": "BEP20"}, timeout=180
        )
        self.assertFalse(is_error, body)
        self.assertEqual(body["address"], venue_address("okx", "BEP20"))
        self.assertTrue(body["qr"]["verified"], body)
        self.assertEqual([item["type"] for item in result["content"]], ["text", "image"], result)

    def test_real_okx_list_member_text_is_never_reflected(self):
        """Round 22, warm profile: a member whose ccy carries untrusted text holds with its code, the list,
        the member's place and the field's kind, never the text."""
        currencies, addresses = "/api/v5/asset/currencies", "/api/v5/asset/deposit-address"
        answers = real_venue_answers.okx()
        bsc = next(row for row in answers[currencies]["data"] if row["chain"] == "USDT-BSC")
        raw_bsc = next(row for row in answers[addresses]["data"] if row["chain"] == "USDT-BSC")
        host = self.host()
        body, is_error = self.real_lookup(host, "okx", "BEP20")
        self.assertFalse(is_error, body)
        for where in ("first", "last"):
            with self.subTest(list="currencies", where=where):
                self.restore_answers()
                member = {**bsc, "ccy": self.okx_planted()}
                self.set_answer(
                    "okx", currencies, self.okx_list_with(currencies, member, where, f"r22 {where}")
                )
                body = self.okx_text_only_lookup(host, "BAD_RESPONSE")
                self.assertIn("OKX currency list", body["message"], body)
                self.assertIn("ccy string", body["message"], body)
                held = self.okx_held_prepare(host)
                self.assertEqual([r["code"] for r in held["reasons"]], ["BAD_RESPONSE"], held)
            for step in ("lookup", "prepare"):
                with self.subTest(list="raw addresses", where=where, step=step):
                    self.restore_answers()
                    member = {**raw_bsc, "ccy": self.okx_planted()}
                    tag = f"r22 raw {where} {step}"
                    valid = {**answers[addresses], "msg": f"gated {tag}"}
                    bad = self.okx_list_with(addresses, member, where, tag)
                    self.set_answer("okx", addresses, {"__sequence": [valid, bad]})
                    if step == "lookup":
                        body = self.okx_text_only_lookup(host, "WRONG_COIN")
                        self.assertIn("OKX address row", body["message"], body)
                        self.assertIn("ccy string", body["message"], body)
                    else:
                        held = self.okx_held_prepare(host)
                        self.assertEqual([r["code"] for r in held["reasons"]], ["WRONG_COIN"], held)
        self.restore_answers()
        self.okx_valid_lookup(host)
        self.assertEqual(self.real_prepare(host, "mexc", "okx")["status"], "ready")
        self.assertEqual(self.posts(), [])

    def okx_cold_case(self, step: str, where: str) -> None:
        """Round 22, cold profile, in this test's own fresh fixture home (ccxt-mcp keeps a markets and
        currencies cache on disk there, so a profile is cold only until one load succeeds in that home):
        ccxt's market load inside the key check (privateGetAccountConfig) fails on a member that carries
        untrusted text, which ccxt-mcp answers as INTERNAL_ERROR with ccxt's own exception text. The lookup
        or prepare keeps that code with fundkit's own text on the first call, on the same host again (the
        failed load stays with the profile), and on the same host after valid data is restored; a fresh
        host then verifies with its QR and prepares ready. Nothing is sent."""
        path = "/api/v5/asset/currencies"
        cached = sorted((self.home / ".cache" / "ccxt-mcp").glob("*/okx-*"))
        self.assertEqual(cached, [], "the fixture home must hold no OKX markets or currencies yet")
        self.set_answer("okx", path, self.okx_list_with(path, self.okx_planted(), where, f"r22 cold {where}"))

        def safe(body: dict) -> dict:
            self.assertEqual(body["error"], "INTERNAL_ERROR", body)
            self.assertIn("OKX account config read (privateGetAccountConfig)", body["message"], body)
            self.assertFalse(body["hold"], body)
            return body

        def held(host) -> dict:
            return safe(
                self.okx_text_only_lookup(host, "INTERNAL_ERROR")
                if step == "lookup"
                else self.okx_held_prepare(host)
            )

        host = self.host()
        try:
            first = held(host)
            self.assertEqual(held(host)["message"], first["message"])
            self.restore_answers()
            self.assertEqual(held(host)["message"], first["message"])
        finally:
            self.restore_answers()
            host.close()
        wait_for(lambda: not recorder_pids(), what="the cold host's servers to stop")
        host = self.host()
        self.okx_valid_lookup(host)
        self.assertEqual(self.real_prepare(host, "mexc", "okx")["status"], "ready")
        host.close()
        self.assertEqual(self.posts(), [])

    def test_real_okx_cold_lookup_is_local_text_member_first(self):
        self.okx_cold_case("lookup", "first")

    def test_real_okx_cold_lookup_is_local_text_member_last(self):
        self.okx_cold_case("lookup", "last")

    def test_real_okx_cold_prepare_is_local_text_member_first(self):
        self.okx_cold_case("prepare", "first")

    def test_real_okx_cold_prepare_is_local_text_member_last(self):
        self.okx_cold_case("prepare", "last")
