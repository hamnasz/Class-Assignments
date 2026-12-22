"""
run_test_cases.py - executes the documented test cases (TC-xx) and records the
ACTUAL output of the program for the test table in Report 2 / TESTING.md.

Run from the project folder:  python tools/run_test_cases.py
Writes docs/test_case_results.json and docs/TESTING.md
"""

import json
import os
import platform
import subprocess
import sys
from datetime import datetime

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

from modules import (wireshark_analysis as wa, hashing, caesar_cipher as caesar,  # noqa: E402
                     columnar_transposition as columnar, playfair_cipher as playfair,
                     des_round, des_key_generation as deskey, diffie_hellman as dh)
from modules.bitutils import bin_to_hex  # noqa: E402

CASES = []


def case(tid, module, inp, expected):
    def wrap(fn):
        CASES.append((tid, module, inp, expected, fn))
        return fn
    return wrap


def err(fn):
    try:
        fn()
        return "no error raised"
    except Exception as e:          # record the program's own error message
        return f"Error: {e}"


PKTS = wa.load_packets(wa.default_capture_path())
DATA = os.path.join(ROOT, "sample_data")


def count(expr):
    return len(wa.apply_filter(PKTS, expr))


def nums(expr):
    return ", ".join(str(p["no"]) for p in wa.apply_filter(PKTS, expr))


# ---------------- Module A ----------------
case("TC-A1", "Wireshark (Python)", "Load sample_data/tuf_sample_traffic.pcap", "43 packets")(
    lambda: f"{len(PKTS)} packets")
case("TC-A2", "Wireshark (Python)", "Filter: tcp", "27 packets")(lambda: f"{count('tcp')} packets")
case("TC-A3", "Wireshark (Python)", "Filter: ip.addr == 192.168.10.50", "31 packets")(
    lambda: f"{count('ip.addr == 192.168.10.50')} packets")
case("TC-A4", "Wireshark (Python)", "Filter: tcp.port == 80", "25 packets")(
    lambda: f"{count('tcp.port == 80')} packets")
case("TC-A5", "Wireshark (Python)", "Filter: arp || icmp", "8 packets")(lambda: f"{count('arp || icmp')} packets")
case("TC-A6", "Wireshark (Python)", "Filter: !(arp || dns || dhcp)", "31 packets")(
    lambda: f"{count('!(arp || dns || dhcp)')} packets")
case("TC-A7", "Wireshark (Python)", "Filter: http.response.code == 404", "Packet 23")(
    lambda: f"Packet {nums('http.response.code == 404')}")
case("TC-A8", "Wireshark (Python)", "Filter: tcp.flags.syn == 1 && tcp.flags.ack == 0",
     "Packets 15, 31, 35")(lambda: f"Packets {nums('tcp.flags.syn == 1 && tcp.flags.ack == 0')}")
case("TC-A9", "Wireshark (Python)", "Invalid filter: tcp.port ==", "Error message, no crash")(
    lambda: err(lambda: wa.apply_filter(PKTS, "tcp.port ==")))

# ---------------- Module B ----------------
case("TC-B1", "Hashing", 'SHA-512 of "abc" (FIPS 180-4 example)', "ddaf35a1...a54ca49f")(
    lambda: (lambda h: f"{h[:8]}...{h[-8:]}")(hashing.hash_text("abc")["SHA-512"]))
case("TC-B2", "Hashing", 'MD5 of "abc" (RFC 1321)', "900150983cd24fb0d6963f7d28e17f72")(
    lambda: hashing.hash_text("abc")["MD5"])
case("TC-B3", "Hashing", 'CRC32 of "123456789"', "cbf43926")(lambda: hashing.hash_text("123456789")["CRC32"])
case("TC-B4", "Hashing", "student_record.txt vs exact copy", "MATCH (all 3)")(
    lambda: " / ".join(hashing.compare_hashes(hashing.hash_file(os.path.join(DATA, "student_record.txt")),
                                              hashing.hash_file(os.path.join(DATA, "student_record_copy.txt"))).values()))
case("TC-B5", "Hashing", "student_record.txt vs modified (A changed to B)", "NOT MATCH (all 3)")(
    lambda: " / ".join(hashing.compare_hashes(hashing.hash_file(os.path.join(DATA, "student_record.txt")),
                                              hashing.hash_file(os.path.join(DATA, "student_record_modified.txt"))).values()))
case("TC-B6", "Hashing", '"Grade: A" vs "Grade: B" (SHA-512 bits changed)', "About 50% of 512 bits")(
    lambda: "{} of {} bits ({:.1f}%)".format(*hashing.bit_difference(hashing.hash_text("Grade: A")["SHA-512"],
                                                                     hashing.hash_text("Grade: B")["SHA-512"])))
case("TC-B7", "Hashing", "Hash a missing file", "Error message, no crash")(
    lambda: err(lambda: hashing.hash_file("missing_file.txt")))

# ---------------- Module C ----------------
case("TC-C1", "Caesar", "ATTACKATDAWN, k = 3", "DWWDFNDWGDZQ")(lambda: caesar.encrypt("ATTACKATDAWN", 3))
case("TC-C2", "Caesar", '"Meet me at the TUF library", k = 3: encrypt then decrypt',
     "Recovers the original text")(
    lambda: (lambda c: f"{c} -> {caesar.decrypt(c, 3)}")(caesar.encrypt("Meet me at the TUF library", 3)))
case("TC-C3", "Caesar", '"Information Security CS-418", k = 11', "Recovers the original text")(
    lambda: (lambda c: f"{c} -> {caesar.decrypt(c, 11)}")(caesar.encrypt("Information Security CS-418", 11)))
case("TC-C4", "Caesar", 'Shift key "three"', "Error message, no crash")(lambda: err(lambda: caesar.parse_shift("three")))
case("TC-C5", "Columnar", "WE ARE DISCOVERED FLEE AT ONCE, key ZEBRAS", "EVLNXACDTXESEAXROFOXDEECXWIREE")(
    lambda: columnar.encrypt("WE ARE DISCOVERED FLEE AT ONCE", "ZEBRAS")[0])
case("TC-C6", "Columnar", '"Exam paper is in room twelve", key SECURE: encrypt then decrypt',
     "EXAMPAPERISINROOMTWELVE")(
    lambda: (lambda r: f"{r[0]} -> {columnar.decrypt(r[0], 'SECURE', r[2])[0]}")(
        columnar.encrypt("Exam paper is in room twelve", "SECURE")))
case("TC-C7", "Columnar", 'Keyword "K3Y"', "Error message, no crash")(
    lambda: err(lambda: columnar.encrypt("TEXT", "K3Y")))
case("TC-C8", "Playfair", '"Hide the gold in the tree stump", key PLAYFAIR EXAMPLE',
     "BMODZBXDNABEKUDMUIXMMOUVIF")(lambda: playfair.encrypt("Hide the gold in the tree stump", "PLAYFAIR EXAMPLE")[0])
case("TC-C9", "Playfair", '"Balloon", key MONARCHY: encrypt then decrypt', "BALXLOON (filler X), BALLOON after removal")(
    lambda: (lambda c: (lambda p: f"{c} -> {p} -> {playfair.remove_fillers(p)}")(playfair.decrypt(c, "MONARCHY")[0]))(
        playfair.encrypt("Balloon", "MONARCHY")[0]))
case("TC-C10", "Playfair", "Ciphertext with odd length (ABC)", "Error message, no crash")(
    lambda: err(lambda: playfair.decrypt("ABC", "KEY")))

# ---------------- Module D ----------------
K1 = deskey.subkeys_only("133457799BBCDFF1")[0]
case("TC-D1", "DES Round", "R = F0AAF0AA, K = K1 of key 133457799BBCDFF1", "Lengths 32, 48, 48, 32, 32")(
    lambda: "Lengths " + ", ".join(map(str, des_round.stage_lengths(des_round.round_function("F0AAF0AA", K1)))))
case("TC-D2", "DES Round", "Same input: value of f(R, K)", "234AA9BB (Grabbe example)")(
    lambda: bin_to_hex(des_round.round_function("F0AAF0AA", K1)["output"]))
case("TC-D3", "DES Round", "Full 16-round DES: P = 0123456789ABCDEF, K = 133457799BBCDFF1", "85E813540F0AB405")(
    lambda: des_round.des_encrypt_block("0123456789ABCDEF", "133457799BBCDFF1"))
case("TC-D4", "DES Round", "Decrypt 85E813540F0AB405 with the same key", "0123456789ABCDEF")(
    lambda: des_round.des_encrypt_block("85E813540F0AB405", "133457799BBCDFF1", decrypt=True))
case("TC-D5", "DES Round", "Full DES: P = 0, K = 0 (NIST-style vector)", "8CA64DE9C1B123A7")(
    lambda: des_round.des_encrypt_block("0" * 16, "0" * 16))
case("TC-D6", "DES Round", 'R = "101" (wrong length)', "Error message, no crash")(
    lambda: err(lambda: des_round.round_function("101", K1)))

# ---------------- Module E ----------------
KG = deskey.generate_subkeys("133457799BBCDFF1")
case("TC-E1", "DES Key Gen", "Key 133457799BBCDFF1: PC-1 output length and C0/D0", "56 bits; C0 = F0CCAAF, D0 = 556678F")(
    lambda: f"{len(KG['pc1'])} bits; C0 = {bin_to_hex(KG['C0'])}, D0 = {bin_to_hex(KG['D0'])}")
case("TC-E2", "DES Key Gen", "Round key K1", "1B02EFFC7072")(lambda: bin_to_hex(KG["rounds"][0]["K"]))
case("TC-E3", "DES Key Gen", "Round key K16", "CB3D8B0E17F5")(lambda: bin_to_hex(KG["rounds"][15]["K"]))
case("TC-E4", "DES Key Gen", "Number/length of keys; C16 = C0 and D16 = D0", "16 keys x 48 bits; True")(
    lambda: f"{len(KG['rounds'])} keys x {set(len(r['K']) for r in KG['rounds']).pop()} bits; "
            f"{KG['rounds'][15]['C'] == KG['C0'] and KG['rounds'][15]['D'] == KG['D0']}")
case("TC-E5", "DES Key Gen", 'Key "1234" (too short)', "Error message, no crash")(
    lambda: err(lambda: deskey.generate_subkeys("1234")))

# ---------------- Module F ----------------
case("TC-F1", "Diffie-Hellman", "p = 23, alpha = 5, a = 6, b = 15", "A = 8, B = 19, both secrets = 2")(
    lambda: (lambda r: f"A = {r['A']}, B = {r['B']}, secrets = {r['secret_A']} and {r['secret_B']}")(dh.exchange(23, 5, 6, 15)))
case("TC-F2", "Diffie-Hellman", "p = 23, alpha = 5, a = 4, b = 3", "A = 4, B = 10, both secrets = 18")(
    lambda: (lambda r: f"A = {r['A']}, B = {r['B']}, secrets = {r['secret_A']} and {r['secret_B']}")(dh.exchange(23, 5, 4, 3)))
case("TC-F3", "Diffie-Hellman", "RFC 3526 2048-bit group, random a and b", "Secrets match")(
    lambda: (lambda r: "Secrets match" if r["match"] else "Secrets differ")(
        dh.exchange(dh.RFC3526_P_2048, 2, dh.random_private(dh.RFC3526_P_2048), dh.random_private(dh.RFC3526_P_2048))))
case("TC-F4", "Diffie-Hellman", "p = 22 (not prime)", "Error message, no crash")(lambda: err(lambda: dh.exchange(22, 5, 6, 15)))
case("TC-F5", "Diffie-Hellman", "p = 23, alpha = 2 (not a primitive root)", "Error message, no crash")(
    lambda: err(lambda: dh.exchange(23, 2, 6, 15)))
case("TC-F6", "Diffie-Hellman", "MITM simulation, attacker m = 13", "Alice and Bob keys differ")(
    lambda: (lambda r: f"Alice {r['alice_key']}, Bob {r['bob_key']} -> "
                       f"{'differ' if r['alice_key'] != r['bob_key'] else 'same'}")(dh.simulate_mitm(23, 5, 6, 15, 13)))


# ---------------- Main menu ----------------
def _menu():
    proc = subprocess.run([sys.executable, os.path.join(ROOT, "main.py")], input="abc\n\n0\n",
                          capture_output=True, text=True, timeout=30)
    ok = "Invalid option" in proc.stdout
    return f"{'Invalid option message' if ok else 'no message'}; exit code {proc.returncode}"


case("TC-G1", "Main menu", 'Menu choice "abc", then 0', "Invalid option message; exit code 0")(_menu)


def status(expected, actual):
    if expected.startswith("Error message"):
        return "PASS" if actual.startswith("Error:") else "FAIL"
    checks = {
        "TC-B4": lambda a: a == "MATCH / MATCH / MATCH",
        "TC-B5": lambda a: a == "NOT MATCH / NOT MATCH / NOT MATCH",
        "TC-B6": lambda a: 30 <= float(a.split("(")[1].rstrip("%)")) <= 70,
        "TC-C2": lambda a: a.endswith("-> Meet me at the TUF library"),
        "TC-C3": lambda a: a.endswith("-> Information Security CS-418"),
        "TC-C6": lambda a: a.endswith("-> EXAMPAPERISINROOMTWELVE"),
        "TC-C9": lambda a: a.endswith("-> BALXLOON -> BALLOON"),
        "TC-B1": lambda a: a == "ddaf35a1...a54ca49f",
        "TC-D2": lambda a: a == "234AA9BB",
        "TC-F1": lambda a: a == "A = 8, B = 19, secrets = 2 and 2",
        "TC-F2": lambda a: a == "A = 4, B = 10, secrets = 18 and 18",
        "TC-F6": lambda a: a.endswith("differ"),
    }
    return None, checks


def main():
    _, checks = status("", "")
    results = []
    for tid, module, inp, expected, fn in CASES:
        try:
            actual = str(fn())
        except Exception as e:
            actual = f"UNEXPECTED EXCEPTION: {e}"
        if expected.startswith("Error message"):
            st = "PASS" if actual.startswith("Error:") else "FAIL"
        elif tid in checks:
            try:
                st = "PASS" if checks[tid](actual) else "FAIL"
            except Exception:
                st = "FAIL"
        else:
            st = "PASS" if actual == expected or actual.startswith(expected) else "FAIL"
        results.append({"id": tid, "module": module, "input": inp, "expected": expected,
                        "actual": actual, "status": st})
    # Manual Wireshark GUI checks - cannot be executed by a script
    for tid, inp in (("TC-W1", "Open the same .pcap in Wireshark, apply the 5+ filters of Section A"),
                     ("TC-W2", "Live capture on own authorised interface, filter: icmp (own ping)")):
        results.append({"id": tid, "module": "Wireshark (GUI)", "input": inp,
                        "expected": "Same packet counts as TC-A2..TC-A8 / own ping visible",
                        "actual": "To be recorded by the group with screenshots", "status": "PENDING"})
    meta = {"date": datetime.now().strftime("%Y-%m-%d %H:%M"), "python": platform.python_version(),
            "platform": platform.system()}
    os.makedirs(os.path.join(ROOT, "docs"), exist_ok=True)
    with open(os.path.join(ROOT, "docs", "test_case_results.json"), "w") as fh:
        json.dump({"meta": meta, "results": results}, fh, indent=2)
    passed = sum(r["status"] == "PASS" for r in results)
    failed = sum(r["status"] == "FAIL" for r in results)
    pending = sum(r["status"] == "PENDING" for r in results)
    md = ["# Testing Documentation", "",
          f"Generated by `tools/run_test_cases.py` on {meta['date']} (Python {meta['python']}, {meta['platform']}).",
          "Every 'Actual Output' value below was produced by running the program, not typed by hand.", "",
          f"**Summary:** {passed} passed, {failed} failed, {pending} pending (manual Wireshark GUI checks).", "",
          "Automated unit tests: run `python main.py --test` (56 unittest cases; latest log in `docs/test_results.txt`).", "",
          "| Test ID | Module | Input | Expected Output | Actual Output | Status |",
          "|---|---|---|---|---|---|"]
    for r in results:
        md.append("| " + " | ".join(str(r[k]).replace("|", "\\|") for k in
                                       ("id", "module", "input", "expected", "actual", "status")) + " |")
    with open(os.path.join(ROOT, "docs", "TESTING.md"), "w") as fh:
        fh.write("\n".join(md) + "\n")
    for r in results:
        print(f"{r['id']:7s} {r['status']:8s} {r['actual']}")
    print(f"\n{passed} passed, {failed} failed, {pending} pending")
    return failed == 0


if __name__ == "__main__":
    sys.exit(0 if main() else 1)
