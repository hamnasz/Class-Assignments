"""
Module E: DES Sub-key Generation Demonstration (CS-418 PBL)
Demonstrates the complete FIPS 46-3 DES key schedule for all 16 rounds:
  Stage 1: PC-1 Parity Drop     : 64 bits -> 56 bits (drops parity bits 8,16,...,64)
  Stage 2: Split Halves         : 56 bits -> C0 (28 bits) and D0 (28 bits)
  Stage 3: Circular Left Shifts : Round-dependent shift schedule (1 or 2 bits)
  Stage 4: PC-2 Compression     : 56 bits -> 48-bit round sub-keys K1..K16
"""

from toolkit.utils import (
    print_banner,
    print_subheading,
    prompt_non_empty,
    parse_bits_or_hex,
    group_bits,
)

# Standard FIPS 46-3 Permuted Choice 1 (64 -> 56 bits)
PC1 = [
    57, 49, 41, 33, 25, 17,  9,  1, 58, 50, 42, 34, 26, 18,
    10,  2, 59, 51, 43, 35, 27, 19, 11,  3, 60, 52, 44, 36,
    63, 55, 47, 39, 31, 23, 15,  7, 62, 54, 46, 38, 30, 22,
    14,  6, 61, 53, 45, 37, 29, 21, 13,  5, 28, 20, 12,  4,
]

# Standard FIPS 46-3 Permuted Choice 2 (56 -> 48 bits)
PC2 = [
    14, 17, 11, 24,  1,  5,  3, 28, 15,  6, 21, 10,
    23, 19, 12,  4, 26,  8, 16,  7, 27, 20, 13,  2,
    41, 52, 31, 37, 47, 55, 30, 40, 51, 45, 33, 48,
    44, 49, 39, 56, 34, 53, 46, 42, 50, 36, 29, 32,
]

# Standard FIPS 46-3 Round Shift Schedule (total shifts = 28 -> returns to C0, D0)
SHIFT_SCHEDULE = [1, 1, 2, 2, 2, 2, 2, 2, 1, 2, 2, 2, 2, 2, 2, 1]


def permute(bits: str, table: list[int]) -> str:
    """Apply a 1-indexed permutation table to a bitstring."""
    return "".join(bits[idx - 1] for idx in table)


def circular_left_shift(bits: str, shift: int) -> str:
    """Rotate a bitstring left by `shift` positions."""
    return bits[shift:] + bits[:shift]


def generate_des_subkeys(key64_bits: str) -> dict:
    """Generate all 16 DES round sub-keys and record intermediate states."""
    if len(key64_bits) != 64 or not set(key64_bits).issubset({"0", "1"}):
        raise ValueError("Master key must be a 64-bit binary string.")

    key56 = permute(key64_bits, PC1)
    c = key56[:28]
    d = key56[28:]
    c0, d0 = c, d

    rounds = []
    for rnd, shift in enumerate(SHIFT_SCHEDULE, start=1):
        c = circular_left_shift(c, shift)
        d = circular_left_shift(d, shift)
        combined56 = c + d
        k48 = permute(combined56, PC2)
        rounds.append({
            "round": rnd,
            "shift": shift,
            "c": c,
            "d": d,
            "subkey_48": k48,
            "subkey_hex": format(int(k48, 2), "012X"),
        })

    return {
        "key64": key64_bits,
        "key64_hex": format(int(key64_bits, 2), "016X"),
        "key56": key56,
        "c0": c0,
        "d0": d0,
        "rounds": rounds,
    }


def display_keygen_result(res: dict) -> None:
    """Display PC-1, initial halves C0/D0, shift schedule, and all 16 sub-keys."""
    print_subheading("Initial Key Preparation (64 -> 56 -> 28 + 28 bits)")
    print(f"  Master Key (64 bits) : 0x{res['key64_hex']}")
    print(f"    Binary             : {group_bits(res['key64'], 8)}")
    print(f"  After PC-1 (56 bits) : {group_bits(res['key56'], 7)}")
    print(f"  Initial C0 (28 bits) : {group_bits(res['c0'], 7)}")
    print(f"  Initial D0 (28 bits) : {group_bits(res['d0'], 7)}")

    print_subheading("Detailed Round 1 Trace (Shift + PC-2 Compression)")
    r1 = res["rounds"][0]
    print(f"  Round 1 Shift = {r1['shift']} bit left")
    print(f"  C1 (28 bits) : {group_bits(r1['c'], 7)}")
    print(f"  D1 (28 bits) : {group_bits(r1['d'], 7)}")
    print(f"  K1 (48 bits) : {group_bits(r1['subkey_48'], 6)}  (0x{r1['subkey_hex']})")

    print_subheading("All 16 Generated DES Round Sub-keys (K1 .. K16)")
    print(f"  {'Rnd':<5} {'Sh':<4} {'48-bit Binary Sub-key (6-bit groups)':<56} {'Hex (12 digits)'}")
    print("  " + "-" * 80)
    for r in res["rounds"]:
        print(
            f"  K{r['round']:<4} {r['shift']:<4} {group_bits(r['subkey_48'], 6):<56} 0x{r['subkey_hex']}"
        )

    # Sanity verification that total shifts == 28
    c16, d16 = res["rounds"][-1]["c"], res["rounds"][-1]["d"]
    cycle_ok = (c16 == res["c0"] and d16 == res["d0"])
    print(f"\n  Shift Schedule Verification: Sum of shifts = {sum(SHIFT_SCHEDULE)} -> "
          f"(C16, D16) == (C0, D0): {'PASS' if cycle_ok else 'FAIL'}")


def run_demo() -> dict:
    """Run standard FIPS 46-3 key schedule example (0x133457799BBCDFF1)."""
    print_banner(
        "MODULE E: DES SUB-KEY GENERATION DEMONSTRATION",
        "PC-1 (64->56) -> Split (28+28) -> Circular Shifts -> PC-2 (56->48) x 16 Rounds"
    )
    key64 = parse_bits_or_hex("133457799BBCDFF1", 64)
    res = generate_des_subkeys(key64)
    display_keygen_result(res)
    return res


def interactive_menu() -> None:
    """Interactive CLI menu for Module E."""
    while True:
        print_banner(
            "MODULE E: DES SUB-KEY GENERATION",
            "Generate all 16 48-bit DES round sub-keys from a 64-bit key"
        )
        print("  1. Run standard FIPS 46-3 example (Key = 0x133457799BBCDFF1)")
        print("  2. Enter a custom 64-bit key (64 binary bits or 16 hex digits)")
        print("  0. Back to Main Menu")

        choice = input("\nSelect an option [0-2]: ").strip()
        try:
            if choice == "1":
                run_demo()
            elif choice == "2":
                raw = prompt_non_empty("Enter 64-bit key (16 hex digits or 64 bits)", "133457799BBCDFF1")
                key64 = parse_bits_or_hex(raw, 64)
                res = generate_des_subkeys(key64)
                display_keygen_result(res)
            elif choice == "0":
                return
            else:
                print("  [!] Invalid selection. Choose 0-2.")
        except Exception as exc:
            print(f"  [!] Error: {exc}")
