"""Module C2 - Columnar transposition: letters keep their identity but change position."""

import math

from app.validation.errors import InputError
from app.validation.inputs import require_keyword, require_text

PAD = "X"


def prepare_message(text: str) -> str:
    """Upper-case the message and keep only A-Z and 0-9, the usual classroom convention."""
    return "".join(c for c in text.upper() if c.isascii() and c.isalnum())


def column_order(keyword: str) -> list[int]:
    """Column indexes in reading order: alphabetical, repeated letters left to right."""
    return sorted(range(len(keyword)), key=lambda index: (keyword[index], index))


def column_ranks(keyword: str) -> list[int]:
    """The 1-based number written above each column."""
    ranks = [0] * len(keyword)
    for rank, column in enumerate(column_order(keyword), start=1):
        ranks[column] = rank
    return ranks


def encrypt_text(prepared: str, keyword: str) -> tuple[str, list[list[str]], int]:
    """Return ciphertext, the filled matrix and the number of padding letters."""
    width = len(keyword)
    padding = (-len(prepared)) % width
    padded = prepared + PAD * padding
    matrix = [list(padded[i : i + width]) for i in range(0, len(padded), width)]
    ciphertext = "".join("".join(row[column] for row in matrix) for column in column_order(keyword))
    return ciphertext, matrix, padding


def decrypt_text(ciphertext: str, keyword: str) -> tuple[str, list[list[str]]]:
    """Rebuild the matrix column by column, then read it row by row."""
    width = len(keyword)
    height = math.ceil(len(ciphertext) / width)
    matrix = [[""] * width for _ in range(height)]
    for block, column in enumerate(column_order(keyword)):
        for row in range(height):
            matrix[row][column] = ciphertext[block * height + row]
    return "".join("".join(row) for row in matrix), matrix


def run_columnar(text: str, keyword: str, mode: str, padding: int = 0) -> dict[str, object]:
    """Encrypt or decrypt and return everything the matrix animation needs.

    ``padding`` is only used when decrypting: the number of trailing filler
    letters to remove. It is told to the receiver rather than guessed, because
    a real message may also end in X.
    """
    require_text(text, "text", "The message")
    keyword = require_keyword(keyword)
    if len(keyword) < 2:
        raise InputError("Use a keyword of at least 2 letters; one column would not hide anything.", "keyword")
    prepared = prepare_message(text)
    if not prepared:
        raise InputError("The message contains no letters or digits to place in the matrix.", "text")

    order = column_order(keyword)
    if mode == "encrypt":
        output, matrix, used_padding = encrypt_text(prepared, keyword)
        padded, _ = decrypt_text(output, keyword)
        recovered = padded[: len(padded) - used_padding]
        round_trip_ok = recovered == prepared
        with_padding = output
    else:
        width = len(keyword)
        if len(prepared) % width:
            raise InputError(
                f"This ciphertext has {len(prepared)} characters, which does not fill {width} columns evenly. "
                "Check the ciphertext and the keyword.",
                "text",
            )
        if not 0 <= padding < width:
            raise InputError(f"The number of padding letters must be between 0 and {width - 1}.", "padding")
        with_padding, matrix = decrypt_text(prepared, keyword)
        used_padding = padding
        if padding and with_padding[-padding:] != PAD * padding:
            raise InputError(
                f"The recovered text does not end in {padding} padding letter(s) {PAD}. "
                "Check the padding count, keyword and ciphertext.",
                "padding",
            )
        output = with_padding[: len(with_padding) - padding]
        recovered = encrypt_text(output, keyword)[0]
        round_trip_ok = recovered == prepared

    height = len(matrix)
    source = prepared + PAD * used_padding if mode == "encrypt" else prepared
    return {
        "mode": mode,
        "input": text,
        "prepared": prepared,
        "keyword": keyword,
        "ranks": column_ranks(keyword),
        "order": order,
        "matrix": matrix,
        "rows": height,
        "columns": len(keyword),
        "padding": used_padding,
        "pad_character": PAD,
        "output": output,
        "output_with_padding": with_padding,
        "column_reads": [
            {"rank": rank, "column": column, "letter": keyword[column], "text": "".join(row[column] for row in matrix)}
            for rank, column in enumerate(order, start=1)
        ],
        "source_sequence": source,
        "round_trip": recovered,
        "round_trip_ok": round_trip_ok,
    }
