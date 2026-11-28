"""The eight venues through the public tools: every deposit address and all 56 directed pairs.

Offline: mock Doppler on loopback, the synthetic ccxt-mcp with the fixtures of
tests/venue_fixtures.py, a T3-shaped host. The session is the operator's terminal session with the
three API passphrases typed up front and Gate's provisioning read allowed (`--allow-provisioning
gate`), as references/recipients.md requires; a headless session without that consent holds Gate.
Nothing is confirmed: no card is opened and nothing is dispatched.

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
    BITGET_CLASSIC_PROBE,
    CODES,
    IDS,
    LABELS,
    MEXC_NETWORKS,
    VENUES,
    address,
    all_venue_fixtures,
    bitget_address,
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
    okx_address_row,
    okx_gated,
)

AMOUNT = "25"
OKX_CURRENCIES = params_key("call_implicit_get", "privateGetAssetCurrencies", {"ccy": "USDT"})
# The holds the venue contract itself imposes, before any read (lib/venues/whitebit.mjs).
WHITEBIT_DESTINATION = "CONTRACT_NOT_PUBLISHED"
WHITEBIT_SOURCE = "SOURCE_BALANCE_NOT_VISIBLE"


def fee_of(fixtures: dict) -> dict:
    return fixtures["call_read_method:fetchDepositWithdrawFee"]["info"]


class VenueTestCase(NativeTestCase):
    """All eight venues in one operator session with passphrases and Gate provisioning consent."""

    provisioning = ("--allow-provisioning", "gate")

    def setUp(self) -> None:
        super().setUp()
        self.fixtures = all_venue_fixtures()
        self.write_fixtures()
        # --keep: the session outlives a host, so a case can start fresh profiles (no cached key check).
        self.session(
            "--keep",
            "--passphrase",
            "okx,bitget,kucoin",
            *self.provisioning,
            passphrases=PASSPHRASES,
        )
        self.host_t3 = self.t3()

    def address(self, exchange: str, network: str) -> tuple[dict, bool]:
        body, is_error, _ = self.host_t3.tool_full(
            "fundkit_deposit_address", {"exchange": exchange, "network": network}, timeout=120
        )
        return body, is_error

    def prepare(self, source: str, destination: str, **extra) -> dict:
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

    def assert_nothing_sent(self) -> None:
        self.assertEqual(self.dispatches(), [])
        self.assertEqual(self.host_t3.cards, [])
        names = {call["name"] for call in self.calls()}
        self.assertTrue(
            names <= {"call_implicit_get", "call_read_method", "get_safety_status", "list_accounts"}, names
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
                with self.subTest(venue=venue, network=code):
                    if venue == "whitebit":
                        self.assertTrue(is_error)
                        self.assertEqual(body["error"], WHITEBIT_DESTINATION)
                        self.assertIsNone(body["qr"])
                        continue
                    self.assertFalse(is_error, body)
                    self.assertEqual(body["status"], "verified")
                    self.assertEqual(body["network"]["code"], code)
                    self.assertTrue(body["qr"]["verified"])
                    if venue not in ("binance", "bybit"):
                        self.assertEqual(body["address"], address(venue, code))
                        self.assertEqual(body["memo"]["value"], memo(venue, code))
                        self.assertEqual(body["network"]["venueId"], IDS[venue][code])
        verified = sorted({key.split("/")[0] for key, row in matrix.items() if row["status"] == "verified"})
        self.assertEqual(verified, sorted(v for v in VENUES if v != "whitebit"))
        # WhiteBIT holds before any read: no profile was started for it.
        self.assertNotIn("whitebit-dst", self.starts())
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
                        "network": body["plan"]["network"],
                        "fee": body["plan"]["fee"],
                        "credit": body["plan"]["credit"],
                        "destinationMinimum": body["plan"]["destinationMinimum"],
                        "otherNetworks": [(item["network"], item["code"]) for item in body["otherNetworks"]],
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
                    if "whitebit" in (source, destination):
                        self.assertEqual(body["status"], "hold", body)
                        codes = {reason["code"] for reason in body["reasons"]}
                        expected = set()
                        if source == "whitebit":
                            expected.add(WHITEBIT_SOURCE)
                        if destination == "whitebit":
                            expected.add(WHITEBIT_DESTINATION)
                        self.assertEqual(codes, expected)
                        continue
                    self.assertEqual(body.get("status"), "ready", body)
                    plan = body["plan"]
                    self.assertEqual(plan["amount"], f"{AMOUNT} USDT")
                    self.assertTrue(
                        plan["recipientSource"].startswith(f"read from your {LABELS[destination]}")
                    )
        ready = [key for key, row in matrix.items() if row["status"] == "ready"]
        self.assertEqual(len(matrix), 56)
        self.assertEqual(len(ready), 42)
        self.assertNotIn("whitebit-src", self.starts())
        self.assertNotIn("whitebit-dst", self.starts())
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
                # Bitget, Gate and MEXC key reads show no withdrawal right either way; the plan says so.
                self.assertEqual("sourceKeyRight" in body["plan"], source in ("bitget", "gate", "mexc"))
                stored = json.loads(
                    (self.home / f".local/state/fundkit/plans/{body['planId']}.json").read_text()
                )
                args = stored["args"]
                self.assertEqual((args["code"], args["network"], args["address"]), ("USDT", code, recipient))
                self.assertEqual(args.get("tag"), memo(destination, code))
                expected_params = {"okx": {"fee": fee.split()[0]}, "bitget": {"uta": False}}.get(source, {})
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
            return params_key(
                "call_implicit_get",
                "privateSpotGetV2SpotWalletDepositAddress",
                {"coin": "USDT", "chain": IDS["bitget"][code]},
            )

        def chain(f, code="BEP20"):
            return next(r for r in fee_of(f)["chains"] if r["chain"] == IDS["bitget"][code])

        uta = params_key("call_implicit_get", "privateUtaGetV3AccountSettings")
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
                "unified account": (
                    "ACCOUNT_MODE_UNSUPPORTED",
                    lambda f: f.update({uta: {"code": "00000", "data": {}}}),
                ),
                "mode probe timeout": (
                    "ACCOUNT_MODE_UNREADABLE",
                    lambda f: f.update({uta: {"__error": {"code": "TIMEOUT", "message": "timeout"}}}),
                ),
                "address is contract": (
                    "ADDRESS_IS_CONTRACT",
                    lambda f: f[addr_key()]["data"].update(
                        address="0x55d398326f99059ff775485246999027b3197955"
                    ),
                ),
            },
        )
        self.assertIs(BITGET_CLASSIC_PROBE["__error"]["code"], "EXCHANGE_ERROR")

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
                f[params_key("call_read_method", "fetchDepositAddress", {"network": code})] = {
                    "__error": {"code": "INVALID_ADDRESS", "message": "gate address is invalid"}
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
            ("okx", "ABOVE_WITHDRAW_MAX", lambda f: f[okx_rows]["data"][1].update(usedWdQuota="9999990")),
            (
                "okx",
                "INSUFFICIENT_BALANCE",
                lambda f: f[params_key("call_read_method", "fetchBalance", {"type": "funding"})].update(
                    USDT={"free": 1}
                ),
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
            if call["args"].get("method") == "privateSpotGetV2SpotWalletDepositAddress"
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
        # Binance BSC fee 0.29 (unconfirmed model) and 0.1% of 25 = 0.025 at KuCoin.
        self.assertEqual(body["plan"]["credit"], "24.685\u201324.975")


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

    def test_whitebit_holds_before_credentials_or_a_read(self):
        host = self.t3()
        body, is_error, _ = host.tool_full(
            "fundkit_deposit_address", {"exchange": "whitebit", "network": "TON"}
        )
        self.assertTrue(is_error)
        self.assertEqual(body["error"], WHITEBIT_DESTINATION)
        for request in ({"from": "whitebit", "to": "binance"}, {"from": "binance", "to": "whitebit"}):
            body, _, _ = host.tool_full("fundkit_transfer_prepare", {**request, "amount": AMOUNT})
            self.assertEqual(body["status"], "hold")
            self.assertEqual(body["dispatch"], "none")
        self.assertEqual([alias for alias in self.starts() if alias.startswith("whitebit")], [])
