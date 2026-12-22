#!/usr/bin/env python3
"""
Test suite for the TUF Information Security Toolkit.
Run:  python3 tests/run_tests.py
Prints a table (Test ID, Module, Input, Expected, Actual, Pass/Fail) and writes
tests/test_results.json. Exit status is 0 only if every test passes.
"""
import json
import os
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

from modules import hashing_module as hm                 # noqa: E402
from modules import classical_ciphers as cc              # noqa: E402
from modules import des_round as dr                      # noqa: E402
from modules import des_keygen as dk                     # noqa: E402
from modules import diffie_hellman as dh                 # noqa: E402
from modules import pcap_analysis as pa                  # noqa: E402

PCAP = os.path.join(ROOT, "sample_data", "tuf_sample_capture.pcap")
RESULTS = []


def record(tid, module, inp, expected, actual, passed):
    RESULTS.append({"id": tid, "module": module, "input": inp, "expected": str(expected),
                    "actual": str(actual), "pass": bool(passed)})


def raises(func, *a):
    try:
        func(*a)
    except ValueError:
        return True
    except Exception:
        return False
    return False


# ---------------------------------------------------------------- T1 Wireshark / pcap
pk = pa.load_capture(PCAP)
syn = [p["no"] for p in pa.apply_filter(pk, "tcp.flags.syn == 1 and tcp.flags.ack == 0")]
record("T1.1", "Wireshark", "filter: tcp", "27 TCP segments", len(pa.apply_filter(pk, "tcp")),
       len(pa.apply_filter(pk, "tcp")) == 27)
record("T1.2", "Wireshark", "filter: udp.port == 53", "4 DNS packets",
       len(pa.apply_filter(pk, "udp.port == 53")), len(pa.apply_filter(pk, "udp.port == 53")) == 4)
record("T1.3", "Wireshark", "filter: ip.addr == 93.184.216.34", "22 packets",
       len(pa.apply_filter(pk, "ip.addr == 93.184.216.34")),
       len(pa.apply_filter(pk, "ip.addr == 93.184.216.34")) == 22)
record("T1.4", "Wireshark", "filter: tcp.flags.syn==1 and tcp.flags.ack==0", "4 SYN packets (17,27,37,39)",
       syn, syn == [17, 27, 37, 39])
record("T1.5", "Wireshark", "filter: http.response.code == 404", "1 packet (No. 32)",
       [p["no"] for p in pa.apply_filter(pk, "http.response.code == 404")],
       [p["no"] for p in pa.apply_filter(pk, "http.response.code == 404")] == [32])
record("T1.6", "Wireshark", "filter: arp or icmp", "8 packets",
       len(pa.apply_filter(pk, "arp or icmp")), len(pa.apply_filter(pk, "arp or icmp")) == 8)
record("T1.7", "Wireshark", "filter: not (tcp or udp)", "8 packets",
       len(pa.apply_filter(pk, "not (tcp or udp)")), len(pa.apply_filter(pk, "not (tcp or udp)")) == 8)
record("T1.8", "Wireshark", "filter: ftp (protocol not in capture)", "0 packets",
       len(pa.apply_filter(pk, "ftp")), len(pa.apply_filter(pk, "ftp")) == 0)
record("T1.9", "Wireshark", "invalid filter 'tcp.port =='", "ValueError (no crash)", "error raised",
       raises(pa.apply_filter, pk, "tcp.port =="))
record("T1.10", "Wireshark", "capture protocols present", "ARP, DHCP, DNS, HTTP, ICMP, TCP, TLS",
       sorted(pa.protocol_summary(pk)), sorted(pa.protocol_summary(pk)) == ["ARP", "DHCP", "DNS", "HTTP", "ICMP", "TCP", "TLS"])

# ---------------------------------------------------------------- T2 Hashing
r = hm.run_demo("Exam paper marks: Ali=85, Sara=92", show=False)
record("T2.1", "Hashing", "same text vs unchanged copy", "SHA-512/MD5/CRC32 all MATCH",
       r["orig_vs_copy"], all(v == "MATCH" for v in r["orig_vs_copy"].values()))
record("T2.2", "Hashing", "same text vs 1 char changed", "all NOT MATCH",
       r["orig_vs_modified"], all(v == "NOT MATCH" for v in r["orig_vs_modified"].values()))
record("T2.3", "Hashing", "MD5('abc')", "900150983cd24fb0d6963f7d28e17f72", hm.md5_hex(b"abc"),
       hm.md5_hex(b"abc") == "900150983cd24fb0d6963f7d28e17f72")
exp512 = ("ddaf35a193617abacc417349ae20413112e6fa4e89a97ea20a9eeee64b55d39a2192992a274fc1a836ba3c23a3feebbd"
          "454d4423643ce80e2a9ac94fa54ca49f")
record("T2.4", "Hashing", "SHA-512('abc') (FIPS 180 test vector)", exp512[:16] + "...", hm.sha512_hex(b"abc")[:16] + "...",
       hm.sha512_hex(b"abc") == exp512)
record("T2.5", "Hashing", "CRC32('123456789')", "cbf43926", hm.crc32_hex(b"123456789"),
       hm.crc32_hex(b"123456789") == "cbf43926")
f = hm.run_file_demo(os.path.join(ROOT, "sample_data", "sample_notice.txt"), show=False)
record("T2.6", "Hashing", "sample file, first byte flipped", "all NOT MATCH", f,
       all(v == "NOT MATCH" for v in f.values()))
record("T2.7", "Hashing", "missing file path", "ValueError (no crash)", "error raised",
       raises(hm.run_file_demo, "/no/such/file.txt", False))

# ---------------------------------------------------------------- T3 Caesar
for i, (pt, k) in enumerate([("Attack at dawn", 3), ("TUF Information Security 2026!", 11), ("xyz XYZ", 29)], 1):
    d = cc.demo_caesar(pt, k, show=False)
    record(f"T3.{i}", "Caesar", f"'{pt}', shift {k}", pt, f"{d['cipher']} -> {d['recovered']}", d["recovered"] == pt)
record("T3.4", "Caesar", "'HELLO', shift 3", "KHOOR", cc.caesar_encrypt("HELLO", 3), cc.caesar_encrypt("HELLO", 3) == "KHOOR")

# ---------------------------------------------------------------- T4 Transposition
for i, (pt, k) in enumerate([("WE ARE DISCOVERED FLEE AT ONCE", "ZEBRAS"), ("MEET ME AT THE LIBRARY", "CIPHER"),
                             ("Information security lab", "KEY")], 1):
    d = cc.demo_transposition(pt, k, show=False)
    record(f"T4.{i}", "Transposition", f"'{pt}', key {k}", "recovered = matrix text (with padding)",
           f"{d['cipher']} -> {d['recovered']}", d["recovered"] == d["expected"])
record("T4.4", "Transposition", "'WE ARE DISCOVERED FLEE AT ONCE', ZEBRAS", "EVLNXACDTXESEAXROFOXDEECXWIREE",
       cc.transposition_encrypt("WE ARE DISCOVERED FLEE AT ONCE", "ZEBRAS"),
       cc.transposition_encrypt("WE ARE DISCOVERED FLEE AT ONCE", "ZEBRAS") == "EVLNXACDTXESEAXROFOXDEECXWIREE")
record("T4.5", "Transposition", "keyword without letters ('123')", "ValueError", "error raised", raises(cc.transposition_encrypt, "HELLO", "123"))

# ---------------------------------------------------------------- T5 Playfair
for i, (pt, k, prep) in enumerate([("Hide the gold in the tree stump", "MONARCHY", "HIDETHEGOLDINTHETREXESTUMP"),
                                   ("Balloon exam in Jaipur", "SECURITY", None),
                                   ("Meet me at Java lab", "JAVA", None)], 1):
    d = cc.demo_playfair(pt, k, show=False)
    expect = prep or d["prepared"]
    record(f"T5.{i}", "Playfair", f"'{pt}', key {k}", "recovered = prepared plaintext",
           f"{d['cipher']} -> {d['recovered']}", d["recovered"] == expect)
record("T5.4", "Playfair", "Wikipedia vector: key 'PLAYFAIR EXAMPLE', 'Hide the gold in the tree stump'",
       "BMODZBXDNABEKUDMUIXMMOUVIF", cc.playfair_encrypt("Hide the gold in the tree stump", "PLAYFAIR EXAMPLE"),
       cc.playfair_encrypt("Hide the gold in the tree stump", "PLAYFAIR EXAMPLE") == "BMODZBXDNABEKUDMUIXMMOUVIF")
record("T5.5", "Playfair", "repeated letters 'BALLOON'", "BA LX LO ON", " ".join(cc.playfair_prepare("BALLOON")),
       cc.playfair_prepare("BALLOON") == ["BA", "LX", "LO", "ON"])
record("T5.6", "Playfair", "odd length 'ABC'", "AB CX", " ".join(cc.playfair_prepare("ABC")),
       cc.playfair_prepare("ABC") == ["AB", "CX"])
record("T5.7", "Playfair", "I/J convention: matrix has no J", "J absent, I present",
       "J absent" if all("J" not in r_ for r_ in cc.playfair_matrix("JUMP")) else "J present",
       all("J" not in r_ for r_ in cc.playfair_matrix("JUMP")))

# ---------------------------------------------------------------- T6 DES round
rr = dr.round_function(dr.DEFAULT_R, dr.DEFAULT_K1)
lens = [len(rr["input32"]), len(rr["expanded48"]), len(rr["xor48"]), len(rr["sbox_out32"]), len(rr["output32"])]
record("T6.1", "DES round", "R0, K1 (textbook example)", "32 -> 48 -> 48 -> 32 -> 32", " -> ".join(map(str, lens)), lens == [32, 48, 48, 32, 32])
record("T6.2", "DES round", "f(R0,K1) output", "00100011010010101010100110111011", rr["output32"],
       rr["output32"] == "00100011010010101010100110111011")
rr2 = dr.round_function("00000000111111110000000011111111", "1" * 48)
record("T6.3", "DES round", "second input (R=00FF00FF, K=all ones)", "lengths 32/48/48/32/32",
       [len(rr2[k]) for k in ("input32", "expanded48", "xor48", "sbox_out32", "output32")],
       [len(rr2[k]) for k in ("input32", "expanded48", "xor48", "sbox_out32", "output32")] == [32, 48, 48, 32, 32])
record("T6.4", "DES round", "31-bit input", "ValueError", "error raised", raises(dr.round_function, "1" * 31, "0" * 48))
try:
    from cryptography.hazmat.decrepit.ciphers.algorithms import TripleDES
    from cryptography.hazmat.primitives.ciphers import Cipher, modes
    ok, import_ok = True, True
    for _ in range(50):
        p_, k_ = os.urandom(8).hex(), os.urandom(8).hex()
        e = Cipher(TripleDES(bytes.fromhex(k_) * 3), modes.ECB()).encryptor()
        ref = (e.update(bytes.fromhex(p_)) + e.finalize()).hex().upper()
        ok &= dr.des_encrypt_hex(p_, k_) == ref and dr.des_decrypt_hex(ref, k_) == p_.upper()
    record("T6.5", "DES tables", "50 random block/key pairs vs OpenSSL DES", "identical ciphertext", "identical" if ok else "differs", ok)
except ImportError:
    pass
record("T6.6", "DES tables", "FIPS example: key 133457799BBCDFF1, pt 0123456789ABCDEF", "85E813540F0AB405",
       dr.des_encrypt_hex("0123456789ABCDEF", "133457799BBCDFF1"),
       dr.des_encrypt_hex("0123456789ABCDEF", "133457799BBCDFF1") == "85E813540F0AB405")

# ---------------------------------------------------------------- T7 DES key schedule
kg = dk.generate_subkeys(dk.hex_to_bits("133457799BBCDFF1"))
record("T7.1", "DES key", "key 133457799BBCDFF1", "56-bit PC-1, 28+28 halves, 16 x 48-bit sub-keys",
       f"{len(kg['key56'])}, {len(kg['C0'])}+{len(kg['D0'])}, {len(kg['subkeys'])} x {len(kg['subkeys'][0])}",
       (len(kg["key56"]), len(kg["C0"]), len(kg["D0"]), len(kg["subkeys"]), {len(s) for s in kg["subkeys"]}) == (56, 28, 28, 16, {48}))
record("T7.2", "DES key", "K1", "000110110000001011101111111111000111000001110010", kg["subkeys"][0],
       kg["subkeys"][0] == "000110110000001011101111111111000111000001110010")
record("T7.3", "DES key", "K16", "110010110011110110001011000011100001011111110101", kg["subkeys"][15],
       kg["subkeys"][15] == "110010110011110110001011000011100001011111110101")
record("T7.4", "DES key", "PC-1 output", "11110000110011001010101011110101010101100110011110001111", kg["key56"],
       kg["key56"] == "11110000110011001010101011110101010101100110011110001111")
record("T7.5", "DES key", "shift schedule total", "28 (returns to C0 after round 16)", sum(dk.SHIFTS),
       sum(dk.SHIFTS) == 28 and kg["rounds"][-1]["C"] == kg["C0"] and kg["rounds"][-1]["D"] == kg["D0"])
record("T7.6", "DES key", "key with non-hex characters", "ValueError", "error raised", raises(dk.hex_to_bits, "ZZ34"))
record("T7.7", "DES key", "key with 15 hex digits", "ValueError", "error raised", raises(dk.hex_to_bits, "133457799BBCDFF"))

# ---------------------------------------------------------------- T8 Diffie-Hellman
d1 = dh.run_exchange(23, 5, 6, 15)
record("T8.1", "Diffie-Hellman", "p=23, alpha=5, a=6, b=15", "A=8, B=19, both K=2",
       f"A={d1['A']}, B={d1['B']}, K_A={d1['secret_A']}, K_B={d1['secret_B']}",
       (d1["A"], d1["B"], d1["secret_A"], d1["secret_B"]) == (8, 19, 2, 2) and d1["match"])
d2 = dh.run_exchange(353, 3, 97, 233)
record("T8.2", "Diffie-Hellman", "p=353, alpha=3, a=97, b=233", "shared keys equal",
       f"K_A={d2['secret_A']}, K_B={d2['secret_B']}", d2["match"])
record("T8.3", "Diffie-Hellman", "alpha=4 is not a primitive root of 23", "ValueError", "error raised", raises(dh.run_exchange, 23, 4, 6, 15))
record("T8.4", "Diffie-Hellman", "p=21 not prime", "ValueError", "error raised", raises(dh.run_exchange, 21, 5, 6, 15))
mi = dh.run_mitm(23, 5, 6, 15, 13)
record("T8.5", "Diffie-Hellman", "MITM with m=13", "Alice key != Bob key; Mallory knows both",
       f"Alice={mi['k_alice']}, Bob={mi['k_bob']}", (not mi["alice_bob_match"]) and mi["mallory_knows_both"])
all_ok = all(dh.run_exchange(23, 5, a, b)["match"] for a in range(1, 22) for b in range(1, 22))
record("T8.6", "Diffie-Hellman", "all private pairs 1..21 for p=23", "always match", all_ok, all_ok)


def trunc(s, n):
    s = str(s)
    return s if len(s) <= n else s[:n - 1] + "…"


if __name__ == "__main__":
    print(f"{'ID':<6}{'Module':<15}{'Input':<34}{'Expected':<26}{'Actual':<26}Result")
    print("-" * 112)
    for r_ in RESULTS:
        print(f"{r_["id"]:<6}{trunc(r_["module"], 14):<15}{trunc(r_["input"], 32):<34}"
              f"{trunc(r_["expected"], 24):<26}{trunc(r_["actual"], 24):<26}{'PASS' if r_['pass'] else 'FAIL'}")
    passed = sum(r_["pass"] for r_ in RESULTS)
    print("-" * 112)
    print(f"{passed} of {len(RESULTS)} tests passed")
    with open(os.path.join(ROOT, "tests", "test_results.json"), "w") as fh:
        json.dump(RESULTS, fh, indent=1)
    sys.exit(0 if passed == len(RESULTS) else 1)
