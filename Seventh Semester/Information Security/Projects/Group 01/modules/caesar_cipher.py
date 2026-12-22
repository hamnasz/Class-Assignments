"""
Module C(1) - Caesar Cipher.

Encryption: C = (P + k) mod 26     Decryption: P = (C - k) mod 26
Upper/lower case is preserved; digits, spaces and punctuation are unchanged.

WARNING: only 25 useful keys - broken instantly by brute force. Learning only.
"""


def _shift_char(ch, k):
    if "A" <= ch <= "Z":
        return chr((ord(ch) - 65 + k) % 26 + 65)
    if "a" <= ch <= "z":
        return chr((ord(ch) - 97 + k) % 26 + 97)
    return ch


def encrypt(plaintext, shift):
    return "".join(_shift_char(c, shift) for c in plaintext)


def decrypt(ciphertext, shift):
    return "".join(_shift_char(c, -shift) for c in ciphertext)


def steps(plaintext, shift, limit=12):
    """Show the arithmetic for the first `limit` letters."""
    rows = []
    for c in plaintext:
        if c.isalpha() and c.isascii():
            base = 65 if c.isupper() else 97
            p = ord(c) - base
            rows.append(f"   {c} ({p:2d}) + {shift % 26:2d} = {(p + shift) % 26:2d} -> {_shift_char(c, shift)}")
            if len(rows) >= limit:
                rows.append("   ...")
                break
    return "\n".join(rows)


def brute_force(ciphertext):
    """Try all 26 shifts - shows why Caesar is insecure."""
    return [(k, decrypt(ciphertext, k)) for k in range(26)]


def parse_shift(text):
    try:
        value = int(text.strip())
    except ValueError:
        raise ValueError(f"Shift must be a whole number (e.g. 3 or -5), got '{text.strip()}'")
    return value % 26


def run_interactive(ask):
    msg = ask("Plaintext [Meet me at the TUF library]: ") or "Meet me at the TUF library"
    raw = ask("Shift key (integer) [3]: ").strip() or "3"
    try:
        k = parse_shift(raw)
    except ValueError:
        print("[ERROR] The shift must be a whole number, e.g. 3 or -5.")
        return
    c = encrypt(msg, k)
    p = decrypt(c, k)
    print(f"\nKey (shift)        : {k}")
    print("Letter arithmetic (C = (P + k) mod 26):")
    print(steps(msg, k))
    print(f"Ciphertext         : {c}")
    print(f"Recovered plaintext: {p}")
    print(f"Round trip         : {'SUCCESS' if p == msg else 'FAILED'}")
    if (ask("Show brute-force attack on the ciphertext? (y/N): ").strip().lower() == "y"):
        for key, guess in brute_force(c):
            print(f"   shift {key:2d}: {guess}")
