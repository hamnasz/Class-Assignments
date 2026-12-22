"""
Module C(3) - Playfair Cipher.

Conventions used in this implementation:
  * 5x5 key square: keyword letters first (duplicates removed), then the rest
    of the alphabet. I and J share one cell (every J is treated as I).
  * Only letters are kept; text is converted to upper case.
  * If both letters of a pair are the same, the filler 'X' is inserted after
    the first letter (for a doubled 'X', the filler 'Q' is used instead).
  * If the prepared text has an odd length, 'X' (or 'Q' after an X) is
    appended.

Rules for each pair:
  * Same row     -> take the letter to the RIGHT (wrap around) [decrypt: LEFT]
  * Same column  -> take the letter BELOW (wrap around)        [decrypt: ABOVE]
  * Rectangle    -> take the letter in the same row but in the other letter's
                    column

Decryption returns the PREPARED plaintext (with fillers and I instead of J).
remove_fillers() gives a best-effort readable version.

WARNING: Playfair is breakable with digram frequency analysis. Learning only.
"""

ALPHABET = "ABCDEFGHIKLMNOPQRSTUVWXYZ"   # 25 letters, no J
FILLER = "X"
ALT_FILLER = "Q"


def _clean(text):
    return "".join("I" if c == "J" else c for c in text.upper() if c.isascii() and c.isalpha())


def build_square(keyword):
    seen = []
    for ch in _clean(keyword) + ALPHABET:
        if ch not in seen:
            seen.append(ch)
    return [seen[i * 5:(i + 1) * 5] for i in range(5)]


def _positions(square):
    return {square[r][c]: (r, c) for r in range(5) for c in range(5)}


def prepare_plaintext(text):
    """Split into digraphs and apply the filler rules. Returns a list of pairs."""
    letters = _clean(text)
    if not letters:
        raise ValueError("Plaintext must contain at least one letter.")
    pairs, i = [], 0
    while i < len(letters):
        a = letters[i]
        b = letters[i + 1] if i + 1 < len(letters) else None
        if b is None:                         # odd length
            pairs.append(a + (ALT_FILLER if a == FILLER else FILLER))
            i += 1
        elif a == b:                          # repeated letter in a pair
            pairs.append(a + (ALT_FILLER if a == FILLER else FILLER))
            i += 1
        else:
            pairs.append(a + b)
            i += 2
    return pairs


def _transform_pair(pair, square, pos, direction):
    (r1, c1), (r2, c2) = pos[pair[0]], pos[pair[1]]
    if r1 == r2:
        rule = "same row"
        out = square[r1][(c1 + direction) % 5] + square[r2][(c2 + direction) % 5]
    elif c1 == c2:
        rule = "same column"
        out = square[(r1 + direction) % 5][c1] + square[(r2 + direction) % 5][c2]
    else:
        rule = "rectangle"
        out = square[r1][c2] + square[r2][c1]
    return out, rule


def encrypt(plaintext, keyword):
    square = build_square(keyword)
    pos = _positions(square)
    pairs = prepare_plaintext(plaintext)
    steps = []
    for p in pairs:
        out, rule = _transform_pair(p, square, pos, +1)
        steps.append((p, rule, out))
    return "".join(s[2] for s in steps), square, steps


def decrypt(ciphertext, keyword):
    square = build_square(keyword)
    pos = _positions(square)
    text = _clean(ciphertext)
    if len(text) % 2 != 0 or not text:
        raise ValueError("Playfair ciphertext must have an even number of letters.")
    steps = []
    for i in range(0, len(text), 2):
        pair = text[i:i + 2]
        if pair[0] == pair[1]:
            raise ValueError(f"Invalid ciphertext pair '{pair}' (identical letters).")
        out, rule = _transform_pair(pair, square, pos, -1)
        steps.append((pair, rule, out))
    return "".join(s[2] for s in steps), square, steps


def remove_fillers(prepared):
    """Best effort: drop X between two equal letters and a trailing X/Q."""
    out = []
    for i, ch in enumerate(prepared):
        if (ch in (FILLER, ALT_FILLER) and 0 < i < len(prepared) - 1
                and prepared[i - 1] == prepared[i + 1] and i % 2 == 1):
            continue
        out.append(ch)
    text = "".join(out)
    if len(prepared) % 2 == 0 and text and text[-1] in (FILLER, ALT_FILLER):
        text = text[:-1]
    return text


def format_square(square):
    return "\n".join("   " + " ".join(row) for row in square)


def run_interactive(ask):
    msg = ask("Plaintext [Hide the gold in the tree stump]: ") or "Hide the gold in the tree stump"
    key = ask("Keyword [PLAYFAIR EXAMPLE]: ").strip() or "PLAYFAIR EXAMPLE"
    if not _clean(key):
        print("[ERROR] Keyword must contain at least one letter.")
        return
    try:
        cipher, square, enc_steps = encrypt(msg, key)
        prepared, _, dec_steps = decrypt(cipher, key)
    except ValueError as err:
        print(f"[ERROR] {err}")
        return
    print(f"\nKeyword: {key.upper()}   (convention: I/J share a cell, filler X, Q after X)")
    print("5x5 key square:")
    print(format_square(square))
    print("Prepared digraphs: " + " ".join(p for p, _, _ in enc_steps))
    print("Encryption steps:")
    for p, rule, out in enc_steps:
        print(f"   {p} -> {out}   ({rule})")
    print(f"Ciphertext           : {cipher}")
    print(f"Decrypted (prepared) : {prepared}")
    print(f"Fillers removed      : {remove_fillers(prepared)}")
    print(f"Round trip           : {'SUCCESS' if prepared == ''.join(p for p, _, _ in enc_steps) else 'FAILED'}")
