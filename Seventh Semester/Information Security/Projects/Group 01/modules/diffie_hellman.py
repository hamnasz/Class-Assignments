"""
Module F - Diffie-Hellman Key Exchange.

Public values : prime p and generator (primitive root) alpha
Private values: a (participant A) and b (participant B), 1 < a, b < p-1
Public keys   : A = alpha^a mod p,   B = alpha^b mod p
Shared secret : A computes B^a mod p, B computes A^b mod p
                Both equal alpha^(ab) mod p.

All exponentiation uses Python's built-in pow(base, exp, mod), which is
efficient square-and-multiply modular exponentiation.

Important: Diffie-Hellman is a key-AGREEMENT method, not an encryption
algorithm, and on its own it does NOT authenticate either participant.
simulate_mitm() shows how an attacker in the middle can share one key with
each side. Real systems add authentication (certificates/signatures, e.g. TLS).
"""

import secrets

# RFC 3526, 2048-bit MODP Group 14 (safe prime, generator 2)
RFC3526_P_2048 = int(
    "FFFFFFFFFFFFFFFFC90FDAA22168C234C4C6628B80DC1CD1"
    "29024E088A67CC74020BBEA63B139B22514A08798E3404DD"
    "EF9519B3CD3A431B302B0A6DF25F14374FE1356D6D51C245"
    "E485B576625E7EC6F44C42E9A637ED6B0BFF5CB6F406B7ED"
    "EE386BFB5A899FA5AE9F24117C4B1FE649286651ECE45B3D"
    "C2007CB8A163BF0598DA48361C55D39A69163FA8FD24CF5F"
    "83655D23DCA3AD961C62F356208552BB9ED529077096966D"
    "670C354E4ABC9804F1746C08CA18217C32905E462E36CE3B"
    "E39E772C180E86039B2783A2EC07A28FB5C55DF06F4C52C9"
    "DE2BCBF6955817183995497CEA956AE515D2261898FA0510"
    "15728E5A8AACAA68FFFFFFFFFFFFFFFF", 16)
RFC3526_G = 2


def is_probable_prime(n, rounds=20):
    """Miller-Rabin primality test (deterministic enough for this project)."""
    if n < 2:
        return False
    small = [2, 3, 5, 7, 11, 13, 17, 19, 23, 29, 31, 37]
    for q in small:
        if n % q == 0:
            return n == q
    d, s = n - 1, 0
    while d % 2 == 0:
        d //= 2
        s += 1
    bases = small if n < 3_317_044_064_679_887_385_961_981 else \
        small + [secrets.randbelow(n - 3) + 2 for _ in range(rounds)]
    for a in bases:
        a %= n
        if a in (0, 1, n - 1):
            continue
        x = pow(a, d, n)
        if x in (1, n - 1):
            continue
        for _ in range(s - 1):
            x = pow(x, 2, n)
            if x == n - 1:
                break
        else:
            return False
    return True


def _prime_factors(n):
    factors, d = set(), 2
    while d * d <= n:
        while n % d == 0:
            factors.add(d)
            n //= d
        d += 1
    if n > 1:
        factors.add(n)
    return factors


def is_primitive_root(g, p, max_p=10**12):
    """
    True if g generates the whole multiplicative group mod p.
    Only checked for p up to max_p (factoring p-1 is slow for large p);
    returns None if the check was skipped.
    """
    if p > max_p:
        return None
    if not 1 < g < p:
        return False
    return all(pow(g, (p - 1) // q, p) != 1 for q in _prime_factors(p - 1))


def validate_parameters(p, g, a, b):
    """Raise ValueError with a clear message if any parameter is unusable."""
    if p < 5 or not is_probable_prime(p):
        raise ValueError(f"p = {p} is not a prime number (or is too small).")
    if not 1 < g < p - 1:
        raise ValueError("alpha must satisfy 1 < alpha < p-1.")
    if is_primitive_root(g, p) is False:
        raise ValueError(f"alpha = {g} is not a primitive root of p = {p}.")
    for name, x in (("a", a), ("b", b)):
        if not 1 < x < p - 1:
            raise ValueError(f"Private value {name} must satisfy 1 < {name} < p-1.")


def exchange(p, g, a, b):
    """Perform the exchange and return every value for display/testing."""
    validate_parameters(p, g, a, b)
    A = pow(g, a, p)          # A's public value (sent to B)
    B = pow(g, b, p)          # B's public value (sent to A)
    s_a = pow(B, a, p)        # computed by A
    s_b = pow(A, b, p)        # computed by B
    return {"p": p, "g": g, "a": a, "b": b, "A": A, "B": B,
            "secret_A": s_a, "secret_B": s_b, "match": s_a == s_b}


def random_private(p):
    """Cryptographically random private value in [2, p-2]."""
    return secrets.randbelow(p - 3) + 2


def simulate_mitm(p, g, a, b, m):
    """
    Mallory intercepts both public values and replaces them with M = g^m.
    Alice and Bob each end up sharing a key with Mallory, not with each other.
    """
    A, B, M = pow(g, a, p), pow(g, b, p), pow(g, m, p)
    alice_key = pow(M, a, p)          # Alice thinks this is shared with Bob
    bob_key = pow(M, b, p)            # Bob thinks this is shared with Alice
    mallory_with_alice = pow(A, m, p)
    mallory_with_bob = pow(B, m, p)
    return {"A": A, "B": B, "M": M, "alice_key": alice_key, "bob_key": bob_key,
            "mallory_alice": mallory_with_alice, "mallory_bob": mallory_with_bob}


def format_report(r):
    short = lambda v: str(v) if len(str(v)) <= 60 else f"{str(v)[:28]}...{str(v)[-28:]} ({v.bit_length()} bits)"
    lines = ["DIFFIE-HELLMAN KEY EXCHANGE", "=" * 70,
             f"Public prime p           : {short(r['p'])}",
             f"Public generator alpha   : {r['g']}",
             f"A's private value a      : {short(r['a'])}  (kept secret)",
             f"B's private value b      : {short(r['b'])}  (kept secret)",
             "-" * 70,
             f"A computes A = alpha^a mod p = {short(r['A'])}",
             f"B computes B = alpha^b mod p = {short(r['B'])}",
             "Only A and B (public values) are exchanged over the network.",
             "-" * 70,
             f"A computes S = B^a mod p     = {short(r['secret_A'])}",
             f"B computes S = A^b mod p     = {short(r['secret_B'])}",
             f"Shared secrets match        : {'YES - MATCH' if r['match'] else 'NO - NOT MATCH'}"]
    return "\n".join(lines)


def run_interactive(ask):
    print("\n1. Small numbers (easy to check by hand, e.g. p=23, alpha=5)")
    print("2. RFC 3526 2048-bit group with random private values")
    print("3. Man-in-the-middle attack simulation")
    choice = ask("Choose 1-3 [1]: ").strip() or "1"
    try:
        if choice == "1":
            p = int(ask("Prime p [23]: ").strip() or "23")
            g = int(ask("Generator alpha [5]: ").strip() or "5")
            a = int(ask("Private value a [6]: ").strip() or "6")
            b = int(ask("Private value b [15]: ").strip() or "15")
            print()
            print(format_report(exchange(p, g, a, b)))
        elif choice == "2":
            p, g = RFC3526_P_2048, RFC3526_G
            r = exchange(p, g, random_private(p), random_private(p))
            print()
            print(format_report(r))
        elif choice == "3":
            p, g, a, b, m = 23, 5, 6, 15, 13
            r = simulate_mitm(p, g, a, b, m)
            print(f"\np={p}, alpha={g}; Alice a={a}, Bob b={b}, Mallory m={m}")
            print(f"Alice sends A={r['A']}, Mallory replaces it with M={r['M']}")
            print(f"Bob sends   B={r['B']}, Mallory replaces it with M={r['M']}")
            print(f"Alice's key  = M^a mod p = {r['alice_key']}  | Mallory's copy = A^m mod p = {r['mallory_alice']}")
            print(f"Bob's key    = M^b mod p = {r['bob_key']}  | Mallory's copy = B^m mod p = {r['mallory_bob']}")
            print("Alice and Bob do NOT share a key with each other; Mallory can")
            print("decrypt, read and re-encrypt all traffic. Defence: authenticate the")
            print("public values (digital signatures / certificates, as in TLS).")
        else:
            print("[ERROR] Invalid choice.")
    except ValueError as err:
        print(f"[ERROR] {err}")
