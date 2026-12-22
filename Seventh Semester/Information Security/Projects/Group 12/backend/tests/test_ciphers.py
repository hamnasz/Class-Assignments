import random
import string

import pytest

from app.algorithms.caesar import run_caesar
from app.algorithms.columnar import column_ranks, run_columnar
from app.algorithms.playfair import build_matrix, run_playfair
from app.validation.errors import InputError


# --- Caesar ---

@pytest.mark.parametrize("text, shift, expected", [
    ("The quick brown fox", 3, "Wkh txlfn eurzq ira"),
    ("xyz XYZ", 3, "abc ABC"),
    ("abc", -3, "xyz"),
    ("Room 2, Block-B!", 26, "Room 2, Block-B!"),
    ("a", 27, "b"),
])
def test_caesar_known_values(text, shift, expected):
    assert run_caesar(text, shift, "encrypt")["output"] == expected


@pytest.mark.parametrize("shift", [-1000, -27, -1, 0, 1, 13, 25, 52, 1000])
def test_caesar_round_trip(shift):
    text = "Exam: Student 017, 85%! caf\u00e9 \u00df \u0627\u0631\u062f\u0648"
    encrypted = run_caesar(text, shift, "encrypt")
    assert encrypted["round_trip_ok"]
    assert run_caesar(encrypted["output"], shift, "decrypt")["output"] == text


def test_caesar_steps_describe_the_output():
    result = run_caesar("Az 9", 1, "encrypt")
    assert "".join(s["output"] for s in result["steps"]) == result["output"] == "Ba 9"
    assert [s["is_letter"] for s in result["steps"]] == [True, True, False, False]


@pytest.mark.parametrize("text, shift, field", [
    ("", 3, "text"), ("   ", 3, "text"), ("a", 1001, "shift"), ("a" * 2001, 1, "text"),
])
def test_caesar_rejects(text, shift, field):
    with pytest.raises(InputError) as caught:
        run_caesar(text, shift, "encrypt")
    assert caught.value.field == field


# --- Columnar transposition ---

@pytest.mark.parametrize("text, keyword, expected, padding", [
    ("WE ARE DISCOVERED FLEE AT ONCE", "ZEBRAS", "EVLNXACDTXESEAXROFOXDEECXWIREE", 5),
    ("ABCDEF", "BA", "BDFACE", 0),
    ("ABCDEF", "AAA", "ADBECF", 0),
])
def test_columnar_known_values(text, keyword, expected, padding):
    result = run_columnar(text, keyword, "encrypt")
    assert (result["output"], result["padding"]) == (expected, padding)


def test_columnar_repeated_letters_are_numbered_left_to_right():
    assert column_ranks("BALLOON") == [2, 1, 3, 4, 6, 7, 5]


def test_columnar_round_trip_random():
    rng = random.Random(17)
    for _ in range(200):
        text = "".join(rng.choices(string.ascii_uppercase + string.digits, k=rng.randint(1, 60)))
        keyword = "".join(rng.choices(string.ascii_uppercase, k=rng.randint(2, 12)))
        encrypted = run_columnar(text, keyword, "encrypt")
        decrypted = run_columnar(encrypted["output"], keyword, "decrypt", encrypted["padding"])
        assert decrypted["output"] == text
        assert decrypted["round_trip_ok"] and encrypted["round_trip_ok"]


def test_columnar_keeps_a_real_trailing_x():
    encrypted = run_columnar("BOX", "KEY", "encrypt")
    assert encrypted["padding"] == 0
    assert run_columnar(encrypted["output"], "KEY", "decrypt", 0)["output"] == "BOX"


@pytest.mark.parametrize("args, field", [
    (("", "KEY", "encrypt"), "text"),
    (("...", "KEY", "encrypt"), "text"),
    (("HI", "", "encrypt"), "keyword"),
    (("HI", "K3Y", "encrypt"), "keyword"),
    (("HI", "A", "encrypt"), "keyword"),
    (("ABCD", "KEY", "decrypt"), "text"),
    (("ABC", "KEY", "decrypt", 3), "padding"),
    (("ABC", "KEY", "decrypt", 1), "padding"),
])
def test_columnar_rejects(args, field):
    with pytest.raises(InputError) as caught:
        run_columnar(*args)
    assert caught.value.field == field


# --- Playfair ---

def test_playfair_matrix_removes_duplicates_and_joins_i_j():
    matrix = build_matrix("PLAYFAIR EXAMPLE")
    assert ["".join(row) for row in matrix] == ["PLAYF", "IREXM", "BCDGH", "KNOQS", "TUVWZ"]
    assert build_matrix("jig") == build_matrix("IG")


@pytest.mark.parametrize("text, keyword, prepared, expected", [
    ("Hide the gold in the tree stump", "PLAYFAIR EXAMPLE", "HIDETHEGOLDINTHETREXESTUMP", "BMODZBXDNABEKUDMUIXMMOUVIF"),
    ("instruments", "MONARCHY", "INSTRUMENTSX", "GATLMZCLRQXA"),
])
def test_playfair_known_values(text, keyword, prepared, expected):
    result = run_playfair(text, keyword, "encrypt")
    assert (result["prepared"], result["output"]) == (prepared, expected)
    assert run_playfair(expected, keyword, "decrypt")["output"] == prepared


@pytest.mark.parametrize("text, prepared", [
    ("BALLOON", "BALXLOON"), ("XX", "XQXQ"), ("X", "XQ"), ("AXX", "AXXQ"), ("JAM", "IAMX"),
])
def test_playfair_fillers(text, prepared):
    assert run_playfair(text, "CAMPUS", "encrypt")["prepared"] == prepared


@pytest.mark.parametrize("pair, rule, output", [
    # Matrix rows for MONARCHY: MONAR CHYBD EFGIK LPQST UVWXZ
    ("AR", "row", "RM"), ("MU", "column", "CM"), ("HS", "rectangle", "BP"),
])
def test_playfair_uses_each_rule_correctly(pair, rule, output):
    result = run_playfair(pair, "MONARCHY", "encrypt")
    assert (result["steps"][0]["rule"], result["output"]) == (rule, output)


def test_playfair_round_trip_random():
    rng = random.Random(17)
    for _ in range(200):
        text = "".join(rng.choices(string.ascii_letters + " .,", k=40)) + "a"
        keyword = "".join(rng.choices(string.ascii_uppercase, k=rng.randint(1, 15)))
        encrypted = run_playfair(text, keyword, "encrypt")
        assert all(s["input"][0] != s["input"][1] for s in encrypted["steps"])
        assert run_playfair(encrypted["output"], keyword, "decrypt")["output"] == encrypted["prepared"]


@pytest.mark.parametrize("args, field", [
    (("", "KEY", "encrypt"), "text"),
    (("123", "KEY", "encrypt"), "text"),
    (("HI", "", "encrypt"), "keyword"),
    (("HI", "123", "encrypt"), "keyword"),
    (("ABC", "KEY", "decrypt"), "text"),
    (("AABB", "KEY", "decrypt"), "text"),
])
def test_playfair_rejects(args, field):
    with pytest.raises(InputError) as caught:
        run_playfair(*args)
    assert caught.value.field == field
