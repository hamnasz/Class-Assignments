#!/usr/bin/env python3
"""
Renders the REAL output of each module (captured by running the code) into terminal-style PNG
images for the report. Run:  python3 tests/make_screenshots.py
Images are saved in screenshots/.  They are rendered text, not live screen grabs; groups should
replace/add genuine screenshots of their own run (and of the Wireshark GUI) before submission.
"""
import contextlib
import io
import os
import sys

from PIL import Image, ImageDraw, ImageFont

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
OUT = os.path.join(ROOT, "screenshots")
os.makedirs(OUT, exist_ok=True)

import main as app                                    # noqa: E402
from modules import pcap_analysis as pa               # noqa: E402
from modules import classical_ciphers as cc           # noqa: E402
from modules import des_keygen as dk                  # noqa: E402
from modules import diffie_hellman as dh              # noqa: E402
from modules import des_round as dr                   # noqa: E402
from modules import hashing_module as hm              # noqa: E402

FONT = ImageFont.truetype("/usr/share/fonts/truetype/dejavu/DejaVuSansMono.ttf", 15)
BOLD = ImageFont.truetype("/usr/share/fonts/truetype/dejavu/DejaVuSansMono-Bold.ttf", 15)
BG, FG, BAR, GREEN, RED, CYAN = (30, 30, 36), (225, 225, 225), (58, 58, 68), (110, 220, 130), (255, 110, 110), (110, 200, 240)
LH, PAD = 21, 16


def capture(func, *a, **k) -> str:
    buf = io.StringIO()
    with contextlib.redirect_stdout(buf):
        func(*a, **k)
    return buf.getvalue()


def render(name: str, cmd: str, text: str):
    lines = text.rstrip("\n").split("\n")
    cw = FONT.getlength("M")
    width = int(min(max(max(len(l) for l in lines), len(cmd) + 12, 60) * cw + 2 * PAD + 2 * cw, 1700))
    height = PAD * 2 + 34 + LH * (len(lines) + 2)
    im = Image.new("RGB", (width, height), BG)
    d = ImageDraw.Draw(im)
    d.rectangle([0, 0, width, 34], fill=BAR)
    for i, c in enumerate([(255, 95, 86), (255, 189, 46), (39, 201, 63)]):
        d.ellipse([14 + i * 22, 11, 26 + i * 22, 23], fill=c)
    d.text((100, 8), f"Terminal — TUF Security Toolkit", font=FONT, fill=(190, 190, 200))
    y = 34 + PAD
    d.text((PAD, y), "$ " + cmd, font=BOLD, fill=GREEN)
    y += LH
    for l in lines:
        col = FG
        s = l.strip()
        if "NOT MATCH" in l or "FAIL" in l or "Input error" in l or "MISMATCH" in l:
            col = RED
        elif "MATCH" in l or s.endswith("OK") or "PASS" in l or "YES" in l:
            col = GREEN
        elif l.startswith("===") or l.startswith("---") and len(l) < 90 and l.strip("-").strip():
            col = CYAN
        d.text((PAD, y), l[:int((width - 2 * PAD) / cw)], font=FONT, fill=col)
        y += LH
    im.save(os.path.join(OUT, name))
    print("saved", name)


def head(text, n):
    return "\n".join(text.split("\n")[:n])


# ---- menu ------------------------------------------------------------------------------
render("00_main_menu.png", "python3 main.py", app.BANNER.strip("\n") + "\n" + app.MENU + "\nSelect a module: ")

# ---- Module A --------------------------------------------------------------------------
pk = pa.load_capture(app.SAMPLE_PCAP)
t = f"Loaded {len(pk)} packets. Protocols: " + ", ".join(f"{k}={v}" for k, v in sorted(pa.protocol_summary(pk).items()))
t += "\n" + capture(pa.print_packets, pk, 14) + f"... ({len(pk) - 14} more packets)"
render("A0_capture_overview.png", "python3 main.py   # Module A, filter: all", t)
for i, (expr, why) in enumerate(pa.DEMO_FILTERS, 1):
    hits = pa.apply_filter(pk, expr)
    body = f"Filter: {expr}\n" + capture(pa.print_packets, hits, 10) + f"-> {len(hits)} packet(s) match"
    if len(hits) > 10:
        body += "  (first 10 shown)"
    render(f"A{i}_filter_{i}.png", f"python3 main.py   # Module A, filter: {expr}", body)

# ---- Module B --------------------------------------------------------------------------
render("B1_hashing_text.png", "python3 main.py --module B   (text message)",
       capture(hm.run_demo, "Exam paper marks: Ali=85, Sara=92"))
render("B2_hashing_file.png", "python3 main.py --module B   (file test)",
       capture(hm.run_file_demo, app.SAMPLE_FILE))

# ---- Module C --------------------------------------------------------------------------
render("C1_caesar.png", "python3 main.py --module C   (Caesar)",
       capture(cc.demo_caesar, "Attack at dawn", 3) + capture(cc.demo_caesar, "TUF Information Security 2026!", 11))
render("C2_transposition.png", "python3 main.py --module C   (Columnar Transposition)",
       capture(cc.demo_transposition, "WE ARE DISCOVERED FLEE AT ONCE", "ZEBRAS") +
       capture(cc.demo_transposition, "MEET ME AT THE LIBRARY", "CIPHER"))
render("C3_playfair.png", "python3 main.py --module C   (Playfair)",
       capture(cc.demo_playfair, "Hide the gold in the tree stump", "MONARCHY") +
       capture(cc.demo_playfair, "Balloon exam in Jaipur", "SECURITY"))

# ---- Module D --------------------------------------------------------------------------
render("D1_des_round.png", "python3 main.py --module D   (textbook example)", capture(dr.demo_round))

# ---- Module E --------------------------------------------------------------------------
full = capture(dk.demo_keygen)
lines = full.split("\n")
render("E1_des_keygen_start.png", "python3 main.py --module E   (PC-1, halves, rounds 1-4)", "\n".join(lines[:36]))
render("E2_des_keygen_end.png", "python3 main.py --module E   (rounds 15-16)", "\n".join(lines[-14:]))

# ---- Module F --------------------------------------------------------------------------
render("F1_diffie_hellman.png", "python3 main.py --module F   (p=23, alpha=5)", capture(dh.demo_dh, 23, 5, 6, 15))
render("F2_diffie_hellman_big.png", "python3 main.py --module F   (p=353, alpha=3)", capture(dh.demo_dh, 353, 3, 97, 233, m=151))

# ---- tests -------------------------------------------------------------------------------
import subprocess                                      # noqa: E402
res = subprocess.run([sys.executable, os.path.join(ROOT, "tests", "run_tests.py")], capture_output=True, text=True)
tl = res.stdout.rstrip("\n").split("\n")
half = (len(tl) - 3) // 2 + 2
render("T1_test_results_part1.png", "python3 tests/run_tests.py   (1 of 2)", "\n".join(tl[:half]))
render("T2_test_results_part2.png", "python3 tests/run_tests.py   (2 of 2)", "\n".join(tl[:2] + tl[half:]))

# ---- error handling ------------------------------------------------------------------------
msgs = []
for desc, f_, a_ in [("DES key 'ZZ34'", dk.hex_to_bits, ("ZZ34",)),
                     ("DH alpha=4, p=23", dh.run_exchange, (23, 4, 6, 15)),
                     ("Transposition keyword '123'", cc.transposition_encrypt, ("HELLO", "123")),
                     ("DES round 31-bit input", dr.round_function, ("1" * 31, "0" * 48)),
                     ("Missing file", hm.run_file_demo, ("/no/such/file.txt", False)),
                     ("Bad display filter 'tcp.port =='", pa.apply_filter, (pk, "tcp.port =="))]:
    try:
        f_(*a_)
        msgs.append(f"{desc}: accepted (unexpected)")
    except ValueError as exc:
        msgs.append(f"{desc}\n    -> Input error: {exc}")
render("X1_error_handling.png", "python3 main.py   # invalid inputs are rejected without crashing", "\n".join(msgs))
