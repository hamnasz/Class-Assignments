"""
demo.py - Non-interactive demonstration of all six modules.

Run with:  python main.py --demo
The output can be saved as evidence:  python main.py --demo > demo_output.txt
"""

import os

from . import (wireshark_analysis as wa, hashing, caesar_cipher as caesar,
               columnar_transposition as columnar, playfair_cipher as playfair,
               des_round, des_key_generation as deskey, diffie_hellman as dh)

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def banner(title):
    print("\n" + "#" * 78)
    print(f"#  {title}")
    print("#" * 78)


def demo_wireshark():
    banner("MODULE A - WIRESHARK TRAFFIC ANALYSIS (synthetic sample capture)")
    packets = wa.load_packets(wa.default_capture_path())
    print(f"Capture: sample_data/tuf_sample_traffic.pcap  ({len(packets)} packets)\n")
    print(wa.format_packet_table(packets))
    print("\nProtocol statistics:")
    for proto, n in wa.protocol_statistics(packets).items():
        print(f"   {proto:<6} {n:3d}")
    wa.run_demo_filters(packets)


def demo_hashing():
    banner("MODULE B - HASHING AND INTEGRITY VERIFICATION")
    original = os.path.join(ROOT, "sample_data", "student_record.txt")
    copy = os.path.join(ROOT, "sample_data", "student_record_copy.txt")
    modified = os.path.join(ROOT, "sample_data", "student_record_modified.txt")
    h_orig, h_copy, h_mod = (hashing.hash_file(original), hashing.hash_file(copy),
                             hashing.hash_file(modified))
    print(hashing.format_hashes("Original file : student_record.txt", h_orig))
    print(hashing.format_hashes("Exact copy    : student_record_copy.txt", h_copy))
    print("Original vs exact copy:")
    print(hashing.format_comparison(h_orig, h_copy))
    print(hashing.format_hashes("\nModified file : student_record_modified.txt (one character changed)", h_mod))
    print("Original vs modified:")
    print(hashing.format_comparison(h_orig, h_mod))
    print("\nText avalanche demonstration:")
    print(hashing.avalanche_report("Grade: A", "Grade: B"))


def demo_caesar():
    banner("MODULE C1 - CAESAR CIPHER")
    for msg, k in (("Meet me at the TUF library", 3), ("Information Security CS-418", 11)):
        c = caesar.encrypt(msg, k)
        print(f"Plaintext : {msg}\nKey       : {k}")
        print(caesar.steps(msg, k, limit=5))
        print(f"Ciphertext: {c}\nDecrypted : {caesar.decrypt(c, k)}\n")


def demo_columnar():
    banner("MODULE C2 - COLUMNAR TRANSPOSITION CIPHER")
    for msg, key in (("WE ARE DISCOVERED FLEE AT ONCE", "ZEBRAS"), ("Exam paper is in room twelve", "SECURE")):
        c, matrix, pad = columnar.encrypt(msg, key)
        p, _ = columnar.decrypt(c, key, pad)
        print(f"Plaintext : {msg}\nKeyword   : {key}  (padding {pad} x X)")
        print(columnar.format_matrix(key, matrix))
        print(f"Ciphertext: {c}\nDecrypted : {p}\n")


def demo_playfair():
    banner("MODULE C3 - PLAYFAIR CIPHER")
    for msg, key in (("Hide the gold in the tree stump", "PLAYFAIR EXAMPLE"), ("Balloon", "MONARCHY")):
        c, square, steps = playfair.encrypt(msg, key)
        p, _, _ = playfair.decrypt(c, key)
        print(f"Plaintext : {msg}\nKeyword   : {key}")
        print(playfair.format_square(square))
        print("Digraphs  : " + " ".join(f"{a}->{b}" for a, _, b in steps))
        print(f"Ciphertext: {c}\nDecrypted (prepared): {p}\nFillers removed    : {playfair.remove_fillers(p)}\n")


def demo_des_round():
    banner("MODULE D - DES ROUND FUNCTION")
    res = des_round.round_function(des_round.DEFAULT_R_HEX, des_round.DEFAULT_K_BIN)
    print(des_round.format_report(res))
    des_round.verify_with_test_vector()


def demo_des_keys():
    banner("MODULE E - DES SUB-KEY GENERATION (all 16 rounds)")
    print(deskey.format_report(deskey.generate_subkeys(deskey.DEFAULT_KEY_HEX)))


def demo_dh():
    banner("MODULE F - DIFFIE-HELLMAN KEY EXCHANGE")
    print(dh.format_report(dh.exchange(23, 5, 6, 15)))
    print()
    print(dh.format_report(dh.exchange(dh.RFC3526_P_2048, dh.RFC3526_G,
                                       dh.random_private(dh.RFC3526_P_2048),
                                       dh.random_private(dh.RFC3526_P_2048))))
    r = dh.simulate_mitm(23, 5, 6, 15, 13)
    print("\nMan-in-the-middle simulation (p=23, alpha=5, a=6, b=15, Mallory m=13):")
    print(f"   Alice key {r['alice_key']} = Mallory-Alice key {r['mallory_alice']}")
    print(f"   Bob key   {r['bob_key']} = Mallory-Bob key   {r['mallory_bob']}")
    print(f"   Alice and Bob share the same key? {'YES' if r['alice_key'] == r['bob_key'] else 'NO'}")


def run_all():
    for fn in (demo_wireshark, demo_hashing, demo_caesar, demo_columnar,
               demo_playfair, demo_des_round, demo_des_keys, demo_dh):
        fn()
    print("\nDemonstration complete.")
