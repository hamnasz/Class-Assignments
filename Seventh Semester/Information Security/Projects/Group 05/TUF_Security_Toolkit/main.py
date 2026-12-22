#!/usr/bin/env python3
"""
TUF Secure University Information Environment - Information Security Toolkit (CS-418)
The University of Faisalabad | BSAI-7A / BSAI-7C

Menu-driven program:  python3 main.py            (interactive)
                      python3 main.py --demo     (runs every module with built-in sample data)
                      python3 main.py --module B (runs one module's demo: A B C D E F)

EDUCATIONAL USE ONLY. Use only your own data, instructor-provided captures, or networks you
are authorised to test. Classical ciphers, DES, MD5 and CRC32 are NOT secure for real data.
"""
import os
import sys

from modules import hashing_module as hm
from modules import classical_ciphers as cc
from modules import des_round as dr
from modules import des_keygen as dk
from modules import diffie_hellman as dh
from modules import pcap_analysis as pa

HERE = os.path.dirname(os.path.abspath(__file__))
SAMPLE_PCAP = os.path.join(HERE, "sample_data", "tuf_sample_capture.pcap")
SAMPLE_FILE = os.path.join(HERE, "sample_data", "sample_notice.txt")

BANNER = """
==============================================================
  The University of Faisalabad (TUF) - Secure Information Toolkit
  CS-418 Information Security
=============================================================="""

MENU = """
 A. Wireshark traffic analysis (pcap viewer + display filters)
 B. Hashing and integrity verification (SHA-512, MD5, CRC32)
 C. Classical ciphers (Caesar, Columnar Transposition, Playfair)
 D. DES round function demonstration
 E. DES sub-key generation demonstration
 F. Diffie-Hellman key exchange
 Q. Quit
"""


# ------------------------------------------------------------------ input helpers
def ask(prompt: str, default: str = "") -> str:
    text = f"{prompt}" + (f" [{default}]" if default else "") + ": "
    try:
        val = input(text).strip()
    except EOFError:
        print()
        return default
    return val or default


def ask_int(prompt: str, default: int) -> int:
    while True:
        raw = ask(prompt, str(default))
        try:
            return int(raw)
        except ValueError:
            print("  Please enter a whole number.")


def safe(func, *args, **kw):
    """Run a demo; show a friendly message instead of a traceback on invalid input."""
    try:
        return func(*args, **kw)
    except ValueError as exc:
        print(f"  Input error: {exc}")
    except Exception as exc:                                    # keep the menu alive
        print(f"  Unexpected problem ({type(exc).__name__}): {exc}")


# ------------------------------------------------------------------ module menus
def menu_traffic():
    path = ask("Capture file (.pcap)", SAMPLE_PCAP)
    pk = safe(pa.load_capture, path)
    if pk is None:
        return
    print(f"Loaded {len(pk)} packets. Protocols: " +
          ", ".join(f"{k}={v}" for k, v in sorted(pa.protocol_summary(pk).items())))
    print("Enter a display filter (e.g. tcp, udp.port == 53, ip.addr == 192.168.10.1,\n"
          "tcp.flags.syn == 1, http.response.code == 404, arp or icmp). 'all' lists everything,\n"
          "'demo' runs the report filters, empty line returns to the menu.")
    while True:
        expr = ask("Filter")
        if not expr:
            return
        if expr.lower() == "demo":
            safe(pa.demo_traffic, path)
        elif expr.lower() == "all":
            pa.print_packets(pk)
        else:
            hits = safe(pa.apply_filter, pk, expr)
            if hits is not None:
                pa.print_packets(hits)
                print(f"-> {len(hits)} packet(s) match")


def menu_hash():
    print("1) Type a message   2) Hash a file")
    ch = ask("Choice", "1")
    if ch == "2":
        path = ask("File path", SAMPLE_FILE)
        safe(hm.run_file_demo, path)
    else:
        msg = ask("Message", "The University of Faisalabad - exam paper v1")
        if not msg:
            print("  Input error: message must not be empty")
            return
        safe(hm.run_demo, msg)
        other = ask("Compare with a second message (blank = skip)")
        if other:
            h1, h2 = hm.sha512_hex(msg.encode()), hm.sha512_hex(other.encode())
            print(f"  SHA-512 comparison of the two messages: {hm.compare_hashes(h1, h2)}")


def menu_ciphers():
    print("1) Caesar   2) Columnar Transposition   3) Playfair")
    ch = ask("Choice", "1")
    if ch == "1":
        text = ask("Plaintext", "Attack at dawn")
        shift = ask_int("Shift (integer)", 3)
        safe(cc.demo_caesar, text, shift)
    elif ch == "2":
        safe(cc.demo_transposition, ask("Plaintext", "WE ARE DISCOVERED FLEE AT ONCE"), ask("Keyword", "ZEBRAS"))
    elif ch == "3":
        safe(cc.demo_playfair, ask("Plaintext", "Hide the gold in the tree stump"), ask("Keyword", "MONARCHY"))
    else:
        print("  Invalid choice.")
    print("  (Decrypt a given ciphertext? choose d, else Enter)")
    if ask("Decrypt option").lower() == "d":
        cipher = ask("Ciphertext")
        try:
            if ch == "1":
                print("  Plaintext:", cc.caesar_decrypt(cipher, ask_int("Shift", 3)))
            elif ch == "2":
                print("  Plaintext:", cc.transposition_decrypt(cipher, ask("Keyword")))
            elif ch == "3":
                print("  Plaintext:", cc.playfair_decrypt(cipher, ask("Keyword")))
        except ValueError as exc:
            print(f"  Input error: {exc}")


def menu_des_round():
    print("Press Enter to use the textbook example (R0 and K1 of the classic worked example).")
    r = ask("32-bit right half R (binary)", dr.DEFAULT_R)
    k = ask("48-bit round key (binary)", dr.DEFAULT_K1)
    safe(dr.demo_round, r, k)


def menu_des_key():
    print("Enter a 64-bit key as 16 hex characters (Enter = textbook example).")
    key = ask("Key (hex)", dk.DEFAULT_KEY_HEX)
    safe(dk.demo_keygen, key)


def menu_dh():
    print("Use small numbers so the arithmetic can be checked by hand (default: p=23, alpha=5).")
    p = ask_int("Prime p", 23)
    g = ask_int("Primitive root alpha", 5)
    a = ask_int("Alice's private value a", 6)
    b = ask_int("Bob's private value b", 15)
    safe(dh.demo_dh, p, g, a, b)


ACTIONS = {"A": menu_traffic, "B": menu_hash, "C": menu_ciphers, "D": menu_des_round,
           "E": menu_des_key, "F": menu_dh}


def run_all_demos(only=None):
    """Non-interactive run with built-in sample data (used for screenshots and testing)."""
    mods = [only.upper()] if only else list("ABCDEF")
    for m in mods:
        if m == "A":
            pa.demo_traffic(SAMPLE_PCAP)
        elif m == "B":
            hm.run_demo("Exam paper marks: Ali=85, Sara=92")
            hm.run_file_demo(SAMPLE_FILE)
        elif m == "C":
            print("\n=== Module C: Classical Ciphers ===")
            cc.demo_caesar("Attack at dawn", 3)
            cc.demo_caesar("TUF Information Security 2026!", 11)
            cc.demo_transposition("WE ARE DISCOVERED FLEE AT ONCE", "ZEBRAS")
            cc.demo_transposition("MEET ME AT THE LIBRARY", "CIPHER")
            cc.demo_playfair("Hide the gold in the tree stump", "MONARCHY")
            cc.demo_playfair("Balloon exam in Jaipur", "SECURITY")
        elif m == "D":
            dr.demo_round()
            dr.demo_round("00000000111111110000000011111111", "101010101010101010101010101010101010101010101010")
        elif m == "E":
            dk.demo_keygen()
        elif m == "F":
            dh.demo_dh(23, 5, 6, 15)
            dh.demo_dh(353, 3, 97, 233, m=151)
        else:
            print(f"Unknown module {m!r}; choose A-F")


def main(argv):
    if "--demo" in argv:
        run_all_demos()
        return 0
    if "--module" in argv:
        i = argv.index("--module")
        run_all_demos(argv[i + 1] if i + 1 < len(argv) else None)
        return 0
    print(BANNER)
    while True:
        print(MENU)
        try:
            choice = input("Select a module: ").strip().upper()
        except EOFError:                       # input stream closed (Ctrl-D / piped input ended)
            print("\nGoodbye.")
            return 0
        if choice in ("Q", "QUIT", "EXIT"):
            print("Goodbye.")
            return 0
        action = ACTIONS.get(choice[:1]) if choice else None
        if action is None:
            print("  Invalid selection - please enter A, B, C, D, E, F or Q.")
            continue
        try:
            action()
        except (KeyboardInterrupt, EOFError):
            print("\n  (cancelled)")


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
