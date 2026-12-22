"""
Module D: DES Round Function Demonstration (CS-418 PBL)
Demonstrates the complete Feistel f-function using standard FIPS 46-3 tables:
  Stage 1: Expansion E(R)              : 32 bits -> 48 bits
  Stage 2: Key Mixing (XOR with Ki)    : 48 bits -> 48 bits
  Stage 3: S-Box Substitution (S1..S8) : 48 bits -> 32 bits
  Stage 4: Straight Permutation (P)    : 32 bits -> 32 bits
"""

from toolkit.utils import (
    print_banner,
    print_subheading,
    prompt_non_empty,
    parse_bits_or_hex,
    group_bits,
)

# Standard FIPS 46-3 Expansion Table (32 -> 48 bits)
E_TABLE = [
    32,  1,  2,  3,  4,  5,
     4,  5,  6,  7,  8,  9,
     8,  9, 10, 11, 12, 13,
    12, 13, 14, 15, 16, 17,
    16, 17, 18, 19, 20, 21,
    20, 21, 22, 23, 24, 25,
    24, 25, 26, 27, 28, 29,
    28, 29, 30, 31, 32,  1,
]

# Standard FIPS 46-3 S-Boxes S1..S8 (each maps 6 bits -> 4 bits)
S_BOXES = [
    # S1
    [[14, 4, 13, 1, 2, 15, 11, 8, 3, 10, 6, 12, 5, 9, 0, 7],
     [0, 15, 7, 4, 14, 2, 13, 1, 10, 6, 12, 11, 9, 5, 3, 8],
     [4, 1, 14, 8, 13, 6, 2, 11, 15, 12, 9, 7, 3, 10, 5, 0],
     [15, 12, 8, 2, 4, 9, 1, 7, 5, 11, 3, 14, 10, 0, 6, 13]],
    # S2
    [[15, 1, 8, 14, 6, 11, 3, 4, 9, 7, 2, 13, 12, 0, 5, 10],
     [3, 13, 4, 7, 15, 2, 8, 14, 12, 0, 1, 10, 6, 9, 11, 5],
     [0, 14, 7, 11, 10, 4, 13, 1, 5, 8, 12, 6, 9, 3, 2, 15],
     [13, 8, 10, 1, 3, 15, 4, 2, 11, 6, 7, 12, 0, 5, 14, 9]],
    # S3
    [[10, 0, 9, 14, 6, 3, 15, 5, 1, 13, 12, 7, 11, 4, 2, 8],
     [13, 7, 0, 9, 3, 4, 6, 10, 2, 8, 5, 14, 12, 11, 15, 1],
     [13, 6, 4, 9, 8, 15, 3, 0, 11, 1, 2, 12, 5, 10, 14, 7],
     [1, 10, 13, 0, 6, 9, 8, 7, 4, 15, 14, 3, 11, 5, 2, 12]],
    # S4
    [[7, 13, 14, 3, 0, 6, 9, 10, 1, 2, 8, 5, 11, 12, 4, 15],
     [13, 8, 11, 5, 6, 15, 0, 3, 4, 7, 2, 12, 1, 10, 14, 9],
     [10, 6, 9, 0, 12, 11, 7, 13, 15, 1, 3, 14, 5, 2, 8, 4],
     [3, 15, 0, 6, 10, 1, 13, 8, 9, 4, 5, 11, 12, 7, 2, 14]],
    # S5
    [[2, 12, 4, 1, 7, 10, 11, 6, 8, 5, 3, 15, 13, 0, 14, 9],
     [14, 11, 2, 12, 4, 7, 13, 1, 5, 0, 15, 10, 3, 9, 8, 6],
     [4, 2, 1, 11, 10, 13, 7, 8, 15, 9, 12, 5, 6, 3, 0, 14],
     [11, 8, 12, 7, 1, 14, 2, 13, 6, 15, 0, 9, 10, 4, 5, 3]],
    # S6
    [[12, 1, 10, 15, 9, 2, 6, 8, 0, 13, 3, 4, 14, 7, 5, 11],
     [10, 15, 4, 2, 7, 12, 9, 5, 6, 1, 13, 14, 0, 11, 3, 8],
     [9, 14, 15, 5, 2, 8, 12, 3, 7, 0, 4, 10, 1, 13, 11, 6],
     [4, 3, 2, 12, 9, 5, 15, 10, 11, 14, 1, 7, 6, 0, 8, 13]],
    # S7
    [[4, 11, 2, 14, 15, 0, 8, 13, 3, 12, 9, 7, 5, 10, 6, 1],
     [13, 0, 11, 7, 4, 9, 1, 10, 14, 3, 5, 12, 2, 15, 8, 6],
     [1, 4, 11, 13, 12, 3, 7, 14, 10, 15, 6, 8, 0, 5, 9, 2],
     [6, 11, 13, 8, 1, 4, 10, 7, 9, 5, 0, 15, 14, 2, 3, 12]],
    # S8
    [[13, 2, 8, 4, 6, 15, 11, 1, 10, 9, 3, 14, 5, 0, 12, 7],
     [1, 15, 13, 8, 10, 3, 7, 4, 12, 5, 6, 11, 0, 14, 9, 2],
     [7, 11, 4, 1, 9, 12, 14, 2, 0, 6, 10, 13, 15, 3, 5, 8],
     [2, 1, 14, 7, 4, 10, 8, 13, 15, 12, 9, 0, 3, 5, 6, 11]],
]

# Standard FIPS 46-3 Straight Permutation Table P (32 -> 32 bits)
P_TABLE = [
    16,  7, 20, 21, 29, 12, 28, 17,
     1, 15, 23, 26,  5, 18, 31, 10,
     2,  8, 24, 14, 32, 27,  3,  9,
    19, 13, 30,  6, 22, 11,  4, 25,
]


def permute(bits: str, table: list[int]) -> str:
    """Apply a 1-indexed permutation or expansion table to a bitstring."""
    return "".join(bits[idx - 1] for idx in table)


def xor_bits(a: str, b: str) -> str:
    """Bitwise XOR of two equal-length binary strings."""
    if len(a) != len(b):
        raise ValueError("Bitstrings must have equal length for XOR.")
    return "".join("1" if x != y else "0" for x, y in zip(a, b))


def des_round_function(right_32: str, round_key_48: str) -> dict:
    """
    Execute the DES Feistel round function f(R, K) and return all intermediate
    stages and bit-length transitions (32 -> 48 -> 48 -> 32 -> 32).
    """
    if len(right_32) != 32 or not set(right_32).issubset({"0", "1"}):
        raise ValueError("Right half R must be a 32-bit binary string.")
    if len(round_key_48) != 48 or not set(round_key_48).issubset({"0", "1"}):
        raise ValueError("Round key K must be a 48-bit binary string.")

    # Stage 1: Expansion (32 -> 48)
    expanded_48 = permute(right_32, E_TABLE)

    # Stage 2: XOR with Round Key (48 -> 48)
    xored_48 = xor_bits(expanded_48, round_key_48)

    # Stage 3: S-Box Substitution (48 -> 32)
    sbox_details = []
    sbox_out_parts = []
    for i in range(8):
        block6 = xored_48[i * 6:(i + 1) * 6]
        row = int(block6[0] + block6[5], 2)
        col = int(block6[1:5], 2)
        val = S_BOXES[i][row][col]
        out4 = format(val, "04b")
        sbox_out_parts.append(out4)
        sbox_details.append({
            "box": f"S{i + 1}",
            "in6": block6,
            "row": row,
            "col": col,
            "val": val,
            "out4": out4,
        })
    sbox_32 = "".join(sbox_out_parts)

    # Stage 4: Straight Permutation P (32 -> 32)
    permuted_32 = permute(sbox_32, P_TABLE)

    return {
        "input_r32": right_32,
        "round_key_48": round_key_48,
        "expanded_48": expanded_48,
        "xored_48": xored_48,
        "sbox_details": sbox_details,
        "sbox_32": sbox_32,
        "output_p32": permuted_32,
        "stage_lengths": [
            len(right_32),
            len(expanded_48),
            len(xored_48),
            len(sbox_32),
            len(permuted_32),
        ],
    }


def display_round_result(res: dict) -> None:
    """Print every stage of the DES round function with bit lengths and hex values."""
    print_subheading("Stage-by-Stage DES Round Function Trace")
    print(f"  Input R0      ({len(res['input_r32'])} bits) : {group_bits(res['input_r32'], 4)}  (0x{int(res['input_r32'], 2):08X})")
    print(f"  Round Key K1  ({len(res['round_key_48'])} bits) : {group_bits(res['round_key_48'], 6)}  (0x{int(res['round_key_48'], 2):012X})")
    print()
    print(f"  [1] Expansion E(R)  ({len(res['input_r32'])} -> {len(res['expanded_48'])} bits):")
    print(f"      {group_bits(res['expanded_48'], 6)}")
    print(f"      (Duplicates boundary bits of each 4-bit block to match the 48-bit sub-key)")
    print()
    print(f"  [2] Key Mixing XOR  ({len(res['expanded_48'])} -> {len(res['xored_48'])} bits):")
    print(f"      {group_bits(res['xored_48'], 6)}")
    print(f"      (Combines expanded data with round sub-key via bitwise XOR)")
    print()
    print(f"  [3] S-Box Substitution ({len(res['xored_48'])} -> {len(res['sbox_32'])} bits):")
    print(f"      {'Box':<5} {'6-bit Input':<13} {'Row (b1b6)':<12} {'Col (b2..b5)':<14} {'Dec':<5} {'4-bit Output'}")
    print("      " + "-" * 62)
    for d in res["sbox_details"]:
        print(
            f"      {d['box']:<5} {d['in6']:<13} {d['row']:<12} {d['col']:<14} {d['val']:<5} {d['out4']}"
        )
    print(f"      Combined S-Box Output (32 bits): {group_bits(res['sbox_32'], 4)}  (0x{int(res['sbox_32'], 2):08X})")
    print()
    print(f"  [4] Straight Permutation P ({len(res['sbox_32'])} -> {len(res['output_p32'])} bits):")
    print(f"      {group_bits(res['output_p32'], 4)}  (0x{int(res['output_p32'], 2):08X})")
    print(f"      (Spreads each S-box's 4 output bits across multiple S-boxes in the next round)")
    print()
    lengths_str = " -> ".join(str(x) for x in res["stage_lengths"])
    print(f"  Verified Bit-Length Progression: {lengths_str} bits")


def run_demo() -> dict:
    """Run standard FIPS 46-3 worked example (R0 = 0xF0AAF0AA, K1 = 0x1B02EFFC7072)."""
    print_banner(
        "MODULE D: DES ROUND FUNCTION DEMONSTRATION",
        "FIPS 46-3 Feistel f(R, K): Expansion -> XOR -> S-Boxes -> Permutation"
    )
    # Classic FIPS/textbook DES Round 1 right-half & K1 from master key 133457799BBCDFF1
    r0_bits = parse_bits_or_hex("F0AAF0AA", 32)
    k1_bits = parse_bits_or_hex("1B02EFFC7072", 48)
    res = des_round_function(r0_bits, k1_bits)
    display_round_result(res)
    print_subheading("Security Note")
    print("  DES uses a 56-bit effective key and 64-bit block size, making it vulnerable to")
    print("  exhaustive key search. It is studied here for its Feistel structure; modern")
    print("  systems should use AES-128/AES-256 instead.")
    return res


def interactive_menu() -> None:
    """Interactive CLI menu for Module D."""
    while True:
        print_banner(
            "MODULE D: DES ROUND FUNCTION",
            "32-bit R -> 48-bit E(R) -> 48-bit XOR -> 32-bit S-Boxes -> 32-bit P"
        )
        print("  1. Run standard FIPS 46-3 example (R0 = 0xF0AAF0AA, K1 = 0x1B02EFFC7072)")
        print("  2. Enter custom 32-bit R and 48-bit Round Key (binary or hex)")
        print("  0. Back to Main Menu")

        choice = input("\nSelect an option [0-2]: ").strip()
        try:
            if choice == "1":
                run_demo()
            elif choice == "2":
                r_raw = prompt_non_empty("Enter 32-bit R (32 binary bits or 8 hex digits)", "F0AAF0AA")
                k_raw = prompt_non_empty("Enter 48-bit Round Key (48 binary bits or 12 hex digits)", "1B02EFFC7072")
                r_bits = parse_bits_or_hex(r_raw, 32)
                k_bits = parse_bits_or_hex(k_raw, 48)
                res = des_round_function(r_bits, k_bits)
                display_round_result(res)
            elif choice == "0":
                return
            else:
                print("  [!] Invalid selection. Choose 0-2.")
        except Exception as exc:
            print(f"  [!] Error: {exc}")
