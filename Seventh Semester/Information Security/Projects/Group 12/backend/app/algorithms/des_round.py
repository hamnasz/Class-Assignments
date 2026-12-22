"""Module D - The DES round function f(R, K).

32 bits -> expansion -> 48 bits -> XOR -> 48 bits -> S-boxes -> 32 bits -> P -> 32 bits
"""

from app.algorithms.des_tables import EXPANSION, P_PERMUTATION, S_BOXES
from app.utils.bits import permute, split_blocks, to_hex, xor_bits
from app.validation.inputs import parse_bits


def expand(right_half: str) -> str:
    """Stage 1: expansion permutation E."""
    return permute(right_half, EXPANSION)


def substitute(block: str, box: int) -> dict[str, object]:
    """Stage 3: look up one 6-bit block in S-box number ``box`` (0 to 7).

    The outer two bits select the row and the middle four bits the column.
    """
    row_bits, column_bits = block[0] + block[5], block[1:5]
    row, column = int(row_bits, 2), int(column_bits, 2)
    value = S_BOXES[box][row][column]
    return {
        "box": box + 1,
        "input": block,
        "row_bits": row_bits,
        "column_bits": column_bits,
        "row": row,
        "column": column,
        "value": value,
        "output": format(value, "04b"),
    }


def round_function(right_half: str, round_key: str) -> str:
    """The complete function on validated bit strings, without a trace."""
    mixed = xor_bits(expand(right_half), round_key)
    substituted = "".join(str(substitute(b, i)["output"]) for i, b in enumerate(split_blocks(mixed, 6)))
    return permute(substituted, P_PERMUTATION)


def run_round_function(right_half: str, round_key: str) -> dict[str, object]:
    """Validate the inputs and return every intermediate value."""
    right = parse_bits(right_half, 32, "right_half", "The right half R")
    key = parse_bits(round_key, 48, "round_key", "The round key K")
    expanded = expand(right)
    mixed = xor_bits(expanded, key)
    boxes = [substitute(block, index) for index, block in enumerate(split_blocks(mixed, 6))]
    substituted = "".join(str(box["output"]) for box in boxes)
    output = permute(substituted, P_PERMUTATION)

    def value(bits: str) -> dict[str, object]:
        return {"bits": bits, "hex": to_hex(bits), "length": len(bits)}

    return {
        "right_half": value(right),
        "round_key": value(key),
        "expanded": value(expanded),
        "xor_result": value(mixed),
        "sboxes": boxes,
        "sbox_output": value(substituted),
        "output": value(output),
        "tables": {"expansion": EXPANSION, "permutation": P_PERMUTATION, "sboxes": S_BOXES},
    }
