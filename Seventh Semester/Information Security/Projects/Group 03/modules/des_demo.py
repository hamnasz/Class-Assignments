"""
Modules D and E - DES Learning Demonstrations
=============================================
D: one DES round function  f(R, K)
   32-bit R --E--> 48 bits --XOR K--> 48 bits --S-boxes--> 32 bits --P--> 32 bits
E: DES sub-key generation
   64-bit key --PC-1--> 56 bits --> C0, D0 (28 + 28) --left shifts--> Ci, Di
   --PC-2--> 48-bit sub-key Ki   (i = 1..16)

All values are handled as strings of '0' and '1' so every intermediate
stage can be displayed. Tables are the standard DES tables from
FIPS PUB 46-3 (positions are numbered from 1, as in the standard).

DES is included for study only. Its 56-bit key is too short to protect
modern sensitive data.
"""

# Expansion table E (32 -> 48 bits)
E_TABLE = [
    32, 1, 2, 3, 4, 5,
    4, 5, 6, 7, 8, 9,
    8, 9, 10, 11, 12, 13,
    12, 13, 14, 15, 16, 17,
    16, 17, 18, 19, 20, 21,
    20, 21, 22, 23, 24, 25,
    24, 25, 26, 27, 28, 29,
    28, 29, 30, 31, 32, 1,
]

# Permutation P applied to the 32-bit S-box output
P_TABLE = [
    16, 7, 20, 21, 29, 12, 28, 17,
    1, 15, 23, 26, 5, 18, 31, 10,
    2, 8, 24, 14, 32, 27, 3, 9,
    19, 13, 30, 6, 22, 11, 4, 25,
]

# Eight S-boxes: each maps 6 bits -> 4 bits (4 rows x 16 columns)
S_BOXES = [
    [[14, 4, 13, 1, 2, 15, 11, 8, 3, 10, 6, 12, 5, 9, 0, 7],
     [0, 15, 7, 4, 14, 2, 13, 1, 10, 6, 12, 11, 9, 5, 3, 8],
     [4, 1, 14, 8, 13, 6, 2, 11, 15, 12, 9, 7, 3, 10, 5, 0],
     [15, 12, 8, 2, 4, 9, 1, 7, 5, 11, 3, 14, 10, 0, 6, 13]],
    [[15, 1, 8, 14, 6, 11, 3, 4, 9, 7, 2, 13, 12, 0, 5, 10],
     [3, 13, 4, 7, 15, 2, 8, 14, 12, 0, 1, 10, 6, 9, 11, 5],
     [0, 14, 7, 11, 10, 4, 13, 1, 5, 8, 12, 6, 9, 3, 2, 15],
     [13, 8, 10, 1, 3, 15, 4, 2, 11, 6, 7, 12, 0, 5, 14, 9]],
    [[10, 0, 9, 14, 6, 3, 15, 5, 1, 13, 12, 7, 11, 4, 2, 8],
     [13, 7, 0, 9, 3, 4, 6, 10, 2, 8, 5, 14, 12, 11, 15, 1],
     [13, 6, 4, 9, 8, 15, 3, 0, 11, 1, 2, 12, 5, 10, 14, 7],
     [1, 10, 13, 0, 6, 9, 8, 7, 4, 15, 14, 3, 11, 5, 2, 12]],
    [[7, 13, 14, 3, 0, 6, 9, 10, 1, 2, 8, 5, 11, 12, 4, 15],
     [13, 8, 11, 5, 6, 15, 0, 3, 4, 7, 2, 12, 1, 10, 14, 9],
     [10, 6, 9, 0, 12, 11, 7, 13, 15, 1, 3, 14, 5, 2, 8, 4],
     [3, 15, 0, 6, 10, 1, 13, 8, 9, 4, 5, 11, 12, 7, 2, 14]],
    [[2, 12, 4, 1, 7, 10, 11, 6, 8, 5, 3, 15, 13, 0, 14, 9],
     [14, 11, 2, 12, 4, 7, 13, 1, 5, 0, 15, 10, 3, 9, 8, 6],
     [4, 2, 1, 11, 10, 13, 7, 8, 15, 9, 12, 5, 6, 3, 0, 14],
     [11, 8, 12, 7, 1, 14, 2, 13, 6, 15, 0, 9, 10, 4, 5, 3]],
    [[12, 1, 10, 15, 9, 2, 6, 8, 0, 13, 3, 4, 14, 7, 5, 11],
     [10, 15, 4, 2, 7, 12, 9, 5, 6, 1, 13, 14, 0, 11, 3, 8],
     [9, 14, 15, 5, 2, 8, 12, 3, 7, 0, 4, 10, 1, 13, 11, 6],
     [4, 3, 2, 12, 9, 5, 15, 10, 11, 14, 1, 7, 6, 0, 8, 13]],
    [[4, 11, 2, 14, 15, 0, 8, 13, 3, 12, 9, 7, 5, 10, 6, 1],
     [13, 0, 11, 7, 4, 9, 1, 10, 14, 3, 5, 12, 2, 15, 8, 6],
     [1, 4, 11, 13, 12, 3, 7, 14, 10, 15, 6, 8, 0, 5, 9, 2],
     [6, 11, 13, 8, 1, 4, 10, 7, 9, 5, 0, 15, 14, 2, 3, 12]],
    [[13, 2, 8, 4, 6, 15, 11, 1, 10, 9, 3, 14, 5, 0, 12, 7],
     [1, 15, 13, 8, 10, 3, 7, 4, 12, 5, 6, 11, 0, 14, 9, 2],
     [7, 11, 4, 1, 9, 12, 14, 2, 0, 6, 10, 13, 15, 3, 5, 8],
     [2, 1, 14, 7, 4, 10, 8, 13, 15, 12, 9, 0, 3, 5, 6, 11]],
]

# Permuted Choice 1 (64 -> 56 bits; parity bits 8,16,...,64 are dropped)
PC1_TABLE = [
    57, 49, 41, 33, 25, 17, 9,
    1, 58, 50, 42, 34, 26, 18,
    10, 2, 59, 51, 43, 35, 27,
    19, 11, 3, 60, 52, 44, 36,
    63, 55, 47, 39, 31, 23, 15,
    7, 62, 54, 46, 38, 30, 22,
    14, 6, 61, 53, 45, 37, 29,
    21, 13, 5, 28, 20, 12, 4,
]

# Permuted Choice 2 (56 -> 48 bits)
PC2_TABLE = [
    14, 17, 11, 24, 1, 5,
    3, 28, 15, 6, 21, 10,
    23, 19, 12, 4, 26, 8,
    16, 7, 27, 20, 13, 2,
    41, 52, 31, 37, 47, 55,
    30, 40, 51, 45, 33, 48,
    44, 49, 39, 56, 34, 53,
    46, 42, 50, 36, 29, 32,
]

# Number of circular left shifts for rounds 1..16
SHIFT_SCHEDULE = [1, 1, 2, 2, 2, 2, 2, 2, 1, 2, 2, 2, 2, 2, 2, 1]


# ---------------------------------------------------------------- helpers
def clean_bits(value: str, length: int, name: str = "Input") -> str:
    """Remove spaces and check that `value` is a binary string of `length` bits."""
    bits = value.replace(" ", "").strip()
    if len(bits) != length or any(b not in "01" for b in bits):
        raise ValueError(f"{name} must be exactly {length} binary digits (0/1). "
                         f"Received {len(bits)} characters.")
    return bits


def hex_to_bits(hex_value: str, length: int) -> str:
    """Convert a hexadecimal string to a binary string of `length` bits."""
    hex_value = hex_value.replace(" ", "").strip()
    if len(hex_value) * 4 != length:
        raise ValueError(f"Hex value must have {length // 4} hex digits.")
    return format(int(hex_value, 16), f"0{length}b")


def permute(bits: str, table: list) -> str:
    """Generic permutation: output bit i = input bit table[i] (1-based)."""
    return "".join(bits[pos - 1] for pos in table)


def xor_bits(a: str, b: str) -> str:
    return "".join("1" if x != y else "0" for x, y in zip(a, b))


def group(bits: str, size: int) -> str:
    """Insert spaces every `size` bits for readability."""
    return " ".join(bits[i:i + size] for i in range(0, len(bits), size))


def left_shift(bits: str, n: int) -> str:
    """Circular left shift by n positions."""
    return bits[n:] + bits[:n]


# ------------------------------------------------------ D: round function
def sbox_substitution(bits48: str):
    """Apply the 8 S-boxes. Returns (32-bit output, list of per-box details)."""
    output, details = "", []
    for i in range(8):
        block = bits48[i * 6:(i + 1) * 6]
        row = int(block[0] + block[5], 2)      # outer bits -> row (0..3)
        col = int(block[1:5], 2)               # middle 4 bits -> column (0..15)
        value = S_BOXES[i][row][col]
        out4 = format(value, "04b")
        output += out4
        details.append({"box": i + 1, "input": block, "row": row,
                        "col": col, "value": value, "output": out4})
    return output, details


def round_function(right32: str, key48: str) -> dict:
    """DES f-function with every intermediate stage."""
    r = clean_bits(right32, 32, "Right half R")
    k = clean_bits(key48, 48, "Round key K")
    expanded = permute(r, E_TABLE)                 # 32 -> 48
    xored = xor_bits(expanded, k)                  # 48 -> 48
    sbox_out, sbox_details = sbox_substitution(xored)   # 48 -> 32
    result = permute(sbox_out, P_TABLE)            # 32 -> 32
    return {
        "input": r, "key": k, "expanded": expanded, "xored": xored,
        "sbox_output": sbox_out, "sbox_details": sbox_details,
        "output": result,
        "lengths": [len(r), len(expanded), len(xored), len(sbox_out), len(result)],
    }


# ------------------------------------------------------ E: key schedule
def generate_subkeys(key64: str, rounds: int = 16) -> dict:
    """DES key schedule with every intermediate stage."""
    if not 1 <= rounds <= 16:
        raise ValueError("Rounds must be between 1 and 16.")
    key = clean_bits(key64, 64, "Key")
    key56 = permute(key, PC1_TABLE)
    c, d = key56[:28], key56[28:]
    c0, d0 = c, d
    round_data = []
    for i in range(rounds):
        shift = SHIFT_SCHEDULE[i]
        c, d = left_shift(c, shift), left_shift(d, shift)
        subkey = permute(c + d, PC2_TABLE)
        round_data.append({"round": i + 1, "shift": shift, "C": c, "D": d,
                           "subkey": subkey})
    return {"key64": key, "key56": key56, "C0": c0, "D0": d0,
            "rounds": round_data}
