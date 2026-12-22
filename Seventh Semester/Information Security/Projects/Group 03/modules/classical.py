"""
Module C - Classical Ciphers
============================
Caesar Cipher, Columnar Transposition Cipher and Playfair Cipher.
Each cipher has an encrypt and a decrypt function. The transposition and
Playfair functions also return their intermediate steps (matrix, pairs)
so the GUI can display them.

Conventions used in this implementation
---------------------------------------
Caesar        : letters are shifted (case is kept); digits, spaces and
                punctuation are left unchanged.
Columnar      : (same convention as Lab 7 of the CS-418 lab manual)
                all characters are kept, including spaces and digits.
                The message is written row by row under the keyword and
                padded with 'X' to fill the last row. Columns are read in
                the alphabetical order of the keyword letters; repeated
                keyword letters are taken left to right. Decryption
                removes trailing 'X' padding (so a message that really
                ends in 'X' loses that X - a known limitation).
Playfair      : (Lab 9/10 convention, plus the Q exception below)
                the key and message are converted to upper case, only
                letters are kept and J is replaced by I (I/J share one
                cell). A repeated letter inside a pair is separated with
                the filler 'X' (or 'Q' if the repeated letter is X).
                An odd-length message is completed with 'X' (or 'Q' if
                the last letter is X). Decryption returns the prepared
                plaintext including the fillers.

These ciphers are for learning only and are not secure.
"""

ALPHABET = "ABCDEFGHIJKLMNOPQRSTUVWXYZ"


# ------------------------------------------------------------------ Caesar
def caesar_encrypt(plaintext: str, shift: int) -> str:
    """Shift each letter forward by `shift` positions (mod 26)."""
    result = []
    for ch in plaintext:
        if ch.isalpha() and ch.isascii():
            base = ord("A") if ch.isupper() else ord("a")
            result.append(chr((ord(ch) - base + shift) % 26 + base))
        else:
            result.append(ch)
    return "".join(result)


def caesar_decrypt(ciphertext: str, shift: int) -> str:
    """Decryption is encryption with the negative shift."""
    return caesar_encrypt(ciphertext, -shift)


# ------------------------------------------------------- Columnar transposition
def _letters_only(text: str) -> str:
    return "".join(ch for ch in text.upper() if ch in ALPHABET)


def column_order(keyword: str) -> list:
    """Return the column indexes in reading order.

    Example: keyword 'ZEBRA' -> letters Z E B R A -> alphabetical order
    A(4) B(2) E(1) R(3) Z(0) -> [4, 2, 1, 3, 0]
    """
    keyword = keyword.upper()
    return sorted(range(len(keyword)), key=lambda i: (keyword[i], i))


def columnar_encrypt(plaintext: str, keyword: str, pad: str = "X"):
    """Encrypt with columnar transposition.

    Returns (ciphertext, matrix, order) where matrix is the list of rows
    written under the keyword and order is the column reading order.
    """
    keyword = keyword.strip()
    if len(keyword) < 2:
        raise ValueError("Keyword must have at least 2 characters.")
    text = plaintext
    if not text:
        raise ValueError("Plaintext must not be empty.")
    cols = len(keyword)
    if len(text) % cols:
        text += pad * (cols - len(text) % cols)
    matrix = [list(text[i:i + cols]) for i in range(0, len(text), cols)]
    order = column_order(keyword)
    ciphertext = "".join("".join(row[c] for row in matrix) for c in order)
    return ciphertext, matrix, order


def columnar_decrypt(ciphertext: str, keyword: str):
    """Decrypt columnar transposition.

    Returns (plaintext, padded_plaintext, matrix, order).
    plaintext has the trailing padding 'X' characters removed.
    """
    keyword = keyword.strip()
    text = ciphertext
    cols = len(keyword)
    if cols < 2 or not text or len(text) % cols:
        raise ValueError("Ciphertext length must be a multiple of the keyword length.")
    rows = len(text) // cols
    order = column_order(keyword)
    matrix = [[""] * cols for _ in range(rows)]
    pos = 0
    for c in order:                 # fill each column in reading order
        for r in range(rows):
            matrix[r][c] = text[pos]
            pos += 1
    padded = "".join("".join(row) for row in matrix)
    return padded.rstrip("X"), padded, matrix, order


# ---------------------------------------------------------------- Playfair
def playfair_matrix(key: str) -> list:
    """Build the 5x5 key matrix (J is merged with I)."""
    seen = []
    for ch in _letters_only(key).replace("J", "I") + ALPHABET.replace("J", ""):
        if ch not in seen:
            seen.append(ch)
    return [seen[i:i + 5] for i in range(0, 25, 5)]


def playfair_prepare(plaintext: str) -> list:
    """Split the message into digraphs (letter pairs).

    - J becomes I
    - a repeated letter in one pair gets the filler X (Q if the letter is X)
    - an odd final letter gets the filler X (Q if that letter is X)
    """
    text = _letters_only(plaintext).replace("J", "I")
    if not text:
        raise ValueError("Plaintext must contain letters.")
    pairs = []
    i = 0
    while i < len(text):
        a = text[i]
        b = text[i + 1] if i + 1 < len(text) else None
        filler = "Q" if a == "X" else "X"
        if b is None:            # odd length
            pairs.append(a + filler)
            i += 1
        elif a == b:             # repeated letter in the pair
            pairs.append(a + filler)
            i += 1
        else:
            pairs.append(a + b)
            i += 2
    return pairs


def _position(matrix, ch):
    for r, row in enumerate(matrix):
        if ch in row:
            return r, row.index(ch)
    raise ValueError(f"Letter {ch} not in matrix")


def _playfair_pair(matrix, pair, direction):
    """Apply the Playfair rules to one pair. direction = +1 encrypt, -1 decrypt."""
    r1, c1 = _position(matrix, pair[0])
    r2, c2 = _position(matrix, pair[1])
    if r1 == r2:                                   # same row -> shift right/left
        return matrix[r1][(c1 + direction) % 5] + matrix[r2][(c2 + direction) % 5]
    if c1 == c2:                                   # same column -> shift down/up
        return matrix[(r1 + direction) % 5][c1] + matrix[(r2 + direction) % 5][c2]
    return matrix[r1][c2] + matrix[r2][c1]         # rectangle -> swap columns


def playfair_encrypt(plaintext: str, key: str):
    """Returns (ciphertext, matrix, plaintext_pairs, cipher_pairs)."""
    matrix = playfair_matrix(key)
    pairs = playfair_prepare(plaintext)
    cipher_pairs = [_playfair_pair(matrix, p, +1) for p in pairs]
    return "".join(cipher_pairs), matrix, pairs, cipher_pairs


def playfair_decrypt(ciphertext: str, key: str):
    """Returns (prepared_plaintext, matrix, cipher_pairs, plain_pairs)."""
    matrix = playfair_matrix(key)
    text = _letters_only(ciphertext).replace("J", "I")
    if len(text) % 2:
        raise ValueError("Playfair ciphertext must have an even number of letters.")
    cipher_pairs = [text[i:i + 2] for i in range(0, len(text), 2)]
    plain_pairs = [_playfair_pair(matrix, p, -1) for p in cipher_pairs]
    return "".join(plain_pairs), matrix, cipher_pairs, plain_pairs
