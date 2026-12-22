"""Tests for Modules D and E - DES round function and sub-key generation."""
import unittest

from modules import des_round, des_key_generation as deskey
from modules.bitutils import hex_to_bin, bin_to_hex

KEY = "133457799BBCDFF1"   # Grabbe, "The DES Algorithm Illustrated"


class TestKeyGeneration(unittest.TestCase):
    def setUp(self):
        self.r = deskey.generate_subkeys(KEY)

    def test_pc1_and_halves(self):
        self.assertEqual(self.r["pc1"], "11110000110011001010101011110101010101100110011110001111")
        self.assertEqual(self.r["C0"], "1111000011001100101010101111")
        self.assertEqual(self.r["D0"], "0101010101100110011110001111")
        self.assertEqual((len(self.r["pc1"]), len(self.r["C0"]), len(self.r["D0"])), (56, 28, 28))

    def test_first_and_last_subkeys(self):
        self.assertEqual(self.r["rounds"][0]["K"], "000110110000001011101111111111000111000001110010")
        self.assertEqual(self.r["rounds"][1]["K"], "011110011010111011011001110110111100100111100101")
        self.assertEqual(self.r["rounds"][15]["K"], "110010110011110110001011000011100001011111110101")

    def test_sixteen_48_bit_keys(self):
        keys = [x["K"] for x in self.r["rounds"]]
        self.assertEqual(len(keys), 16)
        self.assertTrue(all(len(k) == 48 for k in keys))

    def test_shift_schedule_returns_to_start(self):
        self.assertEqual(self.r["rounds"][15]["C"], self.r["C0"])
        self.assertEqual(self.r["rounds"][15]["D"], self.r["D0"])
        self.assertEqual(sum(x["shift"] for x in self.r["rounds"]), 28)

    def test_invalid_keys(self):
        for bad in ("1234", "ZZZZZZZZZZZZZZZZ", "0" * 63):
            with self.assertRaises(ValueError):
                deskey.generate_subkeys(bad)


class TestRoundFunction(unittest.TestCase):
    def setUp(self):
        self.res = des_round.round_function("F0AAF0AA", deskey.subkeys_only(KEY)[0])

    def test_stage_lengths(self):
        self.assertEqual(des_round.stage_lengths(self.res), [32, 48, 48, 32, 32])

    def test_intermediate_values_grabbe_round1(self):
        self.assertEqual(self.res["expanded"], "011110100001010101010101011110100001010101010101")
        self.assertEqual(self.res["xored"], "011000010001011110111010100001100110010100100111")
        self.assertEqual(self.res["sbox_output"], "01011100100000101011010110010111")
        self.assertEqual(self.res["output"], "00100011010010101010100110111011")

    def test_sbox_lookup_rule(self):
        # S1, input 011011 -> row 01, column 1101 -> value 5
        self.assertEqual(des_round.sbox_lookup(0, "011011")[:3], (1, 13, 5))

    def test_invalid_inputs(self):
        with self.assertRaises(ValueError):
            des_round.round_function("101", "0" * 48)
        with self.assertRaises(ValueError):
            des_round.round_function("F0AAF0AA", "XYZ")


class TestFullDesVectors(unittest.TestCase):
    """The round function + key schedule must reproduce standard DES results."""
    VECTORS = [
        ("0123456789ABCDEF", "133457799BBCDFF1", "85E813540F0AB405"),
        ("0000000000000000", "0000000000000000", "8CA64DE9C1B123A7"),
        ("FFFFFFFFFFFFFFFF", "FFFFFFFFFFFFFFFF", "7359B2163E4EDC58"),
        ("1000000000000001", "3000000000000000", "958E6E627A05557B"),
    ]

    def test_encrypt_and_decrypt(self):
        for pt, key, ct in self.VECTORS:
            self.assertEqual(des_round.des_encrypt_block(pt, key), ct)
            self.assertEqual(des_round.des_encrypt_block(ct, key, decrypt=True), pt)

    def test_against_cryptography_library(self):
        """Optional cross-check against an independent DES implementation."""
        try:
            from cryptography.hazmat.primitives.ciphers import Cipher, modes
            try:
                from cryptography.hazmat.decrepit.ciphers.algorithms import TripleDES
            except ImportError:
                from cryptography.hazmat.primitives.ciphers.algorithms import TripleDES
        except ImportError:
            self.skipTest("cryptography package not installed (optional)")
        import os
        for _ in range(25):
            key, block = os.urandom(8), os.urandom(8)
            enc = Cipher(TripleDES(key * 3), modes.ECB()).encryptor()   # K1=K2=K3 -> single DES
            expected = (enc.update(block) + enc.finalize()).hex().upper()
            self.assertEqual(des_round.des_encrypt_block(block.hex(), key.hex()), expected)


if __name__ == "__main__":
    unittest.main()
