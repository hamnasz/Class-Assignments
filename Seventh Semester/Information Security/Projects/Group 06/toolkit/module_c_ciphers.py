"""
Module C: Classical Ciphers (CS-418 PBL)
Implements encryption and decryption with intermediate visualization for:
  1. Caesar Cipher
  2. Columnar Transposition Cipher (with matrix & column reading order)
  3. Playfair Cipher (with 5x5 key matrix, I/J convention, digraph preparation)
"""

import math
from toolkit.utils import print_banner, print_subheading, prompt_non_empty, prompt_int


# =============================================================================
# 1. CAESAR CIPHER
# =============================================================================

def caesar_encrypt(plaintext: str, shift: int) -> str:
    """Encrypt text using Caesar Cipher, preserving letter case and non-letters."""
    shift = shift % 26
    out = []
    for ch in plaintext:
        if "A" <= ch <= "Z":
            out.append(chr((ord(ch) - ord("A") + shift) % 26 + ord("A")))
        elif "a" <= ch <= "z":
            out.append(chr((ord(ch) - ord("a") + shift) % 26 + ord("a")))
        else:
            out.append(ch)
    return "".join(out)


def caesar_decrypt(ciphertext: str, shift: int) -> str:
    """Decrypt Caesar Cipher text using the inverse shift."""
    return caesar_encrypt(ciphertext, -shift)


# =============================================================================
# 2. COLUMNAR TRANSPOSITION CIPHER
# =============================================================================

def _column_order(keyword: str) -> list[int]:
    """
    Determine column reading order from keyword letters (alphabetical order;
    duplicate letters are broken left-to-right by original index).
    Returns a list of column indices in the order they should be read.
    """
    cleaned = "".join(ch.upper() for ch in keyword if ch.isalpha())
    if not cleaned:
        raise ValueError("Keyword must contain at least one alphabetic character.")
    indexed = sorted(enumerate(cleaned), key=lambda pair: (pair[1], pair[0]))
    return [idx for idx, _ in indexed]


def columnar_encrypt(plaintext: str, keyword: str, pad_char: str = "_") -> dict:
    """
    Encrypt plaintext using Columnar Transposition Cipher.
    Returns dict containing ciphertext, matrix, column order, and metadata.
    """
    cleaned_key = "".join(ch.upper() for ch in keyword if ch.isalpha())
    if not cleaned_key:
        raise ValueError("Keyword must contain at least one letter.")
    if len(pad_char) != 1:
        raise ValueError("Padding character must be a single character.")

    num_cols = len(cleaned_key)
    num_rows = math.ceil(len(plaintext) / num_cols) if plaintext else 1
    padded_len = num_rows * num_cols
    padded_text = plaintext.ljust(padded_len, pad_char)

    matrix = [
        list(padded_text[r * num_cols:(r + 1) * num_cols])
        for r in range(num_rows)
    ]

    order = _column_order(cleaned_key)
    # Rank (1-based) for each column position for clear educational display
    ranks = [0] * num_cols
    for rank, col_idx in enumerate(order, start=1):
        ranks[col_idx] = rank

    ciphertext_chars = []
    for col_idx in order:
        for r in range(num_rows):
            ciphertext_chars.append(matrix[r][col_idx])

    return {
        "plaintext": plaintext,
        "keyword": cleaned_key,
        "pad_char": pad_char,
        "num_rows": num_rows,
        "num_cols": num_cols,
        "matrix": matrix,
        "order": order,
        "ranks": ranks,
        "ciphertext": "".join(ciphertext_chars),
    }


def columnar_decrypt(ciphertext: str, keyword: str, pad_char: str = "_", strip_padding: bool = True) -> dict:
    """Decrypt Columnar Transposition ciphertext using the same keyword and padding convention."""
    cleaned_key = "".join(ch.upper() for ch in keyword if ch.isalpha())
    if not cleaned_key:
        raise ValueError("Keyword must contain at least one letter.")

    num_cols = len(cleaned_key)
    if len(ciphertext) % num_cols != 0:
        raise ValueError(
            f"Ciphertext length ({len(ciphertext)}) is not a multiple of key length ({num_cols})."
        )
    num_rows = len(ciphertext) // num_cols
    order = _column_order(cleaned_key)

    matrix = [[""] * num_cols for _ in range(num_rows)]
    pos = 0
    for col_idx in order:
        for r in range(num_rows):
            matrix[r][col_idx] = ciphertext[pos]
            pos += 1

    raw_plain = "".join("".join(row) for row in matrix)
    recovered = raw_plain.rstrip(pad_char) if strip_padding else raw_plain

    return {
        "ciphertext": ciphertext,
        "keyword": cleaned_key,
        "matrix": matrix,
        "raw_plaintext": raw_plain,
        "recovered_plaintext": recovered,
    }


def print_columnar_matrix(enc_info: dict) -> None:
    """Display the row-wise transposition matrix with keyword letters and reading ranks."""
    key = enc_info["keyword"]
    ranks = enc_info["ranks"]
    matrix = enc_info["matrix"]

    print("  Keyword : " + "  ".join(f"{ch:^3}" for ch in key))
    print("  Order   : " + "  ".join(f"{rk:^3}" for rk in ranks))
    print("  " + "-" * (10 + len(key) * 5))
    for idx, row in enumerate(matrix, start=1):
        row_str = "  ".join(f"{ch:^3}" for ch in row)
        print(f"  Row {idx:<2}  : {row_str}")


# =============================================================================
# 3. PLAYFAIR CIPHER (5x5 Matrix, I/J merged)
# =============================================================================

def playfair_build_matrix(keyword: str) -> tuple[list[list[str]], dict[str, tuple[int, int]]]:
    """
    Build the 5x5 Playfair key matrix using the standard I/J merged convention
    (every 'J' is mapped to 'I').
    """
    seen = []
    for ch in keyword.upper():
        if ch.isalpha():
            ch = "I" if ch == "J" else ch
            if ch not in seen:
                seen.append(ch)

    for ch in "ABCDEFGHIKLMNOPQRSTUVWXYZ":  # J omitted (merged with I)
        if ch not in seen:
            seen.append(ch)

    matrix = [seen[i * 5:(i + 1) * 5] for i in range(5)]
    pos = {matrix[r][c]: (r, c) for r in range(5) for c in range(5)}
    return matrix, pos


def playfair_prepare_digraphs(plaintext: str, filler: str = "X") -> list[str]:
    """
    Prepare plaintext into Playfair digraphs:
      - Keep alphabetic letters only, uppercase, replace J -> I.
      - If two letters in a pair are identical, insert filler ('X', or 'Q' if both are 'X').
      - If final length is odd, append filler ('X', or 'Q' if last char is 'X').
    """
    cleaned = "".join(
        ("I" if ch == "J" else ch)
        for ch in plaintext.upper()
        if ch.isalpha()
    )
    digraphs = []
    i = 0
    while i < len(cleaned):
        a = cleaned[i]
        if i + 1 == len(cleaned):
            pad = "Q" if a == filler else filler
            digraphs.append(a + pad)
            i += 1
        else:
            b = cleaned[i + 1]
            if a == b:
                pad = "Q" if a == filler else filler
                digraphs.append(a + pad)
                i += 1
            else:
                digraphs.append(a + b)
                i += 2
    return digraphs


def _playfair_transform_pair(pair: str, matrix: list[list[str]], pos: dict, mode: int) -> str:
    """Transform a single digraph; mode = +1 for encrypt, -1 for decrypt."""
    r1, c1 = pos[pair[0]]
    r2, c2 = pos[pair[1]]
    if r1 == r2:  # Same row
        return matrix[r1][(c1 + mode) % 5] + matrix[r2][(c2 + mode) % 5]
    if c1 == c2:  # Same column
        return matrix[(r1 + mode) % 5][c1] + matrix[(r2 + mode) % 5][c2]
    # Rectangle rule
    return matrix[r1][c2] + matrix[r2][c1]


def playfair_encrypt(plaintext: str, keyword: str) -> dict:
    """Encrypt plaintext with Playfair Cipher and return intermediate artifacts."""
    matrix, pos = playfair_build_matrix(keyword)
    digraphs = playfair_prepare_digraphs(plaintext)
    cipher_pairs = [_playfair_transform_pair(p, matrix, pos, +1) for p in digraphs]
    return {
        "plaintext": plaintext,
        "keyword": keyword.upper(),
        "matrix": matrix,
        "prepared_digraphs": digraphs,
        "prepared_text": "".join(digraphs),
        "cipher_pairs": cipher_pairs,
        "ciphertext": "".join(cipher_pairs),
    }


def playfair_decrypt(ciphertext: str, keyword: str) -> dict:
    """Decrypt Playfair ciphertext back to the prepared plaintext digraphs."""
    matrix, pos = playfair_build_matrix(keyword)
    cleaned = "".join(
        ("I" if ch == "J" else ch)
        for ch in ciphertext.upper()
        if ch.isalpha()
    )
    if len(cleaned) % 2 != 0:
        raise ValueError("Playfair ciphertext must have an even number of letters.")
    pairs = [cleaned[i:i + 2] for i in range(0, len(cleaned), 2)]
    plain_pairs = [_playfair_transform_pair(p, matrix, pos, -1) for p in pairs]
    return {
        "ciphertext": cleaned,
        "keyword": keyword.upper(),
        "matrix": matrix,
        "plain_pairs": plain_pairs,
        "recovered_prepared_text": "".join(plain_pairs),
    }


def print_playfair_matrix(matrix: list[list[str]]) -> None:
    """Pretty-print the 5x5 Playfair key matrix."""
    print("  5x5 Playfair Key Matrix (I/J combined):")
    print("    +---+---+---+---+---+")
    for row in matrix:
        print("    | " + " | ".join(row) + " |")
        print("    +---+---+---+---+---+")


# =============================================================================
# DEMONSTRATION (2 TEST CASES PER CIPHER) & INTERACTIVE MENU
# =============================================================================

def run_caesar_demo() -> list[dict]:
    """Run two test cases for Caesar Cipher."""
    print_subheading("Caesar Cipher Demonstration (2 Test Cases)")
    cases = [
        ("Information Security CS-418", 5),
        ("The University of Faisalabad", 13),
    ]
    results = []
    for idx, (pt, key) in enumerate(cases, start=1):
        ct = caesar_encrypt(pt, key)
        dec = caesar_decrypt(ct, key)
        ok = (dec == pt)
        print(f"  Case {idx}: Shift Key = {key}")
        print(f"    Plaintext  : {pt}")
        print(f"    Ciphertext : {ct}")
        print(f"    Decrypted  : {dec}")
        print(f"    Status     : {'PASS (Recovered Exact Plaintext)' if ok else 'FAIL'}\n")
        results.append({"plaintext": pt, "key": key, "ciphertext": ct, "decrypted": dec, "pass": ok})
    return results


def run_columnar_demo() -> list[dict]:
    """Run two test cases for Columnar Transposition Cipher."""
    print_subheading("Columnar Transposition Cipher Demonstration (2 Test Cases)")
    cases = [
        ("SECURE CAMPUS NETWORK", "SECURITY"),
        ("TUF AMIN CAMPUS BSAI", "ZEBRAS"),
    ]
    results = []
    for idx, (pt, key) in enumerate(cases, start=1):
        enc = columnar_encrypt(pt, key)
        dec = columnar_decrypt(enc["ciphertext"], key)
        ok = (dec["recovered_plaintext"] == pt)
        print(f"  Case {idx}: Keyword = '{enc['keyword']}', Padding Char = '{enc['pad_char']}'")
        print(f"    Plaintext  : {pt}")
        print_columnar_matrix(enc)
        print(f"    Ciphertext : {enc['ciphertext']}")
        print(f"    Decrypted  : {dec['recovered_plaintext']}")
        print(f"    Status     : {'PASS (Recovered Exact Plaintext)' if ok else 'FAIL'}\n")
        results.append({"enc": enc, "dec": dec, "pass": ok})
    return results


def run_playfair_demo() -> list[dict]:
    """Run two test cases for Playfair Cipher."""
    print_subheading("Playfair Cipher Demonstration (2 Test Cases)")
    cases = [
        ("BALLOON SECURITY", "MONARCHY"),
        ("UNIVERSITY PORTAL", "FAISALABAD"),
    ]
    results = []
    for idx, (pt, key) in enumerate(cases, start=1):
        enc = playfair_encrypt(pt, key)
        dec = playfair_decrypt(enc["ciphertext"], key)
        ok = (dec["recovered_prepared_text"] == enc["prepared_text"])
        print(f"  Case {idx}: Keyword = '{enc['keyword']}'")
        print_playfair_matrix(enc["matrix"])
        print(f"    Original Plaintext : {pt}")
        print(f"    Prepared Digraphs  : {' '.join(enc['prepared_digraphs'])}")
        print(f"    Ciphertext Pairs   : {' '.join(enc['cipher_pairs'])}")
        print(f"    Ciphertext         : {enc['ciphertext']}")
        print(f"    Decrypted Pairs    : {' '.join(dec['plain_pairs'])}")
        print(f"    Recovered Prepared : {dec['recovered_prepared_text']}")
        print(f"    Status             : {'PASS (Matches Prepared Plaintext)' if ok else 'FAIL'}\n")
        results.append({"enc": enc, "dec": dec, "pass": ok})
    return results


def run_demo() -> dict:
    """Run all three classical cipher demonstrations."""
    print_banner(
        "MODULE C: CLASSICAL CIPHERS",
        "Caesar Cipher, Columnar Transposition Cipher, and Playfair Cipher"
    )
    c_res = run_caesar_demo()
    t_res = run_columnar_demo()
    p_res = run_playfair_demo()
    print_subheading("Security Note")
    print("  Classical ciphers are vulnerable to brute-force (Caesar has only 25 non-trivial")
    print("  keys), frequency analysis, and digraph cryptanalysis. They are implemented")
    print("  strictly for educational study and MUST NOT protect real confidential data.")
    return {"caesar": c_res, "transposition": t_res, "playfair": p_res}


def interactive_menu() -> None:
    """Interactive CLI menu for Module C."""
    while True:
        print_banner(
            "MODULE C: CLASSICAL CIPHERS",
            "Encrypt & Decrypt with Caesar, Columnar Transposition, and Playfair"
        )
        print("  1. Caesar Cipher (Encrypt & Decrypt)")
        print("  2. Columnar Transposition Cipher (Encrypt & Decrypt)")
        print("  3. Playfair Cipher (Encrypt & Decrypt)")
        print("  4. Run built-in 2-case verification demo for all 3 ciphers")
        print("  0. Back to Main Menu")

        choice = input("\nSelect an option [0-4]: ").strip()
        try:
            if choice == "1":
                pt = prompt_non_empty("Enter plaintext", "Information Security CS-418")
                shift = prompt_int("Enter shift key (integer)", default=5)
                ct = caesar_encrypt(pt, shift)
                dec = caesar_decrypt(ct, shift)
                print(f"\n  Plaintext  : {pt}")
                print(f"  Shift Key  : {shift} (effective: {shift % 26})")
                print(f"  Ciphertext : {ct}")
                print(f"  Decrypted  : {dec}")
            elif choice == "2":
                pt = prompt_non_empty("Enter plaintext", "SECURE CAMPUS NETWORK")
                key = prompt_non_empty("Enter alphabetic keyword", "SECURITY")
                enc = columnar_encrypt(pt, key)
                dec = columnar_decrypt(enc["ciphertext"], key)
                print()
                print_columnar_matrix(enc)
                print(f"\n  Ciphertext : {enc['ciphertext']}")
                print(f"  Decrypted  : {dec['recovered_plaintext']}")
            elif choice == "3":
                pt = prompt_non_empty("Enter plaintext", "BALLOON SECURITY")
                key = prompt_non_empty("Enter alphabetic keyword", "MONARCHY")
                enc = playfair_encrypt(pt, key)
                dec = playfair_decrypt(enc["ciphertext"], key)
                print()
                print_playfair_matrix(enc["matrix"])
                print(f"\n  Prepared Digraphs : {' '.join(enc['prepared_digraphs'])}")
                print(f"  Ciphertext        : {enc['ciphertext']}")
                print(f"  Decrypted         : {dec['recovered_prepared_text']}")
            elif choice == "4":
                run_demo()
            elif choice == "0":
                return
            else:
                print("  [!] Invalid selection. Choose 0-4.")
        except Exception as exc:
            print(f"  [!] Error: {exc}")
