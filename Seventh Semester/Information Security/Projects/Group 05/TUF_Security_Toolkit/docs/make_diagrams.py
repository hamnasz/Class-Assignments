import os
import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt
from matplotlib.patches import FancyBboxPatch, FancyArrowPatch

OUT = os.path.join(os.path.dirname(os.path.abspath(__file__)), "diagrams")
os.makedirs(OUT, exist_ok=True)
NAVY, BLUE, LIGHT, GREY, ORANGE = "#1f3864", "#2e75b6", "#deeaf6", "#f2f2f2", "#c55a11"


def box(ax, x, y, w, h, text, fc=LIGHT, ec=BLUE, fs=9, bold=False):
    ax.add_patch(FancyBboxPatch((x, y), w, h, boxstyle="round,pad=0.02,rounding_size=0.08", fc=fc, ec=ec, lw=1.4, zorder=3))
    ax.text(x + w / 2, y + h / 2, text, ha="center", va="center", fontsize=fs, zorder=4,
            fontweight="bold" if bold else "normal", color=NAVY)


def arrow(ax, x1, y1, x2, y2, label="", color=NAVY, fs=8, rad=0.0):
    ax.add_patch(FancyArrowPatch((x1, y1), (x2, y2), arrowstyle="-|>", mutation_scale=12, lw=1.3, color=color,
                                 connectionstyle=f"arc3,rad={rad}"))
    if label:
        ax.text((x1 + x2) / 2, (y1 + y2) / 2 + 0.12, label, ha="center", fontsize=fs, color=color)


def canvas(w, h):
    fig, ax = plt.subplots(figsize=(w, h))
    ax.set_xlim(0, w)
    ax.set_ylim(0, h)
    ax.axis("off")
    return fig, ax


def save(fig, name):
    fig.savefig(os.path.join(OUT, name), dpi=200, bbox_inches="tight", facecolor="white")
    plt.close(fig)


# 1 ---- architecture -----------------------------------------------------------------------
fig, ax = canvas(10.5, 5.4)
box(ax, 1.1, 4.5, 3.1, 0.65, "main.py\nMenu-driven terminal interface", NAVY, NAVY, 9.5, True)
ax.texts[-1].set_color("white")
box(ax, 6.3, 4.5, 3.4, 0.65, "webapp.py + web/index.html\nBrowser front-end (localhost)", "#548235", "#548235", 9.5, True)
ax.texts[-1].set_color("white")
mods = [("Module A\npcap_analysis\nWireshark /\ntraffic", 0.1), ("Module B\nhashing_module\nSHA-512, MD5,\nCRC32", 1.8),
        ("Module C\nclassical_ciphers\nCaesar, Columnar,\nPlayfair", 3.5),
        ("Module D\ndes_round\nf-function\n(E, XOR, S, P)", 5.2), ("Module E\ndes_keygen\nPC-1, shifts,\nPC-2", 6.9),
        ("Module F\ndiffie_hellman\nkey agreement\n+ MITM", 8.6)]
for t, x in mods:
    box(ax, x, 2.3, 1.6, 1.4, t, LIGHT, BLUE, 8)
    arrow(ax, 2.65, 4.5, x + 0.8, 3.7)
    arrow(ax, 8.0, 4.5, x + 0.8, 3.7, color="#548235")
box(ax, 5.2, 0.9, 3.3, 0.9, "des_tables.py\nIP, FP, E, P, PC-1, PC-2, S-boxes, shifts", GREY, "#7f7f7f", 8)
arrow(ax, 6.0, 2.3, 6.4, 1.8)
arrow(ax, 7.7, 2.3, 7.3, 1.8)
box(ax, 0.1, 0.9, 3.6, 0.9, "sample_data/\nsample capture (.pcap), test notice file", GREY, "#7f7f7f", 8)
arrow(ax, 0.9, 2.3, 1.2, 1.8)
box(ax, 4.0, 0.05, 2.5, 0.55, "tests/run_tests.py (52 tests)", "#fff2cc", ORANGE, 8)
ax.text(5.25, 5.4, "Figure 1: Modular architecture - terminal menu and web front-end share the same modules", ha="center", fontsize=9, style="italic")
save(fig, "architecture.png")

# 2 ---- DES round function --------------------------------------------------------------------
fig, ax = canvas(9, 3.2)
steps = [("R (input)\n32 bits", 0.1), ("Expansion E\n32 → 48 bits", 1.85), ("XOR with\nround key K\n48 bits", 3.6),
         ("8 S-boxes\n6 → 4 bits each\n48 → 32 bits", 5.35), ("Permutation P\n32 bits\n(f output)", 7.1)]
for t, x in steps:
    box(ax, x, 1.2, 1.6, 1.1, t, LIGHT, BLUE, 8.5)
for i in range(4):
    arrow(ax, steps[i][1] + 1.6, 1.75, steps[i + 1][1], 1.75)
box(ax, 3.6, 0.1, 1.6, 0.6, "K_n (48 bits)\nfrom key schedule", GREY, "#7f7f7f", 8)
arrow(ax, 4.4, 0.7, 4.4, 1.2)
ax.text(4.5, 2.85, "Figure 2: DES round function (f-function) with bit lengths", ha="center", fontsize=9, style="italic")
save(fig, "des_round.png")

# 3 ---- DES key schedule ----------------------------------------------------------------------
fig, ax = canvas(9, 3.6)
box(ax, 0.1, 1.5, 1.4, 1.0, "64-bit key\n(8 parity bits)", LIGHT, BLUE, 8.5)
box(ax, 1.9, 1.5, 1.4, 1.0, "PC-1\n64 → 56 bits", LIGHT, BLUE, 8.5)
box(ax, 3.7, 2.05, 1.3, 0.8, "C0 (28 bits)", LIGHT, BLUE, 8.5)
box(ax, 3.7, 1.15, 1.3, 0.8, "D0 (28 bits)", LIGHT, BLUE, 8.5)
box(ax, 5.35, 1.5, 1.7, 1.0, "Circular left shift\n1,1,2,2,2,2,2,2,\n1,2,2,2,2,2,2,1", LIGHT, BLUE, 7.5)
box(ax, 7.4, 1.5, 1.4, 1.0, "PC-2\n56 → 48 bits\n= K_n", "#e2efd9", "#548235", 8.5)
arrow(ax, 1.5, 2.0, 1.9, 2.0)
arrow(ax, 3.3, 2.1, 3.7, 2.45)
arrow(ax, 3.3, 1.9, 3.7, 1.55)
arrow(ax, 5.0, 2.45, 5.35, 2.15)
arrow(ax, 5.0, 1.55, 5.35, 1.85)
arrow(ax, 7.05, 2.0, 7.4, 2.0)
ax.annotate("", xy=(6.2, 1.5), xytext=(6.2, 0.8), arrowprops=dict(arrowstyle="-|>", color=NAVY))
ax.text(6.2, 0.55, "shifted C, D feed the next round (×16)", ha="center", fontsize=8, color=NAVY)
ax.text(4.5, 3.4, "Figure 3: DES sub-key generation (16 rounds)", ha="center", fontsize=9, style="italic")
save(fig, "des_keygen.png")

# 4 ---- Diffie-Hellman ----------------------------------------------------------------------------
fig, ax = canvas(9, 4.6)
ax.text(1.5, 4.2, "Alice", ha="center", fontsize=11, fontweight="bold", color=NAVY)
ax.text(7.5, 4.2, "Bob", ha="center", fontsize=11, fontweight="bold", color=NAVY)
ax.plot([1.5, 1.5], [0.2, 4.0], color="#7f7f7f", lw=1, zorder=0)
ax.plot([7.5, 7.5], [0.2, 4.0], color="#7f7f7f", lw=1, zorder=0)
box(ax, 0.2, 3.2, 2.6, 0.55, "chooses private a", LIGHT, BLUE, 8.5)
box(ax, 6.2, 3.2, 2.6, 0.55, "chooses private b", LIGHT, BLUE, 8.5)
box(ax, 0.2, 2.4, 2.6, 0.55, "A = α^a mod p", LIGHT, BLUE, 8.5)
box(ax, 6.2, 2.4, 2.6, 0.55, "B = α^b mod p", LIGHT, BLUE, 8.5)
arrow(ax, 2.8, 2.1, 6.2, 1.75, "A  (public)", ORANGE)
arrow(ax, 6.2, 1.45, 2.8, 1.1, "B  (public)", ORANGE)
box(ax, 0.2, 0.2, 2.6, 0.6, "K = B^a mod p", "#e2efd9", "#548235", 8.5)
box(ax, 6.2, 0.2, 2.6, 0.6, "K = A^b mod p", "#e2efd9", "#548235", 8.5)
ax.text(4.5, 0.35, "K_Alice = K_Bob = α^(ab) mod p", ha="center", fontsize=9, color="#548235", fontweight="bold")
ax.text(4.5, 4.5, "Figure 4: Diffie-Hellman key agreement (only A and B cross the network)", ha="center", fontsize=9, style="italic")
save(fig, "diffie_hellman.png")

# 5 ---- MITM ------------------------------------------------------------------------------------------
fig, ax = canvas(9, 3.2)
box(ax, 0.1, 1.2, 1.6, 0.9, "Alice\nprivate a", LIGHT, BLUE, 9)
box(ax, 3.7, 1.2, 1.6, 0.9, "Mallory\nprivate m", "#fbe5d6", ORANGE, 9)
box(ax, 7.3, 1.2, 1.6, 0.9, "Bob\nprivate b", LIGHT, BLUE, 9)
arrow(ax, 1.7, 1.85, 3.7, 1.85, "A", NAVY)
arrow(ax, 3.7, 1.45, 1.7, 1.45, "M = α^m", ORANGE)
arrow(ax, 5.3, 1.85, 7.3, 1.85, "M = α^m", ORANGE)
arrow(ax, 7.3, 1.45, 5.3, 1.45, "B", NAVY)
ax.text(2.7, 0.8, "key K1 shared by\nAlice and Mallory", ha="center", fontsize=8, color=ORANGE)
ax.text(6.3, 0.8, "key K2 shared by\nMallory and Bob", ha="center", fontsize=8, color=ORANGE)
ax.text(4.5, 2.85, "Figure 5: Man-in-the-middle attack on unauthenticated Diffie-Hellman", ha="center", fontsize=9, style="italic")
save(fig, "mitm.png")

# 6 ---- workflow ---------------------------------------------------------------------------------------------
fig, ax = canvas(9, 2.4)
wf = ["Start\napplication", "Select module\nfrom menu", "Enter message,\nfile, key or\nparameters", "Run operation,\ndisplay result", "Repeat with changed\ninput / second test", "Save screenshots\nand observations"]
for i, t in enumerate(wf):
    box(ax, 0.05 + i * 1.5, 0.7, 1.3, 1.0, t, LIGHT, BLUE, 7.5)
    if i:
        arrow(ax, 0.05 + i * 1.5 - 0.2, 1.2, 0.05 + i * 1.5, 1.2)
ax.text(4.5, 2.1, "Figure 6: Proposed workflow", ha="center", fontsize=9, style="italic")
save(fig, "workflow.png")
print("diagrams done")
