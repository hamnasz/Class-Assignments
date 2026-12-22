"""
Module B - Hashing and Integrity Verification
TUF Secure University Information Environment (CS-418 Information Security)

Uses only the Python standard library (hashlib, zlib).
NOTE: MD5 and CRC32 are shown for LEARNING only. They are not suitable for
password storage or for protecting against an active attacker.
"""
import hashlib
import zlib


def sha512_hex(data: bytes) -> str:
    """Return the SHA-512 digest (128 hex characters) of data."""
    return hashlib.sha512(data).hexdigest()


def md5_hex(data: bytes) -> str:
    """Return the MD5 digest (32 hex characters) of data. Learning use only."""
    return hashlib.md5(data).hexdigest()


def crc32_hex(data: bytes) -> str:
    """Return the CRC32 checksum (8 hex characters) of data. Not a secure hash."""
    return format(zlib.crc32(data) & 0xFFFFFFFF, "08x")


def hash_all(data: bytes) -> dict:
    """Compute SHA-512, MD5 and CRC32 for the same input."""
    return {"SHA-512": sha512_hex(data), "MD5": md5_hex(data), "CRC32": crc32_hex(data)}


def compare_hashes(h1: str, h2: str) -> str:
    """Return 'MATCH' if both hash strings are equal (case-insensitive), else 'NOT MATCH'."""
    return "MATCH" if h1.strip().lower() == h2.strip().lower() else "NOT MATCH"


def hamming_bit_difference(hex1: str, hex2: str) -> tuple:
    """Return (differing_bits, total_bits) between two equal-length hex strings.
    Used to quantify the avalanche effect."""
    if len(hex1) != len(hex2):
        raise ValueError("hash strings must have equal length")
    a, b = int(hex1, 16), int(hex2, 16)
    return bin(a ^ b).count("1"), len(hex1) * 4


def modify_one_character(text: str) -> str:
    """Return a copy of text with the last character changed by one code point."""
    if not text:
        raise ValueError("cannot modify empty text")
    last = text[-1]
    new = chr(ord(last) + 1) if last != "~" else "}"
    return text[:-1] + new


def read_file_bytes(path: str) -> bytes:
    """Read a (small) file as bytes; raises a clear error if it cannot be read."""
    try:
        with open(path, "rb") as fh:
            return fh.read()
    except OSError as exc:
        raise ValueError(f"cannot read file '{path}': {exc.strerror}") from exc


def _show(label: str, data: bytes):
    for name, val in hash_all(data).items():
        print(f"  {label:<9}{name:<8}: {val}")


def run_demo(text: str, show=True) -> dict:
    """Run the full integrity demonstration on a text message.

    Steps: hash original -> hash unchanged copy -> modify one character -> hash again.
    Returns a dict of results so the test-suite can verify them.
    """
    original = text.encode("utf-8")
    copy = bytes(original)                       # unchanged copy
    modified_text = modify_one_character(text)   # one character changed
    modified = modified_text.encode("utf-8")

    h_orig, h_copy, h_mod = hash_all(original), hash_all(copy), hash_all(modified)
    res = {
        "original": text,
        "modified": modified_text,
        "orig_vs_copy": {k: compare_hashes(h_orig[k], h_copy[k]) for k in h_orig},
        "orig_vs_modified": {k: compare_hashes(h_orig[k], h_mod[k]) for k in h_orig},
        "hashes_original": h_orig,
        "hashes_modified": h_mod,
        "sha512_bits_changed": hamming_bit_difference(h_orig["SHA-512"], h_mod["SHA-512"]),
        "md5_bits_changed": hamming_bit_difference(h_orig["MD5"], h_mod["MD5"]),
    }
    if show:
        print("\n=== Module B: Hashing and Integrity Verification ===")
        print(f"Original message : {text!r}")
        _show("Original", original)
        print(f"\nUnchanged copy   : {text!r}")
        _show("Copy", copy)
        print("  Comparison original vs copy:")
        for k, v in res["orig_vs_copy"].items():
            print(f"    {k:<8}: {v}")
        print(f"\nModified message : {modified_text!r}   (last character changed)")
        _show("Modified", modified)
        print("  Comparison original vs modified:")
        for k, v in res["orig_vs_modified"].items():
            print(f"    {k:<8}: {v}")
        b, t = res["sha512_bits_changed"]
        print(f"\nAvalanche effect: {b} of {t} SHA-512 bits changed ({100*b/t:.1f}%).")
        b, t = res["md5_bits_changed"]
        print(f"                  {b} of {t} MD5 bits changed ({100*b/t:.1f}%).")
        print("Explanation: a good hash function changes about half of its output bits when even")
        print("one input character changes, so any modification is easy to detect.")
        print("Limitation : MD5 has known collisions and CRC32 is only an error-detecting code;")
        print("             neither should be used for password storage or against attackers.")
    return res


def run_file_demo(path: str, show=True) -> dict:
    """Hash a small test file, then hash a modified in-memory copy (first byte flipped)."""
    data = read_file_bytes(path)
    if not data:
        raise ValueError("file is empty")
    modified = bytes([data[0] ^ 0x01]) + data[1:]
    h1, h2 = hash_all(data), hash_all(modified)
    res = {k: compare_hashes(h1[k], h2[k]) for k in h1}
    if show:
        print(f"\n=== File integrity check: {path} ({len(data)} bytes) ===")
        for k in h1:
            print(f"  {k:<8} original : {h1[k]}")
            print(f"  {k:<8} 1-bit mod: {h2[k]}")
            print(f"  {k:<8} result   : {res[k]}")
    return res
