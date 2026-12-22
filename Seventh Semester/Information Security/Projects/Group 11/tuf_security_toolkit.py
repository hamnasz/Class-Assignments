#!/usr/bin/env python3
"""
TUF Information Security Toolkit
================================
Semester project - Information Security, BS (AI) 7A, The University of Faisalabad.

An educational, menu-driven Python program that demonstrates:
  B. Hashing and integrity verification (SHA-512, MD5, CRC32)
  C. Classical ciphers (Caesar, Columnar Transposition, Playfair)
  D. DES round function (expansion, XOR, S-boxes, permutation)
  E. DES sub-key generation (PC-1, 28-bit halves, left shifts, PC-2)
  F. Diffie-Hellman key exchange

Module A (Wireshark traffic analysis) is carried out in Wireshark itself and
documented in the report.

Run:
    python tuf_security_toolkit.py          -> interactive menu
    python tuf_security_toolkit.py --test   -> runs the test table (T2-T8)

Only the Python standard library is used (hashlib, zlib).

WARNING: Caesar, Columnar Transposition, Playfair, DES, MD5 and CRC32 are
included for LEARNING ONLY. They must not be used to protect real data.
"""

import hashlib
import sys
import zlib

# ---------------------------------------------------------------------------
# Small input helpers (keep the menu from crashing on bad input)
# ---------------------------------------------------------------------------

def ask_text(prompt):
    """Ask until the user types something that is not empty."""
    while True:
        value = input(prompt).strip()
        if value:
            return value
        print("  Input cannot be empty, please try again.")


def ask_int(prompt, minimum=None):
    """Ask until the user types a valid whole number."""
    while True:
        value = input(prompt).strip()
        try:
            number = int(value)
        except ValueError:
            print("  Please enter a whole number.")
            continue
        if minimum is not None and number < minimum:
            print(f"  Please enter a number >= {minimum}.")
            continue
        return number


def ask_bits(prompt, length):
    """Ask until the user types a binary string of exactly `length` bits.
    Spaces are ignored, so '1111 0000 ...' is accepted."""
    while True:
        value = input(prompt).replace(" ", "").strip()
        if len(value) == length and set(value) <= {"0", "1"}:
            return value
        print(f"  Please enter exactly {length} binary digits (0/1).")


def group(bits, size=4):
    """Return a bit string split into groups for easier reading."""
    return " ".join(bits[i:i + size] for i in range(0, len(bits), size))


# ===========================================================================
# MODULE B - HASHING AND INTEGRITY VERIFICATION
# ===========================================================================

def compute_hashes(data: bytes) -> dict:
    """Return SHA-512, MD5 and CRC32 of the given bytes as hex strings."""
    return {
        "SHA-512": hashlib.sha512(data).hexdigest(),
        "MD5": hashlib.md5(data).hexdigest(),
        "CRC32": format(zlib.crc32(data) & 0xFFFFFFFF, "08x"),
    }


def compare_hashes(original: dict, other: dict) -> dict:
    """Compare two hash dictionaries algorithm by algorithm."""
    return {name: ("MATCH" if original[name] == other[name] else "NOT MATCH")
            for name in original}


def bit_difference(hex_a: str, hex_b: str) -> int:
    """Count how many bits differ between two equal-length hex digests
    (used to show the avalanche effect)."""
    return bin(int(hex_a, 16) ^ int(hex_b, 16)).count("1")


def hashing_menu():
    print("\n--- Module B: Hashing and Integrity ---")
    print("1. Compare two text messages")
    print("2. Compare two files")
    choice = input("Choose 1 or 2: ").strip()
    if choice == "2":
        try:
            # strip quotes so "Copy as path" from Windows Explorer also works
            path1 = ask_text("Path of original file: ").strip('"')
            path2 = ask_text("Path of file to check: ").strip('"')
            with open(path1, "rb") as f:
                data1 = f.read()
            with open(path2, "rb") as f:
                data2 = f.read()
        except OSError as error:
            print("  Could not read file:", error)
            return
    else:
        data1 = ask_text("Original message: ").encode()
        data2 = ask_text("Message to check: ").encode()

    h1, h2 = compute_hashes(data1), compute_hashes(data2)
    result = compare_hashes(h1, h2)
    for name in h1:
        print(f"\n{name}\n  original : {h1[name]}\n  checked  : {h2[name]}"
              f"\n  result   : {result[name]}")
    if result["SHA-512"] == "NOT MATCH":
        diff = bit_difference(h1["SHA-512"], h2["SHA-512"])
        print(f"\nAvalanche effect: {diff} of 512 SHA-512 bits changed "
              f"({diff / 512:.1%}).")
    print("\nNote: MD5 and CRC32 are shown for comparison only; they are not "
          "secure against a deliberate attacker.")


# ===========================================================================
# MODULE C - CLASSICAL CIPHERS
# ===========================================================================

# ---- Caesar cipher --------------------------------------------------------

def caesar_encrypt(text: str, shift: int) -> str:
    """Shift each letter forward by `shift`; other characters are kept."""
    result = []
    for ch in text:
        if ch.isalpha():
            base = ord("A") if ch.isupper() else ord("a")
            result.append(chr((ord(ch) - base + shift) % 26 + base))
        else:
            result.append(ch)
    return "".join(result)


def caesar_decrypt(text: str, shift: int) -> str:
    """Decryption is encryption with the opposite shift."""
    return caesar_encrypt(text, -shift)


# ---- Columnar transposition ----------------------------------------------

def column_order(keyword: str) -> list:
    """Number the keyword letters in alphabetical order.
    A repeated letter is numbered from left to right.
    Returns a list of rank numbers (1-based), one per keyword letter."""
    keyword = keyword.upper()
    ranked = sorted(range(len(keyword)), key=lambda i: (keyword[i], i))
    order = [0] * len(keyword)
    for rank, index in enumerate(ranked, start=1):
        order[index] = rank
    return order


def clean_letters(text: str) -> str:
    """Keep only letters and change them to upper case."""
    return "".join(ch for ch in text.upper() if ch.isalpha())


def columnar_encrypt(plaintext: str, keyword: str, pad: str = "X"):
    """Write the message row by row under the keyword, fill empty cells
    with `pad`, then read the columns in numbered order.
    Returns (ciphertext, matrix) so the matrix can be displayed."""
    text = clean_letters(plaintext)
    cols = len(keyword)
    rows = -(-len(text) // cols)                 # ceiling division
    text = text + pad * (rows * cols - len(text))
    matrix = [list(text[r * cols:(r + 1) * cols]) for r in range(rows)]
    order = column_order(keyword)
    cipher = ""
    for rank in range(1, cols + 1):
        col = order.index(rank)
        cipher += "".join(matrix[r][col] for r in range(rows))
    return cipher, matrix


def columnar_decrypt(ciphertext: str, keyword: str):
    """Reverse of columnar_encrypt: cut the ciphertext into columns in
    numbered order and put them back in keyword position, then read rows.
    Padding letters stay at the end (they are shown, not guessed away)."""
    text = clean_letters(ciphertext)
    cols = len(keyword)
    if len(text) % cols != 0:
        raise ValueError("Ciphertext length must be a multiple of the key length.")
    rows = len(text) // cols
    order = column_order(keyword)
    matrix = [[""] * cols for _ in range(rows)]
    position = 0
    for rank in range(1, cols + 1):
        col = order.index(rank)
        for r in range(rows):
            matrix[r][col] = text[position]
            position += 1
    return "".join("".join(row) for row in matrix), matrix


# ---- Playfair cipher -----------------------------------------------------
# Convention used: I and J share one cell (J is written as I).
# A repeated letter inside a pair is split with X (Q if the letter is X).
# An odd-length message is completed with X (Q if the last letter is X).

def playfair_matrix(key: str) -> list:
    """Build the 5x5 key square: key letters first (no repeats), then the
    rest of the alphabet without J."""
    seen = []
    for ch in clean_letters(key).replace("J", "I") + "ABCDEFGHIKLMNOPQRSTUVWXYZ":
        if ch not in seen:
            seen.append(ch)
    return [seen[i * 5:(i + 1) * 5] for i in range(5)]


def playfair_prepare(text: str) -> list:
    """Turn the plaintext into a list of two-letter pairs (digraphs)."""
    letters = clean_letters(text).replace("J", "I")
    pairs, i = [], 0
    while i < len(letters):
        first = letters[i]
        second = letters[i + 1] if i + 1 < len(letters) else None
        filler = "Q" if first == "X" else "X"
        if second is None:            # odd length
            pairs.append(first + filler)
            i += 1
        elif first == second:         # repeated letter in a pair
            pairs.append(first + filler)
            i += 1
        else:
            pairs.append(first + second)
            i += 2
    return pairs


def _find(matrix, letter):
    for r, row in enumerate(matrix):
        if letter in row:
            return r, row.index(letter)
    raise ValueError(f"Letter {letter} not in key square")


def _playfair_pair(matrix, pair, step):
    """Apply the three Playfair rules. step=+1 encrypts, step=-1 decrypts."""
    r1, c1 = _find(matrix, pair[0])
    r2, c2 = _find(matrix, pair[1])
    if r1 == r2:                                   # same row -> move along row
        return matrix[r1][(c1 + step) % 5] + matrix[r2][(c2 + step) % 5]
    if c1 == c2:                                   # same column -> move down/up
        return matrix[(r1 + step) % 5][c1] + matrix[(r2 + step) % 5][c2]
    return matrix[r1][c2] + matrix[r2][c1]         # rectangle -> swap columns


def playfair_encrypt(plaintext: str, key: str):
    matrix = playfair_matrix(key)
    pairs = playfair_prepare(plaintext)
    cipher = "".join(_playfair_pair(matrix, p, +1) for p in pairs)
    return cipher, pairs, matrix


def playfair_decrypt(ciphertext: str, key: str):
    matrix = playfair_matrix(key)
    text = clean_letters(ciphertext)
    if len(text) % 2:
        raise ValueError("Playfair ciphertext must have an even number of letters.")
    pairs = [text[i:i + 2] for i in range(0, len(text), 2)]
    return "".join(_playfair_pair(matrix, p, -1) for p in pairs)


def show_matrix(matrix, header=None):
    if header:
        print("  " + "  ".join(header))
    for row in matrix:
        print("  " + "  ".join(row))


def cipher_menu():
    print("\n--- Module C: Classical Ciphers ---")
    print("1. Caesar  2. Columnar Transposition  3. Playfair")
    choice = input("Choose 1, 2 or 3: ").strip()
    if choice == "1":
        text = ask_text("Plaintext: ")
        shift = ask_int("Shift value: ")
        cipher = caesar_encrypt(text, shift)
        print(f"Ciphertext          : {cipher}")
        print(f"Recovered plaintext : {caesar_decrypt(cipher, shift)}")
    elif choice == "2":
        text = ask_text("Plaintext: ")
        key = clean_letters(ask_text("Keyword: "))
        if not key:
            print("  Keyword must contain letters.")
            return
        cipher, matrix = columnar_encrypt(text, key)
        print("Matrix (row-wise) with column numbers:")
        show_matrix([list(key)] + [[str(n) for n in column_order(key)]] + matrix)
        print(f"Ciphertext          : {cipher}")
        plain, _ = columnar_decrypt(cipher, key)
        print(f"Recovered plaintext : {plain}  (trailing X = padding)")
    elif choice == "3":
        text = ask_text("Plaintext: ")
        key = ask_text("Key: ")
        cipher, pairs, matrix = playfair_encrypt(text, key)
        print("5x5 key matrix (I/J share a cell):")
        show_matrix(matrix)
        print(f"Prepared pairs      : {' '.join(pairs)}")
        print(f"Ciphertext          : {cipher}")
        print(f"Recovered plaintext : {playfair_decrypt(cipher, key)}"
              "  (fillers X/Q still present)")
    else:
        print("  Invalid choice.")


# ===========================================================================
# DES TABLES (FIPS 46-3)
# ===========================================================================

E_TABLE = [32, 1, 2, 3, 4, 5, 4, 5, 6, 7, 8, 9,
           8, 9, 10, 11, 12, 13, 12, 13, 14, 15, 16, 17,
           16, 17, 18, 19, 20, 21, 20, 21, 22, 23, 24, 25,
           24, 25, 26, 27, 28, 29, 28, 29, 30, 31, 32, 1]

P_TABLE = [16, 7, 20, 21, 29, 12, 28, 17, 1, 15, 23, 26, 5, 18, 31, 10,
           2, 8, 24, 14, 32, 27, 3, 9, 19, 13, 30, 6, 22, 11, 4, 25]

PC1_TABLE = [57, 49, 41, 33, 25, 17, 9, 1, 58, 50, 42, 34, 26, 18,
             10, 2, 59, 51, 43, 35, 27, 19, 11, 3, 60, 52, 44, 36,
             63, 55, 47, 39, 31, 23, 15, 7, 62, 54, 46, 38, 30, 22,
             14, 6, 61, 53, 45, 37, 29, 21, 13, 5, 28, 20, 12, 4]

PC2_TABLE = [14, 17, 11, 24, 1, 5, 3, 28, 15, 6, 21, 10,
             23, 19, 12, 4, 26, 8, 16, 7, 27, 20, 13, 2,
             41, 52, 31, 37, 47, 55, 30, 40, 51, 45, 33, 48,
             44, 49, 39, 56, 34, 53, 46, 42, 50, 36, 29, 32]

SHIFT_SCHEDULE = [1, 1, 2, 2, 2, 2, 2, 2, 1, 2, 2, 2, 2, 2, 2, 1]

# Initial permutation - used only to derive the 32-bit right half from a
# 64-bit plaintext block for the demonstration.
IP_TABLE = [58, 50, 42, 34, 26, 18, 10, 2, 60, 52, 44, 36, 28, 20, 12, 4,
            62, 54, 46, 38, 30, 22, 14, 6, 64, 56, 48, 40, 32, 24, 16, 8,
            57, 49, 41, 33, 25, 17, 9, 1, 59, 51, 43, 35, 27, 19, 11, 3,
            61, 53, 45, 37, 29, 21, 13, 5, 63, 55, 47, 39, 31, 23, 15, 7]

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


def permute(bits: str, table: list) -> str:
    """Pick bits in the order the table gives (tables are 1-based)."""
    return "".join(bits[i - 1] for i in table)


def xor_bits(a: str, b: str) -> str:
    return "".join("1" if x != y else "0" for x, y in zip(a, b))


def hex_to_bits(hex_string: str) -> str:
    return format(int(hex_string, 16), f"0{len(hex_string) * 4}b")


def bits_to_hex(bits: str) -> str:
    return format(int(bits, 2), f"0{len(bits) // 4}X")


# ===========================================================================
# MODULE D - DES ROUND FUNCTION
# ===========================================================================

def sbox_substitute(bits48: str) -> str:
    """Split 48 bits into eight 6-bit blocks. For each block the outer two
    bits pick the row (0-3) and the middle four bits pick the column (0-15)
    of that S-box; the 4-bit value found replaces the block. 48 -> 32 bits."""
    out = ""
    for box in range(8):
        block = bits48[box * 6:(box + 1) * 6]
        row = int(block[0] + block[5], 2)
        col = int(block[1:5], 2)
        out += format(S_BOXES[box][row][col], "04b")
    return out


def des_round_function(right32: str, key48: str) -> dict:
    """Run the DES f-function and return every stage for display."""
    expanded = permute(right32, E_TABLE)          # 32 -> 48
    mixed = xor_bits(expanded, key48)             # 48 XOR 48 -> 48
    substituted = sbox_substitute(mixed)          # 48 -> 32
    permuted = permute(substituted, P_TABLE)      # 32 -> 32
    return {"input R (32)": right32,
            "expansion E (48)": expanded,
            "round key K (48)": key48,
            "E XOR K (48)": mixed,
            "S-box output (32)": substituted,
            "permutation P (32)": permuted}


def des_round_menu():
    print("\n--- Module D: DES Round Function ---")
    print("Press Enter to use the textbook example, or type your own values.")
    r = input("32-bit right half R (Enter = example): ").replace(" ", "")
    if not r:
        r = DEMO_R0
        k = DEMO_K1
    else:
        if len(r) != 32 or set(r) - {"0", "1"}:
            r = ask_bits("  Please enter exactly 32 bits: ", 32)
        k = ask_bits("48-bit round key K: ", 48)
    for stage, value in des_round_function(r, k).items():
        print(f"{stage:<20} [{len(value):>2} bits] {group(value)}")


# ===========================================================================
# MODULE E - DES SUB-KEY GENERATION
# ===========================================================================

def left_shift(bits: str, n: int) -> str:
    return bits[n:] + bits[:n]


def des_subkeys(key64: str) -> dict:
    """Generate all 16 DES round sub-keys and keep the intermediate values."""
    key56 = permute(key64, PC1_TABLE)             # 64 -> 56 (parity bits dropped)
    c, d = key56[:28], key56[28:]                 # two 28-bit halves
    rounds = []
    for number, shift in enumerate(SHIFT_SCHEDULE, start=1):
        c, d = left_shift(c, shift), left_shift(d, shift)
        subkey = permute(c + d, PC2_TABLE)        # 56 -> 48
        rounds.append({"round": number, "shift": shift, "C": c, "D": d, "K": subkey})
    return {"key64": key64, "pc1": key56, "C0": key56[:28], "D0": key56[28:],
            "rounds": rounds}


def des_key_menu():
    print("\n--- Module E: DES Sub-key Generation ---")
    hex_key = input("64-bit key as 16 hex digits (Enter = 133457799BBCDFF1): ").strip()
    if not hex_key:
        hex_key = "133457799BBCDFF1"
    try:
        if len(hex_key) != 16:
            raise ValueError
        key64 = hex_to_bits(hex_key)
    except ValueError:
        print("  Key must be exactly 16 hexadecimal digits.")
        return
    info = des_subkeys(key64)
    print(f"Key (64)        : {group(info['key64'], 8)}")
    print(f"After PC-1 (56) : {group(info['pc1'], 7)}")
    print(f"C0 (28)         : {group(info['C0'], 7)}")
    print(f"D0 (28)         : {group(info['D0'], 7)}")
    for rnd in info["rounds"]:
        print(f"Round {rnd['round']:>2} shift {rnd['shift']}  "
              f"K{rnd['round']:<2} (48) = {group(rnd['K'], 6)}  [{bits_to_hex(rnd['K'])}]")


# ===========================================================================
# MODULE F - DIFFIE-HELLMAN KEY EXCHANGE
# ===========================================================================

def is_prime(n: int) -> bool:
    if n < 2:
        return False
    i = 2
    while i * i <= n:
        if n % i == 0:
            return False
        i += 1
    return True


def is_primitive_root(g: int, p: int) -> bool:
    """g is a primitive root of p if g^1 ... g^(p-1) produce every value
    1 ... p-1 exactly once (fine for the small primes used in class)."""
    if not is_prime(p) or not 1 < g < p:
        return False
    return len({pow(g, k, p) for k in range(1, p)}) == p - 1


def diffie_hellman(p: int, alpha: int, private_a: int, private_b: int) -> dict:
    """Both sides compute public values, swap only those, then compute the
    shared key on their own. The private values are never sent."""
    public_a = pow(alpha, private_a, p)          # YA = alpha^XA mod p
    public_b = pow(alpha, private_b, p)          # YB = alpha^XB mod p
    key_a = pow(public_b, private_a, p)          # A computes YB^XA mod p
    key_b = pow(public_a, private_b, p)          # B computes YA^XB mod p
    return {"YA": public_a, "YB": public_b, "KA": key_a, "KB": key_b,
            "match": key_a == key_b}


def dh_menu():
    print("\n--- Module F: Diffie-Hellman Key Exchange ---")
    p = ask_int("Public prime p: ", 3)
    if not is_prime(p):
        print("  p must be prime.")
        return
    alpha = ask_int("Primitive root alpha (g): ", 2)
    if not is_primitive_root(alpha, p):
        print(f"  Warning: {alpha} is not a primitive root of {p}; "
              "the demo still runs but the key space is smaller.")
    xa = ask_int("Private value of A (XA): ", 1)
    xb = ask_int("Private value of B (XB): ", 1)
    r = diffie_hellman(p, alpha, xa, xb)
    print(f"A's public value YA = {alpha}^{xa} mod {p} = {r['YA']}")
    print(f"B's public value YB = {alpha}^{xb} mod {p} = {r['YB']}")
    print("Only YA and YB are exchanged over the network.")
    print(f"A computes K = {r['YB']}^{xa} mod {p} = {r['KA']}")
    print(f"B computes K = {r['YA']}^{xb} mod {p} = {r['KB']}")
    print("Shared keys MATCH" if r["match"] else "Shared keys DO NOT MATCH")
    print("Reminder: plain Diffie-Hellman does not authenticate either side, "
          "so it is open to a man-in-the-middle attack.")


# ===========================================================================
# TEST TABLE (T2 - T8)  ->  python tuf_security_toolkit.py --test
# ===========================================================================

# Textbook DES example (key 133457799BBCDFF1, plaintext 0123456789ABCDEF).
DEMO_PLAINTEXT = "0123456789ABCDEF"
DEMO_KEY = "133457799BBCDFF1"
DEMO_R0 = permute(hex_to_bits(DEMO_PLAINTEXT), IP_TABLE)[32:]
DEMO_K1 = des_subkeys(hex_to_bits(DEMO_KEY))["rounds"][0]["K"]


def run_tests():
    results = []

    def record(test_id, module, test_input, expected, actual, passed):
        results.append((test_id, module, test_input, expected, actual,
                        "PASS" if passed else "FAIL"))

    print("=" * 72)
    print("TUF INFORMATION SECURITY TOOLKIT - TEST RUN")
    print("=" * 72)

    # T2 - hashing -------------------------------------------------------
    original = b"TUF Information Security Project"
    modified = b"TUF Information Security Projecu"   # last character changed
    h_orig, h_copy, h_mod = (compute_hashes(original), compute_hashes(original),
                             compute_hashes(modified))
    same = compare_hashes(h_orig, h_copy)
    diff = compare_hashes(h_orig, h_mod)
    changed_bits = bit_difference(h_orig["SHA-512"], h_mod["SHA-512"])
    print("\n[T2] Hashing and integrity")
    print(f"  Original : {original.decode()}")
    print(f"  Modified : {modified.decode()}  (one character changed)")
    for name in h_orig:
        print(f"  {name:<7} original : {h_orig[name]}")
        print(f"  {name:<7} modified : {h_mod[name]}")
    print(f"  Unchanged copy -> {same}")
    print(f"  Modified copy  -> {diff}")
    print(f"  SHA-512 bits changed by one character: {changed_bits}/512")
    record("T2a", "Hashing", "Original vs unchanged copy", "MATCH (all 3)",
           ", ".join(f"{k}: {v}" for k, v in same.items()),
           all(v == "MATCH" for v in same.values()))
    record("T2b", "Hashing", "Original vs 1-char change", "NOT MATCH (all 3)",
           ", ".join(f"{k}: {v}" for k, v in diff.items()),
           all(v == "NOT MATCH" for v in diff.values()))

    # T3 - Caesar --------------------------------------------------------
    print("\n[T3] Caesar cipher")
    for test_id, text, shift in [("T3a", "MEET ME AFTER THE TOGA PARTY", 3),
                                 ("T3b", "Exam Paper Ready", 7)]:
        c = caesar_encrypt(text, shift)
        p = caesar_decrypt(c, shift)
        print(f"  {test_id}: '{text}' shift {shift} -> '{c}' -> '{p}'")
        record(test_id, "Caesar", f"{text} / shift {shift}", text,
               f"C = {c}; P = {p}", p == text)

    # T4 - Columnar transposition --------------------------------------
    print("\n[T4] Columnar transposition")
    for test_id, text, key in [("T4a", "FREEZE WALLET BEFORE NOON", "WALLET"),
                               ("T4b", "STUDENT RECORDS ARE PRIVATE", "SECURE")]:
        c, matrix = columnar_encrypt(text, key)
        p, _ = columnar_decrypt(c, key)
        prepared = clean_letters(text)
        print(f"  {test_id}: key {key}, column numbers {column_order(key)}")
        for row in matrix:
            print("        " + " ".join(row))
        print(f"        ciphertext {c} -> recovered {p}")
        record(test_id, "Transposition", f"{text} / key {key}",
               prepared + " (+X padding)", f"C = {c}; P = {p}",
               p.rstrip("X") == prepared.rstrip("X") and p.startswith(prepared))

    # T5 - Playfair ------------------------------------------------------
    print("\n[T5] Playfair cipher")
    for test_id, text, key in [("T5a", "balloon", "MONARCHY"),
                               ("T5b", "hide the gold in the tree stump", "PLAYFAIR EXAMPLE")]:
        c, pairs, matrix = playfair_encrypt(text, key)
        p = playfair_decrypt(c, key)
        print(f"  {test_id}: key {key}")
        for row in matrix:
            print("        " + " ".join(row))
        print(f"        pairs {' '.join(pairs)}")
        print(f"        ciphertext {c} -> recovered {p}")
        record(test_id, "Playfair", f"{text} / key {key}", "".join(pairs),
               f"C = {c}; P = {p}", p == "".join(pairs))

    # T6 - DES round function -------------------------------------------
    print("\n[T6] DES round function")
    stages = des_round_function(DEMO_R0, DEMO_K1)
    for stage, value in stages.items():
        print(f"  {stage:<20} [{len(value):>2}] {group(value)}")
    lengths = [len(stages[s]) for s in ("input R (32)", "expansion E (48)",
                                        "E XOR K (48)", "S-box output (32)",
                                        "permutation P (32)")]
    record("T6", "DES Round", "R0 and K1 of textbook example",
           "32 -> 48 -> 48 -> 32 -> 32",
           " -> ".join(map(str, lengths)) + f"; f = {bits_to_hex(stages['permutation P (32)'])}",
           lengths == [32, 48, 48, 32, 32])

    # T7 - DES key schedule ---------------------------------------------
    print("\n[T7] DES sub-key generation")
    info = des_subkeys(hex_to_bits(DEMO_KEY))
    print(f"  key {DEMO_KEY}")
    print(f"  PC-1 (56) {group(info['pc1'], 7)}")
    print(f"  C0 {group(info['C0'], 7)}")
    print(f"  D0 {group(info['D0'], 7)}")
    for rnd in info["rounds"]:
        print(f"  K{rnd['round']:<2} shift {rnd['shift']} -> {group(rnd['K'], 6)} "
              f"[{bits_to_hex(rnd['K'])}]")
    ok = (len(info["pc1"]) == 56 and len(info["C0"]) == 28 and
          all(len(r["K"]) == 48 for r in info["rounds"]) and len(info["rounds"]) == 16)
    record("T7", "DES Key", f"Key {DEMO_KEY}", "56-bit PC-1, 28+28 halves, 16 x 48-bit keys",
           f"PC-1 {len(info['pc1'])}, halves {len(info['C0'])}+{len(info['D0'])}, "
           f"{len(info['rounds'])} keys of 48; K1 = {bits_to_hex(info['rounds'][0]['K'])}", ok)

    # T8 - Diffie-Hellman -----------------------------------------------
    print("\n[T8] Diffie-Hellman")
    for test_id, p, g, xa, xb in [("T8a", 353, 3, 97, 233), ("T8b", 23, 5, 6, 15)]:
        r = diffie_hellman(p, g, xa, xb)
        print(f"  {test_id}: p={p}, alpha={g}, XA={xa}, XB={xb} -> YA={r['YA']}, "
              f"YB={r['YB']}, KA={r['KA']}, KB={r['KB']}, match={r['match']}")
        record(test_id, "Diffie-Hellman", f"p={p}, a={g}, XA={xa}, XB={xb}",
               "KA = KB", f"YA={r['YA']}, YB={r['YB']}, KA={r['KA']}, KB={r['KB']}",
               r["match"])

    # Invalid-input checks (reliability requirement) --------------------
    print("\n[R] Invalid input handling")
    try:
        columnar_decrypt("ABCDE", "WALLET")
        handled = False
    except ValueError as error:
        handled = True
        print(f"  Columnar decrypt with wrong length -> ValueError: {error}")
    record("R1", "Reliability", "Ciphertext of wrong length", "Error message, no crash",
           "ValueError caught" if handled else "not caught", handled)

    print("\n" + "=" * 72)
    print("SUMMARY")
    for row in results:
        print(f"  {row[0]:<4} {row[1]:<15} {row[5]}")
    passed = sum(1 for r in results if r[5] == "PASS")
    print(f"  {passed}/{len(results)} tests passed")
    return results


# ===========================================================================
# MAIN MENU
# ===========================================================================

def main_menu():
    actions = {"1": hashing_menu, "2": cipher_menu, "3": des_round_menu,
               "4": des_key_menu, "5": dh_menu, "6": run_tests}
    while True:
        print("\n========== TUF Information Security Toolkit ==========")
        print("1. Hashing and integrity check (SHA-512 / MD5 / CRC32)")
        print("2. Classical ciphers (Caesar / Columnar / Playfair)")
        print("3. DES round function demonstration")
        print("4. DES sub-key generation (16 rounds)")
        print("5. Diffie-Hellman key exchange")
        print("6. Run full test table")
        print("0. Exit")
        choice = input("Select an option: ").strip()
        if choice == "0":
            print("Goodbye.")
            break
        action = actions.get(choice)
        if action is None:
            print("  Invalid option, please choose 0-6.")
            continue
        try:
            action()
        except (ValueError, KeyboardInterrupt) as error:
            print(f"  Operation cancelled: {error}")


if __name__ == "__main__":
    if "--test" in sys.argv:
        run_tests()
    else:
        main_menu()
