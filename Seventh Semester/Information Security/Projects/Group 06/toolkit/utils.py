"""
Shared CLI formatting, input validation, and display utilities
for the TUF Information Security Toolkit (CS-418 PBL).
"""

import os
import re


WIDTH = 78


def print_banner(title: str, subtitle: str = "") -> None:
    """Print a clean, structured section banner."""
    print("\n" + "=" * WIDTH)
    print(f"  {title}")
    if subtitle:
        print(f"  {subtitle}")
    print("=" * WIDTH)


def print_subheading(title: str) -> None:
    """Print a subsection divider."""
    print(f"\n--- {title} " + "-" * max(4, WIDTH - len(title) - 5))


def prompt_non_empty(prompt: str, default: str = "") -> str:
    """Prompt user for a non-empty string, supporting an optional default."""
    while True:
        suffix = f" [default: {default}]" if default else ""
        val = input(f"{prompt}{suffix}: ").strip()
        if not val and default:
            return default
        if val:
            return val
        print("  [!] Input cannot be empty. Please try again.")


def prompt_int(prompt: str, default: int | None = None, min_val: int | None = None, max_val: int | None = None) -> int:
    """Prompt user for a validated integer within optional bounds."""
    while True:
        suffix = f" [default: {default}]" if default is not None else ""
        raw = input(f"{prompt}{suffix}: ").strip()
        if not raw and default is not None:
            return default
        try:
            num = int(raw)
        except ValueError:
            print("  [!] Invalid integer. Please enter a whole number.")
            continue
        if min_val is not None and num < min_val:
            print(f"  [!] Value must be >= {min_val}.")
            continue
        if max_val is not None and num > max_val:
            print(f"  [!] Value must be <= {max_val}.")
            continue
        return num


def parse_bits_or_hex(raw: str, expected_bits: int) -> str:
    """
    Accept either an exact binary string of length `expected_bits` (spaces allowed)
    or a hexadecimal string of length `expected_bits // 4` (optional 0x prefix).
    Returns a clean binary string of length `expected_bits`.
    """
    cleaned = raw.strip().replace(" ", "").replace("_", "")
    if re.fullmatch(r"[01]+", cleaned) and len(cleaned) == expected_bits:
        return cleaned

    hex_str = cleaned[2:] if cleaned.lower().startswith("0x") else cleaned
    expected_hex_len = expected_bits // 4
    if re.fullmatch(r"[0-9a-fA-F]+", hex_str) and len(hex_str) == expected_hex_len:
        return format(int(hex_str, 16), f"0{expected_bits}b")

    raise ValueError(
        f"Expected {expected_bits} binary bits OR {expected_hex_len} hex digits, "
        f"got '{raw}'."
    )


def group_bits(bits: str, group_size: int = 4) -> str:
    """Format a binary string into evenly spaced bit groups for readability."""
    return " ".join(bits[i:i + group_size] for i in range(0, len(bits), group_size))


def get_project_root() -> str:
    """Return the absolute path to the PBL project root directory."""
    return os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
