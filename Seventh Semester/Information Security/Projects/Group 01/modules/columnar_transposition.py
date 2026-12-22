"""
Module C(2) - Columnar Transposition Cipher.

Encryption:
  1. Remove spaces and convert to upper case (the letters stay the same,
     only their positions change).
  2. Write the text row by row under the keyword.
  3. Pad the last row with 'X' so the matrix is full (padding is always
     applied the same way, so decryption knows the exact matrix size).
  4. Number the keyword letters alphabetically (ties are broken left to
     right) and read the columns in that order.

Decryption reverses the process: rebuild the empty matrix, fill the columns
in key order, then read row by row and remove the trailing padding.

WARNING: transposition keeps letter frequencies unchanged and is easy to
break. Learning only.
"""

PAD = "X"


def prepare(text):
    return "".join(ch for ch in text.upper() if not ch.isspace())


def validate_key(key):
    key = key.strip().upper()
    if len(key) < 2 or not key.isalpha():
        raise ValueError("Keyword must contain at least 2 letters (A-Z only).")
    return key


def column_order(key):
    """Return the column indexes in reading order, e.g. ZEBRAS -> [4,2,1,3,5,0]."""
    return sorted(range(len(key)), key=lambda i: (key[i], i))


def key_ranks(key):
    """Rank number printed above each column (1 = read first)."""
    order = column_order(key)
    ranks = [0] * len(key)
    for rank, col in enumerate(order, start=1):
        ranks[col] = rank
    return ranks


def build_matrix(text, ncols):
    rows = [list(text[i:i + ncols]) for i in range(0, len(text), ncols)]
    return rows


def encrypt(plaintext, key):
    key = validate_key(key)
    text = prepare(plaintext)
    if not text:
        raise ValueError("Plaintext is empty.")
    n = len(key)
    pad_len = (-len(text)) % n
    text += PAD * pad_len
    matrix = build_matrix(text, n)
    cipher = "".join("".join(row[c] for row in matrix) for c in column_order(key))
    return cipher, matrix, pad_len


def decrypt(ciphertext, key, pad_len=None):
    """
    Decrypt. If pad_len is None, trailing 'X' padding (fewer than key length)
    is removed automatically - so a real trailing X in the message may be lost.
    """
    key = validate_key(key)
    text = prepare(ciphertext)
    n = len(key)
    if len(text) % n != 0:
        raise ValueError("Ciphertext length must be a multiple of the key length.")
    nrows = len(text) // n
    matrix = [[""] * n for _ in range(nrows)]
    pos = 0
    for c in column_order(key):          # fill columns in key order
        for r in range(nrows):
            matrix[r][c] = text[pos]
            pos += 1
    plain = "".join("".join(row) for row in matrix)
    if pad_len is None:
        stripped = plain.rstrip(PAD)
        pad_len = min(len(plain) - len(stripped), n - 1)
    return (plain[:len(plain) - pad_len] if pad_len else plain), matrix


def format_matrix(key, matrix):
    key = validate_key(key)
    lines = ["   " + "  ".join(key), "   " + "  ".join(str(r) for r in key_ranks(key)),
             "   " + "-" * (3 * len(key) - 2)]
    for row in matrix:
        lines.append("   " + "  ".join(row))
    return "\n".join(lines)


def run_interactive(ask):
    msg = ask("Plaintext [WE ARE DISCOVERED FLEE AT ONCE]: ") or "WE ARE DISCOVERED FLEE AT ONCE"
    key = ask("Keyword [ZEBRAS]: ").strip() or "ZEBRAS"
    try:
        cipher, matrix, pad = encrypt(msg, key)
        plain, _ = decrypt(cipher, key, pad)
    except ValueError as err:
        print(f"[ERROR] {err}")
        return
    k = key.upper()
    print(f"\nKeyword            : {k}")
    print(f"Prepared plaintext : {prepare(msg)}")
    print(f"Padding added      : {pad} x '{PAD}'")
    print("Matrix written row by row (numbers = column reading order):")
    print(format_matrix(k, matrix))
    order = column_order(k)
    print("Columns read in order: " + ", ".join(f"{k[i]}({i + 1})" for i in order))
    print(f"Ciphertext         : {cipher}")
    print(f"Recovered plaintext: {plain}")
    print(f"Round trip         : {'SUCCESS' if plain == prepare(msg) else 'FAILED'}")
