"""
Module E - DES Sub-key Generation Demonstration
Shows: 64-bit key -> PC-1 (56 bits) -> C0 | D0 (28 + 28) -> circular left shifts ->
PC-2 (48-bit sub-key) for each of the 16 rounds.

DES is included for EDUCATION only. It is NOT suitable for protecting modern sensitive data.
"""
from .des_tables import PC1, PC2, SHIFTS

DEFAULT_KEY_HEX = "133457799BBCDFF1"   # classic worked example key


def permute(bits: str, table: list) -> str:
    """Apply a DES permutation table (1-based positions) to a bit-string."""
    return "".join(bits[i - 1] for i in table)


def hex_to_bits(hex_key: str, nbits: int = 64) -> str:
    """Convert hexadecimal text to an nbits-long binary string."""
    h = hex_key.strip().replace(" ", "")
    if not h or any(c not in "0123456789abcdefABCDEF" for c in h):
        raise ValueError("key must be hexadecimal characters only (0-9, A-F)")
    if len(h) * 4 != nbits:
        raise ValueError(f"key must be exactly {nbits // 4} hex characters ({nbits} bits)")
    return format(int(h, 16), f"0{nbits}b")


def validate_bits(bits: str, n: int, name: str) -> str:
    """Validate a binary string of length n and return it with spaces removed."""
    b = bits.replace(" ", "")
    if len(b) != n or any(c not in "01" for c in b):
        raise ValueError(f"{name} must be exactly {n} binary digits (0/1); got {len(b)} characters")
    return b


def left_shift(bits: str, n: int) -> str:
    """Circular left shift of a bit string by n positions."""
    return bits[n:] + bits[:n]


def check_parity(key_bits: str) -> list:
    """Return the byte numbers (1-8) whose odd-parity bit is wrong. DES ignores them
    (PC-1 'drops' bits 8,16,...,64) but a well-formed key has odd parity per byte."""
    bad = []
    for i in range(8):
        if key_bits[8 * i:8 * i + 8].count("1") % 2 == 0:
            bad.append(i + 1)
    return bad


def generate_subkeys(key_bits: str) -> dict:
    """Return all intermediate values and the sixteen 48-bit sub-keys."""
    key_bits = validate_bits(key_bits, 64, "key")
    k56 = permute(key_bits, PC1)
    c, d = k56[:28], k56[28:]
    rounds = []
    for i, s in enumerate(SHIFTS, 1):
        c, d = left_shift(c, s), left_shift(d, s)
        rounds.append({"round": i, "shift": s, "C": c, "D": d, "subkey": permute(c + d, PC2)})
    return {"key64": key_bits, "key56": k56, "C0": k56[:28], "D0": k56[28:], "rounds": rounds,
            "subkeys": [r["subkey"] for r in rounds]}


def _group(bits: str, n: int) -> str:
    return " ".join(bits[i:i + n] for i in range(0, len(bits), n))


def demo_keygen(key_hex: str = DEFAULT_KEY_HEX, show=True, rounds_to_show: int = 16) -> dict:
    key_bits = hex_to_bits(key_hex)
    res = generate_subkeys(key_bits)
    if show:
        print("\n=== Module E: DES Sub-key Generation ===")
        print(f"64-bit key (hex)   : {key_hex.upper()}")
        print(f"64-bit key (binary): {_group(res['key64'], 8)}")
        bad = check_parity(key_bits)
        print("Parity check       : " + ("all 8 bytes have odd parity" if not bad
              else f"bytes {bad} do not have odd parity (DES ignores parity bits anyway)"))
        print(f"\nStep 1  PC-1 (parity drop, 64 -> 56 bits):\n   {_group(res['key56'], 7)}   [{len(res['key56'])} bits]")
        print("Step 2  Split into halves:")
        print(f"   C0 = {_group(res['C0'], 7)}   [{len(res['C0'])} bits]")
        print(f"   D0 = {_group(res['D0'], 7)}   [{len(res['D0'])} bits]")
        print("Step 3  Per round: circular left shift C and D, then PC-2 (56 -> 48 bits)")
        print("Shift schedule: " + " ".join(map(str, SHIFTS)))
        for r in res["rounds"][:rounds_to_show]:
            print(f"\n Round {r['round']:>2}  (left shift by {r['shift']})")
            print(f"   C{r['round']:<2}= {_group(r['C'], 7)}")
            print(f"   D{r['round']:<2}= {_group(r['D'], 7)}")
            print(f"   K{r['round']:<2}= {_group(r['subkey'], 6)}   [{len(r['subkey'])} bits]")
        print("\nAll 16 sub-keys are 48 bits long.  (DES is for learning only - not secure today.)")
    return res
