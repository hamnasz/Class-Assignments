"""
Module F - Diffie-Hellman Key Exchange Demonstration
Diffie-Hellman is a KEY-AGREEMENT method, not an encryption algorithm. Unauthenticated DH is
vulnerable to a man-in-the-middle (MITM) attack; the MITM demonstration below shows why.

Small numbers are used so students can verify the arithmetic by hand. Real systems use
2048-bit or larger primes (or elliptic curves) and authenticate the exchange.
"""


def is_prime(n: int) -> bool:
    """Deterministic trial-division primality test (fine for classroom-sized numbers)."""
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


def prime_factors(n: int) -> set:
    """Return the set of distinct prime factors of n."""
    f, d = set(), 2
    while d * d <= n:
        while n % d == 0:
            f.add(d)
            n //= d
        d += 1
    if n > 1:
        f.add(n)
    return f


def is_primitive_root(g: int, p: int) -> bool:
    """g is a primitive root mod prime p iff g^((p-1)/q) != 1 (mod p) for every prime q | p-1."""
    if not (1 < g < p):
        return False
    return all(pow(g, (p - 1) // q, p) != 1 for q in prime_factors(p - 1))


def validate_parameters(p: int, g: int, a: int, b: int):
    """Raise ValueError with a clear message if the inputs are unusable."""
    if not is_prime(p) or p < 5:
        raise ValueError(f"p = {p} must be a prime number >= 5")
    if not is_primitive_root(g, p):
        raise ValueError(f"alpha = {g} is not a primitive root of p = {p}")
    for name, v in (("private key of A", a), ("private key of B", b)):
        if not (1 <= v <= p - 2):
            raise ValueError(f"{name} must satisfy 1 <= x <= p-2 (got {v})")


def public_value(g: int, private: int, p: int) -> int:
    """Public value = g^private mod p (fast modular exponentiation)."""
    return pow(g, private, p)


def shared_secret(other_public: int, own_private: int, p: int) -> int:
    """Shared secret = (other party's public value)^own_private mod p."""
    return pow(other_public, own_private, p)


def run_exchange(p: int, g: int, a: int, b: int) -> dict:
    """Perform the exchange; only the public values travel over the 'network'."""
    validate_parameters(p, g, a, b)
    A, B = public_value(g, a, p), public_value(g, b, p)
    s_alice, s_bob = shared_secret(B, a, p), shared_secret(A, b, p)
    return {"p": p, "g": g, "a": a, "b": b, "A": A, "B": B,
            "secret_A": s_alice, "secret_B": s_bob, "match": s_alice == s_bob}


def run_mitm(p: int, g: int, a: int, b: int, m: int) -> dict:
    """Man-in-the-middle: Mallory (private value m) replaces both public values with g^m mod p.
    Alice and Bob each end up sharing a key with Mallory, not with each other."""
    validate_parameters(p, g, a, b)
    if not (1 <= m <= p - 2):
        raise ValueError("Mallory's private value must satisfy 1 <= m <= p-2")
    A, B, M = public_value(g, a, p), public_value(g, b, p), public_value(g, m, p)
    k_alice = shared_secret(M, a, p)     # Alice believes M is Bob's public value
    k_bob = shared_secret(M, b, p)       # Bob believes M is Alice's public value
    k_mal_alice = shared_secret(A, m, p)
    k_mal_bob = shared_secret(B, m, p)
    return {"A": A, "B": B, "M": M, "k_alice": k_alice, "k_bob": k_bob,
            "k_mallory_with_alice": k_mal_alice, "k_mallory_with_bob": k_mal_bob,
            "alice_bob_match": k_alice == k_bob,
            "mallory_knows_both": k_mal_alice == k_alice and k_mal_bob == k_bob}


def demo_dh(p=23, g=5, a=6, b=15, show=True, with_mitm=True, m=13) -> dict:
    res = run_exchange(p, g, a, b)
    if show:
        print("\n=== Module F: Diffie-Hellman Key Exchange ===")
        print(f"Public parameters : p = {p} (prime), alpha = {g} (primitive root of p)")
        print(f"Private values    : Alice a = {a}  (kept secret)   Bob b = {b}  (kept secret)")
        print(f"Alice public  A = alpha^a mod p = {g}^{a} mod {p} = {res['A']}")
        print(f"Bob   public  B = alpha^b mod p = {g}^{b} mod {p} = {res['B']}")
        print(f"-- Only A = {res['A']} and B = {res['B']} are exchanged over the network --")
        print(f"Alice computes  K = B^a mod p = {res['B']}^{a} mod {p} = {res['secret_A']}")
        print(f"Bob   computes  K = A^b mod p = {res['A']}^{b} mod {p} = {res['secret_B']}")
        print(f"Shared secrets match? {'YES - MATCH' if res['match'] else 'NO - MISMATCH'}")
        print("Note: the shared secret itself is never transmitted. DH only AGREES on a key; it")
        print("      does not encrypt or decrypt data. It does not authenticate either party.")
    if with_mitm:
        try:
            mi = run_mitm(p, g, a, b, m)
        except ValueError:
            mi = None
        res["mitm"] = mi
        if show and mi:
            print("\n--- Man-in-the-middle attack on UNAUTHENTICATED Diffie-Hellman ---")
            print(f"Mallory picks m = {m}; M = alpha^m mod p = {mi['M']} and sends M to BOTH sides.")
            print(f"Alice's key (with 'Bob') = {mi['k_alice']}   Mallory's key with Alice = {mi['k_mallory_with_alice']}")
            print(f"Bob's   key (with 'Alice') = {mi['k_bob']}   Mallory's key with Bob   = {mi['k_mallory_with_bob']}")
            print(f"Alice's key == Bob's key? {mi['alice_bob_match']}   Mallory can read/modify traffic: {mi['mallory_knows_both']}")
            print("Defence: authenticate the public values (digital signatures / certificates / a")
            print("         pre-shared secret), as TLS does.")
    return res
