"""Round 13 (finding 1): a recipient is a real mainnet address, compared by the account it names.

- lib/venues/addresses.mjs, tests/chain_addresses.py and the guide's own checker
  (references/recipients.md#address-checks) agree on every vector: the guide's table, the EIP-55
  examples, a bad Tron checksum, a testnet or masterchain TON address, mixed base64 alphabets, the raw
  TON form, surrounding space;
- every synthetic deposit address in the fixtures is a valid mainnet address;
- through fundkit_deposit_address and fundkit_transfer_prepare, an invalid address holds
  `ADDRESS_INVALID` and any encoding of a USDT contract (the TON master non-bounceable or in standard
  base64, an EVM contract in another letter case, the other EVM chain's contract) holds
  `ADDRESS_IS_CONTRACT`;
- a venue's contract field in another encoding of the reference contract still matches, and a testnet
  encoding or a bad EIP-55 case does not.
"""

from __future__ import annotations

import json
import re
import subprocess
import textwrap
import unittest

from tests import native_support
from tests.chain_addresses import (
    eip55,
    evm_address,
    identity,
    keccak256,
    ton_account,
    ton_address,
    ton_friendly,
    tron_address,
    tron_from_payload,
)
from tests.support import NODE, ROOT
from tests.test_final_recheck import FinalRecheckCase, kucoin_row
from tests.venue_fixtures import CODES, CONTRACTS, VENUES, address, kucoin_address_key

USDT_TON = CONTRACTS["TON"]
MASTER = ton_account(USDT_TON)
EIP55_EXAMPLES = (
    "0x5aAeb6053F3E94C9b9A09f33669435E7Ef1BeAed",
    "0xfB6916095ca1df60bB79Ce92cE3Ea74c37c5d359",
    "0xdbF03B407c01E7cD3CBea99509d93f8DDDC8C6FB",
    "0xD1220A0cf47c7B9Be7A2E6BA89F429762e7b9aDb",
    "0x52908400098527886E0F7030069857D2E4169EE7",
    "0x8617E340B3D01FA5F11F306F4090FD50E238070D",
    "0xde709f2102306220921060314715629080e2fb77",
    "0x27b1fdb04752bbc536007a920d24acb045561c26",
)


def flip_case(address: str) -> str:
    """The same digits with one letter's case changed: no longer the EIP-55 checksum."""
    digits = list(address)
    for index in range(2, len(digits)):
        if digits[index].isalpha():
            digits[index] = digits[index].swapcase()
            return "".join(digits)
    raise ValueError(address)


def vectors() -> list[tuple[str, str, bool]]:
    """(network code, string, valid) for every case the three checkers must agree on."""
    cases = [
        ("TON", USDT_TON, True),
        ("TON", "UQCxE6mUtQJKFnGfaROTKOt1lZbDiiX1kCixRv7Nw2Id_p0p", True),
        ("TON", "EQCxE6mUtQJKFnGfaROTKOt1lZbDiiX1kCixRv7Nw2Id/sDs", True),
        ("TON", "EQB5ss754loOqK06QDTi14zN42G/dN_oE-sW_jQ3tgTOS135", False),
        ("TON", "EQCxE6mUtQJKFnGfaROTKOt1lZbDiiX1kCixRv7Nw2Id_sDt", False),
        ("TON", "kQCxE6mUtQJKFnGfaROTKOt1lZbDiiX1kCixRv7Nw2Id_ntm", False),
        ("TON", "Ef-xE6mUtQJKFnGfaROTKOt1lZbDiiX1kCixRv7Nw2Id_j-k", False),
        ("TON", ton_friendly(MASTER, bounceable=False, testnet=True), False),
        ("TON", ton_friendly(MASTER, url=False)[:-1] + "=", False),
        ("TON", "0:" + MASTER.hex(), False),
        ("TON", " " + USDT_TON, False),
        ("TRC20", CONTRACTS["TRC20"], True),
        ("TRC20", "TR7NHqjeKQxGTCi8q8ZY4pL8otSzgjLj6u", False),
        ("TRC20", native_support.BINANCE_TRX, True),
        ("TRC20", tron_from_payload(b"\x42" + bytes(20)), False),
        ("TRC20", "41a614f803b6fd780986a42c78ec9c7f77e6ded13c", False),
        ("BEP20", CONTRACTS["BEP20"], True),
        ("ERC20", CONTRACTS["ERC20"], True),
        ("ERC20", CONTRACTS["ERC20"].lower(), True),
        ("ERC20", "0x" + CONTRACTS["ERC20"][2:].upper(), True),
        ("ERC20", flip_case(CONTRACTS["ERC20"]), False),
        ("BEP20", "0x1b6C0d8D0aF0A3a0b6F6e4E5bC6a7F2d3C4e5F60", False),
        ("BEP20", "0X" + CONTRACTS["BEP20"][2:], False),
        ("BEP20", CONTRACTS["BEP20"] + "0", False),
    ]
    cases += [("ERC20", example, True) for example in EIP55_EXAMPLES]
    cases += [("ERC20", flip_case(example), False) for example in EIP55_EXAMPLES[:4]]
    for index in range(12):
        cases += [
            ("BEP20", evm_address(f"v{index}"), True),
            ("TRC20", tron_address(f"v{index}"), True),
            ("TON", ton_address(f"v{index}"), True),
            ("TON", ton_address(f"v{index}", bounceable=True), True),
        ]
    return cases


def js_identities(cases: list[tuple[str, str]]) -> list:
    script = (
        "import { addressIdentity } from './lib/venues/addresses.mjs';"
        "import { NETWORKS } from './lib/venues/networks.mjs';"
        "import { keccak256 } from './lib/venues/keccak.mjs';"
        "const cases = JSON.parse(process.argv[1]);"
        "const out = cases.map(([code, value]) => addressIdentity(NETWORKS[code], value));"
        "out.push(['', 'abc', 'a'.repeat(200)].map((t) => keccak256(Buffer.from(t)).toString('hex')));"
        "console.log(JSON.stringify(out));"
    )
    run = subprocess.run(
        [NODE, "--input-type=module", "-e", script, json.dumps(cases)],
        cwd=ROOT,
        capture_output=True,
        text=True,
        timeout=60,
        check=True,
    )
    return json.loads(run.stdout)


def guide_checker() -> str:
    """The checker the guide lets the agent run, copied from references/recipients.md."""
    text = (ROOT / "references" / "recipients.md").read_text()
    section = text.split("### Address checks", 1)[1]
    return textwrap.dedent(re.search(r"python3 -I -c '\n(.*?)\n  ' '<address>'", section, re.S).group(1))


class AddressCheckerAgreementTests(unittest.TestCase):
    def test_keccak_matches_the_published_vectors(self):
        self.assertEqual(
            keccak256(b"").hex(), "c5d2460186f7233c927e7db2dcc703c0e500b653ca82273b7bfad8045d85a470"
        )
        self.assertEqual(
            keccak256(b"abc").hex(), "4e03657aea45a94fc7d47ba826c8d667c0d1e6e33a64a036ec44f58fa12d6c45"
        )
        for example in EIP55_EXAMPLES:
            self.assertEqual(eip55(example), example if example != example.lower() else eip55(example))
        self.assertEqual(eip55(EIP55_EXAMPLES[0].lower()), EIP55_EXAMPLES[0])
        self.assertEqual(eip55(CONTRACTS["ERC20"].lower()), CONTRACTS["ERC20"])

    def test_lib_python_and_guide_agree_on_every_vector(self):
        cases = vectors()
        out = js_identities([(code, value) for code, value, _ in cases])
        keccak = out.pop()
        self.assertEqual(keccak[0], keccak256(b"").hex())
        self.assertEqual(keccak[1], keccak256(b"abc").hex())
        self.assertEqual(keccak[2], keccak256(b"a" * 200).hex())
        checker = guide_checker()
        for (code, value, valid), js in zip(cases, out, strict=True):
            with self.subTest(network=code, value=value):
                self.assertEqual(js["ok"], valid, js)
                self.assertEqual(identity(code, value) is not None, valid)
                if valid:
                    self.assertEqual(js["identity"], identity(code, value))
                guide = subprocess.run(
                    ["python3", "-I", "-c", checker, value],
                    capture_output=True,
                    text=True,
                    timeout=30,
                    check=False,
                )
                self.assertEqual(guide.stdout.strip() == "OK", valid, guide.stdout + guide.stderr)

    def test_encodings_of_one_account_have_one_identity(self):
        forms = [
            USDT_TON,
            ton_friendly(MASTER, bounceable=False),
            ton_friendly(MASTER, url=False),
            ton_friendly(MASTER, bounceable=False, url=False),
        ]
        out = js_identities([("TON", form) for form in forms])[:-1]
        self.assertEqual({item["identity"] for item in out}, {"ton:0:" + MASTER.hex()})
        evm = [CONTRACTS["BEP20"], CONTRACTS["BEP20"].lower(), "0x" + CONTRACTS["BEP20"][2:].upper()]
        out = js_identities([("BEP20", form) for form in evm])[:-1]
        self.assertEqual({item["identity"] for item in out}, {"evm:" + CONTRACTS["BEP20"][2:].lower()})


class FixtureAddressesAreValidTests(unittest.TestCase):
    def test_every_synthetic_deposit_address_is_a_valid_mainnet_address(self):
        named = {
            "BINANCE_BSC": ("BEP20", native_support.BINANCE_BSC),
            "BINANCE_BSC_OLD": ("BEP20", native_support.BINANCE_BSC_OLD),
            "BYBIT_BSC": ("BEP20", native_support.BYBIT_BSC),
            "BINANCE_TRX": ("TRC20", native_support.BINANCE_TRX),
            "BINANCE_TON": ("TON", native_support.BINANCE_TON),
        }
        for venue in VENUES:
            for code in CODES:
                named[f"{venue}/{code}"] = (code, address(venue, code))
        for name, (code, value) in named.items():
            with self.subTest(name=name):
                self.assertIsNotNone(identity(code, value), value)
                for contract in CONTRACTS.values():
                    self.assertNotEqual(identity(code, value), identity(code, contract))
        evm = [value for code, value in named.values() if code in ("BEP20", "ERC20")]
        self.assertTrue(any(value != value.lower() for value in evm), "no checksummed EVM fixture")


class AddressIdentityEntryPointTests(FinalRecheckCase):
    """The checks through the public tools, on KuCoin's raw v3 address row (its only address read)."""

    def with_address(self, code: str, value: str) -> None:
        self.reset()
        self.set_venue("kucoin", lambda f: f[kucoin_address_key(code)]["data"][0].update(address=value))
        self.fresh_host()

    def assert_both_hold(self, code: str, value: str, expected: str) -> None:
        self.with_address(code, value)
        body, is_error = self.address("kucoin", code)
        self.assertTrue(is_error, body)
        self.assertEqual(body["error"], expected, body)
        self.assertIsNone(body["address"], body)
        plan = self.prepare("okx", "kucoin", network=code)
        self.assertEqual(plan.get("status"), "hold", plan)
        self.assertEqual(self.hold_codes(plan), [expected], plan)

    def test_invalid_addresses_hold(self):
        cases = {
            "Tron checksum": ("TRC20", "TR7NHqjeKQxGTCi8q8ZY4pL8otSzgjLj6u"),
            "Tron version byte": ("TRC20", tron_from_payload(b"\x42" + bytes(20))),
            "TON testnet": ("TON", ton_friendly(ton_account(address("kucoin", "TON")), testnet=True)),
            "TON masterchain": ("TON", ton_friendly(ton_account(address("kucoin", "TON")), workchain=-1)),
            "TON checksum": (
                "TON",
                address("kucoin", "TON")[:-1] + ("A" if address("kucoin", "TON")[-1] != "A" else "B"),
            ),
            "TON raw form": ("TON", "0:" + ton_account(address("kucoin", "TON")).hex()),
            "EVM checksum": ("BEP20", flip_case(address("kucoin", "BEP20"))),
        }
        for name, (code, value) in cases.items():
            with self.subTest(case=name):
                self.assert_both_hold(code, value, "ADDRESS_INVALID")
        self.assertEqual(self.dispatches(), [])

    def test_any_encoding_of_a_usdt_contract_holds(self):
        cases = {
            "TON master bounceable": ("TON", USDT_TON),
            "TON master non-bounceable": ("TON", ton_friendly(MASTER, bounceable=False)),
            "TON master standard base64": ("TON", ton_friendly(MASTER, bounceable=False, url=False)),
            "BEP20 contract lowercase": ("BEP20", CONTRACTS["BEP20"].lower()),
            "BEP20 contract uppercase": ("BEP20", "0x" + CONTRACTS["BEP20"][2:].upper()),
            "ERC20 contract on BEP20": ("BEP20", CONTRACTS["ERC20"]),
            "BEP20 contract on ERC20": ("ERC20", CONTRACTS["BEP20"].lower()),
            "Tron contract": ("TRC20", CONTRACTS["TRC20"]),
        }
        for name, (code, value) in cases.items():
            with self.subTest(case=name):
                self.assert_both_hold(code, value, "ADDRESS_IS_CONTRACT")
        self.assertEqual(self.dispatches(), [])

    def test_a_valid_address_in_another_encoding_is_shown_exactly_as_read(self):
        lower = address("kucoin", "BEP20").lower()
        bounceable = ton_friendly(ton_account(address("kucoin", "TON")), bounceable=True)
        for code, value in (("BEP20", lower), ("TON", bounceable)):
            with self.subTest(network=code):
                self.with_address(code, value)
                body, is_error = self.address("kucoin", code)
                self.assertFalse(is_error, body)
                self.assertEqual(body["address"], value)

    def test_contract_field_in_another_encoding_of_the_reference_still_matches(self):
        def both(code: str, value: str) -> None:
            def change(f):
                kucoin_row(f, code)["contractAddress"] = value
                f[kucoin_address_key(code)]["data"][0]["contractAddress"] = value

            self.reset()
            self.set_venue("kucoin", change)
            self.fresh_host()

        for code, value, expected in (
            ("TON", ton_friendly(MASTER, bounceable=False), None),
            ("TON", "0:" + MASTER.hex(), None),
            ("TON", ton_friendly(MASTER, url=False), None),
            ("BEP20", "0x" + CONTRACTS["BEP20"][2:].upper(), None),
            ("TON", ton_friendly(MASTER, testnet=True), "CONTRACT_MISMATCH"),
            ("BEP20", flip_case(CONTRACTS["BEP20"]), "CONTRACT_MISMATCH"),
            ("BEP20", CONTRACTS["ERC20"], "CONTRACT_MISMATCH"),
        ):
            with self.subTest(network=code, value=value):
                both(code, value)
                body, is_error = self.address("kucoin", code)
                if expected is None:
                    self.assertFalse(is_error, body)
                    self.assertEqual(body["address"], address("kucoin", code))
                else:
                    self.assertTrue(is_error, body)
                    self.assertEqual(body["error"], expected, body)
