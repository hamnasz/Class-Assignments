"""Module B - Hashing and integrity: SHA-512, MD5 and CRC32."""

import hashlib
import zlib

from app.utils.bits import bytes_to_bits

ALGORITHMS: dict[str, dict[str, object]] = {
    "SHA-512": {
        "bits": 512,
        "kind": "Cryptographic hash",
        "note": "No practical collision is known. Suitable for integrity checks when the reference value is trusted.",
    },
    "MD5": {
        "bits": 128,
        "kind": "Broken cryptographic hash",
        "note": "Collisions can be produced deliberately. Shown for comparison only, never for security.",
    },
    "CRC32": {
        "bits": 32,
        "kind": "Checksum",
        "note": "Detects accidental transmission errors. Anyone can forge it, so it gives no protection against tampering.",
    },
}


def compute_digest(data: bytes, algorithm: str) -> str:
    """Return the lower-case hexadecimal digest of ``data``."""
    if algorithm == "SHA-512":
        return hashlib.sha512(data).hexdigest()
    if algorithm == "MD5":
        # usedforsecurity=False states that this is a teaching comparison.
        return hashlib.md5(data, usedforsecurity=False).hexdigest()
    if algorithm == "CRC32":
        return format(zlib.crc32(data) & 0xFFFFFFFF, "08x")
    raise ValueError(f"Unknown algorithm: {algorithm}")


def hash_data(data: bytes) -> list[dict[str, object]]:
    """Digest ``data`` with every supported algorithm."""
    results = []
    for name, info in ALGORITHMS.items():
        digest = compute_digest(data, name)
        results.append(
            {
                "algorithm": name,
                "digest": digest,
                "bits": len(digest) * 4,
                "hex_length": len(digest),
                "kind": info["kind"],
                "note": info["note"],
            }
        )
    return results


def compare_data(original: bytes, candidate: bytes) -> dict[str, object]:
    """Compare two inputs by digest and measure the avalanche effect."""
    comparisons = []
    for name in ALGORITHMS:
        first, second = compute_digest(original, name), compute_digest(candidate, name)
        first_bits = bytes_to_bits(bytes.fromhex(first))
        second_bits = bytes_to_bits(bytes.fromhex(second))
        changed_positions = [i for i, (a, b) in enumerate(zip(first_bits, second_bits)) if a != b]
        total = len(first_bits)
        comparisons.append(
            {
                "algorithm": name,
                "original_digest": first,
                "candidate_digest": second,
                "match": first == second,
                "total_bits": total,
                "changed_bits": len(changed_positions),
                "unchanged_bits": total - len(changed_positions),
                "changed_percent": round(100 * len(changed_positions) / total, 2),
                "changed_bit_positions": changed_positions,
                "changed_hex_positions": [i for i, (a, b) in enumerate(zip(first, second)) if a != b],
            }
        )
    # The verdict uses SHA-512 only: MD5 and CRC32 collide and cannot prove equality.
    return {
        "verdict": "MATCH" if comparisons[0]["match"] else "NOT MATCH",
        "original_size": len(original),
        "candidate_size": len(candidate),
        "comparisons": comparisons,
    }
