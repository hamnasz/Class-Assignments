"""
Module D - DES Round Function f(R, K) (educational).

Stages of the Feistel function used in every DES round:
  1. Expansion E      : 32-bit R      -> 48 bits
  2. Key mixing       : 48 bits XOR 48-bit round key K
  3. S-box layer      : 8 x (6 bits -> 4 bits) = 48 -> 32 bits
  4. Permutation P    : 32 bits -> 32 bits (the round function's final permutation)

The project specification calls stage 4 the "final permutation". In the DES
standard it is named P. It must not be confused with the cipher's overall
Final Permutation (IP^-1), which is applied once after round 16.

A complete 16-round DES encryption (des_encrypt_block) is also included so the
round function and key schedule can be verified against published test
vectors.

WARNING: DES is NOT secure for protecting real data. Learning use only.
"""

from .des_tables import E, P, S_BOXES, IP, FP
from .bitutils import permute, xor_bits, parse_bits, bin_to_hex, group
from .des_key_generation import subkeys_only, DEFAULT_KEY_HEX

# Example values from Grabbe's worked example (round 1 of key 133457799BBCDFF1,
# plaintext 0123456789ABCDEF). Used as the default demo input.
DEFAULT_R_HEX = "F0AAF0AA"                                  # R0 after IP
DEFAULT_K_BIN = "000110110000001011101111111111000111000001110010"  # K1


def sbox_lookup(box_index, six_bits):
    """
    Apply S-box number box_index (0..7) to a 6-bit string.
    Row    = first bit + last bit   (0..3)
    Column = middle four bits       (0..15)
    """
    row = int(six_bits[0] + six_bits[5], 2)
    col = int(six_bits[1:5], 2)
    value = S_BOXES[box_index][row][col]
    return row, col, value, format(value, "04b")


def round_function(r32, k48):
    """
    Compute f(R, K) and return every intermediate value.

    r32 : 32-bit binary string (or 8 hex digits)
    k48 : 48-bit binary string (or 12 hex digits)
    """
    r32 = parse_bits(r32, 32)
    k48 = parse_bits(k48, 48)
    expanded = permute(r32, E)                 # 32 -> 48
    mixed = xor_bits(expanded, k48)            # 48 XOR 48
    sbox_steps = []
    sbox_out = ""
    for i in range(8):                         # 48 -> 32
        block = mixed[i * 6:(i + 1) * 6]
        row, col, val, out4 = sbox_lookup(i, block)
        sbox_steps.append({"box": i + 1, "input": block, "row": row,
                           "col": col, "value": val, "output": out4})
        sbox_out += out4
    permuted = permute(sbox_out, P)            # 32 -> 32
    return {
        "R": r32, "K": k48, "expanded": expanded, "xored": mixed,
        "sboxes": sbox_steps, "sbox_output": sbox_out, "output": permuted,
    }


def stage_lengths(result):
    """Bit lengths at each stage: should be 32, 48, 48, 32, 32."""
    return [len(result["R"]), len(result["expanded"]), len(result["xored"]),
            len(result["sbox_output"]), len(result["output"])]


def des_encrypt_block(plain64, key64, decrypt=False):
    """
    Full single-block DES (16 rounds) using round_function() and the key
    schedule from Module E. Used to verify correctness against known
    test vectors. Returns a hex string.
    """
    block = permute(parse_bits(plain64, 64), IP)
    keys = subkeys_only(key64)
    if decrypt:
        keys = keys[::-1]
    left, right = block[:32], block[32:]
    for k in keys:
        left, right = right, xor_bits(left, round_function(right, k)["output"])
    return bin_to_hex(permute(right + left, FP))   # swap halves, then IP^-1


def format_report(res):
    """Readable text for every stage of the round function."""
    lines = ["DES ROUND FUNCTION  f(R, K)", "=" * 70]
    lines.append(f"Input R (32 bits)        : {group(res['R'], 4)}   hex {bin_to_hex(res['R'])}")
    lines.append(f"Round key K (48 bits)    : {group(res['K'], 6)}")
    lines.append("")
    lines.append("Stage 1 - Expansion E (32 -> 48 bits)")
    lines.append(f"   E(R)                  : {group(res['expanded'], 6)}  [{len(res['expanded'])} bits]")
    lines.append("Stage 2 - XOR with round key (48 -> 48 bits)")
    lines.append(f"   E(R)                  : {group(res['expanded'], 6)}")
    lines.append(f"   K                     : {group(res['K'], 6)}")
    lines.append(f"   E(R) XOR K            : {group(res['xored'], 6)}  [{len(res['xored'])} bits]")
    lines.append("Stage 3 - S-box substitution (8 x 6 bits -> 8 x 4 bits = 32 bits)")
    lines.append("   Box | 6-bit input | row | col | value | 4-bit output")
    for s in res["sboxes"]:
        lines.append(f"   S{s['box']}  |   {s['input']}    |  {s['row']}  | {s['col']:3d} |  {s['value']:3d}  |    {s['output']}")
    lines.append(f"   S-box output          : {group(res['sbox_output'], 4)}  [{len(res['sbox_output'])} bits]")
    lines.append("Stage 4 - Permutation P (32 -> 32 bits)")
    lines.append(f"   f(R, K)               : {group(res['output'], 4)}  [{len(res['output'])} bits]  hex {bin_to_hex(res['output'])}")
    lines.append("")
    lines.append("Stage lengths: " + " -> ".join(str(n) for n in stage_lengths(res)) + " bits")
    return "\n".join(lines)


def run_interactive(ask):
    """Menu handler for the round-function demo."""
    print("\n1. Run round function on custom R and K")
    print("2. Verify complete DES against a standard test vector")
    choice = ask("Choose 1 or 2 [1]: ").strip() or "1"
    if choice == "2":
        verify_with_test_vector()
        return
    print("Enter R as 8 hex digits or 32 bits (Enter = textbook R0 F0AAF0AA).")
    r = ask("R: ").strip() or DEFAULT_R_HEX
    print("Enter K as 12 hex digits or 48 bits (Enter = textbook K1).")
    k = ask("K: ").strip() or DEFAULT_K_BIN
    try:
        res = round_function(r, k)
    except ValueError as err:
        print(f"[ERROR] {err}")
        return
    print()
    print(format_report(res))


def verify_with_test_vector():
    """Show a full DES encryption/decryption check against known vectors."""
    vectors = [
        ("0123456789ABCDEF", "133457799BBCDFF1", "85E813540F0AB405"),
        ("0000000000000000", "0000000000000000", "8CA64DE9C1B123A7"),
        ("FFFFFFFFFFFFFFFF", "FFFFFFFFFFFFFFFF", "7359B2163E4EDC58"),
    ]
    print("\nFULL DES VERIFICATION (16 rounds built from Modules D and E)")
    print("-" * 70)
    for pt, key, expected in vectors:
        got = des_encrypt_block(pt, key)
        back = des_encrypt_block(got, key, decrypt=True)
        status = "PASS" if got == expected and back == pt else "FAIL"
        print(f"Key {key} | Plain {pt} -> Cipher {got} (expected {expected}) "
              f"| Decrypt -> {back} | {status}")
