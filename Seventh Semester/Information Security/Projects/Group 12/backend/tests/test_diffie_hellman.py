import random

import pytest

from app.algorithms.diffie_hellman import is_prime, run_diffie_hellman
from app.validation.errors import InputError


def test_required_example():
    r = run_diffie_hellman(23, 5, 6, 15)
    assert (r["public_a"], r["public_b"], r["shared_amin"], r["shared_saleem"]) == (8, 19, 2, 2)
    assert r["match"] and r["is_primitive_root"]


def test_random_parameters_agree_with_python_pow():
    rng = random.Random(17)
    primes = [n for n in range(5, 3000) if is_prime(n)]
    for _ in range(200):
        p = rng.choice(primes)
        g, a, b = rng.randint(2, p - 2), rng.randint(1, p - 2), rng.randint(1, p - 2)
        r = run_diffie_hellman(p, g, a, b)
        assert r["public_a"] == pow(g, a, p) and r["public_b"] == pow(g, b, p)
        assert r["shared_amin"] == r["shared_saleem"] == pow(g, a * b, p)


def test_private_and_shared_values_are_not_transmitted():
    sent = run_diffie_hellman(23, 5, 6, 15)["transmitted"]
    assert {item["name"] for item in sent} == {"p", "g", "A", "B"}


def test_non_primitive_root_is_reported():
    assert run_diffie_hellman(23, 2, 6, 15)["is_primitive_root"] is False


@pytest.mark.parametrize("values, field", [
    ((21, 5, 6, 15), "p"), ((3, 2, 1, 1), "p"), ((-23, 5, 6, 15), "p"), ((100_003, 5, 6, 15), "p"),
    ((23, 1, 6, 15), "g"), ((23, 22, 6, 15), "g"), ((23, 5, 0, 15), "a"), ((23, 5, 6, 22), "b"),
])
def test_rejects(values, field):
    with pytest.raises(InputError) as caught:
        run_diffie_hellman(*values)
    assert caught.value.field == field
