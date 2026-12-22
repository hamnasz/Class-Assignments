import pytest

from app.algorithms.des_key_schedule import generate_round_keys, run_key_schedule
from app.algorithms.des_round import round_function, run_round_function
from app.algorithms.des_tables import EXPANSION, P_PERMUTATION, PARITY_POSITIONS, PC1, PC2, S_BOXES, SHIFT_SCHEDULE
from app.utils.bits import permute, to_hex, xor_bits
from app.validation.errors import InputError

# All sixteen round keys of the worked example by J. Orlin Grabbe.
GRABBE_KEYS = """
000110110000001011101111111111000111000001110010 011110011010111011011001110110111100100111100101
010101011111110010001010010000101100111110011001 011100101010110111010110110110110011010100011101
011111001110110000000111111010110101001110101000 011000111010010100111110010100000111101100101111
111011001000010010110111111101100001100010111100 111101111000101000111010110000010011101111111011
111000001101101111101011111011011110011110000001 101100011111001101000111101110100100011001001111
001000010101111111010011110111101101001110000110 011101010111000111110101100101000110011111101001
100101111100010111010001111110101011101001000001 010111110100001110110111111100101110011100111010
101111111001000110001101001111010011111100001010 110010110011110110001011000011100001011111110101
""".split()

# Initial permutation and its inverse. The application does not need them;
# they are here so whole-block DES can be compared with published vectors.
IP = [58 - 8 * c + 2 * r for r in range(4) for c in range(8)] + [57 - 8 * c + 2 * r for r in range(4) for c in range(8)]
FP = [IP.index(i) + 1 for i in range(1, 65)]


def full_des(plaintext_hex: str, key_hex: str) -> str:
    """Complete DES built from the project's round function and key schedule."""
    block = permute(format(int(plaintext_hex, 16), "064b"), IP)
    left, right = block[:32], block[32:]
    for round_key in generate_round_keys(format(int(key_hex, 16), "064b")):
        left, right = right, xor_bits(left, round_function(right, round_key))
    return to_hex(permute(right + left, FP))


@pytest.mark.parametrize("key, plaintext, ciphertext", [
    ("133457799BBCDFF1", "0123456789ABCDEF", "85E813540F0AB405"),
    ("0123456789ABCDEF", "4E6F772069732074", "3FA40E8A984D4815"),
    ("10316E028C8F3B4A", "0000000000000000", "82DCBAFBDEAB6602"),
    ("0101010101010101", "95F8A5E5DD31D900", "8000000000000000"),
    ("7CA110454A1A6E57", "01A1D6D039776742", "690F5B0D9A26939B"),
])
def test_whole_cipher_known_answers(key, plaintext, ciphertext):
    """A wrong table entry would almost certainly break these published vectors."""
    assert full_des(plaintext, key) == ciphertext


def test_tables_have_the_required_structure():
    assert len(EXPANSION) == 48 and set(EXPANSION) == set(range(1, 33))
    assert sorted(P_PERMUTATION) == list(range(1, 33))
    assert set(PC1) == set(range(1, 65)) - set(PARITY_POSITIONS)
    assert len(PC2) == len(set(PC2)) == 48
    assert sum(SHIFT_SCHEDULE) == 28
    for box in S_BOXES:
        assert all(sorted(row) == list(range(16)) for row in box)


def test_round_function_published_stages():
    result = run_round_function("1111 0000 1010 1010 1111 0000 1010 1010", GRABBE_KEYS[0])
    assert result["expanded"]["bits"] == "011110100001010101010101011110100001010101010101"
    assert result["xor_result"]["bits"] == "011000010001011110111010100001100110010100100111"
    assert result["sbox_output"]["bits"] == "01011100100000101011010110010111"
    assert result["output"]["bits"] == "00100011010010101010100110111011"
    stages = ("right_half", "expanded", "xor_result", "sbox_output", "output")
    assert [result[s]["length"] for s in stages] == [32, 48, 48, 32, 32]


def test_sbox_row_and_column():
    first = run_round_function("0xF0AAF0AA", "0x1B02EFFC7072")["sboxes"][0]
    assert (first["input"], first["row"], first["column"], first["value"]) == ("011000", 0, 12, 5)


@pytest.mark.parametrize("right, key, words", [
    ("", "0" * 48, "empty"),
    ("0" * 31, "0" * 48, "31 were entered"),
    ("0" * 33, "0" * 48, "remove 1"),
    ("0" * 31 + "2", "0" * 48, "only 0 and 1"),
    ("0" * 32, "1" * 47, "48 bits"),
    ("0xZZ", "0" * 48, "not hexadecimal"),
    ("0x1234", "0" * 48, "8 hexadecimal"),
])
def test_round_function_rejects(right, key, words):
    with pytest.raises(InputError, match=words):
        run_round_function(right, key)


def test_key_schedule_all_sixteen_published_keys():
    result = run_key_schedule("0x133457799BBCDFF1")
    assert result["reduced"]["bits"] == "11110000110011001010101011110101010101100110011110001111"
    assert [r["subkey"] for r in result["rounds"]] == GRABBE_KEYS
    last = result["rounds"][-1]
    assert last["total_shift"] == 28
    assert (last["left"], last["right"]) == (result["c0"], result["d0"])


def test_parity_bits_do_not_matter():
    flipped = format(0x133457799BBCDFF1 ^ 0x0101010101010101, "064b")
    assert generate_round_keys(flipped) == GRABBE_KEYS


def test_weak_key_is_reported():
    assert run_key_schedule("0101010101010101")["weak_key_warning"] is True
    assert run_key_schedule("133457799BBCDFF1")["weak_key_warning"] is False


@pytest.mark.parametrize("key", ["", "0" * 63, "0" * 65, "x" * 64, "0x123"])
def test_key_schedule_rejects(key):
    with pytest.raises(InputError) as caught:
        run_key_schedule(key)
    assert caught.value.field == "key"
