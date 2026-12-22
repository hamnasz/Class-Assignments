"""Module C3 - Playfair cipher: letters are encrypted in pairs using a 5x5 key matrix."""

from app.validation.errors import InputError
from app.validation.inputs import require_text

# J is written as I so that 26 letters fit into 25 cells.
MATRIX_ALPHABET = "ABCDEFGHIKLMNOPQRSTUVWXYZ"
FILLER = "X"
ALTERNATE_FILLER = "Q"  # used when the letter itself is X

RULE_TEXT = {
    "row": "Same row: take the letter to the {direction} of each one, wrapping round the edge.",
    "column": "Same column: take the letter {direction} each one, wrapping round the edge.",
    "rectangle": "Rectangle: each letter keeps its row and takes the column of its partner.",
}


def normalize(text: str) -> str:
    """Upper-case, replace J with I and drop everything except A-Z."""
    return "".join(c for c in text.upper() if c.isascii() and c.isalpha()).replace("J", "I")


def build_matrix(keyword: str) -> list[list[str]]:
    """Keyword letters first (no repeats), then the rest of the alphabet."""
    letters = list(dict.fromkeys(normalize(keyword) + MATRIX_ALPHABET))
    return [letters[i : i + 5] for i in range(0, 25, 5)]


def filler_for(letter: str) -> str:
    """The filler to place after ``letter`` (never the same letter)."""
    return ALTERNATE_FILLER if letter == FILLER else FILLER


def make_digraphs(prepared: str) -> list[dict[str, object]]:
    """Split into pairs, separating repeated letters and completing an odd ending."""
    pairs: list[dict[str, object]] = []
    index = 0
    while index < len(prepared):
        first = prepared[index]
        if index + 1 == len(prepared):
            pairs.append({"pair": first + filler_for(first), "filler": "end"})
            index += 1
        elif prepared[index + 1] == first:
            pairs.append({"pair": first + filler_for(first), "filler": "repeat"})
            index += 1
        else:
            pairs.append({"pair": first + prepared[index + 1], "filler": None})
            index += 2
    return pairs


def transform_pair(pair: str, matrix: list[list[str]], direction: int) -> dict[str, object]:
    """Apply one Playfair rule. ``direction`` is +1 to encrypt and -1 to decrypt."""
    positions = {letter: (r, c) for r, row in enumerate(matrix) for c, letter in enumerate(row)}
    (r1, c1), (r2, c2) = positions[pair[0]], positions[pair[1]]
    if r1 == r2:
        rule = "row"
        target = [(r1, (c1 + direction) % 5), (r2, (c2 + direction) % 5)]
        text = RULE_TEXT[rule].format(direction="right" if direction == 1 else "left")
    elif c1 == c2:
        rule = "column"
        target = [((r1 + direction) % 5, c1), ((r2 + direction) % 5, c2)]
        text = RULE_TEXT[rule].format(direction="below" if direction == 1 else "above")
    else:
        rule = "rectangle"
        target = [(r1, c2), (r2, c1)]
        text = RULE_TEXT[rule]
    return {
        "input": pair,
        "output": "".join(matrix[r][c] for r, c in target),
        "rule": rule,
        "explanation": text,
        "from_cells": [[r1, c1], [r2, c2]],
        "to_cells": [list(cell) for cell in target],
    }


def remove_fillers(prepared: str) -> str:
    """Best guess at the original letters: drop X between equal letters and at the end.

    This is a reading aid. It can also remove a genuine X, so the prepared
    plaintext is always shown next to it.
    """
    pairs = [prepared[i : i + 2] for i in range(0, len(prepared), 2)]
    readable = []
    for number, pair in enumerate(pairs):
        is_filler = pair[1] == filler_for(pair[0])
        is_last = number == len(pairs) - 1
        if is_filler and (is_last or pairs[number + 1][0] == pair[0]):
            readable.append(pair[0])
        else:
            readable.append(pair)
    return "".join(readable)


def run_playfair(text: str, keyword: str, mode: str) -> dict[str, object]:
    """Encrypt or decrypt and record the rule used for every pair."""
    require_text(text, "text", "The message", max_length=500)
    key_letters = normalize(keyword or "")
    if not key_letters:
        raise InputError("The keyword needs at least one letter from A to Z.", "keyword")
    if len(keyword) > 50:
        raise InputError("The keyword is too long (the limit is 50 characters).", "keyword")
    normalized = normalize(text)
    if not normalized:
        raise InputError("The message contains no letters from A to Z.", "text")

    matrix = build_matrix(keyword)
    if mode == "encrypt":
        digraphs = make_digraphs(normalized)
        direction = 1
    else:
        if len(normalized) % 2:
            raise InputError(
                f"Playfair ciphertext always has an even number of letters, but this has {len(normalized)}.", "text"
            )
        digraphs = [{"pair": normalized[i : i + 2], "filler": None} for i in range(0, len(normalized), 2)]
        for digraph in digraphs:
            if digraph["pair"][0] == digraph["pair"][1]:
                raise InputError(
                    f"The pair {digraph['pair']} cannot appear in Playfair ciphertext. Check the message.", "text"
                )
        direction = -1

    steps = [{**transform_pair(d["pair"], matrix, direction), "filler": d["filler"]} for d in digraphs]
    prepared = "".join(d["pair"] for d in digraphs)
    output = "".join(step["output"] for step in steps)
    reverse = "".join(
        transform_pair(output[i : i + 2], matrix, -direction)["output"] for i in range(0, len(output), 2)
    )
    return {
        "mode": mode,
        "input": text,
        "keyword": keyword.upper(),
        "keyword_letters": "".join(dict.fromkeys(key_letters)),
        "normalized": normalized,
        "prepared": prepared,
        "matrix": matrix,
        "steps": steps,
        "output": output,
        "readable": remove_fillers(output if mode == "decrypt" else prepared),
        "fillers_added": sum(1 for d in digraphs if d["filler"]),
        "j_replaced": "J" in text.upper(),
        "round_trip": reverse,
        "round_trip_ok": reverse == prepared,
    }
