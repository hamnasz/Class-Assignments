"""
Module F - Diffie-Hellman Key Exchange
======================================
Both participants agree on public values p (prime) and alpha (primitive
root of p). Each chooses a private value, computes a public value with
modular exponentiation, exchanges ONLY the public value, and computes
the shared secret independently.

Diffie-Hellman is a key-agreement method, not an encryption algorithm.
Without authentication it is vulnerable to a man-in-the-middle attack.
"""


def is_prime(n: int) -> bool:
    """Simple trial-division primality test (fine for demonstration sizes)."""
    if n < 2:
        return False
    if n % 2 == 0:
        return n == 2
    i = 3
    while i * i <= n:
        if n % i == 0:
            return False
        i += 2
    return True


def _prime_factors(n: int) -> set:
    factors, d = set(), 2
    while d * d <= n:
        while n % d == 0:
            factors.add(d)
            n //= d
        d += 1
    if n > 1:
        factors.add(n)
    return factors


def is_primitive_root(alpha: int, p: int) -> bool:
    """alpha is a primitive root of prime p if alpha^((p-1)/q) != 1 (mod p)
    for every prime factor q of p-1."""
    if not (1 < alpha < p):
        return False
    return all(pow(alpha, (p - 1) // q, p) != 1 for q in _prime_factors(p - 1))


def public_value(alpha: int, private: int, p: int) -> int:
    """Public value = alpha^private mod p."""
    return pow(alpha, private, p)


def shared_secret(other_public: int, private: int, p: int) -> int:
    """Shared secret = (other participant's public value)^private mod p."""
    return pow(other_public, private, p)


def run_exchange(p: int, alpha: int, xa: int, xb: int) -> dict:
    """Run the full exchange and return every value for display.

    Raises ValueError for invalid parameters.
    """
    if not is_prime(p):
        raise ValueError(f"p = {p} is not a prime number.")
    if not is_primitive_root(alpha, p):
        raise ValueError(f"alpha = {alpha} is not a primitive root of {p}.")
    for name, x in (("A", xa), ("B", xb)):
        if not (1 <= x <= p - 2):
            raise ValueError(f"Private value of {name} must be between 1 and p-2.")
    ya = public_value(alpha, xa, p)        # A sends ya to B
    yb = public_value(alpha, xb, p)        # B sends yb to A
    ka = shared_secret(yb, xa, p)          # computed by A
    kb = shared_secret(ya, xb, p)          # computed by B
    return {"p": p, "alpha": alpha, "xa": xa, "xb": xb,
            "ya": ya, "yb": yb, "ka": ka, "kb": kb, "match": ka == kb}
