"""
Module B - Hashing and Integrity Verification.

Uses Python's standard hashlib (SHA-512, MD5) and zlib (CRC32).

Security notes:
  * SHA-512 is a modern secure hash function (SHA-2 family, FIPS 180-4).
  * MD5 is BROKEN for collision resistance. It is shown here only for
    educational comparison. Never use it for passwords or signatures.
  * CRC32 is an error-detecting checksum, NOT a cryptographic hash. Anyone can
    change data and recompute or even preserve the CRC on purpose.
"""

import hashlib
import os
import zlib

CHUNK_SIZE = 64 * 1024   # read files in 64 KB chunks so large files are fine


def hash_bytes(data):
    """Return SHA-512, MD5 and CRC32 values for a bytes object."""
    return {
        "SHA-512": hashlib.sha512(data).hexdigest(),
        "MD5": hashlib.md5(data).hexdigest(),
        "CRC32": format(zlib.crc32(data) & 0xFFFFFFFF, "08x"),
    }


def hash_text(text):
    """Hash a text message (encoded as UTF-8)."""
    return hash_bytes(text.encode("utf-8"))


def hash_file(path):
    """Hash a file in chunks. Raises FileNotFoundError / IsADirectoryError."""
    if not os.path.isfile(path):
        raise FileNotFoundError(f"File not found: {path}")
    sha, md5, crc = hashlib.sha512(), hashlib.md5(), 0
    with open(path, "rb") as fh:
        while True:
            chunk = fh.read(CHUNK_SIZE)
            if not chunk:
                break
            sha.update(chunk)
            md5.update(chunk)
            crc = zlib.crc32(chunk, crc)
    return {"SHA-512": sha.hexdigest(), "MD5": md5.hexdigest(),
            "CRC32": format(crc & 0xFFFFFFFF, "08x")}


def compare_hashes(h1, h2):
    """Compare two hash dictionaries: {'SHA-512': 'MATCH' or 'NOT MATCH', ...}."""
    return {alg: ("MATCH" if h1[alg] == h2[alg] else "NOT MATCH") for alg in h1}


def bit_difference(hex1, hex2):
    """
    Count how many bits differ between two equal-length hex digests.
    Used to demonstrate the avalanche effect.
    """
    x = int(hex1, 16) ^ int(hex2, 16)
    total = len(hex1) * 4
    diff = bin(x).count("1")
    return diff, total, 100.0 * diff / total


def avalanche_report(text_a, text_b):
    """Text report comparing two messages that differ slightly."""
    ha, hb = hash_text(text_a), hash_text(text_b)
    lines = [f"Message 1: {text_a!r}", f"Message 2: {text_b!r}", ""]
    for alg in ("SHA-512", "MD5", "CRC32"):
        diff, total, pct = bit_difference(ha[alg], hb[alg])
        lines.append(f"{alg:8s} 1: {ha[alg]}")
        lines.append(f"{alg:8s} 2: {hb[alg]}")
        lines.append(f"{alg:8s} result: {compare_hashes(ha, hb)[alg]} | "
                     f"{diff}/{total} bits changed ({pct:.1f}%)")
        lines.append("")
    lines.append("Avalanche effect: a tiny input change flips about half of the")
    lines.append("output bits of a good hash, so the new value looks unrelated.")
    return "\n".join(lines)


def format_hashes(label, hashes):
    lines = [f"{label}"]
    for alg in ("SHA-512", "MD5", "CRC32"):
        lines.append(f"  {alg:8s}: {hashes[alg]}")
    return "\n".join(lines)


def format_comparison(h1, h2):
    lines = []
    for alg, status in compare_hashes(h1, h2).items():
        lines.append(f"  {alg:8s}: {status}")
    return "\n".join(lines)


def make_modified_copy(src, dst, position=0):
    """
    Copy a file and flip ONE byte (XOR 0x01) at `position`, so students can
    see that a single-byte change gives a completely different hash.
    """
    with open(src, "rb") as fh:
        data = bytearray(fh.read())
    if not data:
        raise ValueError("Cannot modify an empty file")
    position = min(max(position, 0), len(data) - 1)
    data[position] ^= 0x01
    with open(dst, "wb") as fh:
        fh.write(data)
    return position


def run_interactive(ask):
    print("\n1. Hash a text message and compare with a second message")
    print("2. Hash two files and verify integrity (MATCH / NOT MATCH)")
    print("3. Avalanche-effect demonstration (one-character change)")
    choice = ask("Choose 1-3 [1]: ").strip() or "1"
    if choice == "1":
        m1 = ask("Message 1 [TUF Information Security]: ") or "TUF Information Security"
        m2 = ask("Message 2 (press Enter to reuse Message 1): ")
        if m2 == "":
            m2 = m1
        h1, h2 = hash_text(m1), hash_text(m2)
        print()
        print(format_hashes("Message 1", h1))
        print(format_hashes("Message 2", h2))
        print("Comparison:")
        print(format_comparison(h1, h2))
    elif choice == "2":
        here = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
        default1 = os.path.join(here, "sample_data", "student_record.txt")
        default2 = os.path.join(here, "sample_data", "student_record_modified.txt")
        f1 = ask(f"Original file [{default1}]: ").strip().strip('"') or default1
        f2 = ask(f"File to check [{default2}]: ").strip().strip('"') or default2
        try:
            h1, h2 = hash_file(f1), hash_file(f2)
        except (OSError, ValueError) as err:
            print(f"[ERROR] {err}")
            return
        print()
        print(format_hashes(f"Original : {f1}", h1))
        print(format_hashes(f"Checked  : {f2}", h2))
        print("Integrity result:")
        print(format_comparison(h1, h2))
        if h1["SHA-512"] == h2["SHA-512"]:
            print("=> The file appears UNCHANGED.")
        else:
            print("=> The file has been MODIFIED (integrity check failed).")
    elif choice == "3":
        m1 = ask("Original message [Grade: A]: ") or "Grade: A"
        default2 = m1[:-1] + chr(ord(m1[-1]) ^ 1) if m1 else "x"
        m2 = ask(f"Modified message [{default2}]: ") or default2
        print()
        print(avalanche_report(m1, m2))
    else:
        print("[ERROR] Invalid choice.")
    print("\nNote: MD5 and CRC32 are shown for comparison only; use SHA-512 (or SHA-256)")
    print("for integrity, and a slow salted algorithm (e.g. Argon2/bcrypt) for passwords.")
