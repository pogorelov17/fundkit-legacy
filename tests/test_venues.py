"""The eight venues through the public tools: every deposit address and all 56 directed pairs.

Offline: mock Doppler on loopback, the synthetic ccxt-mcp with the fixtures of
tests/venue_fixtures.py, a T3-shaped host. The session is the operator's terminal session with the
three API passphrases typed up front and the Gate and WhiteBIT provisioning reads allowed
(`--allow-provisioning gate,whitebit`), as references/recipients.md requires; a headless session
without that consent holds both. The operator's local evidence files (WhiteBIT; Gate's key line)
are written as the operator would, mode 600. Unless a case says so, nothing is confirmed: no card is
opened and nothing is dispatched.

Set FUNDKIT_MATRIX_OUT=<file> to keep the observed matrix as JSON.
"""

from __future__ import annotations

import json
import os
from pathlib import Path

from tests.native_support import params_key
from tests.support import PASSPHRASES
from tests.test_native import NativeTestCase
from tests.venue_fixtures import (
    BITGET_INFO,
    BITGET_SETTINGS,
    CODES,
    CONTRACTS,
    IDS,
    LABELS,
    MEXC_KEY_INFO,
    MEXC_NETWORKS,
    VENUES,
    WHITEBIT_ASSETS,
    WHITEBIT_DOCUMENTED_WITHDRAWABLE,
    WHITEBIT_FEES,
    WHITEBIT_MAIN,
    WHITEBIT_WITHDRAWABLE,
    address,
    all_evidence,
    all_venue_fixtures,
    bitget_address,
    bitget_address_key,
    bitget_settings,
    evidence_file,
    gate_address_row,
    gate_set_addresses,
    gate_withdraw_status,
    kucoin_address,
    kucoin_address_key,
    kucoin_currency_key,
    kucoin_live_fee_shape,
    memo,
    mexc_address,
    mexc_address_key,
    mexc_key_info,
    okx_address_row,
    okx_gated,
    whitebit_address_key,
    whitebit_allowlist_entry,
    whitebit_evidence,
    whitebit_main,
    write_evidence,
)

AMOUNT = "25"
OKX_CURRENCIES = params_key("call_implicit_get", "privateGetAssetCurrencies", {"ccy": "USDT"})
# Routes that rely on operator evidence (lib/venues/evidence.mjs) are `conditional`, never `native`:
# WhiteBIT on either side (entity, contract pin; as source also its key right), Gate as source (its
# key right). Each of these is a one-time enrollment fact; no route relies on a per-transfer value
# typed by the operator (operatorInputs.perTransfer is empty everywhere).
CONDITIONAL_ADDRESS = {"whitebit"}


def expected_readiness(source: str, destination: str) -> str:
    return "conditional" if "whitebit" in (source, destination) or source == "gate" else "native"


def fee_of(fixtures: dict) -> dict:
    return fixtures["call_read_method:fetchDepositWithdrawFee"]["info"]


class VenueTestCase(NativeTestCase):
    """All eight venues in one operator session with passphrases and Gate provisioning consent."""

    provisioning = ("--allow-provisioning", "gate,whitebit")

    def setUp(self) -> None:
        super().setUp()
        self.fixtures = all_venue_fixtures()
        self.write_fixtures()
        self.evidence = all_evidence()
        # --keep: the session outlives a host, so a case can start fresh profiles (no cached key check).
        self.session(
            "--keep",
            "--passphrase",
            "okx,bitget,kucoin",
            *self.provisioning,
            passphrases=PASSPHRASES,
        )
        # The operator writes each evidence file and imports it into this session in a terminal.
        self.write_all_evidence()
        self.host_t3 = self.t3()

    def address(self, exchange: str, network: str) -> tuple[dict, bool]:
        self.drain_terminals()
        body, is_error, _ = self.host_t3.tool_full(
            "fundkit_deposit_address", {"exchange": exchange, "network": network}, timeout=120
        )
        return body, is_error

    def prepare(self, source: str, destination: str, **extra) -> dict:
        self.drain_terminals()
        body, _, _ = self.host_t3.tool_full(
            "fundkit_transfer_prepare",
            {"from": source, "to": destination, "amount": AMOUNT, **extra},
            timeout=120,
        )
        return body

    def fresh_host(self) -> None:
        """A new host: its profiles start again, so no key check is cached from an earlier case."""
        self.host_t3.close()
        self.host_t3 = self.t3()

    def set_venue(self, venue: str, change) -> None:
        change(self.fixtures[venue])
        self.write_fixtures()

    def reset(self) -> None:
        self.fixtures = all_venue_fixtures()
        self.write_fixtures()
        self.evidence = all_evidence()
        self.write_all_evidence()

    def write_all_evidence(self) -> None:
        for venue, data in self.evidence.items():
            write_evidence(self.home, venue, data)
            self.import_evidence(venue, expect=None)

    def set_evidence(self, venue: str, change, *, whole: bool = False, imported: bool = True) -> None:
        """Change the operator's record (its first bound account, or the whole file) and import it."""
        change(self.evidence[venue] if whole else self.evidence[venue]["accounts"][0])
        write_evidence(self.home, venue, self.evidence[venue])
        if imported:
            self.import_evidence(venue, expect=None)

    def whitebit_calls(self, method: str) -> list[dict]:
        return [
            call
            for call in self.calls()
            if call["args"].get("exchange") == "whitebit" and call["args"].get("method") == method
        ]

    def assert_nothing_sent(self) -> None:
        self.assertEqual(self.dispatches(), [])
        self.assertEqual(self.host_t3.cards, [])
        names = {call["name"] for call in self.calls()}
        self.assertTrue(
            names
            <= {
                "call_implicit_get",
                "call_read_method",
                "get_safety_status",
                "list_accounts",
                "fundkit_typed_read",
            },
            names,
        )


class VenueMatrixTests(VenueTestCase):
    def test_every_venue_address_on_every_network(self):
        matrix = {}
        for venue in VENUES:
            for code in CODES:
                body, is_error = self.address(venue, code)
                matrix[f"{venue}/{code}"] = (
                    {"status": body["status"], "address": body["address"], "memo": body["memo"]["value"]}
                    if not is_error
                    else {"status": "hold", "code": body["error"], "detail": body["message"]}
                )
                if not is_error:
                    matrix[f"{venue}/{code}"]["verification"] = body["verification"]
                    matrix[f"{venue}/{code}"]["operatorInputs"] = body["operatorInputs"]
                with self.subTest(venue=venue, network=code):
                    self.assertFalse(is_error, body)
                    self.assertEqual(body["status"], "verified")
                    expected = "conditional" if venue in CONDITIONAL_ADDRESS else "native"
                    self.assertEqual(body["verification"], expected)
                    self.assertEqual(bool(body["conditions"]), venue in CONDITIONAL_ADDRESS)
                    self.assertEqual(body["operatorInputs"]["perTransfer"], [])
                    self.assertEqual(bool(body["operatorInputs"]["enrollment"]), venue in CONDITIONAL_ADDRESS)
                    self.assertEqual(body["network"]["code"], code)
                    self.assertTrue(body["qr"]["verified"])
                    if venue not in ("binance", "bybit"):
                        self.assertEqual(body["address"], address(venue, code))
                        self.assertEqual(body["memo"]["value"], memo(venue, code))
                        self.assertEqual(body["network"]["venueId"], IDS[venue][code])
        verified = sorted({key.split("/")[0] for key, row in matrix.items() if row["status"] == "verified"})
        self.assertEqual(verified, sorted(VENUES))
        self.assertEqual(sum(row["status"] == "verified" for row in matrix.values()), 32)
        # WhiteBIT TON: the memo is required and kept exactly, leading zeros included.
        self.assertEqual(matrix["whitebit/TON"]["memo"], "0048565488244493")
        self.assert_nothing_sent()
        self.record("addresses", matrix)

    def test_all_56_directed_pairs(self):
        matrix = {}
        for source in VENUES:
            for destination in VENUES:
                if source == destination:
                    continue
                body = self.prepare(source, destination)
                key = f"{source}->{destination}"
                if body.get("status") == "ready":
                    matrix[key] = {
                        "status": "ready",
                        "readiness": body["readiness"],
                        "network": body["plan"]["network"],
                        "fee": body["plan"]["fee"],
                        "credit": body["plan"]["credit"],
                        "destinationMinimum": body["plan"]["destinationMinimum"],
                        "otherNetworks": [(item["network"], item["code"]) for item in body["otherNetworks"]],
                        "operatorInputs": body["operatorInputs"],
                        **({"withdrawable": body["plan"]["withdrawable"]} if source == "whitebit" else {}),
                    }
                else:
                    matrix[key] = {
                        "status": body.get("status", "error"),
                        "reasons": [
                            (r.get("side") or r.get("network"), r["code"]) for r in body.get("reasons", [])
                        ],
                        "error": body.get("error"),
                    }
                with self.subTest(pair=key):
                    self.assertEqual(body.get("status"), "ready", body)
                    self.assertEqual(body["readiness"], expected_readiness(source, destination))
                    self.assertEqual(body["plan"]["readiness"], body["readiness"])
                    self.assertEqual(bool(body["conditions"]), body["readiness"] == "conditional")
                    # No pair rests on a per-transfer value typed by the operator.
                    self.assertEqual(body["operatorInputs"]["perTransfer"], [])
                    self.assertEqual(
                        bool(body["operatorInputs"]["enrollment"]), body["readiness"] == "conditional"
                    )
                    plan = body["plan"]
                    self.assertEqual(plan["amount"], f"{AMOUNT} USDT")
                    self.assertTrue(
                        plan["recipientSource"].startswith(f"read from your {LABELS[destination]}")
                    )
        ready = [key for key, row in matrix.items() if row["status"] == "ready"]
        self.assertEqual(len(matrix), 56)
        self.assertEqual(len(ready), 56)
        modes = [row["readiness"] for row in matrix.values()]
        # 14 WhiteBIT pairs, plus the 6 other Gate-source pairs.
        self.assertEqual((modes.count("native"), modes.count("conditional")), (36, 20))
        self.assertEqual(
            matrix["whitebit->binance"]["network"],
            "BNB Smart Chain (BEP20): WhiteBIT BEP20 \u2192 Binance BSC",
        )
        self.assertEqual(matrix["bitget->whitebit"]["network"], "TON: Bitget TON \u2192 WhiteBIT TON")
        self.assert_nothing_sent()
        self.record("pairs", matrix)

    def record(self, name: str, matrix: dict) -> None:
        out = os.environ.get("FUNDKIT_MATRIX_OUT")
        if not out:
            return
        path = Path(out)
        current = json.loads(path.read_text()) if path.exists() else {}
        current[name] = matrix
        path.write_text(json.dumps(current, indent=1))

    def test_plan_fields_carry_each_venues_own_values(self):
        cases = {
            # (from, to, network): what the plan must say
            ("okx", "kucoin", "BEP20"): ("0.02 USDT (unconfirmed)", address("kucoin", "BEP20")),
            ("kucoin", "okx", "TON"): ("0.4 USDT (unconfirmed)", address("okx", "TON")),
            ("bitget", "mexc", "TON"): ("0.3 USDT (unconfirmed)", address("mexc", "TON")),
            ("mexc", "gate", "TRC20"): ("1 USDT (unconfirmed)", address("gate", "TRC20")),
            ("gate", "bitget", "BEP20"): ("0.1 USDT (unconfirmed)", address("bitget", "BEP20")),
        }
        for (source, destination, code), (fee, recipient) in cases.items():
            with self.subTest(route=(source, destination, code)):
                body = self.prepare(source, destination, network=code)
                self.assertEqual(body["status"], "ready", body)
                self.assertEqual(body["plan"]["fee"], fee)
                self.assertEqual(body["plan"]["recipient"], recipient)
                self.assertEqual(body["plan"]["memo"], memo(destination, code) or "none")
                # Every source here shows its withdrawal right (Gate: operator evidence).
                self.assertNotIn("sourceKeyRight", body["plan"])
                self.assertEqual(body["readiness"], expected_readiness(source, destination))
                stored = json.loads(
                    (self.home / f".local/state/fundkit/plans/{body['planId']}.json").read_text()
                )
                args = stored["args"]
                self.assertEqual((args["code"], args["network"], args["address"]), ("USDT", code, recipient))
                self.assertEqual(args.get("tag"), memo(destination, code))
                expected_params = {
                    "okx": {"fee": fee.split()[0]},
                    "bitget": {"uta": True, "accountType": "funding"},
                }.get(source, {})
                self.assertEqual(args["params"], expected_params)
                self.assertEqual(stored["network"]["sourceId"], IDS[source][code])
                self.assertEqual(stored["network"]["destinationId"], IDS[destination][code])
        self.assert_nothing_sent()


class VenueDispatchTests(VenueTestCase):
    """One approval on a plan from each new source sends exactly that plan's withdrawal, once."""

    def test_one_approval_sends_once_from_each_new_source(self):
        routes = [
            ("okx", "binance", "BEP20"),
            ("bitget", "okx", "TON"),
            ("gate", "mexc", "BEP20"),
            ("kucoin", "gate", "ERC20"),
            ("mexc", "kucoin", "TRC20"),
        ]
        host = self.t3(decisions=["approve"] * len(routes))
        for source, destination, code in routes:
            with self.subTest(route=(source, destination, code)):
                before = len(self.dispatches())
                body, is_error, _ = host.tool_full(
                    "fundkit_transfer_prepare",
                    {"from": source, "to": destination, "amount": AMOUNT, "network": code},
                    timeout=120,
                )
                self.assertFalse(is_error, body)
                self.assertEqual(body["status"], "ready", body)
                self.assertEqual(len(self.dispatches()), before)
                result, _, _ = host.tool_full(
                    "fundkit_transfer_confirm", {"planId": body["planId"]}, timeout=120
                )
                self.assertEqual(result["status"], "sent", result)
                stored = json.loads(
                    (self.home / f".local/state/fundkit/plans/{body['planId']}.json").read_text()
                )
                sent = self.dispatches()[before:]
                self.assertEqual([event["args"] for event in sent], [stored["args"]])
                again, _, _ = host.tool_full("fundkit_transfer_confirm", {"planId": body["planId"]})
                self.assertTrue(again["duplicate"])
                self.assertEqual(len(self.dispatches()), before + 1)
        self.assertEqual(len(host.cards), len(routes))


class VenueRecipientHoldTests(VenueTestCase):
    """Negative cases per venue through fundkit_deposit_address: no address, no QR, nothing written."""

    def run_cases(self, venue: str, cases: dict, network: str = "BEP20") -> None:
        for name, (code, change) in cases.items():
            with self.subTest(venue=venue, case=name):
                self.reset()
                self.set_venue(venue, change)
                self.fresh_host()
                body, is_error = self.address(venue, network if not name.startswith("TON") else "TON")
                self.assertTrue(is_error, body)
                self.assertEqual(body["error"], code, body)
                self.assertIsNone(body["address"])
                self.assertIsNone(body["qr"])
        self.reset()
        body, is_error = self.address(venue, network)
        self.assertFalse(is_error, body)  # the unchanged fixture still verifies
        self.assert_nothing_sent()

    def test_okx(self):
        currencies = OKX_CURRENCIES
        raw = params_key("call_implicit_get", "privateGetAssetDepositAddress", {"ccy": "USDT"})

        def rows(f):
            return f[raw]["data"]

        def chain(f, code="BEP20"):
            return next(r for r in f[currencies]["data"] if r["chain"] == IDS["okx"][code])

        self.run_cases(
            "okx",
            {
                "deposits off": ("DEPOSIT_DISABLED", lambda f: chain(f).update(canDep=False)),
                "contract": ("CONTRACT_MISMATCH", lambda f: chain(f).update(ctAddr="0x" + "1" * 40)),
                "deposit quota": ("INBOUND_CAP", lambda f: chain(f).update(depQuotaFixed="10000")),
                "currency row for USDC": (
                    "BAD_RESPONSE",
                    lambda f: f[currencies]["data"].append({"ccy": "USDC", "chain": "USDC-BSC"}),
                ),
                "address row for USDC": (
                    "WRONG_COIN",
                    lambda f: rows(f).append({**rows(f)[1], "ccy": "USDC"}),
                ),
                "two selected": (
                    "AMBIGUOUS_ROWS",
                    lambda f: rows(f).append({**rows(f)[1], "addr": "0x" + "2" * 40}),
                ),
                "none selected": ("NO_ROW", lambda f: rows(f)[1].update(selected=False)),
                "suffix": ("CONTRACT_MISMATCH", lambda f: rows(f)[1].update(ctAddr="123456")),
                "gated network": (
                    "WRONG_CHAIN",
                    lambda f: okx_gated(f, "BEP20", okx_address_row("BEP20"), network="ERC20"),
                ),
                "reads disagree": (
                    "READS_DISAGREE",
                    lambda f: okx_gated(f, "BEP20", {**okx_address_row("BEP20"), "addr": "0x" + "3" * 40}),
                ),
                "memo flag": (
                    "MEMO_REQUIRED_MISSING",
                    lambda f: chain(f).update(needTag=True),
                ),
                "TON memos differ": (
                    "MEMO_FIELD_INVALID",
                    lambda f: rows(f)[3].update(memo="111"),
                ),
                "address is contract": (
                    "ADDRESS_IS_CONTRACT",
                    lambda f: (
                        rows(f)[1].update(addr=chain(f)["ctAddr"]),
                        okx_gated(f, "BEP20", rows(f)[1]),
                    ),
                ),
            },
        )

    def test_bitget(self):
        def addr_key(code="BEP20"):
            return bitget_address_key(code)

        def chain(f, code="BEP20"):
            return next(r for r in fee_of(f)["chains"] if r["chain"] == IDS["bitget"][code])

        self.run_cases(
            "bitget",
            {
                "deposits off": ("DEPOSIT_DISABLED", lambda f: chain(f).update(rechargeable="false")),
                "contract": ("CONTRACT_MISMATCH", lambda f: chain(f).update(contractAddress="0x" + "1" * 40)),
                "coin row": ("BAD_RESPONSE", lambda f: fee_of(f).update(coin="USDC")),
                "no chain row": ("NO_ROW", lambda f: fee_of(f).update(chains=[chain(f, "TRC20")])),
                "wrong chain": (
                    "WRONG_CHAIN",
                    lambda f: f.update({addr_key(): bitget_address("BEP20", chain="BSC")}),
                ),
                "wrong coin": (
                    "WRONG_COIN",
                    lambda f: f.update({addr_key(): bitget_address("BEP20", coin="USDC")}),
                ),
                "tag missing": (
                    "MEMO_FIELD_MISSING",
                    lambda f: f[addr_key()]["data"].pop("tag"),
                ),
                "bad code": ("BAD_RESPONSE", lambda f: f[addr_key()].update(code="40001")),
                "switching to classic": (
                    "ACCOUNT_MODE_UNSUPPORTED",
                    lambda f: f.update({BITGET_SETTINGS: bitget_settings("switching")}),
                ),
                "mode read timeout": (
                    "ACCOUNT_MODE_UNREADABLE",
                    lambda f: f.update(
                        {BITGET_SETTINGS: {"__error": {"code": "TIMEOUT", "message": "timeout"}}}
                    ),
                ),
                "address is contract": (
                    "ADDRESS_IS_CONTRACT",
                    lambda f: f[addr_key()]["data"].update(
                        address="0x55d398326f99059ff775485246999027b3197955"
                    ),
                ),
            },
        )

    def test_gate(self):
        chains = params_key("call_implicit_get", "publicWalletGetCurrencyChains", {"currency": "USDT"})
        raw = params_key("call_implicit_get", "privateWalletGetDepositAddress", {"currency": "USDT"})

        def chain(f, code="BEP20"):
            return next(r for r in f[chains] if r["chain"] == IDS["gate"][code])

        def rows_with(*extra, drop=None):
            def change(f):
                rows = [gate_address_row(code) for code in CODES if code != drop]
                gate_set_addresses(f, rows + list(extra))

            return change

        self.run_cases(
            "gate",
            {
                "deposits off": ("DEPOSIT_DISABLED", lambda f: chain(f).update(is_deposit_disabled=1)),
                "chain off": ("DEPOSIT_DISABLED", lambda f: chain(f).update(is_disabled=1)),
                "contract": (
                    "CONTRACT_MISMATCH",
                    lambda f: chain(f).update(contract_address="0x" + "1" * 40),
                ),
                "currency": ("WRONG_COIN", lambda f: f[raw].update(currency="USDC")),
                "two rows": (
                    "AMBIGUOUS_ROWS",
                    rows_with({**gate_address_row("BEP20"), "address": "0x" + "4" * 40}),
                ),
                "failed row only": (
                    "NO_ROW",
                    rows_with({**gate_address_row("BEP20"), "obtain_failed": 1}, drop="BEP20"),
                ),
                "no row": ("NO_ROW", rows_with(drop="BEP20")),
                "payment_id missing": (
                    "MEMO_FIELD_MISSING",
                    lambda f: f[raw]["multichain_addresses"][1].pop("payment_id"),
                ),
                "TON memo flag": (
                    "MEMO_REQUIRED_MISSING",
                    lambda f: f[raw]["multichain_addresses"][3].update(payment_id=""),
                ),
                "reads disagree": (
                    "READS_DISAGREE",
                    lambda f: f[
                        params_key("call_read_method", "fetchDepositAddress", {"network": "BEP20"})
                    ].update(address="0x" + "5" * 40),
                ),
            },
        )

    def test_gate_failed_entry_elsewhere_leaves_the_raw_row_alone(self):
        # One failed entry on another chain makes ccxt's fetchDepositAddress fail for every chain;
        # the raw row then stands alone (references/recipients.md#gate).
        def change(f):
            rows = [gate_address_row(code) for code in CODES]
            rows.append({**gate_address_row("TRC20"), "address": "", "obtain_failed": 1})
            gate_set_addresses(f, rows)
            for code in CODES:
                # ccxt-mcp 0.1.3's answer to ccxt 4.5.85's InvalidAddress for that entry (round 15: only
                # this exact rejection of a row marked obtain_failed 1 lets the raw row stand alone).
                f[params_key("call_read_method", "fetchDepositAddress", {"network": code})] = {
                    "__error": {
                        "code": "EXCHANGE_ERROR",
                        "type": "InvalidAddress",
                        "message": "gate address is undefined",
                    }
                }

        self.set_venue("gate", change)
        body, is_error = self.address("gate", "BEP20")
        self.assertFalse(is_error, body)
        self.assertEqual(body["address"], address("gate", "BEP20"))
        self.assertNotIn("fetchDepositAddress", body["source"]["reads"])
        # Without a failed entry, a failing gated read holds.
        self.reset()
        self.set_venue(
            "gate",
            lambda f: f.update(
                {
                    params_key("call_read_method", "fetchDepositAddress", {"network": "BEP20"}): {
                        "__error": {"code": "EXCHANGE_ERROR", "message": "boom"}
                    }
                }
            ),
        )
        body, is_error = self.address("gate", "BEP20")
        self.assertTrue(is_error)
        self.assertEqual(body["error"], "EXCHANGE_ERROR")

    def test_kucoin(self):
        def chain(f, code="BEP20"):
            return next(
                r for r in f[kucoin_currency_key()]["data"]["chains"] if r["chainId"] == IDS["kucoin"][code]
            )

        mode = params_key("call_implicit_get", "utaPrivateGetAccountMode")
        key = params_key("call_implicit_get", "privateGetUserApiKey")
        self.run_cases(
            "kucoin",
            {
                "deposits off": ("DEPOSIT_DISABLED", lambda f: chain(f).update(isDepositEnabled=False)),
                "contract": ("CONTRACT_MISMATCH", lambda f: chain(f).update(contractAddress="0x" + "1" * 40)),
                "row contract": (
                    "CONTRACT_MISMATCH",
                    lambda f: f[kucoin_address_key("BEP20")]["data"][0].update(
                        contractAddress="0x" + "2" * 40
                    ),
                ),
                "wrong chain": (
                    "WRONG_CHAIN",
                    lambda f: f[kucoin_address_key("BEP20")].update(data=[kucoin_address("ERC20")]),
                ),
                "wrong coin": (
                    "WRONG_COIN",
                    lambda f: f[kucoin_address_key("BEP20")]["data"][0].update(currency="USDC"),
                ),
                "two rows": (
                    "AMBIGUOUS_ROWS",
                    lambda f: f[kucoin_address_key("BEP20")]["data"].append(
                        kucoin_address("BEP20", address="0x" + "6" * 40)
                    ),
                ),
                "no row": ("NO_ROW", lambda f: f[kucoin_address_key("BEP20")].update(data=[])),
                "expires": (
                    "ADDRESS_EXPIRES",
                    lambda f: f[kucoin_address_key("BEP20")]["data"][0].update(expirationDate=1767225600000),
                ),
                "memo missing": (
                    "MEMO_FIELD_MISSING",
                    lambda f: f[kucoin_address_key("BEP20")]["data"][0].pop("memo"),
                ),
                "TON memo flag": (
                    "MEMO_REQUIRED_MISSING",
                    lambda f: f[kucoin_address_key("TON")]["data"][0].update(memo=""),
                ),
                "unified account": (
                    "ACCOUNT_MODE_UNSUPPORTED",
                    lambda f: f[mode]["data"].update(selfAccountMode="UNIFIED"),
                ),
                "no General": ("KEY_CANNOT_READ", lambda f: f[key]["data"].update(permission="Withdrawal")),
            },
        )

    def test_mexc(self):
        def row(f, code="BEP20"):
            return next(r for r in fee_of(f)["networkList"] if r["netWork"] == IDS["mexc"][code])

        self.run_cases(
            "mexc",
            {
                "deposits off": ("DEPOSIT_DISABLED", lambda f: row(f).update(depositEnable=False)),
                "contract": ("CONTRACT_MISMATCH", lambda f: row(f).update(contract="0x" + "1" * 40)),
                "long netWork id": ("NO_ROW", lambda f: row(f).update(netWork="BNB Smart Chain(BEP20)")),
                "row for another network": (
                    "WRONG_CHAIN",
                    lambda f: f[mexc_address_key("BEP20")].append(
                        {**mexc_address("BEP20"), "network": MEXC_NETWORKS["ERC20"]}
                    ),
                ),
                "row for another coin": (
                    "WRONG_COIN",
                    lambda f: f[mexc_address_key("BEP20")].append({**mexc_address("BEP20"), "coin": "USDC"}),
                ),
                "two rows": (
                    "AMBIGUOUS_ROWS",
                    lambda f: f[mexc_address_key("BEP20")].append(
                        {**mexc_address("BEP20"), "address": "0x" + "7" * 40}
                    ),
                ),
                "no row": ("NO_ROW", lambda f: f.update({mexc_address_key("BEP20"): []})),
                "TON memo null": (
                    "MEMO_FIELD_MISSING",
                    lambda f: f[mexc_address_key("TON")][0].update(memo=None),
                ),
                "TON memo empty": (
                    "MEMO_REQUIRED_MISSING",
                    lambda f: f[mexc_address_key("TON")][0].update(memo=""),
                ),
            },
        )

    def test_bep20_rows_with_null_memo_on_mexc_mean_none(self):
        body, is_error = self.address("mexc", "BEP20")
        self.assertFalse(is_error, body)
        self.assertEqual(body["memo"], {"required": False, "value": None})


class VenueRouteHoldTests(VenueTestCase):
    """Source and destination facts per venue through fundkit_transfer_prepare."""

    def held(self, source: str, destination: str, code: str, network: str = "BEP20") -> dict:
        body = self.prepare(source, destination, network=network)
        self.assertEqual(body.get("status"), "hold", body)
        self.assertEqual([reason["code"] for reason in body["reasons"]], [code], body)
        return body

    def test_source_side_holds(self):
        okx_rows = OKX_CURRENCIES
        cases = [
            ("okx", "WITHDRAW_DISABLED", lambda f: f[okx_rows]["data"][1].update(canWd=False)),
            ("okx", "FEE_NOT_EXACT", lambda f: f[okx_rows]["data"][1].update(burningFeeRate="0.001")),
            # 10 USD of the 24 h quota left: no USDT amount is taken as 10 USD (lib/venues/okx.mjs).
            (
                "okx",
                "WITHDRAW_QUOTA_UNPROVEN",
                lambda f: f[okx_rows]["data"][1].update(usedWdQuota="9999990"),
            ),
            ("okx", "ABOVE_WITHDRAW_MAX", lambda f: f[okx_rows]["data"][1].update(maxWd="20")),
            # The funding wallet's USDT is the raw asset/balances row (read three times), not fetchBalance.
            (
                "okx",
                "INSUFFICIENT_BALANCE",
                lambda f: f[params_key("call_implicit_get", "privateGetAssetBalances", {"ccy": "USDT"})][
                    "data"
                ][0].update(bal="1", availBal="1"),
            ),
            ("bitget", "FEE_NOT_EXACT", lambda f: fee_of(f)["chains"][2].update(extraWithdrawFee="0.5")),
            ("bitget", "WITHDRAW_DISABLED", lambda f: fee_of(f)["chains"][2].update(withdrawable="false")),
            (
                "gate",
                "FEE_NOT_EXACT",
                lambda f: f[
                    params_key("call_implicit_get", "privateWalletGetWithdrawStatus", {"currency": "USDT"})
                ].__setitem__(
                    0,
                    gate_withdraw_status(
                        withdraw_percent_on_chains={"TRX": "0%", "BSC": "0.1%", "ETH": "0%", "TON": "0%"}
                    )[0],
                ),
            ),
            (
                "gate",
                "BELOW_WITHDRAW_MIN",
                lambda f: f[
                    params_key("call_implicit_get", "privateWalletGetWithdrawStatus", {"currency": "USDT"})
                ][0].update(withdraw_amount_mini="100"),
            ),
            (
                "kucoin",
                "FEE_NOT_EXACT",
                lambda f: f[kucoin_currency_key()]["data"]["chains"][1].update(withdrawFeeRate="0.001"),
            ),
            (
                "kucoin",
                "WITHDRAW_DISABLED",
                lambda f: f[kucoin_currency_key()]["data"]["chains"][1].update(isWithdrawEnabled=False),
            ),
            (
                "mexc",
                "SOURCE_FIELDS",
                lambda f: fee_of(f)["networkList"][1].update(withdrawIntegerMultiple=None),
            ),
            ("mexc", "WITHDRAW_DISABLED", lambda f: fee_of(f)["networkList"][1].update(withdrawEnable=False)),
            (
                "mexc",
                "AMOUNT_STEP",
                lambda f: fee_of(f)["networkList"][1].update(withdrawIntegerMultiple="10"),
            ),
        ]
        for venue, code, change in cases:
            with self.subTest(venue=venue, code=code):
                self.reset()
                self.set_venue(venue, change)
                network = "ERC20" if venue == "bitget" else "BEP20"
                self.held(venue, "binance", code, network=network)
        self.assert_nothing_sent()

    def test_bitget_bep20_outbound_holds_and_other_chains_settle(self):
        self.held("bitget", "okx", "OUTBOUND_CHAIN_UNVERIFIED", network="BEP20")
        body = self.prepare("bitget", "okx")
        self.assertEqual(body["status"], "ready")
        self.assertIn(
            ("BEP20", "OUTBOUND_CHAIN_UNVERIFIED"), [(r["network"], r["code"]) for r in body["otherNetworks"]]
        )
        # Bitget as destination on BEP20 reads the raw endpoint with the live id BEP20.
        body = self.prepare("okx", "bitget", network="BEP20")
        self.assertEqual(body["status"], "ready", body)
        chains = [
            call["args"]["params"]["chain"]
            for call in self.calls("call_implicit_get")
            if call["args"].get("method") == "privateUtaGetV3AccountDepositAddress"
        ]
        self.assertEqual(set(chains), {"BEP20"})

    def test_gate_ton_withdrawals_disabled_in_the_live_shape(self):
        self.held("gate", "okx", "WITHDRAW_DISABLED", network="TON")

    def test_key_rights_that_the_read_shows(self):
        cases = [
            (
                "okx",
                lambda f: f[params_key("call_implicit_get", "privateGetAccountConfig")]["data"][0].update(
                    perm="read_only"
                ),
            ),
            (
                "kucoin",
                lambda f: f[params_key("call_implicit_get", "privateGetUserApiKey")]["data"].update(
                    permission="General"
                ),
            ),
            (
                "mexc",
                lambda f: f[params_key("call_implicit_get", "spotPrivateGetAccount")].update(
                    canWithdraw=False
                ),
            ),
        ]
        for venue, change in cases:
            with self.subTest(venue=venue):
                self.reset()
                self.set_venue(venue, change)
                self.fresh_host()
                body = self.prepare(venue, "binance")
                self.assertEqual(body["status"], "hold", body)
                self.assertEqual(body["reasons"][0]["code"], "SOURCE_KEY_CANNOT_WITHDRAW")
        self.assert_nothing_sent()

    def test_destination_side_holds(self):
        gate_status = params_key("call_implicit_get", "privateWalletGetWithdrawStatus", {"currency": "USDT"})
        cases = [
            ("kucoin", "DEPOSIT_FEE_UNKNOWN", kucoin_live_fee_shape),
            (
                "kucoin",
                "DEPOSIT_FEE_UNKNOWN",
                lambda f: f[kucoin_currency_key()]["data"]["chains"][1].update(depositTierFee=[{"fee": "1"}]),
            ),
            (
                "kucoin",
                "BELOW_DEPOSIT_MIN",
                lambda f: f[kucoin_currency_key()]["data"]["chains"][1].update(depositMinSize="30"),
            ),
            ("okx", "BELOW_DEPOSIT_MIN", lambda f: f[OKX_CURRENCIES]["data"][1].update(minDep="30")),
            (
                "okx",
                "DESTINATION_MINIMUM_UNREADABLE",
                lambda f: f[OKX_CURRENCIES]["data"][1].update(minDep=""),
            ),
            ("bitget", "BELOW_DEPOSIT_MIN", lambda f: fee_of(f)["chains"][1].update(minDepositAmount="30")),
            ("gate", "DEPOSIT_FEE_UNKNOWN", lambda f: f[gate_status][0].pop("deposit")),
            (
                "gate",
                "DESTINATION_MINIMUM_CONTRARY",
                lambda f: f[
                    params_key("call_implicit_get", "privateWalletGetDepositAddress", {"currency": "USDT"})
                ].update(min_deposit_amount="30"),
            ),
            (
                "gate",
                "BELOW_DEPOSIT_MIN",
                lambda f: gate_set_addresses(f, [gate_address_row("BEP20")], min_deposit_amount="30"),
            ),
        ]
        for venue, code, change in cases:
            with self.subTest(venue=venue, code=code):
                self.reset()
                self.set_venue(venue, change)
                self.held("binance", venue, code)
        self.assert_nothing_sent()

    def test_kucoin_live_fee_shape_still_shows_the_address(self):
        self.set_venue("kucoin", kucoin_live_fee_shape)
        body, is_error = self.address("kucoin", "BEP20")
        self.assertFalse(is_error, body)
        self.assertEqual(body["status"], "verified")

    def test_minimum_basis_per_destination(self):
        expected = {
            "okx": ("0.00000001", "venue minimum (OKX asset/currencies minDep)"),
            "bitget": ("0.01", "venue minimum (Bitget chains[].minDepositAmount)"),
            "kucoin": ("unknown", "Destination deposit minimum unknown."),
            "mexc": ("unknown", "Destination deposit minimum unknown."),
            "gate": ("unknown", "Destination deposit minimum unknown."),
        }
        for venue, (value, basis) in expected.items():
            with self.subTest(venue=venue):
                body = self.prepare("binance", venue, network="BEP20")
                self.assertEqual(body["status"], "ready", body)
                self.assertEqual(body["plan"]["destinationMinimum"], value)
                self.assertIn(basis, body["plan"]["destinationMinimumBasis"])
        # Gate's single-chain response makes its minimum this chain's own.
        self.set_venue(
            "gate", lambda f: gate_set_addresses(f, [gate_address_row("BEP20")], min_deposit_amount="2")
        )
        body = self.prepare("binance", "gate", network="BEP20")
        self.assertEqual(body["plan"]["destinationMinimum"], "2")

    def test_kucoin_deposit_fee_rate_is_charged_on_the_amount(self):
        self.set_venue(
            "kucoin", lambda f: f[kucoin_currency_key()]["data"]["chains"][1].update(depositFeeRate="0.001")
        )
        body = self.prepare("binance", "kucoin", network="BEP20")
        self.assertEqual(body["status"], "ready", body)
        # Binance BSC fee 0.29 (unconfirmed model); KuCoin's 0.1 % is charged on the deposit (round 14):
        # included, 24.71 arrives and 0.02471 is kept (24.68529); on top, 25 arrives and 0.025 is kept.
        self.assertEqual(body["plan"]["credit"], "24.68529\u201324.975")


class HeadlessVenueTests(NativeTestCase):
    """A session started from a card has no provisioning consent: Gate's address read holds."""

    def setUp(self) -> None:
        super().setUp()
        self.fixtures = all_venue_fixtures()
        self.write_fixtures()
        self.start_session()

    def test_gate_without_provisioning_consent_holds_before_the_read(self):
        host = self.t3()
        body, is_error, _ = host.tool_full(
            "fundkit_deposit_address", {"exchange": "gate", "network": "BEP20"}
        )
        self.assertTrue(is_error)
        self.assertEqual(body["error"], "PROVISIONING_NOT_AUTHORIZED")
        self.assertIn("--allow-provisioning gate", body["message"])
        methods = [call["args"].get("method") for call in self.calls() if call["name"] == "call_implicit_get"]
        self.assertNotIn("privateWalletGetDepositAddress", methods)
        body, _, _ = host.tool_full(
            "fundkit_transfer_prepare", {"from": "binance", "to": "gate", "amount": AMOUNT}
        )
        self.assertEqual(body["status"], "hold")
        self.assertEqual({reason["code"] for reason in body["reasons"]}, {"PROVISIONING_NOT_AUTHORIZED"})

    def test_whitebit_without_provisioning_consent_holds_before_the_address_read(self):
        write_evidence(self.home, "whitebit", whitebit_evidence())
        self.import_evidence("whitebit")
        host = self.t3()
        body, is_error, _ = host.tool_full(
            "fundkit_deposit_address", {"exchange": "whitebit", "network": "TON"}
        )
        self.assertTrue(is_error)
        self.assertEqual(body["error"], "PROVISIONING_NOT_AUTHORIZED")
        self.assertIn("--allow-provisioning whitebit", body["message"])
        methods = [
            call["args"].get("method")
            for call in self.calls()
            if call["name"] == "call_read_method" and call["args"].get("exchange") == "whitebit"
        ]
        self.assertNotIn("fetchDepositAddress", methods)
        body, _, _ = host.tool_full(
            "fundkit_transfer_prepare", {"from": "binance", "to": "whitebit", "amount": AMOUNT}
        )
        self.assertEqual(body["status"], "hold")
        self.assertEqual({reason["code"] for reason in body["reasons"]}, {"PROVISIONING_NOT_AUTHORIZED"})
        self.assertEqual(self.dispatches(), [])


class WhiteBitRecipientTests(VenueTestCase):
    """WhiteBIT as destination through fundkit_deposit_address: evidence first, then the reads."""

    def hold_case(self, network: str, code: str, *, address_read: bool) -> dict:
        self.fresh_host()
        before = len(self.whitebit_calls("fetchDepositAddress"))
        body, is_error = self.address("whitebit", network)
        self.assertTrue(is_error, body)
        self.assertEqual(body["error"], code, body)
        self.assertIsNone(body["address"])
        self.assertIsNone(body["qr"])
        # A hold on the evidence comes before the address read, which may create an address.
        self.assertEqual(len(self.whitebit_calls("fetchDepositAddress")) > before, address_read)
        return body

    def test_verified_address_is_conditional_with_each_fact_and_its_provenance(self):
        body, is_error = self.address("whitebit", "BEP20")
        self.assertFalse(is_error, body)
        self.assertEqual((body["status"], body["verification"]), ("verified", "conditional"))
        self.assertEqual(body["address"], address("whitebit", "BEP20"))
        self.assertEqual(body["memo"], {"required": False, "value": None})
        facts = {item["fact"]: item for item in body["conditions"]}
        self.assertEqual(set(facts), {"entity", "contract BEP20 deposit"})
        self.assertEqual(facts["contract BEP20 deposit"]["value"], CONTRACTS["BEP20"])
        for item in body["conditions"]:
            self.assertEqual(item["basis"], "operator evidence, not an API field")
            self.assertTrue(item["source"] and item["at"] and item["maxAge"])
        self.assertEqual(body["depositMinimum"]["status"], "published")
        reads = self.whitebit_calls("fetchDepositAddress")
        self.assertEqual(reads[-1]["args"]["params"], {"network": "BEP20"})
        ton, is_error = self.address("whitebit", "TON")
        self.assertFalse(is_error, ton)
        self.assertEqual(ton["memo"]["value"], "0048565488244493")
        self.assertTrue(ton["memo"]["required"])
        self.assert_nothing_sent()

    def test_evidence_holds_before_the_address_read(self):
        def drop_pin(data):
            data["contracts"] = [
                pin for pin in data["contracts"] if (pin["network"], pin["direction"]) != ("BEP20", "deposit")
            ]

        cases = {
            "entity in Poland": ("ENTITY_RESTRICTED", lambda d: d["entity"].update(jurisdiction="PL")),
            "entity in Norway": ("ENTITY_RESTRICTED", lambda d: d["entity"].update(jurisdiction="NO")),
            "entity in Turkey": ("ENTITY_RESTRICTED", lambda d: d["entity"].update(jurisdiction="TR")),
            "regional entity": ("ENTITY_NOT_SUPPORTED", lambda d: d["entity"].update(name="WhiteBIT EU")),
            "no jurisdiction": ("ENTITY_UNKNOWN", lambda d: d["entity"].pop("jurisdiction")),
            "no entity": ("ENTITY_UNKNOWN", lambda d: d.pop("entity")),
            "no pin": ("CONTRACT_NOT_PINNED", drop_pin),
            "wrong pin": (
                "CONTRACT_MISMATCH",
                lambda d: d["contracts"][2].update(contract="0x" + "1" * 40),
            ),
            "stale pin": (
                "OPERATOR_EVIDENCE_STALE",
                lambda d: d["contracts"][2].update(pinnedAt="2026-01-01T00:00:00Z"),
            ),
            "future pin": (
                "OPERATOR_EVIDENCE_INVALID",
                lambda d: d["contracts"][2].update(pinnedAt="2099-01-01T00:00:00Z"),
            ),
            "pin without source": ("OPERATOR_EVIDENCE_INVALID", lambda d: d["contracts"][2].pop("source")),
            "explorer of another token": (
                "OPERATOR_EVIDENCE_INVALID",
                lambda d: d["contracts"][2].update(explorer="https://bscscan.com/token/0x" + "2" * 40),
            ),
            "wrong venue": ("OPERATOR_EVIDENCE_INVALID", ("whole", lambda d: d.update(venue="gate"))),
            "unknown version": ("OPERATOR_EVIDENCE_INVALID", ("whole", lambda d: d.update(version=3))),
        }
        self.assertEqual(self.evidence["whitebit"]["accounts"][0]["contracts"][2]["network"], "BEP20")
        for name, (code, change) in cases.items():
            with self.subTest(case=name):
                self.reset()
                whole = isinstance(change, tuple)
                self.set_evidence("whitebit", change[1] if whole else change, whole=whole)
                self.hold_case("BEP20", code, address_read=False)
        self.assert_nothing_sent()

    def test_the_evidence_file_must_be_the_operators_own(self):
        path = evidence_file(self.home, "whitebit")
        cases = {
            "missing": ("OPERATOR_EVIDENCE_MISSING", path.unlink),
            "readable by others": ("OPERATOR_EVIDENCE_UNSAFE", lambda: path.chmod(0o644)),
            "directory writable by others": ("OPERATOR_EVIDENCE_UNSAFE", lambda: path.parent.chmod(0o777)),
            "symlink": ("OPERATOR_EVIDENCE_UNSAFE", lambda: self.symlink_evidence(path)),
            "not JSON": ("OPERATOR_EVIDENCE_INVALID", lambda: path.write_text("{not json")),
        }
        for name, (code, change) in cases.items():
            with self.subTest(case=name):
                self.reset()
                change()
                self.hold_case("BEP20", code, address_read=False)
        self.reset()
        self.assert_nothing_sent()

    def symlink_evidence(self, path: Path) -> None:
        target = self.tmp / "elsewhere.json"
        target.write_text(path.read_text())
        target.chmod(0o600)
        path.unlink()
        path.symlink_to(target)

    def test_venue_reads(self):
        def fee_row(f, code="BEP20"):
            return f[WHITEBIT_FEES][f"USDT ({code})"]

        cases = {
            "fee row deposits off": ("DEPOSIT_DISABLED", lambda f: fee_row(f).update(is_depositable=False)),
            "asset deposits off": (
                "DEPOSIT_DISABLED",
                lambda f: f[WHITEBIT_ASSETS]["USDT"].update(can_deposit=False),
            ),
            "network not listed": (
                "DEPOSIT_DISABLED",
                lambda f: f[WHITEBIT_ASSETS]["USDT"]["networks"].update(deposits=["TRC20", "ERC20", "TON"]),
            ),
            "no USDT asset": ("BAD_RESPONSE", lambda f: f[WHITEBIT_ASSETS].pop("USDT")),
            "no fee row": ("NO_ROW", lambda f: f[WHITEBIT_FEES].pop("USDT (BEP20)")),
            "fee row for USDC": ("WRONG_COIN", lambda f: fee_row(f).update(ticker="USDC")),
            "answer for USDC": (
                "WRONG_COIN",
                lambda f: f[whitebit_address_key("BEP20")].update(currency="USDC"),
            ),
            "no account object": (
                "BAD_RESPONSE",
                lambda f: f[whitebit_address_key("BEP20")]["info"].pop("account"),
            ),
            "no required object": (
                "BAD_RESPONSE",
                lambda f: f[whitebit_address_key("BEP20")]["info"].pop("required"),
            ),
            "TRON address on BEP20": (
                "ADDRESS_INVALID",
                lambda f: self.set_whitebit_address(f, "BEP20", address("whitebit", "TRC20")),
            ),
            "the contract as address": (
                "ADDRESS_IS_CONTRACT",
                lambda f: self.set_whitebit_address(f, "BEP20", CONTRACTS["BEP20"]),
            ),
            "unified and raw differ": (
                "READS_DISAGREE",
                lambda f: f[whitebit_address_key("BEP20")].update(address="0x" + "3" * 40),
            ),
            "two minimums": (
                "READS_DISAGREE",
                lambda f: f[whitebit_address_key("BEP20")]["info"]["required"].update(minAmount="2"),
            ),
            "memo whitespace": (
                "MEMO_FIELD_INVALID",
                lambda f: f[whitebit_address_key("BEP20")]["info"]["account"].update(memo="  "),
            ),
            "memo required by is_memo": (
                "MEMO_REQUIRED_MISSING",
                lambda f: f[WHITEBIT_ASSETS]["USDT"].update(is_memo=True),
            ),
        }
        for name, (code, change) in cases.items():
            with self.subTest(case=name):
                self.reset()
                self.set_venue("whitebit", change)
                address_read = code not in ("DEPOSIT_DISABLED", "BAD_RESPONSE", "NO_ROW") or name in (
                    "no account object",
                    "no required object",
                )
                if name == "fee row for USDC":
                    address_read = False
                self.hold_case("BEP20", code, address_read=address_read)
        for name, change in {
            "TON without memo": lambda f: f[whitebit_address_key("TON")]["info"]["account"].pop("memo"),
        }.items():
            with self.subTest(case=name):
                self.reset()
                self.set_venue("whitebit", change)
                self.hold_case("TON", "MEMO_REQUIRED_MISSING", address_read=True)
        self.reset()
        self.assert_nothing_sent()

    @staticmethod
    def set_whitebit_address(fixtures: dict, code: str, value: str) -> None:
        answer = fixtures[whitebit_address_key(code)]
        answer["address"] = value
        answer["info"]["account"]["address"] = value


class WhiteBitRouteTests(VenueTestCase):
    """WhiteBIT on either end of fundkit_transfer_prepare: fees, minimums, evidence, holds."""

    def held(self, source: str, destination: str, code: str, network: str = "BEP20") -> dict:
        body = self.prepare(source, destination, network=network)
        self.assertEqual(body.get("status"), "hold", body)
        self.assertEqual([reason["code"] for reason in body["reasons"]], [code], body)
        return body

    def test_whitebit_source_plan(self):
        body = self.prepare("whitebit", "okx", network="BEP20")
        self.assertEqual(body["status"], "ready", body)
        self.assertEqual(body["readiness"], "conditional")
        plan = body["plan"]
        # /main-account/withdraw is gross: the fee comes out of the 25 USDT.
        self.assertEqual(plan["fee"], "0.05 USDT (included)")
        self.assertEqual(plan["debit"], "25")
        self.assertEqual(plan["credit"], "24.95")
        self.assertEqual(plan["available"], "500 USDT in main")
        # Nothing held back as printed: the rounding margins still apply, so the bound is
        # (5000 - 1) * 812.44 / (5000 + 1), below the main balance (812.44); free USDT (500) decides.
        self.assertEqual(
            plan["withdrawable"],
            "500 USDT proven withdrawable now (free 500, account bound 812.115088982203; read "
            "automatically, read again before sending)",
        )
        facts = {item["fact"] for item in body["conditions"]}
        # One-time enrollment facts only; the amount is read live.
        self.assertEqual(facts, {"entity", "contract BEP20 withdraw", "key withdrawal right", "allowlist"})
        self.assertEqual(body["operatorInputs"]["perTransfer"], [])
        self.assertEqual(
            sorted(body["operatorInputs"]["enrollment"]),
            [
                "WhiteBIT allowlist",
                "WhiteBIT contract BEP20 withdraw",
                "WhiteBIT entity",
                "WhiteBIT key withdrawal right",
            ],
        )
        stored = json.loads((self.home / f".local/state/fundkit/plans/{body['planId']}.json").read_text())
        self.assertEqual(stored["sourceFacts"]["withdrawable"]["mainBalance"], "812.44")
        self.assertEqual(stored["sourceFacts"]["withdrawable"]["pendingDeposit"], "0")
        # The amount came from the two typed reads (main balance before and after), not ccxt's balance.
        reads = [call["args"] for call in self.calls() if call["name"] == "fundkit_typed_read"]
        # The public lists come narrowed to USDT (usdtAsset, usdtFees) through the same typed-read tool.
        self.assertEqual(
            [item["read"] for item in reads],
            ["usdtAsset", "usdtFees", "mainBalance", "withdrawableBalance", "mainBalance"],
        )
        self.assertEqual(self.whitebit_calls("fetchBalance"), [])
        unique = "fundkit" + body["planId"].replace("-", "")
        self.assertEqual(stored["args"]["params"], {"uniqueId": unique})
        self.assertEqual(
            (stored["args"]["network"], stored["args"]["address"]), ("BEP20", address("okx", "BEP20"))
        )
        self.assertEqual(stored["readiness"], "conditional")
        self.assertEqual(len(stored["conditions"]), len(body["conditions"]))
        self.assert_nothing_sent()

    def test_whitebit_destination_plan(self):
        body = self.prepare("okx", "whitebit", network="TON")
        self.assertEqual(body["status"], "ready", body)
        self.assertEqual(body["readiness"], "conditional")
        self.assertEqual(body["plan"]["memo"], "0048565488244493")
        self.assertEqual(body["plan"]["destinationMinimum"], "1")
        facts = {item["fact"] for item in body["conditions"]}
        self.assertEqual(facts, {"entity", "contract TON deposit"})
        stored = json.loads((self.home / f".local/state/fundkit/plans/{body['planId']}.json").read_text())
        self.assertEqual(stored["args"]["tag"], "0048565488244493")
        self.assert_nothing_sent()

    def test_source_holds(self):
        def evidence(change):
            return ("evidence", change)

        def venue(change):
            return ("venue", change)

        cases = {
            "key withdraw false": (
                "SOURCE_KEY_CANNOT_WITHDRAW",
                evidence(lambda d: d["key"].update(withdraw=False)),
            ),
            "no key line": ("SOURCE_KEY_RIGHT_UNKNOWN", evidence(lambda d: d.pop("key"))),
            "key line without withdraw": (
                "SOURCE_KEY_RIGHT_UNKNOWN",
                evidence(lambda d: d["key"].pop("withdraw")),
            ),
            "stale key line": (
                "SOURCE_KEY_RIGHT_UNKNOWN",
                evidence(lambda d: d["key"].update(checkedAt="2026-01-01T00:00:00Z")),
            ),
            # WhiteBIT's account allowlist (one-time setting): unknown, or on without B's address.
            "allowlist unknown": ("ALLOWLIST_UNKNOWN", evidence(lambda d: d["key"].pop("addressAllowlist"))),
            "allowlist enabled not a boolean": (
                "ALLOWLIST_UNKNOWN",
                evidence(lambda d: d["key"].update(addressAllowlist={"enabled": "yes"})),
            ),
            "allowlist on without the recipient": (
                "RECIPIENT_NOT_ALLOWLISTED",
                evidence(lambda d: d["key"].update(addressAllowlist={"enabled": True, "entries": []})),
            ),
            "allowlist on, recipient listed on another network": (
                "RECIPIENT_NOT_ALLOWLISTED",
                evidence(
                    lambda d: d["key"].update(
                        addressAllowlist={
                            "enabled": True,
                            "entries": [{**whitebit_allowlist_entry("okx", "BEP20"), "network": "ERC20"}],
                        }
                    )
                ),
            ),
            "allowlist on, address differs in letter case": (
                "RECIPIENT_NOT_ALLOWLISTED",
                evidence(
                    lambda d: d["key"].update(
                        addressAllowlist={
                            "enabled": True,
                            "entries": [
                                {
                                    **whitebit_allowlist_entry("okx", "BEP20"),
                                    "address": address("okx", "BEP20").upper().replace("0X", "0x"),
                                }
                            ],
                        }
                    )
                ),
            ),
            # The withdrawable USDT, read live (typed reads), never typed by the operator.
            "assets.USDT too small": (
                "INSUFFICIENT_BALANCE",
                venue(lambda f: f[WHITEBIT_WITHDRAWABLE]["assets"].update(USDT="10")),
            ),
            "USDT absent from assets (fully held or none)": (
                "INSUFFICIENT_BALANCE",
                venue(lambda f: f[WHITEBIT_WITHDRAWABLE]["assets"].pop("USDT")),
            ),
            "USDT fully held back (assets.USDT 0)": (
                "INSUFFICIENT_BALANCE",
                venue(lambda f: f[WHITEBIT_WITHDRAWABLE]["assets"].update(USDT="0")),
            ),
            "pending deposit leaves too little on main": (
                "INSUFFICIENT_BALANCE",
                venue(lambda f: f.update({WHITEBIT_MAIN: whitebit_main("812.44", "800")})),
            ),
            "main balance changes between the reads": (
                "READS_DISAGREE",
                venue(
                    lambda f: f.update(
                        {WHITEBIT_MAIN: {"__sequence": [whitebit_main("812.44"), whitebit_main("700")]}}
                    )
                ),
            ),
            "withdrawable read refused (403)": (
                "WITHDRAWABLE_UNREADABLE",
                venue(
                    lambda f: f.update(
                        {WHITEBIT_WITHDRAWABLE: {"__error": {"code": "PERMISSION_DENIED", "message": "403"}}}
                    )
                ),
            ),
            "main balance read refused": (
                "WITHDRAWABLE_UNREADABLE",
                venue(
                    lambda f: f.update(
                        {WHITEBIT_MAIN: {"__error": {"code": "NETWORK_ERROR", "message": "down"}}}
                    )
                ),
            ),
            "availableBalanceStable given a unit": (
                "WITHDRAWABLE_UNREADABLE",
                venue(
                    lambda f: f[WHITEBIT_WITHDRAWABLE].update(
                        availableBalanceStable={"value": "5000", "unit": "USDT"}
                    )
                ),
            ),
            "availableBalanceStable above totalBalanceStable": (
                "WITHDRAWABLE_UNREADABLE",
                venue(lambda f: f[WHITEBIT_WITHDRAWABLE].update(availableBalanceStable="5001")),
            ),
            "main balance without pending_deposit_amount": (
                "WITHDRAWABLE_UNREADABLE",
                venue(lambda f: f[WHITEBIT_MAIN]["USDT"].pop("pending_deposit_amount")),
            ),
            "pending above main": (
                "WITHDRAWABLE_UNREADABLE",
                venue(lambda f: f[WHITEBIT_MAIN]["USDT"].update(pending_deposit_amount="900")),
            ),
            "no USDT on the main-balance answer": (
                "WITHDRAWABLE_UNREADABLE",
                venue(lambda f: f[WHITEBIT_MAIN].pop("USDT")),
            ),
            "account limit binds below the amount (deposits held back)": (
                "WITHDRAWABLE_ACCOUNT_CAP_UNPROVEN",
                venue(
                    lambda f: f[WHITEBIT_WITHDRAWABLE].update(
                        totalBalanceStable="5000", lockedBalanceStable="4990", availableBalanceStable="10"
                    )
                ),
            ),
            "EEA account": ("ENTITY_RESTRICTED", evidence(lambda d: d["entity"].update(jurisdiction="DE"))),
            "no withdraw pin": (
                "CONTRACT_NOT_PINNED",
                evidence(
                    lambda d: d.update(contracts=[p for p in d["contracts"] if p["direction"] == "deposit"])
                ),
            ),
            "API withdrawals off": (
                "WITHDRAW_DISABLED",
                venue(lambda f: f[WHITEBIT_FEES]["USDT (BEP20)"].update(is_api_withdrawal=False)),
            ),
            "network not withdrawable": (
                "WITHDRAW_DISABLED",
                venue(lambda f: f[WHITEBIT_ASSETS]["USDT"]["networks"].update(withdraws=["TRC20"])),
            ),
            "percentage fee": (
                "FEE_NOT_EXACT",
                venue(
                    lambda f: f[WHITEBIT_FEES]["USDT (BEP20)"]["withdraw"].update(
                        flex={"percent": "0.1", "min_fee": "0", "max_fee": "0"}
                    )
                ),
            ),
            "below minimum": (
                "BELOW_WITHDRAW_MIN",
                venue(lambda f: f[WHITEBIT_FEES]["USDT (BEP20)"]["withdraw"].update(min_amount="30")),
            ),
            "above maximum": (
                "ABOVE_WITHDRAW_MAX",
                venue(lambda f: f[WHITEBIT_FEES]["USDT (BEP20)"]["withdraw"].update(max_amount="20")),
            ),
        }
        for name, (code, (kind, change)) in cases.items():
            with self.subTest(case=name):
                self.reset()
                if kind == "evidence":
                    self.set_evidence("whitebit", change)
                else:
                    self.set_venue("whitebit", change)
                self.fresh_host()
                self.held("whitebit", "okx", code)
        self.reset()
        self.assert_nothing_sent()

    def test_documented_partially_locked_example_has_a_provable_eligible_amount(self):
        """WhiteBIT's own example (247.869 of 795.738 held back, assets.USDT 300), main balance 300 USDT.

        Without any rate: one USDT is worth at most totalBalanceStable / main_balance, so the account
        limit (availableBalanceStable) holds for every amount up to
        (547.869 - 0.001) * 300 / (795.738 + 0.001) USDT; above it nothing is planned.
        """
        bound = (547_868 * 300 * 10**12) // 795_739  # in 1e-12 USDT, rounded down
        bound_text = f"{bound // 10**12}.{bound % 10**12:012d}".rstrip("0")
        self.assertEqual(bound_text, "206.550640348154")
        self.set_venue(
            "whitebit",
            lambda f: f.update(
                {
                    WHITEBIT_WITHDRAWABLE: dict(WHITEBIT_DOCUMENTED_WITHDRAWABLE),
                    WHITEBIT_MAIN: whitebit_main("300"),
                }
            ),
        )
        cases = {
            "25": ("ready", None),
            "206.55": ("ready", None),
            "206.56": ("hold", "WITHDRAWABLE_ACCOUNT_CAP_UNPROVEN"),
            "300": ("hold", "WITHDRAWABLE_ACCOUNT_CAP_UNPROVEN"),
            "300.5": ("hold", "INSUFFICIENT_BALANCE"),
        }
        for amount, (status, code) in cases.items():
            with self.subTest(amount=amount):
                body = self.prepare("whitebit", "okx", network="BEP20", amount=amount)
                self.assertEqual(body.get("status"), status, body)
                if status == "ready":
                    facts = json.loads(
                        (self.home / f".local/state/fundkit/plans/{body['planId']}.json").read_text()
                    )["sourceFacts"]["withdrawable"]
                    self.assertEqual(facts["accountCapUsdt"], bound_text)
                    self.assertEqual(facts["freeUsdt"], "300")
                    self.assertEqual(facts["withdrawableUsdt"], bound_text)
                    self.assertEqual(facts["lockedBalanceStable"], "247.869")
                    self.assertEqual(body["operatorInputs"]["perTransfer"], [])
                else:
                    self.assertEqual([reason["code"] for reason in body["reasons"]], [code], body)
                    if code == "WITHDRAWABLE_ACCOUNT_CAP_UNPROVEN":
                        self.assertIn(f"at most {bound_text} USDT", body["reasons"][0]["detail"])
        self.assert_nothing_sent()

    def test_pending_deposit_on_main_and_partial_lock_together(self):
        """main 300 with 100 still pending: 200 free on main; the account bound is computed on main 300."""
        self.set_venue(
            "whitebit",
            lambda f: f.update(
                {
                    WHITEBIT_WITHDRAWABLE: {
                        "totalBalanceStable": "300",
                        "lockedBalanceStable": "100",
                        "availableBalanceStable": "200",
                        "assets": {"USDT": "200"},
                    },
                    WHITEBIT_MAIN: whitebit_main("300", "100"),
                }
            ),
        )
        # (200 - 1) * 300 / (300 + 1) = 198.338870431893... USDT
        ready = self.prepare("whitebit", "okx", network="BEP20", amount="198")
        self.assertEqual(ready.get("status"), "ready", ready)
        above = self.prepare("whitebit", "okx", network="BEP20", amount="199")
        self.assertEqual([r["code"] for r in above["reasons"]], ["WITHDRAWABLE_ACCOUNT_CAP_UNPROVEN"], above)
        short = self.prepare("whitebit", "okx", network="BEP20", amount="201")
        self.assertEqual([r["code"] for r in short["reasons"]], ["INSUFFICIENT_BALANCE"], short)
        self.assert_nothing_sent()

    def test_allowlisted_recipient_settles(self):
        """Allowlist on and B's address listed on the network: planned, the entry is an enrollment fact."""
        entry = whitebit_allowlist_entry("okx", "BEP20")
        self.set_evidence(
            "whitebit", lambda d: d["key"].update(addressAllowlist={"enabled": True, "entries": [entry]})
        )
        body = self.prepare("whitebit", "okx", network="BEP20")
        self.assertEqual(body["status"], "ready", body)
        facts = {item["fact"]: item for item in body["conditions"]}
        self.assertEqual(facts["allowlist entry"]["value"], f"BEP20 {address('okx', 'BEP20')}")
        self.assertEqual(facts["allowlist entry"]["kind"], "key")
        self.assertIn("WhiteBIT allowlist entry", body["operatorInputs"]["enrollment"])
        self.assertEqual(body["operatorInputs"]["perTransfer"], [])
        # A TON destination is listed only with its exact memo.
        ton = whitebit_allowlist_entry("okx", "TON")
        self.assertIsNotNone(ton.get("memo"))
        for entries, status in (([{k: v for k, v in ton.items() if k != "memo"}], "hold"), ([ton], "ready")):
            with self.subTest(entries=entries):
                self.set_evidence(
                    "whitebit",
                    lambda d, e=entries: d["key"].update(addressAllowlist={"enabled": True, "entries": e}),
                )
                body = self.prepare("whitebit", "okx", network="TON")
                self.assertEqual(body["status"], status, body)
                if status == "hold":
                    self.assertEqual([r["code"] for r in body["reasons"]], ["RECIPIENT_NOT_ALLOWLISTED"])
        self.assert_nothing_sent()

    def test_old_operator_lines_are_not_read(self):
        """An operator copy of the withdrawable answer, or a typed withdrawal limit, changes nothing."""
        self.set_evidence(
            "whitebit",
            lambda d: d["key"].update(withdrawLimit={"remaining": "1", "unit": "USDT"}),
        )
        self.set_evidence(
            "whitebit",
            lambda d: d.update(
                withdrawable={
                    "response": {
                        "totalBalanceStable": "0",
                        "lockedBalanceStable": "0",
                        "availableBalanceStable": "0",
                        "assets": {},
                    },
                    "source": "operator copy",
                    "readAt": "2026-01-01T00:00:00Z",
                }
            ),
        )
        body = self.prepare("whitebit", "okx", network="BEP20")
        self.assertEqual(body["status"], "ready", body)
        self.assertEqual(body["plan"]["available"], "500 USDT in main")
        self.assertEqual(
            {item["fact"] for item in body["conditions"]},
            {"entity", "contract BEP20 withdraw", "key withdrawal right", "allowlist"},
        )

    def test_destination_holds(self):
        def required(**fields):
            return lambda f: f[whitebit_address_key("BEP20")]["info"]["required"].update(**fields)

        cases = {
            "percentage deposit fee": (
                "DEPOSIT_FEE_UNKNOWN",
                required(flexFee={"percent": "0.5", "minFee": "0", "maxFee": "0"}),
            ),
            "inexact fixed fee": ("DEPOSIT_FEE_UNKNOWN", required(fixedFee="abc")),
            # required.maxAmount is not a crypto credit cap (WhiteBIT); the public network maximum is.
            "deposit cap": (
                "ABOVE_DEPOSIT_MAX",
                lambda f: f[WHITEBIT_ASSETS]["USDT"]["limits"]["deposit"]["BEP20"].update(max="10"),
            ),
            "minimum above the credit": (
                "BELOW_DEPOSIT_MIN",
                lambda f: (
                    required(minAmount="30")(f),
                    f[WHITEBIT_FEES]["USDT (BEP20)"]["deposit"].update(min_amount="30"),
                    f[WHITEBIT_ASSETS]["USDT"]["limits"]["deposit"]["BEP20"].update(min="30"),
                ),
            ),
        }
        for name, (code, change) in cases.items():
            with self.subTest(case=name):
                self.reset()
                self.set_venue("whitebit", change)
                self.held("okx", "whitebit", code)
        self.reset()
        self.assert_nothing_sent()


class SourceKeyRightTests(VenueTestCase):
    """A denied or unknown withdrawal right never authorizes a plan (Bitget, MEXC, Gate)."""

    def assert_right(self, source: str, code: str) -> dict:
        self.fresh_host()
        body = self.prepare(source, "binance", network="ERC20" if source == "bitget" else "BEP20")
        self.assertEqual(body["status"], "hold", body)
        self.assertEqual([reason["code"] for reason in body["reasons"]], [code], body)
        return body

    def test_bitget_uta_permissions(self):
        self.set_venue(
            "bitget", lambda f: f[BITGET_INFO]["data"].update(permissions=["uta_mgt", "uta_trade"])
        )
        self.assert_right("bitget", "SOURCE_KEY_CANNOT_WITHDRAW")
        self.set_venue("bitget", lambda f: f[BITGET_INFO]["data"].pop("permissions"))
        self.assert_right("bitget", "SOURCE_KEY_RIGHT_UNKNOWN")
        self.reset()
        self.fresh_host()
        self.assertEqual(self.prepare("bitget", "binance", network="ERC20")["status"], "ready")
        self.assert_nothing_sent()

    def test_mexc_key_info_for_the_sessions_own_key(self):
        body = self.prepare("mexc", "binance", network="BEP20")
        self.assertEqual(body["status"], "ready", body)
        reads = [
            call
            for call in self.calls("call_implicit_get")
            if call["args"].get("method") == "spotPrivateGetApiKeyInfo"
        ]
        self.assertTrue(reads)
        # The session added the profile's own access key (recorded by the fake server as a hash only).
        self.assertTrue(all(call["args"]["params"]["accessKey"].startswith("sha256:") for call in reads))
        cases = {
            "no SPOT_WITHDRAW_WRITE": (
                "SOURCE_KEY_CANNOT_WITHDRAW",
                lambda f: f.update(
                    {MEXC_KEY_INFO: mexc_key_info(permissions=["SPOT_ACCOUNT_READ", "SPOT_WITHDRAW_READ"])}
                ),
            ),
            "another key": (
                "SOURCE_KEY_RIGHT_UNKNOWN",
                lambda f: f.update({MEXC_KEY_INFO: mexc_key_info(apikey="mx0someoneelse")}),
            ),
            "no permissions": (
                "SOURCE_KEY_RIGHT_UNKNOWN",
                lambda f: f.update({MEXC_KEY_INFO: mexc_key_info(permissions=None)}),
            ),
            "key info refused": (
                "SOURCE_KEY_RIGHT_UNKNOWN",
                lambda f: f.update(
                    {MEXC_KEY_INFO: {"__error": {"code": "AUTH_FAILED", "message": "mexc 700007"}}}
                ),
            ),
        }
        for name, (code, change) in cases.items():
            with self.subTest(case=name):
                self.reset()
                self.set_venue("mexc", change)
                self.assert_right("mexc", code)
        self.reset()
        self.assert_nothing_sent()

    def test_mexc_key_info_failure_does_not_stop_the_address(self):
        self.set_venue(
            "mexc", lambda f: f.update({MEXC_KEY_INFO: {"__error": {"code": "AUTH_FAILED", "message": "x"}}})
        )
        body, is_error = self.address("mexc", "BEP20")
        self.assertFalse(is_error, body)

    def test_gate_key_right_is_operator_evidence(self):
        cases = {
            "no evidence": ("SOURCE_KEY_RIGHT_UNKNOWN", lambda: evidence_file(self.home, "gate").unlink()),
            "withdraw false": (
                "SOURCE_KEY_CANNOT_WITHDRAW",
                lambda: self.set_evidence("gate", lambda d: d["key"].update(withdraw=False)),
            ),
            "stale": (
                "SOURCE_KEY_RIGHT_UNKNOWN",
                lambda: self.set_evidence(
                    "gate", lambda d: d["key"].update(checkedAt="2026-01-01T00:00:00Z")
                ),
            ),
            "readable by others": (
                "SOURCE_KEY_RIGHT_UNKNOWN",
                lambda: evidence_file(self.home, "gate").chmod(0o644),
            ),
        }
        for name, (code, change) in cases.items():
            with self.subTest(case=name):
                self.reset()
                change()
                body = self.assert_right("gate", code)
                self.assertIn("Gate", body["reasons"][0]["detail"])
        self.reset()
        self.fresh_host()
        body = self.prepare("gate", "binance", network="BEP20")
        self.assertEqual((body["status"], body["readiness"]), ("ready", "conditional"))
        self.assertEqual([item["fact"] for item in body["conditions"]], ["key withdrawal right"])
        # Gate as destination needs no evidence.
        evidence_file(self.home, "gate").unlink()
        self.assertEqual(self.prepare("binance", "gate", network="BEP20")["readiness"], "native")
        self.assert_nothing_sent()


class ConditionalDispatchTests(VenueTestCase):
    """One approval sends a conditional plan once; changed evidence or a changed amount sends nothing."""

    def test_whitebit_and_gate_sources_send_once(self):
        routes = [("whitebit", "binance", "BEP20"), ("gate", "whitebit", "ERC20"), ("okx", "whitebit", "TON")]
        host = self.t3(decisions=["approve"] * len(routes))
        for source, destination, code in routes:
            with self.subTest(route=(source, destination, code)):
                before = len(self.dispatches())
                body, _, _ = host.tool_full(
                    "fundkit_transfer_prepare",
                    {"from": source, "to": destination, "amount": AMOUNT, "network": code},
                    timeout=120,
                )
                self.assertEqual(body["status"], "ready", body)
                reads_before = len(self.calls("fundkit_typed_read"))
                result, _, _ = host.tool_full(
                    "fundkit_transfer_confirm", {"planId": body["planId"]}, timeout=120
                )
                self.assertEqual(result["status"], "sent", result)
                if source == "whitebit":
                    # The whole source is read again through the plan profile (the narrowed public lists,
                    # then the amount reads): before the card and after the approval.
                    again = [c["args"]["read"] for c in self.calls("fundkit_typed_read")[reads_before:]]
                    self.assertEqual(
                        again,
                        ["usdtAsset", "usdtFees", "mainBalance", "withdrawableBalance", "mainBalance"] * 2,
                    )
                stored = json.loads(
                    (self.home / f".local/state/fundkit/plans/{body['planId']}.json").read_text()
                )
                sent = self.dispatches()[before:]
                self.assertEqual([event["args"] for event in sent], [stored["args"]])
                if source == "whitebit":
                    self.assertEqual(
                        sent[0]["args"]["params"]["uniqueId"], "fundkit" + body["planId"].replace("-", "")
                    )
        self.assertEqual(len(host.cards), len(routes))
        # The card names the operator evidence the plan relies on.
        self.assertIn("operator evidence", host.cards[0]["message"])

    def test_changed_or_stale_evidence_sends_nothing(self):
        cases = {
            # The withdrawable USDT is read again through the plan profile before the card.
            "withdrawable fell below the debit": (
                "whitebit",
                "SOURCE_RECHECK_FAILED",
                lambda: self.set_venue(
                    "whitebit", lambda f: f[WHITEBIT_WITHDRAWABLE]["assets"].update(USDT="24")
                ),
            ),
            "deposits now held back below the debit": (
                "whitebit",
                "SOURCE_RECHECK_FAILED",
                lambda: self.set_venue(
                    "whitebit",
                    lambda f: f[WHITEBIT_WITHDRAWABLE].update(
                        lockedBalanceStable="4990", availableBalanceStable="10"
                    ),
                ),
            ),
            "withdrawable read failing": (
                "whitebit",
                "SOURCE_RECHECK_FAILED",
                lambda: self.set_venue(
                    "whitebit",
                    lambda f: f.update(
                        {WHITEBIT_WITHDRAWABLE: {"__error": {"code": "NETWORK_ERROR", "message": "x"}}}
                    ),
                ),
            ),
            # The allowlist setting is part of the key line the plan is bound to.
            "allowlist switched on after the plan": (
                "whitebit",
                "OPERATOR_EVIDENCE_CHANGED",
                lambda: self.set_evidence(
                    "whitebit",
                    lambda d: d["key"].update(addressAllowlist={"enabled": True, "entries": []}),
                ),
            ),
            # The key right rests on the same file, so it is the first check to fail.
            "evidence removed": (
                "whitebit",
                "SOURCE_KEY_RIGHT_UNKNOWN",
                lambda: evidence_file(self.home, "whitebit").unlink(),
            ),
            "Gate key right withdrawn": (
                "gate",
                "SOURCE_KEY_CANNOT_WITHDRAW",
                lambda: self.set_evidence("gate", lambda d: d["key"].update(withdraw=False)),
            ),
        }
        host = self.host_t3
        for name, (source, reason, change) in cases.items():
            with self.subTest(case=name):
                self.reset()
                body, _, _ = host.tool_full(
                    "fundkit_transfer_prepare",
                    {"from": source, "to": "binance", "amount": AMOUNT, "network": "BEP20"},
                    timeout=120,
                )
                self.assertEqual(body.get("status"), "ready", body)
                change()
                result, _, _ = host.tool_full(
                    "fundkit_transfer_confirm", {"planId": body["planId"]}, timeout=120
                )
                self.assertEqual((result["status"], result["reason"]), ("not-sent", reason), result)
                self.assertEqual(host.cards, [])
        self.assertEqual(self.dispatches(), [])
