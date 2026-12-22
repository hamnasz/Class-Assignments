"""
Automated Verification Suite (Tests T1 - T8) for CS-418 Semester PBL.
Executes every required test case from the PBL specification and prints
a structured Pass/Fail verification table.
"""

import os
import sys
from toolkit.utils import print_banner, get_project_root
from toolkit import (
    module_a_wireshark,
    module_b_hashing,
    module_c_ciphers,
    module_d_des_round,
    module_e_des_keygen,
    module_f_diffie_hellman,
)


def run_verification() -> list[dict]:
    """Execute tests T1 through T8 and return structured results."""
    results = []

    # T1: Wireshark display filters on authorized campus capture
    pcap_path = module_a_wireshark.DEFAULT_PCAP
    http_pkts = module_a_wireshark.run_tshark_filter(pcap_path, "http")
    syn_pkts = module_a_wireshark.run_tshark_filter(pcap_path, "tcp.flags.syn == 1 and tcp.flags.ack == 0")
    resp200_pkts = module_a_wireshark.run_tshark_filter(pcap_path, "http.response.code == 200")
    t1_pass = len(http_pkts) > 0 and len(syn_pkts) > 0 and len(resp200_pkts) > 0
    results.append({
        "id": "T1",
        "module": "Wireshark",
        "test": "Apply valid display filters (http, SYN, HTTP 200)",
        "actual": f"http={len(http_pkts)}, syn={len(syn_pkts)}, http_200={len(resp200_pkts)} packets",
        "status": "PASS" if t1_pass else "FAIL",
    })

    # T2: Hashing & Integrity Verification (unchanged == match, modified == mismatch)
    sample_dir = os.path.join(get_project_root(), "sample_data")
    h1 = module_b_hashing.compute_hashes_file(os.path.join(sample_dir, "tuf_notice_original.txt"))
    h1_again = module_b_hashing.compute_hashes_file(os.path.join(sample_dir, "tuf_notice_original.txt"))
    h2 = module_b_hashing.compute_hashes_file(os.path.join(sample_dir, "tuf_notice_tampered.txt"))
    _, _, pct = module_b_hashing.bit_difference_percentage(h1["sha512"], h2["sha512"])
    t2_pass = (
        h1["sha512"] == h1_again["sha512"]
        and h1["sha512"] != h2["sha512"]
        and h1["md5"] != h2["md5"]
        and h1["crc32"] != h2["crc32"]
    )
    results.append({
        "id": "T2",
        "module": "Hashing",
        "test": "Unchanged -> MATCH; 1-byte modified -> NOT MATCH",
        "actual": f"Unchanged=MATCH; Tampered=NOT MATCH ({pct:.2f}% SHA-512 bits flipped)",
        "status": "PASS" if t2_pass else "FAIL",
    })

    # T3: Caesar Cipher (2 test cases)
    c1_pt, c1_k = "Information Security CS-418", 5
    c2_pt, c2_k = "The University of Faisalabad", 13
    c1_rec = module_c_ciphers.caesar_decrypt(module_c_ciphers.caesar_encrypt(c1_pt, c1_k), c1_k)
    c2_rec = module_c_ciphers.caesar_decrypt(module_c_ciphers.caesar_encrypt(c2_pt, c2_k), c2_k)
    t3_pass = (c1_rec == c1_pt) and (c2_rec == c2_pt)
    results.append({
        "id": "T3",
        "module": "Caesar",
        "test": "Decryption recovers exact plaintext (2 keys)",
        "actual": "Both test cases recovered exact original plaintext",
        "status": "PASS" if t3_pass else "FAIL",
    })

    # T4: Columnar Transposition Cipher (2 test cases)
    t4_cases = [("SECURE CAMPUS NETWORK", "SECURITY"), ("TUF AMIN CAMPUS BSAI", "ZEBRAS")]
    t4_ok = True
    for pt, kw in t4_cases:
        enc = module_c_ciphers.columnar_encrypt(pt, kw)
        dec = module_c_ciphers.columnar_decrypt(enc["ciphertext"], kw)
        t4_ok = t4_ok and (dec["recovered_plaintext"] == pt)
    results.append({
        "id": "T4",
        "module": "Transposition",
        "test": "Decryption recovers exact plaintext (2 keywords)",
        "actual": "Both test cases recovered exact plaintext via matrix",
        "status": "PASS" if t4_ok else "FAIL",
    })

    # T5: Playfair Cipher (2 test cases)
    t5_cases = [("BALLOON SECURITY", "MONARCHY"), ("UNIVERSITY PORTAL", "FAISALABAD")]
    t5_ok = True
    for pt, kw in t5_cases:
        enc = module_c_ciphers.playfair_encrypt(pt, kw)
        dec = module_c_ciphers.playfair_decrypt(enc["ciphertext"], kw)
        t5_ok = t5_ok and (dec["recovered_prepared_text"] == enc["prepared_text"])
    results.append({
        "id": "T5",
        "module": "Playfair",
        "test": "Decryption recovers prepared plaintext (I/J + filler)",
        "actual": "Both 5x5 matrix cases matched prepared digraphs",
        "status": "PASS" if t5_ok else "FAIL",
    })

    # T6: DES Round Function (stage lengths 32 -> 48 -> 48 -> 32 -> 32 + FIPS vector)
    r0 = module_d_des_round.parse_bits_or_hex("F0AAF0AA", 32)
    k1 = module_d_des_round.parse_bits_or_hex("1B02EFFC7072", 48)
    d_res = module_d_des_round.des_round_function(r0, k1)
    p_hex = format(int(d_res["output_p32"], 2), "08X")
    t6_pass = d_res["stage_lengths"] == [32, 48, 48, 32, 32] and p_hex == "234AA9BB"
    results.append({
        "id": "T6",
        "module": "DES Round",
        "test": "Stage lengths 32->48->48->32->32 & FIPS vector",
        "actual": f"Lengths={'->'.join(map(str, d_res['stage_lengths']))}; P=0x{p_hex}",
        "status": "PASS" if t6_pass else "FAIL",
    })

    # T7: DES Sub-key Generation (16 x 48-bit subkeys + known FIPS K1 & K16)
    key64 = module_e_des_keygen.parse_bits_or_hex("133457799BBCDFF1", 64)
    k_res = module_e_des_keygen.generate_des_subkeys(key64)
    k1_hex = k_res["rounds"][0]["subkey_hex"]
    k16_hex = k_res["rounds"][15]["subkey_hex"]
    t7_pass = (
        len(k_res["key56"]) == 56
        and len(k_res["rounds"]) == 16
        and all(len(r["subkey_48"]) == 48 for r in k_res["rounds"])
        and k1_hex == "1B02EFFC7072"
        and k16_hex == "CB3D8B0E17F5"
    )
    results.append({
        "id": "T7",
        "module": "DES Key",
        "test": "PC-1, 28-bit halves, shifts, PC-2 -> 16 x 48-bit keys",
        "actual": f"16 subkeys; K1=0x{k1_hex}, K16=0x{k16_hex}",
        "status": "PASS" if t7_pass else "FAIL",
    })

    # T8: Diffie-Hellman Key Exchange (both parties derive identical shared secret)
    dh1 = module_f_diffie_hellman.diffie_hellman_exchange(23, 5, 6, 15)
    dh2 = module_f_diffie_hellman.diffie_hellman_exchange(353, 3, 97, 233)
    t8_pass = dh1["match"] and dh1["shared_a"] == 2 and dh2["match"] and dh2["shared_a"] == 160
    results.append({
        "id": "T8",
        "module": "Diffie-Hellman",
        "test": "Both participants derive identical shared secret",
        "actual": f"Case1 K={dh1['shared_a']} (MATCH); Case2 K={dh2['shared_a']} (MATCH)",
        "status": "PASS" if t8_pass else "FAIL",
    })

    return results


def main() -> None:
    print_banner(
        "CS-418 PBL AUTOMATED VERIFICATION SUITE (TESTS T1 - T8)",
        "The University of Faisalabad (TUF) — Information Security Toolkit"
    )
    results = run_verification()
    print(f"  {'ID':<4} {'Module':<15} {'Status':<8} Actual Verified Result")
    print("  " + "-" * 74)
    passed = 0
    for r in results:
        if r["status"] == "PASS":
            passed += 1
        print(f"  {r['id']:<4} {r['module']:<15} [{r['status']:<4}]   {r['actual']}")

    print("\n" + "=" * 78)
    print(f"  OVERALL SUMMARY: {passed}/{len(results)} TESTS PASSED")
    print("=" * 78)
    sys.exit(0 if passed == len(results) else 1)


if __name__ == "__main__":
    main()
