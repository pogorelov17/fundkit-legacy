"""Round 17, rulings 3 to 6: the two answers of one address check must agree field by field.

3. OKX: the network's USDT contract suffix (`ctAddr`) must end the reference contract on the selected
   raw row and on the gated read's own row (ccxt's `info`, a second answer of the same endpoint). A
   missing or another chain's suffix in either read holds `CONTRACT_MISMATCH`; BEP20 and ERC20 sharing
   one EVM address, each row with its own suffix, verify.
4. Gate: the gated read's own row carries `payment_id` in the raw form the raw row is checked in (a
   string, "" for none): null, a number, whitespace or a missing field holds; the unified tag may be unset
   (missing, null, as the pinned parser leaves it, or "") only for a raw "", and is otherwise the raw memo
   exactly.
5. Unified fields: Binance's and Bybit's unified address must be the raw recipient's; OKX's unified tag
   must be the raw memo; WhiteBIT's unified network may be unset (the pinned parser sets none) but never
   another network, and a raw `memo: ""` holds whatever the unified tag says. A disagreement names the
   field that differs (address or memo).
6. A WhiteBIT contract pin whose explorer URL carries a malformed percent escape is invalid operator
   evidence (`OPERATOR_EVIDENCE_INVALID`, naming the pin) at the lookup and at prepare; the session keeps
   answering, and the next valid request verifies.

The disagreements in 5 are what the fake ccxt-mcp can answer; the pinned parser derives the unified
fields from the raw row (tests/test_real_ccxt_mcp.py has its positive and negative controls). Everything
is synthetic; nothing reaches a venue unless a control approves a card on purpose.
"""

from __future__ import annotations

import copy

from tests.chain_addresses import evm_address, ton_address
from tests.native_support import params_key
from tests.test_contract_repair import RepairCase
from tests.venue_fixtures import CONTRACTS, IDS, address, memo, recipient_of

OKX_RAW = params_key("call_implicit_get", "privateGetAssetDepositAddress", {"ccy": "USDT"})
GATE_RAW = params_key("call_implicit_get", "privateWalletGetDepositAddress", {"currency": "USDT"})
ABSENT = object()
KEEP = object()


def gated_key(code: str, network: str | None = None) -> str:
    return params_key("call_read_method", "fetchDepositAddress", {"network": network or code})


def bybit_key(code: str) -> str:
    return params_key("call_read_method", "fetchDepositAddressesByNetwork", {"network": code})


def put(target: dict, field: str, value) -> None:
    if value is ABSENT:
        target.pop(field, None)
    else:
        target[field] = value


def suffix(code: str) -> str:
    return CONTRACTS[code][-6:]


class AgreementCase(RepairCase):
    def setUp(self) -> None:
        super().setUp()
        self.fresh_host()

    def lookup_holds(self, venue: str, code: str, error: str, *, detail: str | None = None) -> dict:
        self.fresh_host()
        body, is_error = self.address(venue, code)
        self.assertTrue(is_error, body)
        self.assertEqual(body["error"], error, body)
        self.assertIsNone(body["address"], body)
        if detail:
            self.assertIn(detail, body["message"], body)
        return body

    def prepare_holds(self, source: str, destination: str, code: str, error: str, *, detail=None) -> dict:
        body = self.prepare(source, destination, network=code)
        self.assertEqual(body.get("status"), "hold", body)
        self.assertEqual(self.hold_codes(body), [error], body)
        if detail:
            self.assertIn(detail, body["reasons"][0]["detail"], body)
        return body

    def verifies(self, venue: str, code: str) -> dict:
        self.fresh_host()
        body, is_error = self.address(venue, code)
        self.assertFalse(is_error, body)
        self.assertEqual(body["status"], "verified", body)
        self.assertEqual(body["address"], recipient_of(venue, code)[0], body)
        self.assertEqual((body.get("memo") or {}).get("value"), recipient_of(venue, code)[1], body)
        return body


# ------------------------------------------------------------------------------------------ ruling 3
class OkxContractSuffixTests(AgreementCase):
    def rows(self, code: str, *, raw=KEEP, gated=KEEP) -> None:
        """Set the selected raw row's and the gated read's own row's ctAddr for `code` (None: JSON null)."""

        def change(f):
            if raw is not KEEP:
                for row in f[OKX_RAW]["data"]:
                    if row["chain"] == IDS["okx"][code] and row["selected"]:
                        put(row, "ctAddr", raw)
            if gated is not KEEP:
                answer = copy.deepcopy(f[gated_key(code)])
                put(answer["info"], "ctAddr", gated)
                f[gated_key(code)] = answer

        self.set_venue("okx", change)

    def cases(self, code: str) -> dict:
        other = "ERC20" if code == "BEP20" else "BEP20"
        wrong = {
            "another chain's suffix": suffix(other),
            "missing": ABSENT,
            "null": None,
            "empty": "",
            "too short": suffix(code)[-5:],
            "the whole other contract": CONTRACTS[other],
        }
        cases = {f"gated row {name}": {"gated": value} for name, value in wrong.items()}
        if code == "BEP20":
            # The raw row's check is round 3's; the other direction, as a control.
            for name in ("another chain's suffix", "missing", "null"):
                cases[f"raw row {name}"] = {"raw": wrong[name]}
        return cases

    def test_a_suffix_that_does_not_end_the_contract_in_either_read_holds(self):
        for code in ("BEP20", "TON"):
            for name, change in self.cases(code).items():
                with self.subTest(network=code, case=name):
                    self.reset()
                    self.rows(code, **change)
                    body = self.lookup_holds("okx", code, "CONTRACT_MISMATCH", detail="ctAddr")
                    self.assertIn("gated" if "gated" in change else "address row", body["message"], body)
                    self.prepare_holds("bybit", "okx", code, "CONTRACT_MISMATCH", detail="ctAddr")
        self.assert_nothing_sent()

    def test_a_wrong_gated_suffix_around_the_card_sends_nothing(self):
        self.boundary(
            "bybit",
            "okx",
            lambda: self.rows("BEP20", gated=suffix("ERC20")),
            inner="ctAddr",
            reason="DESTINATION_RECHECK_FAILED",
            network="BEP20",
        )
        self.assertEqual(self.dispatches(), [])

    def test_one_evm_address_on_two_chains_with_their_own_suffixes_verifies(self):
        self.assertEqual(address("okx", "BEP20"), address("okx", "ERC20"))
        for code in ("BEP20", "ERC20"):
            with self.subTest(network=code):
                body = self.verifies("okx", code)
                self.assertEqual(body["network"]["venueId"], IDS["okx"][code])
        sent = self.sends("bybit", "okx", network="BEP20")
        self.assertEqual(sent["result"]["status"], "sent")
        self.assertEqual(len(self.dispatches()), 1)


# ------------------------------------------------------------------------------------------ ruling 4
class GatePaymentIdTests(AgreementCase):
    def gated(self, code: str, *, info=KEEP, tag=KEEP) -> None:
        """The gated read's own row's payment_id and the unified tag (None: JSON null)."""

        def change(f):
            answer = copy.deepcopy(f[gated_key(code)])
            if info is not KEEP:
                put(answer["info"], "payment_id", info)
            if tag is not KEEP:
                put(answer, "tag", tag)
            f[gated_key(code)] = answer

        self.set_venue("gate", change)

    def raw_payment_id(self, code: str, value) -> None:
        def change(f):
            for row in f[GATE_RAW]["multichain_addresses"]:
                if row["chain"] == IDS["gate"][code]:
                    put(row, "payment_id", value)

        self.set_venue("gate", change)

    def test_the_gated_rows_payment_id_is_read_as_strictly_as_the_raw_rows(self):
        cases = {
            ("BEP20", "null"): None,
            ("BEP20", "a number"): 0,
            ("BEP20", "whitespace"): " ",
            ("BEP20", "a list"): [],
            ("BEP20", "missing"): ABSENT,
            ("BEP20", "a memo the raw row lacks"): "12345",
            ("TON", "null"): None,
            ("TON", "padded"): f" {memo('gate', 'TON')}",
            ("TON", "another memo"): "1029384757",
            ("TON", "the memo as a number"): int(memo("gate", "TON")),
            ("TON", "empty"): "",
        }
        for (code, name), value in cases.items():
            with self.subTest(network=code, case=name):
                self.reset()
                self.gated(code, info=value)
                body = self.lookup_holds("gate", code, "READS_DISAGREE", detail="payment_id")
                self.assertNotIn("address,", body["message"], body)
                self.prepare_holds("okx", "gate", code, "READS_DISAGREE", detail="payment_id")
        self.assert_nothing_sent()

    def test_the_raw_rows_payment_id_keeps_its_validator(self):
        for name, value, error in (
            ("null", None, "MEMO_FIELD_INVALID"),
            ("missing", ABSENT, "MEMO_FIELD_MISSING"),
            ("whitespace", "  ", "MEMO_FIELD_INVALID"),
        ):
            with self.subTest(case=name):
                self.reset()
                self.raw_payment_id("BEP20", value)
                self.lookup_holds("gate", "BEP20", error)
        self.assert_nothing_sent()

    def test_the_unified_tag_is_unset_only_for_a_raw_empty_memo(self):
        # Unset for "": verified (the pinned parser answers null; the fake's default is "").
        for name, tag in (("null", None), ("missing", ABSENT), ("empty", "")):
            with self.subTest(code="BEP20", tag=name):
                self.reset()
                self.gated("BEP20", tag=tag)
                body = self.verifies("gate", "BEP20")
                self.assertIn("fetchDepositAddress", body["source"]["reads"])
        # A tag beside a raw "", and anything but TON's exact memo, holds and names the memo.
        for code, name, tag in (
            ("BEP20", "a memo", "12345"),
            ("TON", "null", None),
            ("TON", "missing", ABSENT),
            ("TON", "padded", f"{memo('gate', 'TON')} "),
            ("TON", "another memo", "1029384757"),
        ):
            with self.subTest(code=code, tag=name):
                self.reset()
                self.gated(code, tag=tag)
                self.lookup_holds("gate", code, "READS_DISAGREE", detail="memo")
        # The exact TON memo in both rows and the unified tag verifies and sends with it.
        self.reset()
        self.verifies("gate", "TON")
        sent = self.sends("okx", "gate", network="TON")
        self.assertEqual(sent["result"]["status"], "sent")
        self.assertEqual(len(self.dispatches()), 1)
        self.assertEqual(self.dispatches()[0]["args"].get("tag"), memo("gate", "TON"))

    def test_a_null_gated_payment_id_around_the_card_sends_nothing(self):
        self.boundary(
            "okx",
            "gate",
            lambda: self.gated("BEP20", info=None),
            inner="payment_id",
            reason="DESTINATION_RECHECK_FAILED",
            network="BEP20",
        )
        self.assertEqual(self.dispatches(), [])


# ------------------------------------------------------------------------------------------ ruling 5
class UnifiedFieldTests(AgreementCase):
    def unified(self, venue: str, code: str, **fields) -> None:
        """Set unified fields of the gated answer (ABSENT removes one)."""

        def change(f):
            if venue == "bybit":
                answer = copy.deepcopy(f[bybit_key(code)])
                target = answer[code]
                key = bybit_key(code)
            else:
                key = gated_key(code, IDS["whitebit"][code] if venue == "whitebit" else None)
                answer = copy.deepcopy(f[key])
                target = answer
            for field, value in fields.items():
                put(target, field, value)
            f[key] = answer

        self.set_venue(venue, change)

    def test_binance_and_bybit_unified_address_must_be_the_raw_recipients(self):
        other = evm_address("round17-unified-other")
        for venue in ("binance", "bybit"):
            with self.subTest(venue=venue):
                self.reset()
                self.unified(venue, "BEP20", address=other)
                body = self.lookup_holds(venue, "BEP20", "READS_DISAGREE", detail="address")
                self.assertNotIn("tag", body["message"], body)
                self.prepare_holds("okx", venue, "BEP20", "READS_DISAGREE", detail="address")
                self.reset()
                self.unified(venue, "BEP20", address=ABSENT)
                self.lookup_holds(venue, "BEP20", "READS_DISAGREE", detail="address")
        self.assert_nothing_sent()

    def test_binance_memo_only_disagreement_names_the_memo(self):
        def change(f):
            answer = copy.deepcopy(f[gated_key("BEP20")])
            answer["info"]["tag"] = "12345"
            f[gated_key("BEP20")] = answer

        self.set_venue("binance", change)
        body = self.lookup_holds("binance", "BEP20", "READS_DISAGREE", detail="tag")
        self.assertNotIn("address", body["message"], body)
        self.assert_nothing_sent()

    def test_okx_unified_tag_must_be_the_raw_memo(self):
        ton = memo("okx", "TON")
        cases = (
            ("TON", "another memo", "7654322"),
            ("TON", "padded", f" {ton}"),
            ("TON", "missing", ABSENT),
            ("TON", "null", None),
            ("TON", "a number", int(ton)),
            ("BEP20", "a memo the raw row lacks", "12345"),
        )
        for code, name, tag in cases:
            with self.subTest(network=code, tag=name):
                self.reset()
                self.unified("okx", code, tag=tag)
                body = self.lookup_holds("okx", code, "READS_DISAGREE", detail="tag")
                self.assertNotIn("address", body["message"], body)
                self.prepare_holds("bybit", "okx", code, "READS_DISAGREE", detail="tag")
        # Address-only: the message names the address, not the memo.
        self.reset()
        self.unified("okx", "TON", address=ton_address("round17-okx-other"))
        body = self.lookup_holds("okx", "TON", "READS_DISAGREE", detail="address")
        self.assertNotIn("tag", body["message"], body)
        self.assert_nothing_sent()

    def test_unchanged_unified_fields_verify_on_each_venue(self):
        for venue, code in (("binance", "BEP20"), ("bybit", "BEP20"), ("okx", "TON"), ("okx", "BEP20")):
            with self.subTest(venue=venue, network=code):
                self.verifies(venue, code)
        # OKX with no memo: the pinned parser's null unified tag verifies.
        self.reset()
        self.unified("okx", "BEP20", tag=None)
        self.verifies("okx", "BEP20")

    def test_whitebit_unified_network_may_be_unset_but_never_another(self):
        for name, value in (("missing", ABSENT), ("null", None), ("the requested network", "BEP20")):
            with self.subTest(network=name):
                self.reset()
                self.unified("whitebit", "BEP20", network=value)
                self.verifies("whitebit", "BEP20")
        for value in ("ERC20", "TRC20", "BSC", ""):
            with self.subTest(network=value):
                self.reset()
                self.unified("whitebit", "BEP20", network=value)
                self.lookup_holds("whitebit", "BEP20", "WRONG_CHAIN", detail=repr(value).replace("'", '"'))
                self.prepare_holds("okx", "whitebit", "BEP20", "WRONG_CHAIN")
        self.assert_nothing_sent()

    def test_whitebit_raw_empty_memo_holds_whatever_the_unified_tag(self):
        key = gated_key("BEP20", IDS["whitebit"]["BEP20"])
        for name, tag in (("empty", ""), ("null", None), ("missing", ABSENT)):
            with self.subTest(tag=name):
                self.reset()

                def change(f, t=tag):
                    answer = copy.deepcopy(f[key])
                    answer["info"]["account"]["memo"] = ""
                    put(answer, "tag", t)
                    f[key] = answer

                self.set_venue("whitebit", change)
                self.lookup_holds("whitebit", "BEP20", "MEMO_REQUIRED_MISSING", detail="memo")
                self.prepare_holds("okx", "whitebit", "BEP20", "MEMO_REQUIRED_MISSING")
        # An absent optional memo (BEP20) and a valid required one (TON) verify.
        self.reset()
        self.verifies("whitebit", "BEP20")
        self.verifies("whitebit", "TON")
        self.assert_nothing_sent()

    def test_unified_disagreements_around_the_card_send_nothing(self):
        other = evm_address("round17-unified-other")
        for venue, source, change, inner in (
            ("binance", "okx", lambda: self.unified("binance", "BEP20", address=other), "address"),
            ("bybit", "okx", lambda: self.unified("bybit", "BEP20", address=other), "address"),
            ("whitebit", "okx", lambda: self.unified("whitebit", "BEP20", network="ERC20"), "ERC20"),
        ):
            with self.subTest(venue=venue):
                self.boundary(
                    source, venue, change, inner=inner, reason="DESTINATION_RECHECK_FAILED", network="BEP20"
                )
        self.boundary(
            "bybit",
            "okx",
            lambda: self.unified("okx", "TON", tag="7654322"),
            inner="tag",
            reason="DESTINATION_RECHECK_FAILED",
            network="TON",
        )
        self.assertEqual(self.dispatches(), [])


# ------------------------------------------------------------------------------------------ ruling 6
class WhitebitExplorerEscapeTests(AgreementCase):
    MALFORMED = ("%", "%zz", "%E0%A4%A", "%C3%28")

    def pin(self, code: str, direction: str, explorer: str) -> None:
        def change(record):
            for row in record["contracts"]:
                if row["network"] == code and row["direction"] == direction:
                    row["explorer"] = explorer

        self.set_evidence("whitebit", change)

    def explorer(self, code: str, tail: str) -> str:
        return f"https://bscscan.com/token/{CONTRACTS[code]}{tail}"

    def test_a_malformed_escape_is_invalid_evidence_naming_the_pin(self):
        for tail in self.MALFORMED:
            with self.subTest(tail=tail):
                self.reset()
                self.pin("BEP20", "deposit", self.explorer("BEP20", tail))
                body = self.lookup_holds("whitebit", "BEP20", "OPERATOR_EVIDENCE_INVALID")
                self.assertIn("BNB Smart Chain (BEP20)", body["message"], body)
                self.assertIn("explorer", body["message"], body)
                held = self.prepare_holds("okx", "whitebit", "BEP20", "OPERATOR_EVIDENCE_INVALID")
                self.assertIn("BNB Smart Chain (BEP20)", held["reasons"][0]["detail"], held)
                # The session keeps answering: another network's valid pin verifies right after.
                self.verifies("whitebit", "TRC20")
        self.assert_nothing_sent()

    def test_a_malformed_withdraw_pin_holds_the_source_and_a_fixed_pin_verifies(self):
        self.pin("BEP20", "withdraw", self.explorer("BEP20", "%zz"))
        self.fresh_host()
        held = self.prepare_holds("whitebit", "okx", "BEP20", "OPERATOR_EVIDENCE_INVALID")
        self.assertIn("BNB Smart Chain (BEP20)", held["reasons"][0]["detail"], held)
        # The operator corrects the pin and imports it again: the next request verifies.
        self.pin("BEP20", "withdraw", self.explorer("BEP20", ""))
        self.pin("BEP20", "deposit", self.explorer("BEP20", "%zz"))
        self.lookup_holds("whitebit", "BEP20", "OPERATOR_EVIDENCE_INVALID")
        self.pin("BEP20", "deposit", self.explorer("BEP20", "%3F"))
        self.verifies("whitebit", "BEP20")
        self.assert_nothing_sent()
