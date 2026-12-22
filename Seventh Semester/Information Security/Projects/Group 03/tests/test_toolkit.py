"""
Automated tests for the TUF Security Toolkit.
Run from the project folder:   python -m unittest discover -s tests -v
"""
import os
import sys
import tempfile
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from modules import hashing, classical, des_demo, dh  # noqa: E402


class TestHashing(unittest.TestCase):
    def test_known_values(self):
        h = hashing.hash_text("abc")
        self.assertTrue(h["SHA-512"].startswith("ddaf35a193617aba"))
        self.assertEqual(h["MD5"], "900150983cd24fb0d6963f7d28e17f72")
        self.assertEqual(h["CRC32"], "352441c2")

    def test_unchanged_copy_matches(self):
        text = "TUF Student Record 2026"
        result = hashing.compare_hashes(hashing.hash_text(text), hashing.hash_text(text))
        self.assertTrue(all(v == "MATCH" for v in result.values()))

    def test_one_character_change(self):
        text = "TUF Student Record 2026"
        changed = hashing.modify_one_character(text, 0)
        self.assertEqual(sum(a != b for a, b in zip(text, changed)), 1)
        result = hashing.compare_hashes(hashing.hash_text(text), hashing.hash_text(changed))
        self.assertTrue(all(v == "NOT MATCH" for v in result.values()))

    def test_file_hash_equals_text_hash(self):
        with tempfile.NamedTemporaryFile("wb", delete=False) as f:
            f.write(b"abc")
        try:
            self.assertEqual(hashing.hash_file(f.name), hashing.hash_text("abc"))
        finally:
            os.remove(f.name)


class TestClassical(unittest.TestCase):
    def test_caesar(self):
        self.assertEqual(classical.caesar_encrypt("HELLO", 3), "KHOOR")
        self.assertEqual(classical.caesar_decrypt("KHOOR", 3), "HELLO")
        msg = "Exam on Monday, Room 12!"
        self.assertEqual(classical.caesar_decrypt(classical.caesar_encrypt(msg, 7), 7), msg)

    def test_columnar_lab_manual_example(self):
        # Lab 7 example: message "Reem 026", keyword "ZEBRA"
        cipher, matrix, order = classical.columnar_encrypt("Reem 026", "ZEBRA")
        self.assertEqual(order, [4, 2, 1, 3, 0])
        self.assertEqual(matrix, [list("Reem "), list("026XX")])
        self.assertEqual(cipher, " Xe6e2mXR0")
        plain, padded, _, _ = classical.columnar_decrypt(cipher, "ZEBRA")
        self.assertEqual(padded, "Reem 026XX")
        self.assertEqual(plain, "Reem 026")

    def test_columnar_round_trip(self):
        msg = "Secure the server"
        cipher, _, _ = classical.columnar_encrypt(msg, "CYBER")
        plain, _, _, _ = classical.columnar_decrypt(cipher, "CYBER")
        self.assertEqual(plain, msg)

    def test_playfair_textbook(self):
        cipher, _, _, _ = classical.playfair_encrypt("instruments", "MONARCHY")
        self.assertEqual(cipher, "GATLMZCLRQXA")
        plain, _, _, _ = classical.playfair_decrypt(cipher, "MONARCHY")
        self.assertEqual(plain, "INSTRUMENTSX")

    def test_playfair_lab_manual_example(self):
        # Lab 10 example: "Reem 026" with key MONARCHY -> MKLC
        cipher, matrix, pairs, _ = classical.playfair_encrypt("Reem 026", "MONARCHY")
        self.assertEqual(matrix[0], list("MONAR"))
        self.assertEqual(pairs, ["RE", "EM"])
        self.assertEqual(cipher, "MKLC")
        self.assertEqual(classical.playfair_decrypt(cipher, "MONARCHY")[0], "REEM")

    def test_playfair_rules(self):
        self.assertEqual(classical.playfair_prepare("balloon"), ["BA", "LX", "LO", "ON"])
        self.assertEqual(classical.playfair_prepare("jump"), ["IU", "MP"])
        self.assertEqual(classical.playfair_prepare("box"), ["BO", "XQ"])


class TestDES(unittest.TestCase):
    # Key used in Lab 14 of the lab manual (also the worked example in
    # J. Orlin Grabbe, "The DES Algorithm Illustrated")
    KEY = des_demo.hex_to_bits("133457799BBCDFF1", 64)
    LAB_MANUAL_SUBKEYS_HEX = [
        "1B02EFFC7072", "79AED9DBC9E5", "55FC8A42CF99", "72ADD6DB351D",
        "7CEC07EB53A8", "63A53E507B2F", "EC84B7F618BC", "F78A3AC13BFB",
        "E0DBEBEDE781", "B1F347BA464F", "215FD3DED386", "7571F59467E9",
        "97C5D1FABA41", "5F43B7F2E73A", "BF918D3D3F0A", "CB3D8B0E17F5",
    ]

    def test_subkeys_match_lab_manual(self):
        ks = des_demo.generate_subkeys(self.KEY)
        got = [format(int(r["subkey"], 2), "012X") for r in ks["rounds"]]
        self.assertEqual(got, self.LAB_MANUAL_SUBKEYS_HEX)

    def test_key_schedule(self):
        ks = des_demo.generate_subkeys(self.KEY)
        self.assertEqual(len(ks["key56"]), 56)
        self.assertEqual(ks["C0"], "1111000011001100101010101111")
        self.assertEqual(ks["D0"], "0101010101100110011110001111")
        self.assertEqual(ks["rounds"][0]["subkey"],
                         "000110110000001011101111111111000111000001110010")
        self.assertEqual(ks["rounds"][15]["subkey"],
                         "110010110011110110001011000011100001011111110101")
        self.assertTrue(all(len(r["subkey"]) == 48 for r in ks["rounds"]))

    def test_round_function(self):
        k1 = des_demo.generate_subkeys(self.KEY)["rounds"][0]["subkey"]
        res = des_demo.round_function("11110000101010101111000010101010", k1)
        self.assertEqual(res["lengths"], [32, 48, 48, 32, 32])
        self.assertEqual(res["expanded"],
                         "011110100001010101010101011110100001010101010101")
        self.assertEqual(res["output"], "00100011010010101010100110111011")

    def test_invalid_input(self):
        with self.assertRaises(ValueError):
            des_demo.round_function("1010", "0" * 48)


class TestDiffieHellman(unittest.TestCase):
    def test_small_example(self):
        r = dh.run_exchange(23, 5, 6, 15)
        self.assertEqual((r["ya"], r["yb"], r["ka"], r["kb"]), (8, 19, 2, 2))
        self.assertTrue(r["match"])

    def test_second_example(self):
        r = dh.run_exchange(353, 3, 97, 233)
        self.assertEqual((r["ya"], r["yb"], r["ka"]), (40, 248, 160))
        self.assertTrue(r["match"])

    def test_invalid_parameters(self):
        with self.assertRaises(ValueError):
            dh.run_exchange(24, 5, 6, 15)      # 24 is not prime
        with self.assertRaises(ValueError):
            dh.run_exchange(23, 2, 6, 15)      # 2 is not a primitive root of 23


if __name__ == "__main__":
    unittest.main()
