"""
Group members : Hafiza Tehreem (2023-BS-AI-026)
                Amna Shehzad   (2023-BS-AI-027)
Instructor    : Mr. Shakeel

Tkinter GUI that lets the instructor select and test each module:
  A - Wireshark Traffic Analysis (filter reference used in the report)
  B - Hashing and Integrity Verification
  C - Classical Ciphers (Caesar, Columnar Transposition, Playfair)
  D - DES Round Function
  E - DES Sub-key Generation
  F - Diffie-Hellman Key Exchange

"""

import tkinter as tk
from tkinter import ttk, filedialog, messagebox, scrolledtext

from modules import hashing, classical, des_demo, dh

APP_TITLE = "TUF Security Toolkit - CS-418 Information Security Project"
MONO = ("Consolas", 10)
LINE = "-" * 78


class OutputBox(scrolledtext.ScrolledText):
    """Read-only output area with helper methods."""

    def __init__(self, master, height=18):
        super().__init__(master, height=height, font=MONO, wrap="none",
                         state="disabled", background="#FBFBFB")
        xscroll = ttk.Scrollbar(master, orient="horizontal", command=self.xview)
        self.configure(xscrollcommand=xscroll.set)
        self._xscroll = xscroll

    def show(self, text: str):
        self.configure(state="normal")
        self.delete("1.0", "end")
        self.insert("end", text)
        self.configure(state="disabled")

    def pack_with_scroll(self):
        self.pack(fill="both", expand=True, padx=8, pady=(4, 0))
        self._xscroll.pack(fill="x", padx=8, pady=(0, 8))


def labeled_entry(parent, label, default="", width=60, row=0):
    """Create a label + entry in a grid row and return the entry."""
    ttk.Label(parent, text=label).grid(row=row, column=0, sticky="w", padx=6, pady=3)
    entry = ttk.Entry(parent, width=width, font=MONO)
    entry.insert(0, default)
    entry.grid(row=row, column=1, sticky="we", padx=6, pady=3)
    return entry


def safe(func):
    """Decorator: show input errors in a message box instead of crashing."""
    def wrapper(self, *args, **kwargs):
        try:
            return func(self, *args, **kwargs)
        except ValueError as exc:
            self.out.show("Error: " + str(exc))
            messagebox.showerror("Invalid input", str(exc))
        except OSError as exc:
            self.out.show("Error: " + str(exc))
            messagebox.showerror("File error", str(exc))
    return wrapper


# ====================================================================== A
class WiresharkTab(ttk.Frame):
    """Module A is carried out in Wireshark itself. This tab lists the
    display filters applied in the report so they can be repeated."""

    FILTERS = [
        ("tcp.port == 80", "Port", "HTTP traffic on TCP port 80"),
        ("tcp.port == 443", "Port", "HTTPS (TLS) traffic on TCP port 443"),
        ("udp.port == 53", "Port", "DNS queries and responses on UDP port 53"),
        ("udp", "Protocol", "All UDP packets (DNS, QUIC, ...)"),
        ("tcp.flags.ack == 1", "TCP flag", "TCP packets with the ACK flag set"),
        ("icmp", "Protocol", "ICMP echo (ping) messages"),
        ("arp", "Protocol", "ARP requests / announcements"),
    ]

    def __init__(self, master):
        super().__init__(master)
        ttk.Label(self, text="Module A - Wireshark Traffic Analysis",
                  font=("Segoe UI", 12, "bold")).pack(anchor="w", padx=8, pady=(8, 2))
        ttk.Label(self, wraplength=780, justify="left", text=(
            "Traffic was captured on the group's own Windows laptop (Wi-Fi interface) "
            "with Wireshark. Open the saved capture in Wireshark, type a filter in the "
            "display-filter bar and press Enter. A green bar means the filter is valid. "
            "Only capture traffic on networks you are authorized to monitor.")
        ).pack(anchor="w", padx=8, pady=(0, 6))
        tree = ttk.Treeview(self, columns=("filter", "type", "shows"),
                            show="headings", height=len(self.FILTERS))
        for col, text, width in (("filter", "Display filter", 170),
                                 ("type", "Filter type", 100),
                                 ("shows", "What it shows", 500)):
            tree.heading(col, text=text)
            tree.column(col, width=width, anchor="w")
        for f in self.FILTERS:
            tree.insert("", "end", values=f)
        tree.pack(fill="x", padx=8, pady=4)
        ttk.Label(self, wraplength=780, justify="left", text=(
            "Packet-list columns: No. (packet number), Time (seconds since capture start), "
            "Source and Destination (IP or MAC address), Protocol, Length (bytes on wire) "
            "and Info (summary such as ports, flags or DNS query).")
        ).pack(anchor="w", padx=8, pady=6)


# ====================================================================== B
class HashingTab(ttk.Frame):
    def __init__(self, master):
        super().__init__(master)
        form = ttk.LabelFrame(self, text="Module B - Hashing and Integrity Verification")
        form.pack(fill="x", padx=8, pady=8)
        form.columnconfigure(1, weight=1)
        self.text = labeled_entry(form, "Message:", "Information Security Lab", row=0)
        self.pos = labeled_entry(form, "Character position to modify (0 = first):",
                                 "0", width=8, row=1)
        self.pos.grid(sticky="w")
        btns = ttk.Frame(form)
        btns.grid(row=2, column=0, columnspan=2, sticky="w", padx=6, pady=6)
        ttk.Button(btns, text="Generate Hashes", command=self.generate).pack(side="left", padx=3)
        ttk.Button(btns, text="Compare with Unchanged Copy",
                   command=self.compare_unchanged).pack(side="left", padx=3)
        ttk.Button(btns, text="Modify One Character and Compare",
                   command=self.compare_modified).pack(side="left", padx=3)
        ttk.Button(btns, text="Compare Two Files...",
                   command=self.compare_files).pack(side="left", padx=3)
        self.out = OutputBox(self)
        self.out.pack_with_scroll()

    @staticmethod
    def _format(title, data, h):
        lines = [title, f"  Input : {data!r}"]
        for alg, value in h.items():
            # SHA-512 (128 hex digits) is shown on two lines of 64 digits
            parts = [value[i:i + 64] for i in range(0, len(value), 64)]
            lines.append(f"  {alg:<8}: {parts[0]}")
            lines += [f"  {'':<8}  {p}" for p in parts[1:]]
        return "\n".join(lines)

    @staticmethod
    def _compare_report(h1, h2):
        result = hashing.compare_hashes(h1, h2)
        lines = ["Comparison:"]
        for alg, status in result.items():
            extra = ""
            if status == "NOT MATCH" and alg != "CRC32":
                bits = len(h1[alg]) * 4
                diff = hashing.bit_difference(h1[alg], h2[alg])
                extra = f"   ({diff} of {bits} bits differ = {diff / bits:.1%})"
            lines.append(f"  {alg:<8}: {status}{extra}")
        return "\n".join(lines)

    @safe
    def generate(self):
        msg = self.text.get()
        h = hashing.hash_text(msg)
        self.out.show(self._format("Hash values of the message", msg, h) +
                      f"\n\nLengths: SHA-512 = {len(h['SHA-512']) * 4} bits, "
                      f"MD5 = {len(h['MD5']) * 4} bits, CRC32 = 32 bits")

    @safe
    def compare_unchanged(self):
        msg = self.text.get()
        copy = str(msg)
        h1, h2 = hashing.hash_text(msg), hashing.hash_text(copy)
        self.out.show("\n\n".join([
            self._format("Original message", msg, h1),
            self._format("Unchanged copy", copy, h2),
            self._compare_report(h1, h2),
            "Result: the content is unchanged, so every algorithm gives the same value."]))

    @safe
    def compare_modified(self):
        msg = self.text.get()
        pos = int(self.pos.get())
        changed = hashing.modify_one_character(msg, pos)
        h1, h2 = hashing.hash_text(msg), hashing.hash_text(changed)
        p = pos % len(msg)
        self.out.show("\n\n".join([
            self._format("Original message", msg, h1),
            self._format(f"Modified message (character {p}: "
                         f"'{msg[p]}' -> '{changed[p]}')", changed, h2),
            self._compare_report(h1, h2),
            "Result: a one-character change produces completely different hash values\n"
            "(avalanche effect), so the modification is detected."]))

    @safe
    def compare_files(self):
        f1 = filedialog.askopenfilename(title="Select the ORIGINAL file")
        if not f1:
            return
        f2 = filedialog.askopenfilename(title="Select the file to VERIFY")
        if not f2:
            return
        h1, h2 = hashing.hash_file(f1), hashing.hash_file(f2)
        self.out.show("\n\n".join([
            self._format("Original file", f1, h1),
            self._format("File to verify", f2, h2),
            self._compare_report(h1, h2)]))


# ====================================================================== C
class ClassicalTab(ttk.Frame):
    def __init__(self, master):
        super().__init__(master)
        form = ttk.LabelFrame(self, text="Module C - Classical Ciphers")
        form.pack(fill="x", padx=8, pady=8)
        form.columnconfigure(1, weight=1)
        ttk.Label(form, text="Cipher:").grid(row=0, column=0, sticky="w", padx=6, pady=3)
        self.cipher = ttk.Combobox(form, state="readonly", width=30,
                                   values=["Caesar Cipher", "Columnar Transposition",
                                           "Playfair Cipher"])
        self.cipher.current(0)
        self.cipher.grid(row=0, column=1, sticky="w", padx=6, pady=3)
        self.cipher.bind("<<ComboboxSelected>>", self._set_default_key)
        self.text = labeled_entry(form, "Text:", "HELLO", row=1)
        self.key = labeled_entry(form, "Key (shift / keyword):", "3", width=30, row=2)
        self.key.grid(sticky="w")
        btns = ttk.Frame(form)
        btns.grid(row=3, column=0, columnspan=2, sticky="w", padx=6, pady=6)
        ttk.Button(btns, text="Encrypt", command=self.encrypt).pack(side="left", padx=3)
        ttk.Button(btns, text="Decrypt", command=self.decrypt).pack(side="left", padx=3)
        ttk.Button(btns, text="Encrypt then Decrypt (Round Trip)",
                   command=self.round_trip).pack(side="left", padx=3)
        self.out = OutputBox(self)
        self.out.pack_with_scroll()

    DEFAULTS = {"Caesar Cipher": ("HELLO", "3"),
                "Columnar Transposition": ("Reem 026", "ZEBRA"),
                "Playfair Cipher": ("Reem 026", "MONARCHY")}

    def _set_default_key(self, _event=None):
        text, key = self.DEFAULTS[self.cipher.get()]
        for entry, value in ((self.text, text), (self.key, key)):
            entry.delete(0, "end")
            entry.insert(0, value)

    # ---- helpers that build the display text
    @staticmethod
    def _matrix_text(matrix, header=None):
        lines = []
        if header:
            lines.append("  " + "  ".join(header))
            lines.append("  " + "  ".join("-" for _ in header))
        for row in matrix:
            lines.append("  " + "  ".join(ch if ch != " " else "_" for ch in row))
        return "\n".join(lines)

    def _caesar(self, text, encrypt):
        shift = int(self.key.get())
        if encrypt:
            result = classical.caesar_encrypt(text, shift)
            return result, (f"Caesar encryption  E(x) = (x + {shift}) mod 26\n"
                            f"Plaintext  : {text}\nShift      : {shift}\n"
                            f"Ciphertext : {result}")
        result = classical.caesar_decrypt(text, shift)
        return result, (f"Caesar decryption  D(x) = (x - {shift}) mod 26\n"
                        f"Ciphertext : {text}\nShift      : {shift}\n"
                        f"Plaintext  : {result}")

    def _columnar(self, text, encrypt):
        key = self.key.get().strip()
        if encrypt:
            result, matrix, order = classical.columnar_encrypt(text, key)
            return result, "\n".join([
                "Columnar Transposition - encryption",
                f"Plaintext : {text!r}   Keyword : {key}",
                "Matrix written row by row under the keyword ('_' = space, X = padding):",
                self._matrix_text(matrix, list(key.upper())),
                "Column reading order (alphabetical order of keyword letters):\n  " +
                ", ".join(f"{key.upper()[c]}(col {c + 1})" for c in order),
                f"Ciphertext : {result!r}"])
        result, padded, matrix, order = classical.columnar_decrypt(text, key)
        return result, "\n".join([
            "Columnar Transposition - decryption",
            f"Ciphertext : {text!r}   Keyword : {key}",
            "Columns refilled in reading order, then read row by row:",
            self._matrix_text(matrix, list(key.upper())),
            f"Text read from matrix : {padded!r}",
            f"Plaintext (padding X removed) : {result!r}"])

    def _playfair(self, text, encrypt):
        key = self.key.get().strip()
        if encrypt:
            result, matrix, pairs, cpairs = classical.playfair_encrypt(text, key)
            return result, "\n".join([
                "Playfair - encryption (I/J share one cell, filler = X)",
                f"Plaintext : {text!r}   Key : {key.upper()}",
                "5x5 key matrix:", self._matrix_text(matrix),
                "Prepared pairs   : " + " ".join(pairs),
                "Encrypted pairs  : " + " ".join(cpairs),
                f"Ciphertext : {result}"])
        result, matrix, cpairs, ppairs = classical.playfair_decrypt(text, key)
        return result, "\n".join([
            "Playfair - decryption",
            f"Ciphertext : {text}   Key : {key.upper()}",
            "5x5 key matrix:", self._matrix_text(matrix),
            "Cipher pairs     : " + " ".join(cpairs),
            "Decrypted pairs  : " + " ".join(ppairs),
            f"Recovered prepared plaintext : {result}  (filler X kept)"])

    def _run(self, text, encrypt):
        handler = {"Caesar Cipher": self._caesar,
                   "Columnar Transposition": self._columnar,
                   "Playfair Cipher": self._playfair}[self.cipher.get()]
        return handler(text, encrypt)

    @safe
    def encrypt(self):
        self.out.show(self._run(self.text.get(), True)[1])

    @safe
    def decrypt(self):
        self.out.show(self._run(self.text.get(), False)[1])

    @safe
    def round_trip(self):
        cipher, enc_text = self._run(self.text.get(), True)
        _, dec_text = self._run(cipher, False)
        self.out.show(enc_text + "\n" + LINE + "\n" + dec_text)


# ====================================================================== D
class DESRoundTab(ttk.Frame):
    def __init__(self, master):
        super().__init__(master)
        form = ttk.LabelFrame(self, text="Module D - DES Round Function  f(R, K)")
        form.pack(fill="x", padx=8, pady=8)
        form.columnconfigure(1, weight=1)
        self.right = labeled_entry(
            form, "32-bit right half R (binary):",
            "1111 0000 1010 1010 1111 0000 1010 1010", row=0)
        k1 = des_demo.generate_subkeys(des_demo.hex_to_bits("133457799BBCDFF1", 64))
        self.key = labeled_entry(
            form, "48-bit round key K (binary):",
            des_demo.group(k1["rounds"][0]["subkey"], 6), row=1)
        ttk.Label(form, text="Default K = K1 of the key 133457799BBCDFF1 (Lab 14).",
                  foreground="#555").grid(row=2, column=1, sticky="w", padx=6)
        ttk.Button(form, text="Run Round Function", command=self.run).grid(
            row=3, column=0, sticky="w", padx=6, pady=6)
        self.out = OutputBox(self, height=22)
        self.out.pack_with_scroll()

    @safe
    def run(self):
        r = des_demo.round_function(self.right.get(), self.key.get())
        g = des_demo.group
        lines = [
            f"Step 0  Input R                ({len(r['input'])} bits): {g(r['input'], 4)}",
            f"Step 1  Expansion E(R)         ({len(r['expanded'])} bits): {g(r['expanded'], 6)}",
            f"        Round key K            ({len(r['key'])} bits): {g(r['key'], 6)}",
            f"Step 2  E(R) XOR K             ({len(r['xored'])} bits): {g(r['xored'], 6)}",
            "Step 3  S-box substitution (row = outer bits b1b6, column = middle bits b2-b5):"]
        for d in r["sbox_details"]:
            lines.append(f"        S{d['box']}: {d['input']} -> row {d['row']}, "
                         f"col {d['col']:>2} -> {d['value']:>2} -> {d['output']}")
        lines += [
            f"        S-box output           ({len(r['sbox_output'])} bits): {g(r['sbox_output'], 4)}",
            f"Step 4  Permutation P          ({len(r['output'])} bits): {g(r['output'], 4)}",
            LINE,
            "Stage lengths: " + " -> ".join(str(n) for n in r["lengths"]) + " bits",
            f"f(R, K) = {g(r['output'], 4)}  (hex {int(r['output'], 2):08X})"]
        self.out.show("\n".join(lines))


# ====================================================================== E
class DESKeyTab(ttk.Frame):
    def __init__(self, master):
        super().__init__(master)
        form = ttk.LabelFrame(self, text="Module E - DES Sub-key Generation")
        form.pack(fill="x", padx=8, pady=8)
        form.columnconfigure(1, weight=1)
        self.key = labeled_entry(form, "64-bit key (16 hex digits):",
                                 "133457799BBCDFF1", width=30, row=0)
        self.key.grid(sticky="w")
        self.rounds = labeled_entry(form, "Number of rounds (1-16):", "16",
                                    width=8, row=1)
        self.rounds.grid(sticky="w")
        ttk.Button(form, text="Generate Sub-keys", command=self.run).grid(
            row=2, column=0, sticky="w", padx=6, pady=6)
        self.out = OutputBox(self, height=24)
        self.out.pack_with_scroll()

    @safe
    def run(self):
        bits = des_demo.hex_to_bits(self.key.get(), 64)
        ks = des_demo.generate_subkeys(bits, int(self.rounds.get()))
        g = des_demo.group
        lines = [
            f"Key (hex)             : {self.key.get().strip().upper()}",
            f"Key (64 bits)         : {g(ks['key64'], 8)}",
            f"After PC-1 (56 bits)  : {g(ks['key56'], 7)}",
            f"C0 (28 bits)          : {g(ks['C0'], 7)}",
            f"D0 (28 bits)          : {g(ks['D0'], 7)}",
            LINE,
            f"{'Rnd':>3}  {'Sh':>3}  {'C (28 bits)':<28}  {'D (28 bits)':<28}  K (48 bits, hex)"]
        for r in ks["rounds"]:
            lines.append(f"{r['round']:>3}  {r['shift']:>3}  {r['C']}  {r['D']}"
                         f"  {int(r['subkey'], 2):012X}")
        lines += ["", "Sub-keys in binary (after PC-2, grouped in 6 bits):"]
        for r in ks["rounds"]:
            lines.append(f"  K{r['round']:<2} = {g(r['subkey'], 6)}")
        lines += [LINE, f"{len(ks['rounds'])} sub-keys generated, each "
                        f"{len(ks['rounds'][0]['subkey'])} bits long."]
        self.out.show("\n".join(lines))


# ====================================================================== F
class DiffieHellmanTab(ttk.Frame):
    def __init__(self, master):
        super().__init__(master)
        form = ttk.LabelFrame(self, text="Module F - Diffie-Hellman Key Exchange")
        form.pack(fill="x", padx=8, pady=8)
        self.p = labeled_entry(form, "Public prime p:", "23", width=20, row=0)
        self.g = labeled_entry(form, "Public primitive root alpha (g):", "5", width=20, row=1)
        self.a = labeled_entry(form, "Private value of A (Alice):", "6", width=20, row=2)
        self.b = labeled_entry(form, "Private value of B (Bob):", "15", width=20, row=3)
        ttk.Button(form, text="Run Key Exchange", command=self.run).grid(
            row=4, column=0, sticky="w", padx=6, pady=6)
        self.out = OutputBox(self, height=20)
        self.out.pack_with_scroll()

    @safe
    def run(self):
        r = dh.run_exchange(int(self.p.get()), int(self.g.get()),
                            int(self.a.get()), int(self.b.get()))
        p, g = r["p"], r["alpha"]
        lines = [
            f"Public parameters : p = {p} (prime), alpha = {g} (primitive root of p)",
            f"Private values    : A keeps a = {r['xa']} secret, B keeps b = {r['xb']} secret",
            LINE,
            f"A computes public value  YA = {g}^{r['xa']} mod {p} = {r['ya']}",
            f"B computes public value  YB = {g}^{r['xb']} mod {p} = {r['yb']}",
            "",
            f"Exchanged over the network:  A -> B : YA = {r['ya']}     B -> A : YB = {r['yb']}",
            "(Only public values are sent. a, b and the shared key are never sent.)",
            "",
            f"A computes shared key  K = YB^a mod p = {r['yb']}^{r['xa']} mod {p} = {r['ka']}",
            f"B computes shared key  K = YA^b mod p = {r['ya']}^{r['xb']} mod {p} = {r['kb']}",
            LINE,
            f"Result: {'MATCH - both participants derived the same shared secret.' if r['match'] else 'NOT MATCH'}",
            "",
            "Note: Diffie-Hellman only agrees on a key; it does not encrypt data by itself.",
            "Without authentication an attacker in the middle could run separate exchanges",
            "with A and B (man-in-the-middle). Real systems authenticate the public values",
            "(e.g. with certificates / digital signatures) and use very large primes."]
        self.out.show("\n".join(lines))


# ====================================================================== App
class App(tk.Tk):
    def __init__(self):
        super().__init__()
        self.title(APP_TITLE)
        self.geometry("1000x700")
        self.minsize(800, 560)
        style = ttk.Style(self)
        for theme in ("vista", "winnative", "clam"):   # native look on Windows
            if theme in style.theme_names():
                style.theme_use(theme)
                break
        header = ttk.Frame(self)
        header.pack(fill="x", padx=8, pady=(8, 0))
        ttk.Label(header, text="Secure University Information Environment - Security Toolkit",
                  font=("Segoe UI", 13, "bold")).pack(anchor="w")
        ttk.Label(header, text="The University of Faisalabad  |  CS-418 Information Security  |  BSAI-7A",
                  foreground="#444").pack(anchor="w")
        ttk.Label(header, text="Hafiza Tehreem (2023-BS-AI-026)  |  Amna Shehzad (2023-BS-AI-027)",
                  foreground="#444").pack(anchor="w")
        self.notebook = ttk.Notebook(self)
        self.notebook.pack(fill="both", expand=True, padx=8, pady=8)
        self.tabs = {}
        for name, cls in (("A. Wireshark", WiresharkTab),
                          ("B. Hashing", HashingTab),
                          ("C. Classical Ciphers", ClassicalTab),
                          ("D. DES Round", DESRoundTab),
                          ("E. DES Sub-keys", DESKeyTab),
                          ("F. Diffie-Hellman", DiffieHellmanTab)):
            tab = cls(self.notebook)
            self.notebook.add(tab, text=f"  {name}  ")
            self.tabs[name[0]] = tab


if __name__ == "__main__":
    App().mainloop()
