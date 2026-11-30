"""Round 16: the session daemon's own checks of the registered transaction digest, without the broker.

The broker sends the session the digest of a plan's whole transaction at prepare (plan-register) and,
with the plan's one withdrawal, the digest of the plan it checked (channel "plan"). These tests speak to
the control socket directly, as any local process could, with synthetic keys and the fake ccxt-mcp:

- plan-register refuses a missing or malformed digest (BAD_PLAN) and keeps a well-formed one, which
  plan-get then answers unchanged;
- the plan profile forwards the withdrawal only with exactly the registered digest: a missing digest or
  another well-formed one is refused (PLAN_FIELDS) and never reaches the venue, the registered one is
  forwarded once, and a repeat is refused (PLAN_ALREADY_DISPATCHED).

Nothing reaches a venue: the fake ccxt-mcp records the one withdrawal it is handed.
"""

from __future__ import annotations

import hashlib
import json
import socket
import time

from tests.support import SessionTestCase

PLAN_ID = "FK-ABCDEFGH"
SOURCE = "bybit"
ALIAS = f"{SOURCE}-{PLAN_ID.lower()}"
DIGEST = hashlib.sha256(b"round16 synthetic transaction").hexdigest()
OTHER = hashlib.sha256(b"another synthetic transaction").hexdigest()


def canonical(value) -> str:
    return json.dumps(value, sort_keys=True, separators=(",", ":"))


def plan_args(amount: float = 40) -> dict:
    return {
        "account": ALIAS,
        "code": "USDT",
        "amount": amount,
        "address": "0x1B6C0D8D0Af0A3a0B6f6E4e5BC6A7F2d3c4E5F60",
        "network": "BEP20",
        "params": {"chain": "BSC", "accountType": "FUND"},
    }


class Control:
    def __init__(self, path: str) -> None:
        self.sock = socket.socket(socket.AF_UNIX)
        self.sock.connect(path)
        self.stream = self.sock.makefile("rwb")
        self.next_id = 100

    def send(self, message: dict) -> None:
        self.stream.write(json.dumps(message).encode() + b"\n")
        self.stream.flush()

    def until(self, predicate, timeout: float = 30) -> dict:
        self.sock.settimeout(timeout)
        while True:
            message = json.loads(self.stream.readline())
            if predicate(message):
                return message

    def request(self, message: dict) -> dict:
        self.next_id += 1
        self.send({**message, "id": self.next_id})
        return self.until(lambda m: m.get("id") == self.next_id and m.get("t") != "rpc")

    def rpc(self, alias: str, method: str, params: dict, call: dict | None = None) -> dict:
        self.next_id += 1
        rid = self.next_id
        msg = {"jsonrpc": "2.0", "id": rid, "method": method, "params": params}
        self.send({"t": "rpc", "alias": alias, "msg": msg, **({"call": call} if call else {})})
        while True:
            message = self.until(lambda m: m.get("t") == "rpc" and m.get("alias") == alias)
            inner = message["msg"]
            if inner.get("method") == "elicitation/create":
                # The fake ccxt-mcp's own form: approved, so only the session's checks decide.
                answer = {"action": "accept", "content": {"confirm": True}}
                self.send(
                    {
                        "t": "rpc",
                        "alias": alias,
                        "msg": {"jsonrpc": "2.0", "id": inner["id"], "result": answer},
                    }
                )
                continue
            if inner.get("id") == rid:
                return inner

    def close(self) -> None:
        self.stream.close()
        self.sock.close()


class DaemonDigestTests(SessionTestCase):
    def setUp(self) -> None:
        super().setUp()
        self.session("--keep")
        self.control = Control(str(self.run_dir / "session.sock"))
        self.addCleanup(self.control.close)
        self.assertEqual(self.control.request({"t": "hello", "host": "raw"})["t"], "hello")
        for exchange, role in ((SOURCE, "source"), ("binance", "deposit-only")):
            reply = self.control.request({"t": "connect", "exchange": exchange, "role": role})
            self.assertEqual(reply["t"], "connected", reply)

    def register(self, **overrides) -> dict:
        args = plan_args()
        plan = {
            "planId": PLAN_ID,
            "exchange": SOURCE,
            "to": "binance",
            "args": args,
            "argsHash": hashlib.sha256(canonical(args).encode()).hexdigest(),
            "digest": DIGEST,
            "cap": 40,
            "expiresAt": int(time.time() * 1000) + 5 * 60_000,
            "sourceAlias": f"{SOURCE}-src",
            "destinationAlias": "binance-dst",
            **overrides,
        }
        plan = {key: value for key, value in plan.items() if value is not None}
        return self.control.request({"t": "plan-register", "plan": plan})

    def withdraw(self, call: dict) -> dict:
        reply = self.control.rpc(ALIAS, "tools/call", {"name": "withdraw", "arguments": plan_args()}, call)
        result = reply["result"]
        body = json.loads(result["content"][0]["text"])
        return {"isError": bool(result.get("isError")), **body}

    def test_registration_refuses_a_missing_or_malformed_digest(self):
        for name, value in (
            ("missing", None),
            ("short", DIGEST[:63]),
            ("upper case", DIGEST.upper()),
            ("not hex", "z" * 64),
            ("a number", 7),
        ):
            with self.subTest(digest=name):
                reply = self.register(digest=value)
                self.assertEqual((reply["t"], reply.get("code")), ("error", "BAD_PLAN"), reply)
                missing = self.control.request({"t": "plan-get", "planId": PLAN_ID})
                self.assertEqual(missing.get("code"), "PLAN_NOT_REGISTERED", missing)
        reply = self.register()
        self.assertEqual(reply["t"], "plan-registered", reply)
        got = self.control.request({"t": "plan-get", "planId": PLAN_ID})
        self.assertEqual((got["t"], got["digest"], got["state"]), ("plan", DIGEST, "registered"), got)

    def test_registration_needs_both_profiles_with_their_keys(self):
        for field in ("sourceAlias", "destinationAlias"):
            with self.subTest(missing=field):
                reply = self.register(**{field: None})
                self.assertEqual((reply["t"], reply.get("code")), ("error", "BAD_PLAN"), reply)

    def test_only_the_registered_digest_forwards_the_withdrawal_once(self):
        self.assertEqual(self.register()["t"], "plan-registered")
        connected = self.control.request({"t": "connect", "exchange": SOURCE, "planId": PLAN_ID})
        self.assertEqual((connected["t"], connected["alias"]), ("connected", ALIAS), connected)
        init = self.control.rpc(
            ALIAS,
            "initialize",
            {
                "protocolVersion": "2025-06-18",
                "capabilities": {"elicitation": {}},
                "clientInfo": {"name": "raw", "version": "0"},
            },
        )
        self.assertIn("result", init)
        key = self.control.rpc(
            ALIAS,
            "tools/call",
            {
                "name": "call_implicit_get",
                "arguments": {"exchange": SOURCE, "account": ALIAS, "method": "privateGetV5UserQueryApi"},
            },
        )
        self.assertFalse(key["result"].get("isError"), key)
        for name, call in (
            ("missing", {"channel": "plan"}),
            ("another digest", {"channel": "plan", "digest": OTHER}),
            ("malformed", {"channel": "plan", "digest": "x"}),
        ):
            with self.subTest(digest=name):
                refused = self.withdraw(call)
                self.assertEqual((refused["isError"], refused["error"]), (True, "PLAN_FIELDS"), refused)
                self.assertEqual(self.calls("withdraw"), [])
        self.assertEqual(self.events("dispatch"), [])
        sent = self.withdraw({"channel": "plan", "digest": DIGEST})
        self.assertFalse(sent["isError"], sent)
        self.assertEqual(len(self.events("dispatch")), 1)
        self.assertEqual(self.events("dispatch")[0]["args"], plan_args())
        again = self.withdraw({"channel": "plan", "digest": DIGEST})
        self.assertEqual((again["isError"], again["error"]), (True, "PLAN_ALREADY_DISPATCHED"), again)
        self.assertEqual(len(self.events("dispatch")), 1)
