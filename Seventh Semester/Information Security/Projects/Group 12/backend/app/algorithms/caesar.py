"""Module C1 - Caesar cipher: every letter moves a fixed distance in the alphabet."""

from app.validation.errors import InputError
from app.validation.inputs import require_text

ALPHABET = "ABCDEFGHIJKLMNOPQRSTUVWXYZ"
MAX_SHIFT = 1000


def shift_character(character: str, shift: int) -> str:
    """Move one ASCII letter by ``shift`` places; leave every other character alone."""
    upper = character.upper()
    if len(upper) != 1 or upper not in ALPHABET:
        return character
    moved = ALPHABET[(ALPHABET.index(upper) + shift) % 26]
    return moved if character.isupper() else moved.lower()


def transform(text: str, shift: int) -> str:
    """Apply the same shift to a whole message."""
    return "".join(shift_character(character, shift) for character in text)


def run_caesar(text: str, shift: int, mode: str) -> dict[str, object]:
    """Encrypt or decrypt, recording one step for each character."""
    require_text(text, "text", "The message")
    if abs(shift) > MAX_SHIFT:
        raise InputError(f"The shift must be between -{MAX_SHIFT} and {MAX_SHIFT}.", "shift")

    # Decryption is the same movement in the opposite direction.
    applied = shift if mode == "encrypt" else -shift
    output = transform(text, applied)
    steps = []
    for index, (before, after) in enumerate(zip(text, output)):
        is_letter = before.upper() in ALPHABET
        steps.append(
            {
                "index": index,
                "input": before,
                "output": after,
                "is_letter": is_letter,
                "from_position": ALPHABET.index(before.upper()) if is_letter else None,
                "to_position": ALPHABET.index(after.upper()) if is_letter else None,
            }
        )
    return {
        "mode": mode,
        "input": text,
        "output": output,
        "shift": shift,
        "applied_shift": applied,
        "effective_shift": applied % 26,
        "steps": steps,
        "round_trip": transform(output, -applied),
        "round_trip_ok": transform(output, -applied) == text,
    }
