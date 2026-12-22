"""Module E - The DES key schedule: one 64-bit key becomes sixteen 48-bit round keys."""

from app.algorithms.des_tables import PARITY_POSITIONS, PC1, PC2, SHIFT_SCHEDULE
from app.utils.bits import permute, rotate_left, split_blocks, to_hex
from app.validation.inputs import parse_bits


def generate_round_keys(key_bits: str) -> list[str]:
    """Return the 16 round keys for a validated 64-bit key."""
    return [str(entry["subkey"]) for entry in _schedule(permute(key_bits, PC1))]


def _schedule(reduced_key: str) -> list[dict[str, object]]:
    """Rotate both halves and apply PC-2 for rounds 1 to 16."""
    left, right = reduced_key[:28], reduced_key[28:]
    rounds: list[dict[str, object]] = []
    total_shift = 0
    for number, shift in enumerate(SHIFT_SCHEDULE, start=1):
        previous_left, previous_right = left, right
        left, right = rotate_left(left, shift), rotate_left(right, shift)
        total_shift += shift
        subkey = permute(left + right, PC2)
        rounds.append(
            {
                "round": number,
                "shift": shift,
                "total_shift": total_shift,
                "previous_left": previous_left,
                "previous_right": previous_right,
                "left": left,
                "right": right,
                "combined": left + right,
                "combined_hex": to_hex(left + right),
                "subkey": subkey,
                "subkey_hex": to_hex(subkey),
                "subkey_length": len(subkey),
            }
        )
    return rounds


def run_key_schedule(key: str) -> dict[str, object]:
    """Validate the key and return PC-1, both halves and all 16 rounds."""
    bits = parse_bits(key, 64, "key", "The key")
    reduced = permute(bits, PC1)
    rounds = _schedule(reduced)
    parity = [
        {"byte": i + 1, "bits": byte, "ones": byte.count("1"), "odd_parity": byte.count("1") % 2 == 1}
        for i, byte in enumerate(split_blocks(bits, 8))
    ]
    distinct = len({entry["subkey"] for entry in rounds})
    return {
        "key": {"bits": bits, "hex": to_hex(bits), "length": 64},
        "parity_positions": PARITY_POSITIONS,
        "parity": parity,
        "reduced": {"bits": reduced, "hex": to_hex(reduced), "length": len(reduced)},
        "c0": reduced[:28],
        "d0": reduced[28:],
        "rounds": rounds,
        "distinct_subkeys": distinct,
        "weak_key_warning": distinct < 16,
        "tables": {"pc1": PC1, "pc2": PC2, "shifts": SHIFT_SCHEDULE},
    }
