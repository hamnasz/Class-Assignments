"""
Secure University Information Environment - Information Security (CS-418)
The University of Faisalabad

Menu-driven Python toolkit for the semester project:
  A. Wireshark traffic analysis      D. DES round function
  B. Hashing and integrity            E. DES sub-key generation
  C. Classical ciphers                F. Diffie-Hellman key exchange

Run:      python main.py
Demo:     python main.py --demo      (runs every module with sample inputs)
Tests:    python main.py --test      (or: python -m unittest discover -s tests -v)

Educational use only. Classical ciphers, MD5, CRC32 and DES are NOT secure for
real data. Analyse only authorised network traffic.
"""

import os
import sys
import unittest

from modules import (wireshark_analysis, hashing, caesar_cipher, columnar_transposition,
                     playfair_cipher, des_round, des_key_generation, diffie_hellman, demo)

TITLE = "SECURE UNIVERSITY INFORMATION ENVIRONMENT"


class ExitToMenu(Exception):
    """Raised when the user presses Ctrl+C or input ends inside a module."""


def ask(prompt):
    """input() wrapper: never crashes on Ctrl+C / end of input."""
    try:
        return input(prompt)
    except (EOFError, KeyboardInterrupt):
        print()
        raise ExitToMenu()


MENU = [
    ("1", "Module A - Wireshark Traffic Analysis (PCAP + display filters)", wireshark_analysis.run_interactive),
    ("2", "Module B - Hashing & Integrity (SHA-512, MD5, CRC32)", hashing.run_interactive),
    ("3", "Module C - Caesar Cipher", caesar_cipher.run_interactive),
    ("4", "Module C - Columnar Transposition Cipher", columnar_transposition.run_interactive),
    ("5", "Module C - Playfair Cipher", playfair_cipher.run_interactive),
    ("6", "Module D - DES Round Function", des_round.run_interactive),
    ("7", "Module E - DES Sub-key Generation (16 rounds)", des_key_generation.run_interactive),
    ("8", "Module F - Diffie-Hellman Key Exchange", diffie_hellman.run_interactive),
]


def print_menu():
    print("\n" + "=" * 70)
    print(f"  {TITLE}")
    print("  The University of Faisalabad - Information Security (CS-418)")
    print("=" * 70)
    for key, label, _ in MENU:
        print(f"  {key}. {label}")
    print("  9. Run full demonstration (all modules, sample inputs)")
    print("  T. Run automated tests")
    print("  0. Exit")
    print("-" * 70)


def run_tests():
    root = os.path.dirname(os.path.abspath(__file__))
    suite = unittest.defaultTestLoader.discover(os.path.join(root, "tests"), top_level_dir=root)
    result = unittest.TextTestRunner(verbosity=2).run(suite)
    return result.wasSuccessful()


def main():
    handlers = {key: fn for key, _, fn in MENU}
    while True:
        print_menu()
        try:
            choice = ask("Select an option: ").strip().upper()
        except ExitToMenu:
            print("Goodbye.")
            return
        if choice == "0":
            print("Goodbye.")
            return
        try:
            if choice in handlers:
                handlers[choice](ask)
            elif choice == "9":
                demo.run_all()
            elif choice == "T":
                run_tests()
            else:
                print("[ERROR] Invalid option. Please enter a number from the menu.")
                continue
        except ExitToMenu:
            print("[INFO] Returned to main menu.")
        except Exception as err:          # last-resort guard: never crash the demo
            print(f"[ERROR] Unexpected problem: {err}")
        try:
            ask("\nPress Enter to return to the main menu...")
        except ExitToMenu:
            pass


if __name__ == "__main__":
    if "--demo" in sys.argv:
        demo.run_all()
    elif "--test" in sys.argv:
        sys.exit(0 if run_tests() else 1)
    else:
        main()
