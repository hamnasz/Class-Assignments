"""
Module B - Hashing and Integrity Verification
=============================================
Calculates SHA-512, MD5 and CRC32 values for a text message or a file
and compares two sets of values to decide whether content is unchanged.

Libraries used: hashlib and zlib (Python standard library).

Note: MD5 and CRC32 are included only as learning / comparison
demonstrations. MD5 is broken against collision attacks and CRC32 is a
non-cryptographic error-detection checksum. Neither should be used for
password storage or protection against a deliberate attacker.
"""

import hashlib
import zlib


def hash_bytes(data: bytes) -> dict:
    """Return the SHA-512, MD5 and CRC32 values of a byte string."""
    return {
        "SHA-512": hashlib.sha512(data).hexdigest(),
        "MD5": hashlib.md5(data).hexdigest(),
        # & 0xFFFFFFFF keeps the CRC32 value unsigned; shown as 8 hex digits
        "CRC32": format(zlib.crc32(data) & 0xFFFFFFFF, "08x"),
    }


def hash_text(text: str) -> dict:
    """Hash a text message (encoded as UTF-8)."""
    return hash_bytes(text.encode("utf-8"))


def hash_file(path: str) -> dict:
    """Hash a file by reading it in 4 KB blocks (works for any file size)."""
    sha512 = hashlib.sha512()
    md5 = hashlib.md5()
    crc = 0
    with open(path, "rb") as f:
        for block in iter(lambda: f.read(4096), b""):
            sha512.update(block)
            md5.update(block)
            crc = zlib.crc32(block, crc)
    return {
        "SHA-512": sha512.hexdigest(),
        "MD5": md5.hexdigest(),
        "CRC32": format(crc & 0xFFFFFFFF, "08x"),
    }


def compare_hashes(h1: dict, h2: dict) -> dict:
    """Compare two hash dictionaries algorithm by algorithm.

    Returns {algorithm: "MATCH" or "NOT MATCH"}.
    """
    return {alg: ("MATCH" if h1[alg] == h2[alg] else "NOT MATCH") for alg in h1}


def bit_difference(hex1: str, hex2: str) -> int:
    """Count how many bits differ between two equal-length hex digests.

    Used to show the avalanche effect: a one-character change in the
    input changes roughly half of the output bits of SHA-512 / MD5.
    """
    return bin(int(hex1, 16) ^ int(hex2, 16)).count("1")


def modify_one_character(text: str, position: int = 0) -> str:
    """Return a copy of text with exactly one character changed.

    The character at `position` is replaced by the next character in
    the character set (e.g. 'a' -> 'b'). Used for the integrity test.
    """
    if not text:
        raise ValueError("Text must not be empty.")
    position = position % len(text)
    changed = chr(ord(text[position]) + 1)
    return text[:position] + changed + text[position + 1:]
