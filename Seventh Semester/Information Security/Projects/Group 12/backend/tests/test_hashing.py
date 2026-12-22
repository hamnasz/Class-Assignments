import pytest

from app.algorithms.hashing import compare_data, compute_digest, hash_data
from app.services.digest_comparison import compare_digests
from app.validation.errors import InputError

SHA512_EMPTY = (
    "cf83e1357eefb8bdf1542850d66d8007d620e4050b5715dc83f4a921d36ce9ce"
    "47d0d13c5d85f2b0ff8318d2877eec2f63b931bd47417a81a538327af927da3e"
)


@pytest.mark.parametrize("data, algorithm, expected", [
    (b"", "SHA-512", SHA512_EMPTY),
    (b"", "MD5", "d41d8cd98f00b204e9800998ecf8427e"),
    (b"message digest", "MD5", "f96b697d7cb7938d525a2f31aaf161d0"),
    (b"", "CRC32", "00000000"),
    (b"123456789", "CRC32", "cbf43926"),
])
def test_published_digests(data, algorithm, expected):
    assert compute_digest(data, algorithm) == expected


def test_lengths_do_not_depend_on_input():
    for data in (b"a", b"a" * 10_000):
        assert [d["bits"] for d in hash_data(data)] == [512, 128, 32]


def test_identical_copies_match():
    result = compare_data(b"ROOM 2", b"ROOM 2")
    assert result["verdict"] == "MATCH"
    assert all(c["changed_bits"] == 0 for c in result["comparisons"])


def test_avalanche_counts_equal_integer_xor():
    result = compare_data(b"Student 017 obtained 85 marks.", b"Student 017 obtained 86 marks.")
    assert result["verdict"] == "NOT MATCH"
    for c in result["comparisons"]:
        independent = (int(c["original_digest"], 16) ^ int(c["candidate_digest"], 16)).bit_count()
        assert c["changed_bits"] == independent == len(c["changed_bit_positions"])
        assert c["changed_bits"] + c["unchanged_bits"] == c["total_bits"]
    assert 35 < result["comparisons"][0]["changed_percent"] < 65


def test_compare_digest_values():
    md5 = compute_digest(b"a", "MD5")
    assert compare_digests(md5.upper(), f" {md5} ")["verdict"] == "MATCH"
    assert compare_digests(md5, compute_digest(b"b", "MD5"))["verdict"] == "NOT MATCH"


@pytest.mark.parametrize("first, second, words", [
    ("", "cbf43926", "empty"),
    ("xyz", "cbf43926", "hexadecimal"),
    ("abc", "cbf43926", "3 characters"),
    ("cbf43926", "d41d8cd98f00b204e9800998ecf8427e", "different kinds"),
])
def test_bad_digest_values(first, second, words):
    with pytest.raises(InputError, match=words):
        compare_digests(first, second)
