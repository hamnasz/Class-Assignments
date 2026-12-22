"""Tests for Module C - Caesar, Columnar Transposition and Playfair ciphers."""
import unittest

from modules import caesar_cipher as caesar
from modules import columnar_transposition as columnar
from modules import playfair_cipher as playfair


class TestCaesar(unittest.TestCase):
    def test_known_vector(self):
        self.assertEqual(caesar.encrypt("ATTACKATDAWN", 3), "DWWDFNDWGDZQ")

    def test_round_trip_two_cases(self):
        for msg, k in (("Meet me at the TUF library", 3), ("Information Security CS-418", 11)):
            self.assertEqual(caesar.decrypt(caesar.encrypt(msg, k), k), msg)

    def test_case_and_symbols_preserved(self):
        self.assertEqual(caesar.encrypt("Hello, World! 123", 1), "Ifmmp, Xpsme! 123")

    def test_wraparound_and_negative_key(self):
        self.assertEqual(caesar.encrypt("XYZ", 3), "ABC")
        self.assertEqual(caesar.encrypt("ABC", -3), "XYZ")

    def test_invalid_shift(self):
        with self.assertRaises(ValueError):
            caesar.parse_shift("three")

    def test_brute_force_contains_plaintext(self):
        self.assertIn((7, "SECRET"), caesar.brute_force(caesar.encrypt("SECRET", 7)))


class TestColumnar(unittest.TestCase):
    def test_known_vector_zebras(self):
        c, _, pad = columnar.encrypt("WE ARE DISCOVERED FLEE AT ONCE", "ZEBRAS")
        self.assertEqual(c, "EVLNXACDTXESEAXROFOXDEECXWIREE")
        self.assertEqual(pad, 5)

    def test_round_trip_two_cases(self):
        for msg, key in (("WE ARE DISCOVERED FLEE AT ONCE", "ZEBRAS"),
                         ("Exam paper is in room twelve", "SECURE")):
            c, _, pad = columnar.encrypt(msg, key)
            self.assertEqual(columnar.decrypt(c, key, pad)[0], columnar.prepare(msg))

    def test_auto_padding_removal(self):
        c, _, _ = columnar.encrypt("HELLOWORLD", "KEY")
        self.assertEqual(columnar.decrypt(c, "KEY")[0], "HELLOWORLD")

    def test_repeated_key_letters(self):
        self.assertEqual(columnar.column_order("SECURE"), [2, 1, 5, 4, 0, 3])
        c, _, pad = columnar.encrypt("ATTACK AT DAWN", "BALLOON")
        self.assertEqual(columnar.decrypt(c, "BALLOON", pad)[0], "ATTACKATDAWN")

    def test_invalid_key(self):
        for bad in ("", "A", "K3Y"):
            with self.assertRaises(ValueError):
                columnar.encrypt("TEXT", bad)

    def test_invalid_ciphertext_length(self):
        with self.assertRaises(ValueError):
            columnar.decrypt("ABCDE", "KEY")


class TestPlayfair(unittest.TestCase):
    def test_known_vector_wikipedia(self):
        c, _, _ = playfair.encrypt("Hide the gold in the tree stump", "playfair example")
        self.assertEqual(c, "BMODZBXDNABEKUDMUIXMMOUVIF")

    def test_square(self):
        sq = playfair.build_square("MONARCHY")
        self.assertEqual(sq[0], list("MONAR"))
        self.assertEqual(sq[1], list("CHYBD"))
        self.assertEqual(sum(len(r) for r in sq), 25)

    def test_repeated_letters_and_odd_length(self):
        self.assertEqual(playfair.prepare_plaintext("BALLOON"), ["BA", "LX", "LO", "ON"])
        self.assertEqual(playfair.prepare_plaintext("ABC"), ["AB", "CX"])
        self.assertEqual(playfair.prepare_plaintext("XX"), ["XQ", "XQ"])

    def test_i_j_convention(self):
        self.assertEqual(playfair.prepare_plaintext("JAM"), ["IA", "MX"])

    def test_round_trip_two_cases(self):
        for msg, key in (("Hide the gold in the tree stump", "PLAYFAIR EXAMPLE"),
                         ("Balloon", "MONARCHY")):
            c, _, steps = playfair.encrypt(msg, key)
            prepared = "".join(p for p, _, _ in steps)
            self.assertEqual(playfair.decrypt(c, key)[0], prepared)

    def test_remove_fillers(self):
        c, _, _ = playfair.encrypt("Balloon", "MONARCHY")
        self.assertEqual(playfair.remove_fillers(playfair.decrypt(c, "MONARCHY")[0]), "BALLOON")

    def test_invalid_inputs(self):
        with self.assertRaises(ValueError):
            playfair.prepare_plaintext("1234 !!")
        with self.assertRaises(ValueError):
            playfair.decrypt("ABC", "KEY")


if __name__ == "__main__":
    unittest.main()
