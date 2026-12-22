"""
Module E - DES Sub-key Generation (educational).

Steps (FIPS PUB 46-3):
  1. 64-bit key  --PC-1-->  56 bits (the 8 parity bits are dropped)
  2. Split into C0 (left 28 bits) and D0 (right 28 bits)
  3. For each round i = 1..16: circular left shift C and D by SHIFT_SCHEDULE[i]
  4. Ki = PC-2(Ci || Di)  -> 48-bit round sub-key

WARNING: DES has a 56-bit effective key and is NOT secure for real data.
It is implemented here only for learning.
"""

from .des_tables import PC1, PC2, SHIFT_SCHEDULE
from .bitutils import permute, left_shift, parse_bits, bin_to_hex, group

# Classic textbook key (J. Orlin Grabbe, "The DES Algorithm Illustrated")
DEFAULT_KEY_HEX = "133457799BBCDFF1"


def generate_subkeys(key64):
    """
    Generate all 16 DES round keys.

    key64 : 64-character binary string (or 16 hex digits).
    Returns a dict containing every intermediate value so it can be shown
    to the user and checked in tests.
    """
    key64 = parse_bits(key64, 64)
    pc1_out = permute(key64, PC1)          # 56 bits
    c, d = pc1_out[:28], pc1_out[28:]      # two 28-bit halves
    rounds = []
    for i, shift in enumerate(SHIFT_SCHEDULE, start=1):
        c = left_shift(c, shift)
        d = left_shift(d, shift)
        k = permute(c + d, PC2)            # 48-bit round key
        rounds.append({"round": i, "shift": shift, "C": c, "D": d, "K": k})
    return {
        "key64": key64,
        "pc1": pc1_out,
        "C0": pc1_out[:28],
        "D0": pc1_out[28:],
        "rounds": rounds,
    }


def subkeys_only(key64):
    """Return just the list of 16 round keys (48-bit binary strings)."""
    return [r["K"] for r in generate_subkeys(key64)["rounds"]]


def format_report(result, show_all=True):
    """Build readable text describing every key-generation stage."""
    lines = []
    lines.append("DES SUB-KEY GENERATION")
    lines.append("=" * 70)
    lines.append(f"64-bit key (hex)  : {bin_to_hex(result['key64'])}")
    lines.append(f"64-bit key (bin)  : {group(result['key64'], 8)}  [{len(result['key64'])} bits]")
    lines.append(f"After PC-1        : {group(result['pc1'], 7)}  [{len(result['pc1'])} bits]")
    lines.append(f"C0                : {group(result['C0'], 7)}  [{len(result['C0'])} bits]")
    lines.append(f"D0                : {group(result['D0'], 7)}  [{len(result['D0'])} bits]")
    lines.append("-" * 70)
    rounds = result["rounds"] if show_all else result["rounds"][:2]
    for r in rounds:
        lines.append(f"Round {r['round']:2d} | left shift = {r['shift']}")
        lines.append(f"   C{r['round']:<2d} = {group(r['C'], 7)}")
        lines.append(f"   D{r['round']:<2d} = {group(r['D'], 7)}")
        lines.append(f"   K{r['round']:<2d} = {group(r['K'], 6)}  "
                     f"(hex {bin_to_hex(r['K'])}, {len(r['K'])} bits)")
    lines.append("-" * 70)
    total = sum(r["shift"] for r in result["rounds"])
    lines.append(f"Total shifts over 16 rounds = {total} (so C16 = C0 and D16 = D0)")
    return "\n".join(lines)


def run_interactive(ask):
    """Menu handler. `ask` is a prompt function supplied by main.py."""
    print("\nEnter a 64-bit key as 16 hex digits or 64 binary digits.")
    print(f"Press Enter to use the textbook key {DEFAULT_KEY_HEX}.")
    raw = ask("Key: ").strip() or DEFAULT_KEY_HEX
    try:
        result = generate_subkeys(raw)
    except ValueError as err:
        print(f"[ERROR] {err}")
        return
    print()
    print(format_report(result))
    print("\nNote: DES is shown for learning only; its 56-bit key is too short today.")
