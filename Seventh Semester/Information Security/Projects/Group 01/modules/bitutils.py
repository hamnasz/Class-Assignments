"""
bitutils.py - Small helpers for working with binary strings.

DES is easiest to follow when every value is a visible string of '0' and '1'
characters, so the learning modules use strings instead of integers.
"""


def permute(bits, table):
    """Rearrange `bits` according to a 1-based permutation `table`."""
    return "".join(bits[pos - 1] for pos in table)


def xor_bits(a, b):
    """Bitwise XOR of two equal-length binary strings."""
    if len(a) != len(b):
        raise ValueError("XOR inputs must have the same length")
    return "".join("1" if x != y else "0" for x, y in zip(a, b))


def left_shift(bits, n):
    """Circular left shift of a binary string by n positions."""
    n %= len(bits)
    return bits[n:] + bits[:n]


def hex_to_bin(hex_str, bits):
    """Convert a hexadecimal string to a zero-padded binary string."""
    hex_str = hex_str.strip().replace(" ", "")
    if hex_str.lower().startswith("0x"):
        hex_str = hex_str[2:]
    value = int(hex_str, 16)
    if value >= (1 << bits):
        raise ValueError(f"Hex value does not fit in {bits} bits")
    return format(value, f"0{bits}b")


def bin_to_hex(bits):
    """Convert a binary string to an upper-case hex string."""
    width = (len(bits) + 3) // 4
    return format(int(bits, 2), f"0{width}X")


def is_binary(text, length=None):
    """True if text contains only 0/1 (and has the given length, if set)."""
    if not text or any(ch not in "01" for ch in text):
        return False
    return length is None or len(text) == length


def parse_bits(text, length):
    """
    Accept either a binary string of `length` bits or a hex string of
    length/4 digits. Spaces are ignored. Raises ValueError otherwise.
    """
    cleaned = text.strip().replace(" ", "").replace("_", "")
    if is_binary(cleaned, length):
        return cleaned
    if cleaned.lower().startswith("0x"):
        cleaned = cleaned[2:]
    if len(cleaned) == length // 4 and all(c in "0123456789abcdefABCDEF" for c in cleaned):
        return hex_to_bin(cleaned, length)
    raise ValueError(
        f"Expected {length} binary digits or {length // 4} hex digits, got '{text.strip()}'"
    )


def group(bits, size):
    """Insert spaces every `size` bits to make long binary strings readable."""
    return " ".join(bits[i:i + size] for i in range(0, len(bits), size))
