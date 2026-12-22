"""
Module D - DES Round Function Demonstration (f-function)
Stages:  R (32 bits) --E--> 48 bits --XOR K--> 48 bits --S-boxes--> 32 bits --P--> 32 bits

Also contains a complete DES block encrypt/decrypt used ONLY to verify that the tables are
correct against the published FIPS/NIST worked example. DES is NOT secure for real data.
"""
from .des_tables import E, P, SBOXES, IP, FP
from .des_keygen import permute, validate_bits, generate_subkeys, hex_to_bits


def xor_bits(a: str, b: str) -> str:
    """Bitwise XOR of two equal-length binary strings."""
    if len(a) != len(b):
        raise ValueError("XOR operands must have equal length")
    return "".join("1" if x != y else "0" for x, y in zip(a, b))


def sbox_lookup(box_index: int, six_bits: str) -> str:
    """S-box lookup: outer bits (1st and 6th) select the row, middle four bits the column."""
    row = int(six_bits[0] + six_bits[5], 2)
    col = int(six_bits[1:5], 2)
    return format(SBOXES[box_index][row][col], "04b")


def round_function(right32: str, subkey48: str) -> dict:
    """Run the DES f-function and return every intermediate value."""
    right32 = validate_bits(right32, 32, "right half (R)")
    subkey48 = validate_bits(subkey48, 48, "round key")
    expanded = permute(right32, E)
    xored = xor_bits(expanded, subkey48)
    blocks = [xored[i:i + 6] for i in range(0, 48, 6)]
    sbox_steps = []
    for i, blk in enumerate(blocks):
        row, col = int(blk[0] + blk[5], 2), int(blk[1:5], 2)
        sbox_steps.append({"box": i + 1, "in": blk, "row": row, "col": col,
                           "val": SBOXES[i][row][col], "out": format(SBOXES[i][row][col], "04b")})
    sbox_out = "".join(s["out"] for s in sbox_steps)
    permuted = permute(sbox_out, P)
    return {"input32": right32, "expanded48": expanded, "key48": subkey48, "xor48": xored,
            "blocks": blocks, "sbox": sbox_steps, "sbox_out32": sbox_out, "output32": permuted}


def _group(bits: str, n: int) -> str:
    return " ".join(bits[i:i + n] for i in range(0, len(bits), n))


# Example data: right half R0 and round-1 key K1 of the classic DES worked example
DEFAULT_R = "1111 0000 1010 1010 1111 0000 1010 1010".replace(" ", "")
DEFAULT_K1 = "000110 110000 001011 101111 111111 000111 000001 110010".replace(" ", "")


def demo_round(right32: str = DEFAULT_R, subkey48: str = DEFAULT_K1, show=True) -> dict:
    res = round_function(right32, subkey48)
    if show:
        print("\n=== Module D: DES Round Function Demonstration ===")
        print(f"Input  R (32 bits)       : {_group(res['input32'], 4)}   [{len(res['input32'])} bits]")
        print(f"Stage 1 Expansion (E)    : {_group(res['expanded48'], 6)}   [{len(res['expanded48'])} bits]")
        print(f"        Round key K (48) : {_group(res['key48'], 6)}   [{len(res['key48'])} bits]")
        print(f"Stage 2 XOR              : {_group(res['xor48'], 6)}   [{len(res['xor48'])} bits]")
        print("Stage 3 S-box substitution (eight 6-bit blocks -> eight 4-bit values):")
        for s in res["sbox"]:
            print(f"        S{s['box']}: {s['in']} row={s['row']} (bits {s['in'][0]}{s['in'][5]}) "
                  f"col={s['col']} (bits {s['in'][1:5]}) -> {s['val']:>2} = {s['out']}")
        print(f"        S-box output     : {_group(res['sbox_out32'], 4)}   [{len(res['sbox_out32'])} bits]")
        print(f"Stage 4 Permutation (P)  : {_group(res['output32'], 4)}   [{len(res['output32'])} bits]")
        lens = [len(res['input32']), len(res['expanded48']), len(res['xor48']),
                len(res['sbox_out32']), len(res['output32'])]
        print("Bit lengths per stage    : " + " -> ".join(map(str, lens)))
        print("(Educational demonstration only - DES must not protect modern sensitive data.)")
    return res


# ---- full DES, used for verification only --------------------------------------------------
def _des_block(block64: str, subkeys: list) -> str:
    bits = permute(block64, IP)
    left, right = bits[:32], bits[32:]
    for k in subkeys:
        left, right = right, xor_bits(left, round_function(right, k)["output32"])
    return permute(right + left, FP)          # note the final swap R16|L16


def des_encrypt_hex(plain_hex: str, key_hex: str) -> str:
    sk = generate_subkeys(hex_to_bits(key_hex))["subkeys"]
    return format(int(_des_block(hex_to_bits(plain_hex), sk), 2), "016X")


def des_decrypt_hex(cipher_hex: str, key_hex: str) -> str:
    sk = generate_subkeys(hex_to_bits(key_hex))["subkeys"][::-1]
    return format(int(_des_block(hex_to_bits(cipher_hex), sk), 2), "016X")
