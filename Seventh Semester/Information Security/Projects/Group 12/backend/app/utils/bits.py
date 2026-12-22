"""Small helpers for working with bits stored as strings of '0' and '1'.

Strings are slower than integers but keep leading zeroes and make every
intermediate value easy to read, which is what a teaching tool needs.
"""

from collections.abc import Sequence


def permute(bits: str, table: Sequence[int]) -> str:
    """Build a new bit string by picking the 1-based positions listed in ``table``."""
    return "".join(bits[position - 1] for position in table)


def xor_bits(left: str, right: str) -> str:
    """XOR two equally long bit strings."""
    if len(left) != len(right):
        raise ValueError("XOR needs two values of the same length")
    return "".join("1" if a != b else "0" for a, b in zip(left, right))


def rotate_left(bits: str, count: int) -> str:
    """Circular left shift: bits that fall off the left return on the right."""
    count %= len(bits)
    return bits[count:] + bits[:count]


def split_blocks(bits: str, size: int) -> list[str]:
    """Cut a bit string into consecutive blocks of ``size`` bits."""
    return [bits[i : i + size] for i in range(0, len(bits), size)]


def to_hex(bits: str) -> str:
    """Hexadecimal form of a bit string, keeping leading zeroes."""
    return format(int(bits, 2), f"0{(len(bits) + 3) // 4}X")


def bytes_to_bits(data: bytes) -> str:
    """Bits of a byte string, most significant bit first."""
    return "".join(format(byte, "08b") for byte in data)
