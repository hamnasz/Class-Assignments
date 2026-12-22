"""Tests for Module B - hashing and integrity verification."""
import os
import tempfile
import unittest

from modules import hashing

DATA = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "sample_data")


class TestKnownDigests(unittest.TestCase):
    """Published reference values (FIPS 180-4 example, RFC 1321, CRC-32 check value)."""

    def test_sha512_abc(self):
        self.assertEqual(hashing.hash_text("abc")["SHA-512"],
                         "ddaf35a193617abacc417349ae20413112e6fa4e89a97ea20a9eeee64b55d39a"
                         "2192992a274fc1a836ba3c23a3feebbd454d4423643ce80e2a9ac94fa54ca49f")

    def test_md5_abc(self):
        self.assertEqual(hashing.hash_text("abc")["MD5"], "900150983cd24fb0d6963f7d28e17f72")

    def test_crc32_check_value(self):
        self.assertEqual(hashing.hash_text("123456789")["CRC32"], "cbf43926")

    def test_digest_lengths(self):
        h = hashing.hash_text("TUF")
        self.assertEqual(len(h["SHA-512"]) * 4, 512)
        self.assertEqual(len(h["MD5"]) * 4, 128)
        self.assertEqual(len(h["CRC32"]) * 4, 32)


class TestIntegrity(unittest.TestCase):
    def test_original_vs_exact_copy_match(self):
        a = hashing.hash_file(os.path.join(DATA, "student_record.txt"))
        b = hashing.hash_file(os.path.join(DATA, "student_record_copy.txt"))
        self.assertEqual(set(hashing.compare_hashes(a, b).values()), {"MATCH"})

    def test_original_vs_modified_not_match(self):
        a = hashing.hash_file(os.path.join(DATA, "student_record.txt"))
        b = hashing.hash_file(os.path.join(DATA, "student_record_modified.txt"))
        self.assertEqual(set(hashing.compare_hashes(a, b).values()), {"NOT MATCH"})

    def test_file_hash_equals_text_hash(self):
        with tempfile.TemporaryDirectory() as d:
            p = os.path.join(d, "t.txt")
            with open(p, "wb") as fh:
                fh.write(b"integrity")
            self.assertEqual(hashing.hash_file(p), hashing.hash_bytes(b"integrity"))

    def test_single_byte_flip_changes_hash(self):
        with tempfile.TemporaryDirectory() as d:
            src, dst = os.path.join(d, "a.bin"), os.path.join(d, "b.bin")
            with open(src, "wb") as fh:
                fh.write(b"TUF exam results")
            hashing.make_modified_copy(src, dst, position=3)
            self.assertNotEqual(hashing.hash_file(src)["SHA-512"], hashing.hash_file(dst)["SHA-512"])

    def test_avalanche_roughly_half_bits(self):
        diff, total, pct = hashing.bit_difference(hashing.hash_text("Grade: A")["SHA-512"],
                                                  hashing.hash_text("Grade: B")["SHA-512"])
        self.assertEqual(total, 512)
        self.assertTrue(30 <= pct <= 70, pct)

    def test_missing_file_raises(self):
        with self.assertRaises(FileNotFoundError):
            hashing.hash_file("does_not_exist_12345.txt")

    def test_empty_file_cannot_be_modified(self):
        with tempfile.TemporaryDirectory() as d:
            p = os.path.join(d, "empty.txt")
            open(p, "wb").close()
            with self.assertRaises(ValueError):
                hashing.make_modified_copy(p, p + ".mod")


if __name__ == "__main__":
    unittest.main()
