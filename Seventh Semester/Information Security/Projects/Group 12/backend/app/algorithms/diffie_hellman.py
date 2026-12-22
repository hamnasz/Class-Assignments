"""Module F - Diffie-Hellman key agreement with small classroom numbers."""

import math

from app.validation.errors import InputError

MAX_PRIME = 100_000


def is_prime(number: int) -> bool:
    """Trial division: fast enough for classroom-sized numbers."""
    if number < 2:
        return False
    return all(number % divisor for divisor in range(2, math.isqrt(number) + 1))


def modular_power(base: int, exponent: int, modulus: int) -> tuple[int, list[dict[str, object]]]:
    """Square-and-multiply, reading the exponent bits from left to right."""
    result = 1
    trace = []
    for bit in format(exponent, "b"):
        squared = result * result % modulus
        updated = squared * base % modulus if bit == "1" else squared
        trace.append({"bit": bit, "before": result, "squared": squared, "after": updated})
        result = updated
    return result, trace


def multiplicative_order(g: int, p: int) -> int:
    """How many different values g^1, g^2, ... produces before it repeats."""
    value, order = g % p, 1
    while value != 1:
        value = value * g % p
        order += 1
    return order


def run_diffie_hellman(p: int, g: int, a: int, b: int) -> dict[str, object]:
    """Validate the parameters and compute both sides independently."""
    if p < 5 or p > MAX_PRIME:
        raise InputError(f"Choose a prime p between 5 and {MAX_PRIME} for this classroom demonstration.", "p")
    if not is_prime(p):
        factor = next(d for d in range(2, p) if p % d == 0)
        raise InputError(f"p must be a prime number, but {p} = {factor} x {p // factor}.", "p")
    if not 2 <= g <= p - 2:
        raise InputError(f"The generator g must be between 2 and {p - 2} (that is, p - 2).", "g")
    for name, secret, campus in (("a", a, "Amin Campus"), ("b", b, "Saleem Campus")):
        if not 1 <= secret <= p - 2:
            raise InputError(f"The private value {name} of {campus} must be between 1 and {p - 2}.", name)

    public_a, trace_a = modular_power(g, a, p)
    public_b, trace_b = modular_power(g, b, p)
    # Each campus uses its own private value and the public value it received.
    shared_amin, trace_k1 = modular_power(public_b, a, p)
    shared_saleem, trace_k2 = modular_power(public_a, b, p)
    order = multiplicative_order(g, p)
    return {
        "p": p, "g": g, "a": a, "b": b,
        "public_a": public_a,
        "public_b": public_b,
        "shared_amin": shared_amin,
        "shared_saleem": shared_saleem,
        "match": shared_amin == shared_saleem,
        "traces": {"public_a": trace_a, "public_b": trace_b, "shared_amin": trace_k1, "shared_saleem": trace_k2},
        "generator_order": order,
        "is_primitive_root": order == p - 1,
        "transmitted": [
            {"name": "p", "value": p}, {"name": "g", "value": g},
            {"name": "A", "value": public_a}, {"name": "B", "value": public_b},
        ],
    }
