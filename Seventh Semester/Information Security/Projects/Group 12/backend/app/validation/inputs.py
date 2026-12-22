"""Reusable input checks shared by the algorithm modules."""

from app.validation.errors import InputError

MAX_TEXT_LENGTH = 2000
MAX_KEYWORD_LENGTH = 30


def require_text(value: str, field: str, label: str, max_length: int = MAX_TEXT_LENGTH) -> str:
    """Return the text unchanged, or explain why it cannot be used."""
    if not value or not value.strip():
        raise InputError(f"{label} is empty. Please type some text first.", field)
    if len(value) > max_length:
        raise InputError(
            f"{label} is too long: {len(value)} characters (the limit is {max_length}).", field
        )
    return value


def require_keyword(value: str, field: str = "keyword") -> str:
    """Return an upper-case A-Z keyword."""
    cleaned = (value or "").strip().upper()
    if not cleaned:
        raise InputError("The keyword is empty. Please enter a word such as CAMPUS.", field)
    if not (cleaned.isascii() and cleaned.isalpha()):
        raise InputError("The keyword may contain only the letters A to Z, without spaces.", field)
    if len(cleaned) > MAX_KEYWORD_LENGTH:
        raise InputError(
            f"The keyword is too long: {len(cleaned)} letters (the limit is {MAX_KEYWORD_LENGTH}).",
            field,
        )
    return cleaned


def parse_bits(value: str, length: int, field: str, label: str) -> str:
    """Accept binary or 0x-prefixed hexadecimal and return exactly ``length`` bits.

    Spaces and underscores are treated as visual separators. Hexadecimal
    without the 0x prefix is accepted when it has exactly length/4 digits.
    """
    compact = "".join((value or "").split()).replace("_", "")
    if not compact:
        raise InputError(f"{label} is empty. It needs exactly {length} bits.", field)

    hex_digits = length // 4
    is_hex = compact.lower().startswith("0x")
    body = compact[2:] if is_hex else compact
    if is_hex or (len(body) == hex_digits and all(c in "0123456789abcdefABCDEF" for c in body)):
        if not body or any(c not in "0123456789abcdefABCDEF" for c in body):
            raise InputError(f"{label} contains a character that is not hexadecimal (0-9, A-F).", field)
        if len(body) != hex_digits:
            raise InputError(
                f"{label} needs exactly {hex_digits} hexadecimal digits ({length} bits), "
                f"but {len(body)} were entered.",
                field,
            )
        return format(int(body, 16), f"0{length}b")

    invalid = sorted({c for c in compact if c not in "01"})
    if invalid:
        shown = " ".join(invalid[:5])
        raise InputError(f"{label} may contain only 0 and 1. Found: {shown}", field)
    if len(compact) != length:
        difference = length - len(compact)
        hint = f"add {difference} more" if difference > 0 else f"remove {-difference}"
        raise InputError(
            f"{label} needs exactly {length} bits, but {len(compact)} were entered ({hint}).", field
        )
    return compact
