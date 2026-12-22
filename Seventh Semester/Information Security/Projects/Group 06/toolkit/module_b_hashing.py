"""
Module B: Hashing and Integrity Verification (CS-418 PBL)
Demonstrates SHA-512, MD5, and CRC32 calculation on text messages or files,
integrity comparison (MATCH / NOT MATCH), and the cryptographic avalanche effect.
"""

import hashlib
import os
import zlib
from toolkit.utils import print_banner, print_subheading, prompt_non_empty, get_project_root


def compute_hashes_bytes(data: bytes) -> dict:
    """Compute SHA-512, MD5, and CRC32 for raw bytes."""
    sha512_hex = hashlib.sha512(data).hexdigest()
    md5_hex = hashlib.md5(data).hexdigest()
    crc32_hex = format(zlib.crc32(data) & 0xFFFFFFFF, "08x")
    return {
        "sha512": sha512_hex,
        "md5": md5_hex,
        "crc32": crc32_hex,
        "size_bytes": len(data),
    }


def compute_hashes_text(text: str) -> dict:
    """Compute SHA-512, MD5, and CRC32 for a UTF-8 string."""
    return compute_hashes_bytes(text.encode("utf-8"))


def compute_hashes_file(filepath: str) -> dict:
    """Compute SHA-512, MD5, and CRC32 for a file on disk."""
    if not os.path.isfile(filepath):
        raise FileNotFoundError(f"File not found: {filepath}")
    with open(filepath, "rb") as f:
        data = f.read()
    return compute_hashes_bytes(data)


def bit_difference_percentage(hex1: str, hex2: str) -> tuple[int, int, float]:
    """Compute Hamming distance (differing bits) between two equal-length hex digests."""
    b1 = bin(int(hex1, 16))[2:].zfill(len(hex1) * 4)
    b2 = bin(int(hex2, 16))[2:].zfill(len(hex2) * 4)
    diff = sum(c1 != c2 for c1, c2 in zip(b1, b2))
    total = len(b1)
    pct = (diff / total) * 100.0
    return diff, total, pct


def display_hashes(label: str, hashes: dict) -> None:
    """Pretty-print hash digests."""
    print(f"  [{label}] ({hashes['size_bytes']} bytes)")
    print(f"    SHA-512 : {hashes['sha512']}")
    print(f"    MD5     : {hashes['md5']}")
    print(f"    CRC32   : {hashes['crc32']}")


def compare_digests(label_a: str, hashes_a: dict, label_b: str, hashes_b: dict) -> dict:
    """Compare two hash sets and report MATCH or NOT MATCH with avalanche metrics."""
    sha_match = hashes_a["sha512"] == hashes_b["sha512"]
    md5_match = hashes_a["md5"] == hashes_b["md5"]
    crc_match = hashes_a["crc32"] == hashes_b["crc32"]
    diff_bits, total_bits, diff_pct = bit_difference_percentage(
        hashes_a["sha512"], hashes_b["sha512"]
    )

    print_subheading(f"Integrity Comparison: {label_a} vs {label_b}")
    print(f"  SHA-512 Status : {'MATCH (Content Unchanged)' if sha_match else 'NOT MATCH (Content Modified!)'}")
    print(f"  MD5 Status     : {'MATCH' if md5_match else 'NOT MATCH'}")
    print(f"  CRC32 Status   : {'MATCH' if crc_match else 'NOT MATCH'}")
    if not sha_match:
        print(f"  Avalanche Effect (SHA-512): {diff_bits}/{total_bits} bits flipped ({diff_pct:.2f}% changed)")
        print("  Explanation: Even a 1-character or 1-byte modification completely alters")
        print("  approximately 50% of the output bits, immediately exposing tampering.")
    return {
        "sha512_match": sha_match,
        "md5_match": md5_match,
        "crc32_match": crc_match,
        "avalanche_bits": diff_bits,
        "avalanche_pct": diff_pct,
    }


def print_security_note() -> None:
    """Display required academic security note about MD5 and CRC32."""
    print_subheading("Security Note")
    print("  * SHA-512 (SHA-2 family) is suitable for modern cryptographic integrity checks.")
    print("  * MD5 is cryptographically broken (practical collision attacks exist) and")
    print("    MUST NOT be used for password storage or adversarial integrity protection.")
    print("  * CRC32 is a non-cryptographic error-detection checksum (accidental bit flips")
    print("    only); it is trivially forgeable and provides zero security against tampering.")


def run_demo() -> dict:
    """Run standardized demonstration for text & file integrity checking (Test T2)."""
    print_banner(
        "MODULE B: HASHING AND INTEGRITY VERIFICATION",
        "Algorithms: SHA-512, MD5, and CRC32 (Avalanche Effect Demo)"
    )

    msg_orig = "TUF Exam Schedule CS-418: Final Exam on 22-Dec-2026 at 09:00 AM."
    msg_copy = "TUF Exam Schedule CS-418: Final Exam on 22-Dec-2026 at 09:00 AM."
    msg_mod = "TUF Exam Schedule CS-418: Final Exam on 22-Dec-2026 at 10:00 AM."

    h_orig = compute_hashes_text(msg_orig)
    h_copy = compute_hashes_text(msg_copy)
    h_mod = compute_hashes_text(msg_mod)

    print_subheading("1. Text Message Integrity Test")
    print(f"  Original : \"{msg_orig}\"")
    print(f"  Modified : \"{msg_mod}\"  (Changed '09:00' -> '10:00')")
    print()
    display_hashes("Original Message", h_orig)
    display_hashes("Unchanged Copy", h_copy)
    display_hashes("Modified Message", h_mod)

    res_same = compare_digests("Original", h_orig, "Unchanged Copy", h_copy)
    res_diff = compare_digests("Original", h_orig, "Modified Message", h_mod)

    # Also test sample files if present
    sample_dir = os.path.join(get_project_root(), "sample_data")
    orig_file = os.path.join(sample_dir, "tuf_notice_original.txt")
    tamp_file = os.path.join(sample_dir, "tuf_notice_tampered.txt")
    file_res = None
    if os.path.isfile(orig_file) and os.path.isfile(tamp_file):
        print_subheading("2. Sample File Integrity Test")
        hf1 = compute_hashes_file(orig_file)
        hf2 = compute_hashes_file(tamp_file)
        display_hashes(os.path.basename(orig_file), hf1)
        display_hashes(os.path.basename(tamp_file), hf2)
        file_res = compare_digests(
            os.path.basename(orig_file), hf1,
            os.path.basename(tamp_file), hf2
        )

    print_security_note()
    return {"same": res_same, "diff": res_diff, "file_diff": file_res}


def interactive_menu() -> None:
    """Interactive CLI menu for Module B."""
    while True:
        print_banner(
            "MODULE B: HASHING AND INTEGRITY VERIFICATION",
            "SHA-512, MD5, and CRC32 Integrity Checker"
        )
        print("  1. Hash a custom text message")
        print("  2. Compare two text messages (Original vs Modified)")
        print("  3. Hash and compare two files on disk")
        print("  4. Run built-in integrity & avalanche demonstration")
        print("  0. Back to Main Menu")

        choice = input("\nSelect an option [0-4]: ").strip()
        try:
            if choice == "1":
                msg = prompt_non_empty("Enter message to hash", "The University of Faisalabad")
                h = compute_hashes_text(msg)
                display_hashes("Input Message", h)
                print_security_note()
            elif choice == "2":
                m1 = prompt_non_empty("Enter original message", "TUF BSAI-7A Information Security")
                m2 = prompt_non_empty("Enter second message to verify", "TUF BSAI-7A Information Security.")
                h1 = compute_hashes_text(m1)
                h2 = compute_hashes_text(m2)
                display_hashes("Message 1", h1)
                display_hashes("Message 2", h2)
                compare_digests("Message 1", h1, "Message 2", h2)
                print_security_note()
            elif choice == "3":
                default_f1 = os.path.join(get_project_root(), "sample_data", "tuf_notice_original.txt")
                default_f2 = os.path.join(get_project_root(), "sample_data", "tuf_notice_tampered.txt")
                f1 = prompt_non_empty("Path to original file", default_f1)
                f2 = prompt_non_empty("Path to file to verify", default_f2)
                h1 = compute_hashes_file(f1)
                h2 = compute_hashes_file(f2)
                display_hashes(os.path.basename(f1), h1)
                display_hashes(os.path.basename(f2), h2)
                compare_digests(os.path.basename(f1), h1, os.path.basename(f2), h2)
                print_security_note()
            elif choice == "4":
                run_demo()
            elif choice == "0":
                return
            else:
                print("  [!] Invalid selection. Choose 0-4.")
        except Exception as exc:
            print(f"  [!] Error: {exc}")
