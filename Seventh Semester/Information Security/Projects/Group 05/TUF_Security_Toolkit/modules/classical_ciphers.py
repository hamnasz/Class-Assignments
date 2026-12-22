"""
Module C - Classical Ciphers (Caesar, Columnar Transposition, Playfair)
TUF Secure University Information Environment (CS-418 Information Security)

Classical ciphers are included for LEARNING only and must never be used to
protect real confidential information.
"""
import string

ALPHA = string.ascii_uppercase


# ----------------------------------------------------------------------------
# Caesar cipher
# ----------------------------------------------------------------------------
def caesar_encrypt(plaintext: str, shift: int) -> str:
    """Shift every letter forward by `shift` (mod 26). Case is preserved and
    non-letters (spaces, digits, punctuation) are left unchanged."""
    return _caesar(plaintext, shift)


def caesar_decrypt(ciphertext: str, shift: int) -> str:
    """Reverse caesar_encrypt using the same shift value."""
    return _caesar(ciphertext, -shift)


def _caesar(text: str, shift: int) -> str:
    out = []
    for ch in text:
        if ch.isascii() and ch.isalpha():
            base = ord("A") if ch.isupper() else ord("a")
            out.append(chr((ord(ch) - base + shift) % 26 + base))
        else:
            out.append(ch)
    return "".join(out)


# ----------------------------------------------------------------------------
# Columnar transposition
# ----------------------------------------------------------------------------
PAD_CHAR = "X"


def _clean(text: str) -> str:
    """Keep letters only and upper-case them (used by transposition & Playfair)."""
    return "".join(c for c in text.upper() if c.isascii() and c.isalpha())


def column_order(keyword: str) -> list:
    """Return column indices in the order they are read.
    Columns are ranked alphabetically by keyword letter; ties are broken left-to-right."""
    key = _clean(keyword)
    if not key:
        raise ValueError("keyword must contain at least one letter")
    return sorted(range(len(key)), key=lambda i: (key[i], i))


def transposition_matrix(plaintext: str, keyword: str) -> list:
    """Write the message row-wise under the keyword. The last row is padded with 'X'."""
    text, cols = _clean(plaintext), len(_clean(keyword))
    if cols == 0:
        raise ValueError("keyword must contain at least one letter")
    if not text:
        raise ValueError("plaintext must contain at least one letter")
    text += PAD_CHAR * (-len(text) % cols)
    return [list(text[i:i + cols]) for i in range(0, len(text), cols)]


def transposition_encrypt(plaintext: str, keyword: str) -> str:
    """Read the matrix column by column in alphabetical keyword order."""
    matrix = transposition_matrix(plaintext, keyword)
    return "".join(row[c] for c in column_order(keyword) for row in matrix)


def transposition_decrypt(ciphertext: str, keyword: str) -> str:
    """Rebuild the matrix from column lengths and read it row by row.
    Returned text still contains any trailing padding 'X' characters."""
    ct, cols = _clean(ciphertext), len(_clean(keyword))
    if cols == 0:
        raise ValueError("keyword must contain at least one letter")
    if not ct or len(ct) % cols:
        raise ValueError("ciphertext length must be a non-zero multiple of the keyword length")
    rows = len(ct) // cols
    grid = [[""] * cols for _ in range(rows)]
    pos = 0
    for c in column_order(keyword):
        for r in range(rows):
            grid[r][c] = ct[pos]
            pos += 1
    return "".join("".join(row) for row in grid)


# ----------------------------------------------------------------------------
# Playfair cipher (I/J share one cell: every J is treated as I)
# ----------------------------------------------------------------------------
FILLER = "X"


def playfair_matrix(keyword: str) -> list:
    """Build the 5x5 key square: keyword letters first (no repeats), then the rest of
    the alphabet. J is merged into I."""
    seen, letters = set(), []
    for ch in _clean(keyword).replace("J", "I") + ALPHA.replace("J", ""):
        if ch not in seen:
            seen.add(ch)
            letters.append(ch)
    return [letters[i:i + 5] for i in range(0, 25, 5)]


def playfair_prepare(plaintext: str) -> list:
    """Convert text to digraphs: J->I, split into pairs, insert 'X' between identical
    letters in a pair, and append 'X' if the final pair is incomplete."""
    text = _clean(plaintext).replace("J", "I")
    if not text:
        raise ValueError("plaintext must contain at least one letter")
    pairs, i = [], 0
    while i < len(text):
        a = text[i]
        b = text[i + 1] if i + 1 < len(text) else FILLER
        if a == b:               # repeated letter -> insert filler, move on by ONE letter
            pairs.append(a + FILLER)
            i += 1
        else:
            pairs.append(a + b)
            i += 2
    # if the last pair is a single letter + filler produced by odd length it is already complete
    return pairs


def _locate(matrix: list, ch: str) -> tuple:
    for r, row in enumerate(matrix):
        if ch in row:
            return r, row.index(ch)
    raise ValueError(f"letter {ch!r} not in matrix")


def _playfair_pair(matrix: list, pair: str, direction: int) -> str:
    """direction = +1 for encryption, -1 for decryption."""
    (r1, c1), (r2, c2) = _locate(matrix, pair[0]), _locate(matrix, pair[1])
    if r1 == r2:                                     # same row    -> shift along the row
        return matrix[r1][(c1 + direction) % 5] + matrix[r2][(c2 + direction) % 5]
    if c1 == c2:                                     # same column -> shift along the column
        return matrix[(r1 + direction) % 5][c1] + matrix[(r2 + direction) % 5][c2]
    return matrix[r1][c2] + matrix[r2][c1]           # rectangle   -> swap columns


def playfair_encrypt(plaintext: str, keyword: str) -> str:
    matrix = playfair_matrix(keyword)
    return "".join(_playfair_pair(matrix, p, +1) for p in playfair_prepare(plaintext))


def playfair_decrypt(ciphertext: str, keyword: str) -> str:
    """Returns the *prepared* plaintext (J->I, filler X kept)."""
    ct = _clean(ciphertext)
    if not ct or len(ct) % 2:
        raise ValueError("Playfair ciphertext must have a non-zero, even number of letters")
    matrix = playfair_matrix(keyword)
    return "".join(_playfair_pair(matrix, ct[i:i + 2], -1) for i in range(0, len(ct), 2))


# ----------------------------------------------------------------------------
# Demonstrations (print step-by-step output)
# ----------------------------------------------------------------------------
def demo_caesar(plaintext: str, shift: int, show=True) -> dict:
    ct = caesar_encrypt(plaintext, shift)
    rec = caesar_decrypt(ct, shift)
    if show:
        print("\n--- Caesar Cipher ---")
        print(f"Plaintext : {plaintext}")
        print(f"Shift key : {shift}")
        print(f"Ciphertext: {ct}")
        print(f"Recovered : {rec}   -> {'OK' if rec == plaintext else 'FAIL'}")
    return {"cipher": ct, "recovered": rec}


def demo_transposition(plaintext: str, keyword: str, show=True) -> dict:
    matrix = transposition_matrix(plaintext, keyword)
    order = column_order(keyword)
    ct = transposition_encrypt(plaintext, keyword)
    rec = transposition_decrypt(ct, keyword)
    if show:
        key = _clean(keyword)
        ranks = [0] * len(key)
        for rank, col in enumerate(order, 1):
            ranks[col] = rank
        print("\n--- Columnar Transposition Cipher ---")
        print(f"Plaintext : {plaintext}")
        print(f"Keyword   : {key}")
        print("Matrix written row-wise (padding '" + PAD_CHAR + "' on last row):")
        print("  Key    : " + " ".join(key))
        print("  Order  : " + " ".join(str(r) for r in ranks))
        print("  " + "-" * (2 * len(key) + 7))
        for row in matrix:
            print("         " + " ".join(row))
        print("Columns are read in order 1,2,3... (alphabetical keyword order).")
        print(f"Ciphertext: {ct}")
        print(f"Recovered : {rec}   (padding included)")
        print(f"Check     : {'OK' if rec == ''.join(''.join(r) for r in matrix) else 'FAIL'}")
    return {"cipher": ct, "recovered": rec,
            "expected": "".join("".join(r) for r in matrix)}


def demo_playfair(plaintext: str, keyword: str, show=True) -> dict:
    matrix = playfair_matrix(keyword)
    pairs = playfair_prepare(plaintext)
    ct = playfair_encrypt(plaintext, keyword)
    rec = playfair_decrypt(ct, keyword)
    prepared = "".join(pairs)
    if show:
        print("\n--- Playfair Cipher (I/J share one cell; J is replaced by I) ---")
        print(f"Plaintext : {plaintext}")
        print(f"Keyword   : {_clean(keyword)}")
        print("5x5 key matrix:")
        for row in matrix:
            print("   " + " ".join(row))
        print("Digraphs  : " + " ".join(pairs) + "   (repeated letters split with 'X'; odd length padded with 'X')")
        print("Cipher pairs: " + " ".join(ct[i:i + 2] for i in range(0, len(ct), 2)))
        print(f"Ciphertext: {ct}")
        print(f"Recovered : {rec}   (prepared plaintext incl. filler X)")
        print(f"Check     : {'OK' if rec == prepared else 'FAIL'}")
    return {"cipher": ct, "recovered": rec, "prepared": prepared, "matrix": matrix}
