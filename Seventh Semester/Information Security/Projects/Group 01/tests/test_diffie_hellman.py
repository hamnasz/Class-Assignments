"""Tests for Module F - Diffie-Hellman key exchange."""
import unittest

from modules import diffie_hellman as dh


class TestDiffieHellman(unittest.TestCase):
    def test_textbook_example(self):
        r = dh.exchange(23, 5, 4, 3)          # common textbook example
        self.assertEqual((r["A"], r["B"], r["secret_A"], r["secret_B"]), (4, 10, 18, 18))
        self.assertTrue(r["match"])

    def test_default_demo_values(self):
        r = dh.exchange(23, 5, 6, 15)
        self.assertEqual((r["A"], r["B"], r["secret_A"]), (8, 19, 2))
        self.assertTrue(r["match"])

    def test_rfc3526_group_random_keys(self):
        p, g = dh.RFC3526_P_2048, dh.RFC3526_G
        self.assertEqual(p.bit_length(), 2048)
        for _ in range(3):
            r = dh.exchange(p, g, dh.random_private(p), dh.random_private(p))
            self.assertTrue(r["match"])

    def test_primality(self):
        self.assertTrue(dh.is_probable_prime(23))
        self.assertTrue(dh.is_probable_prime(dh.RFC3526_P_2048))
        self.assertFalse(dh.is_probable_prime(21))
        self.assertFalse(dh.is_probable_prime(561))     # Carmichael number

    def test_primitive_root(self):
        self.assertTrue(dh.is_primitive_root(5, 23))
        self.assertFalse(dh.is_primitive_root(2, 23))    # 2 has order 11 mod 23

    def test_invalid_parameters(self):
        for args in ((22, 5, 6, 15), (23, 2, 6, 15), (23, 5, 1, 15), (23, 5, 6, 22), (23, 1, 6, 15)):
            with self.assertRaises(ValueError):
                dh.exchange(*args)

    def test_mitm_breaks_shared_key(self):
        r = dh.simulate_mitm(23, 5, 6, 15, 13)
        self.assertEqual(r["alice_key"], r["mallory_alice"])
        self.assertEqual(r["bob_key"], r["mallory_bob"])
        self.assertNotEqual(r["alice_key"], r["bob_key"])


if __name__ == "__main__":
    unittest.main()
