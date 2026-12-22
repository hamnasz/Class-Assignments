"""The predefined university test cases T1 to T8.

T2 to T8 call the real algorithm functions and compare their output with fixed
expected values. T1 needs a person working in Wireshark, so it can never be
passed by this program.
"""

import time
from collections.abc import Callable
from dataclasses import dataclass, field

from app.algorithms.caesar import run_caesar
from app.algorithms.columnar import run_columnar
from app.algorithms.des_key_schedule import run_key_schedule
from app.algorithms.des_round import run_round_function
from app.algorithms.diffie_hellman import run_diffie_hellman
from app.algorithms.hashing import compare_data, compute_digest
from app.algorithms.playfair import run_playfair


@dataclass
class Check:
    """One comparison between an expected and an actual value."""

    name: str
    input: str
    expected: str
    actual: str

    def as_dict(self) -> dict[str, object]:
        return {
            "name": self.name,
            "input": self.input,
            "expected": self.expected,
            "actual": self.actual,
            "passed": self.expected == self.actual,
        }


@dataclass
class UniversityTest:
    """Description of a test and, when it can be automated, the code that runs it."""

    id: str
    module: str
    title: str
    description: str
    input: str
    expected: str
    reference: str
    run: Callable[[], list[Check]] | None = None
    manual_steps: list[str] = field(default_factory=list)


ORIGINAL, MODIFIED = "Student 017 obtained 85 marks.", "Student 017 obtained 86 marks."
SHA512_ABC = (
    "ddaf35a193617abacc417349ae20413112e6fa4e89a97ea20a9eeee64b55d39a"
    "2192992a274fc1a836ba3c23a3feebbd454d4423643ce80e2a9ac94fa54ca49f"
)


def _check_hashing() -> list[Check]:
    same = compare_data(ORIGINAL.encode(), ORIGINAL.encode())
    changed = compare_data(ORIGINAL.encode(), MODIFIED.encode())
    return [
        Check("Unchanged copy", f"{ORIGINAL} | {ORIGINAL}", "MATCH", str(same["verdict"])),
        Check("One character changed", f"{ORIGINAL} | {MODIFIED}", "NOT MATCH", str(changed["verdict"])),
        Check("SHA-512 published value", "abc", SHA512_ABC, compute_digest(b"abc", "SHA-512")),
        Check("MD5 published value", "abc", "900150983cd24fb0d6963f7d28e17f72", compute_digest(b"abc", "MD5")),
        Check("CRC32 check value", "123456789", "cbf43926", compute_digest(b"123456789", "CRC32")),
    ]


def _check_caesar() -> list[Check]:
    checks = []
    for text, shift, expected in (
        ("Meet at Amin Campus.", 3, "Phhw dw Dplq Fdpsxv."),
        ("Exam papers: Room 2!", -5, "Zsvh kvkzmn: Mjjh 2!"),
    ):
        encrypted = str(run_caesar(text, shift, "encrypt")["output"])
        recovered = str(run_caesar(encrypted, shift, "decrypt")["output"])
        checks.append(Check(f"Encrypt with shift {shift}", text, expected, encrypted))
        checks.append(Check(f"Decrypt with shift {shift}", encrypted, text, recovered))
    return checks


def _check_columnar() -> list[Check]:
    checks = []
    for text, keyword, expected in (
        ("WE ARE DISCOVERED FLEE AT ONCE", "ZEBRAS", "EVLNXACDTXESEAXROFOXDEECXWIREE"),
        ("EXAM FILE READY", "CAMPUS", "XEXELYARXMEXIDXFAX"),
    ):
        result = run_columnar(text, keyword, "encrypt")
        encrypted = str(result["output"])
        recovered = str(run_columnar(encrypted, keyword, "decrypt", int(result["padding"]))["output"])
        checks.append(Check(f"Encrypt with {keyword}", text, expected, encrypted))
        checks.append(Check(f"Decrypt with {keyword}", encrypted, text.replace(" ", ""), recovered))
    return checks


def _check_playfair() -> list[Check]:
    checks = []
    for text, keyword, prepared, expected in (
        ("Hide the gold in the tree stump", "PLAYFAIR EXAMPLE", "HIDETHEGOLDINTHETREXESTUMP", "BMODZBXDNABEKUDMUIXMMOUVIF"),
        ("instruments", "MONARCHY", "INSTRUMENTSX", "GATLMZCLRQXA"),
    ):
        encrypted = str(run_playfair(text, keyword, "encrypt")["output"])
        recovered = str(run_playfair(encrypted, keyword, "decrypt")["output"])
        checks.append(Check(f"Encrypt with {keyword}", text, expected, encrypted))
        checks.append(Check(f"Recover prepared plaintext with {keyword}", encrypted, prepared, recovered))
    return checks


def _check_des_round() -> list[Check]:
    result = run_round_function("0xF0AAF0AA", "0x1B02EFFC7072")
    given = "R = F0AAF0AA, K = 1B02EFFC7072"
    stages = ("right_half", "expanded", "xor_result", "sbox_output", "output")
    lengths = " -> ".join(str(result[stage]["length"]) for stage in stages)
    return [
        Check("Stage lengths", given, "32 -> 48 -> 48 -> 32 -> 32", lengths),
        Check("Expansion E(R)", given, "7A15557A1555", result["expanded"]["hex"]),
        Check("XOR with round key", given, "6117BA866527", result["xor_result"]["hex"]),
        Check("S-box output", given, "5C82B597", result["sbox_output"]["hex"]),
        Check("Permutation P", given, "234AA9BB", result["output"]["hex"]),
    ]


def _check_des_keys() -> list[Check]:
    result = run_key_schedule("0x133457799BBCDFF1")
    rounds, key = result["rounds"], "133457799BBCDFF1"
    lengths = "/".join(sorted({str(entry["subkey_length"]) for entry in rounds}))
    return [
        Check("C0 after PC-1", key, "1111000011001100101010101111", str(result["c0"])),
        Check("D0 after PC-1", key, "0101010101100110011110001111", str(result["d0"])),
        Check("Round key K1", key, "1B02EFFC7072", str(rounds[0]["subkey_hex"])),
        Check("Round key K16", key, "CB3D8B0E17F5", str(rounds[15]["subkey_hex"])),
        Check("Number of keys and length", key, "16 keys of 48 bits", f"{len(rounds)} keys of {lengths} bits"),
    ]


def _check_diffie_hellman() -> list[Check]:
    result = run_diffie_hellman(23, 5, 6, 15)
    given = "p = 23, g = 5, a = 6, b = 15"
    return [
        Check("Public value A", given, "8", str(result["public_a"])),
        Check("Public value B", given, "19", str(result["public_b"])),
        Check("Secret at Amin Campus K1", given, "2", str(result["shared_amin"])),
        Check("Secret at Saleem Campus K2", given, "2", str(result["shared_saleem"])),
    ]


GRABBE = "J. Orlin Grabbe, The DES Algorithm Illustrated (worked example); tables from FIPS 46-3"

UNIVERSITY_TESTS: dict[str, UniversityTest] = {
    case.id: case
    for case in (
        UniversityTest(
            "T1", "Wireshark", "Wireshark filter verification",
            "A valid display filter shows matching packets when they are present.",
            "An approved capture and a display filter, for example tcp.flags.syn == 1",
            "Every listed packet satisfies the filter", "Assignment brief, test T1",
            manual_steps=[
                "Open an instructor-approved capture, or one of your own traffic, in Wireshark.",
                "Apply a display filter such as tcp.flags.syn == 1.",
                "Read the Displayed count in the status bar and inspect one matching packet.",
                "Save a screenshot that shows the filter and the packet list.",
                "Record the filter, count and observation in the form below.",
            ],
        ),
        UniversityTest(
            "T2", "Hashing", "Hashing and integrity comparison",
            "Unchanged input gives the same hash and modified input gives a different hash.",
            f"{ORIGINAL} / 85 changed to 86", "MATCH for the copy, NOT MATCH after one edit",
            "FIPS 180-4 example, RFC 1321 test suite, CRC-32 check value", _check_hashing,
        ),
        UniversityTest(
            "T3", "Caesar", "Caesar encryption and decryption",
            "Decryption recovers the original plaintext for two messages and two shifts.",
            "Two messages, shifts 3 and -5", "Recovered text equals the original",
            "Expected values worked out by hand", _check_caesar,
        ),
        UniversityTest(
            "T4", "Transposition", "Columnar transposition",
            "Decryption recovers the original plaintext using the same keyword.",
            "Two messages, keywords ZEBRAS and CAMPUS", "Recovered text equals the prepared message",
            "Expected values worked out by hand from the matrix", _check_columnar,
        ),
        UniversityTest(
            "T5", "Playfair", "Playfair cipher",
            "Decryption recovers the prepared plaintext, accounting for filler letters.",
            "Two messages, keywords PLAYFAIR EXAMPLE and MONARCHY", "Recovered text equals the prepared plaintext",
            "Well-known PLAYFAIR EXAMPLE and MONARCHY examples", _check_playfair,
        ),
        UniversityTest(
            "T6", "DES round", "DES round function",
            "Stage lengths are 32, 48, 48, 32 and 32 bits and every stage equals the published value.",
            "R = F0AAF0AA, K = 1B02EFFC7072", "32 -> 48 -> 48 -> 32 -> 32 and f(R, K) = 234AA9BB",
            GRABBE, _check_des_round,
        ),
        UniversityTest(
            "T7", "DES key", "DES key generation",
            "PC-1, halves, shifts and PC-2 produce sixteen 48-bit sub-keys.",
            "Key 133457799BBCDFF1", "K1 = 1B02EFFC7072 and K16 = CB3D8B0E17F5", GRABBE, _check_des_keys,
        ),
        UniversityTest(
            "T8", "Diffie-Hellman", "Diffie-Hellman key agreement",
            "Both participants calculate the same shared secret.",
            "p = 23, g = 5, a = 6, b = 15", "A = 8, B = 19, K1 = K2 = 2",
            "Example given in the project requirements", _check_diffie_hellman,
        ),
    )
}


def describe(case: UniversityTest) -> dict[str, object]:
    """Static information, before anything has been executed."""
    return {
        "id": case.id,
        "module": case.module,
        "title": case.title,
        "description": case.description,
        "input": case.input,
        "expected": case.expected,
        "reference": case.reference,
        "automated": case.run is not None,
        "manual_steps": case.manual_steps,
    }


def execute(case: UniversityTest) -> dict[str, object]:
    """Run an automated case. An unexpected exception counts as a failure."""
    if case.run is None:
        raise ValueError(f"{case.id} must be verified by hand")
    started = time.perf_counter()
    try:
        checks = [check.as_dict() for check in case.run()]
    except Exception as error:  # a broken algorithm must be reported, not hidden
        checks = [Check("Execution", "", "completed", f"stopped: {type(error).__name__}").as_dict()]
    duration = (time.perf_counter() - started) * 1000
    passed = sum(1 for check in checks if check["passed"])
    return {
        **describe(case),
        "status": "passed" if passed == len(checks) else "failed",
        "checks": checks,
        "actual": f"{passed} of {len(checks)} checks agree",
        "duration_ms": round(duration, 3),
        "executed_at": time.strftime("%Y-%m-%dT%H:%M:%S%z"),
    }
