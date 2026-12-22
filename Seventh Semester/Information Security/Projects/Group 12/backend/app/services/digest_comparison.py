"""Compare two digest strings that the user already has."""

from app.validation.errors import InputError

DIGEST_LENGTHS = {8: "CRC32", 32: "MD5", 128: "SHA-512"}


def _clean_digest(value: str, field: str, label: str) -> str:
    text = "".join(value.split()).lower()
    if not text:
        raise InputError(f"{label} is empty. Paste a hash value first.", field)
    if any(c not in "0123456789abcdef" for c in text):
        raise InputError(f"{label} contains characters that are not hexadecimal.", field)
    if len(text) not in DIGEST_LENGTHS:
        raise InputError(f"{label} has {len(text)} characters. SHA-512 has 128, MD5 has 32 and CRC32 has 8.", field)
    return text


def compare_digests(first: str, second: str) -> dict[str, object]:
    """Check both values are digests of the same kind, then compare them."""
    one = _clean_digest(first, "first", "The first hash")
    two = _clean_digest(second, "second", "The second hash")
    kind_one, kind_two = DIGEST_LENGTHS[len(one)], DIGEST_LENGTHS[len(two)]
    if kind_one != kind_two:
        raise InputError(
            f"These are different kinds of hash: {kind_one} and {kind_two}. Compare two values of the same kind.",
            "second",
        )
    return {
        "algorithm": kind_one,
        "first": one,
        "second": two,
        "verdict": "MATCH" if one == two else "NOT MATCH",
    }
