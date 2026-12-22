"""
Module F: Diffie-Hellman Key Exchange Demonstration (CS-418 PBL)
Demonstrates public parameter validation (prime p, primitive root alpha/g),
independent public key computation, public-only exchange, shared secret
derivation, and security discussion on Man-in-the-Middle (MITM) attacks.
"""

from toolkit.utils import print_banner, print_subheading, prompt_int


def is_prime(n: int) -> bool:
    """Deterministic primality test suitable for educational prime sizes."""
    if n < 2:
        return False
    if n in (2, 3):
        return True
    if n % 2 == 0 or n % 3 == 0:
        return False
    i = 5
    while i * i <= n:
        if n % i == 0 or n % (i + 2) == 0:
            return False
        i += 6
    return True


def prime_factors(n: int) -> set[int]:
    """Return the set of distinct prime factors of n."""
    factors = set()
    d = 2
    while d * d <= n:
        while n % d == 0:
            factors.add(d)
            n //= d
        d += 1 if d == 2 else 2
    if n > 1:
        factors.add(n)
    return factors


def is_primitive_root(g: int, p: int) -> bool:
    """Check whether g is a primitive root modulo prime p."""
    if not is_prime(p) or not (1 < g < p):
        return False
    phi = p - 1
    for q in prime_factors(phi):
        if pow(g, phi // q, p) == 1:
            return False
    return True


def diffie_hellman_exchange(p: int, g: int, private_a: int, private_b: int) -> dict:
    """
    Perform Diffie-Hellman key agreement between Participant A and Participant B.
    Uses Python's built-in fast modular exponentiation `pow(base, exp, mod)`.
    """
    if not is_prime(p):
        raise ValueError(f"Parameter p={p} is not a prime number.")
    if not (1 < g < p):
        raise ValueError(f"Generator g={g} must satisfy 1 < g < p.")
    if not (1 <= private_a < p - 1):
        raise ValueError(f"Participant A private key must be in [1, {p - 2}].")
    if not (1 <= private_b < p - 1):
        raise ValueError(f"Participant B private key must be in [1, {p - 2}].")

    primitive = is_primitive_root(g, p)

    # Step 1: Independent public value calculation
    public_a = pow(g, private_a, p)
    public_b = pow(g, private_b, p)

    # Step 2: Public values exchanged over insecure channel; private keys remain secret
    # Step 3: Independent shared secret derivation
    shared_a = pow(public_b, private_a, p)
    shared_b = pow(public_a, private_b, p)

    return {
        "p": p,
        "g": g,
        "is_primitive_root": primitive,
        "private_a": private_a,
        "private_b": private_b,
        "public_a": public_a,
        "public_b": public_b,
        "shared_a": shared_a,
        "shared_b": shared_b,
        "match": shared_a == shared_b,
    }


def display_dh_result(res: dict) -> None:
    """Pretty-print the complete Diffie-Hellman key agreement trace."""
    print_subheading("Public Domain Parameters (Known to Everyone)")
    print(f"  Prime modulus (p)      : {res['p']}")
    print(f"  Primitive root (g/α)   : {res['g']}  (Verified primitive root: {'YES' if res['is_primitive_root'] else 'NO - warning'})")

    print_subheading("Private Keys (Kept Secret on Each Host)")
    print(f"  Participant A (Amin Campus)   private key a = {res['private_a']}")
    print(f"  Participant B (Saleem Campus) private key b = {res['private_b']}")

    print_subheading("Public Values Exchanged Over Network")
    print(f"  A computes Y_A = g^a mod p = {res['g']}^{res['private_a']} mod {res['p']} = {res['public_a']}")
    print(f"  B computes Y_B = g^b mod p = {res['g']}^{res['private_b']} mod {res['p']} = {res['public_b']}")
    print(f"  --> Network Transmission: A sends Y_A = {res['public_a']} to B; B sends Y_B = {res['public_b']} to A.")
    print("      (Note: Neither private keys nor the shared secret are ever transmitted!)")

    print_subheading("Independent Shared Secret Derivation")
    print(f"  A computes K_A = (Y_B)^a mod p = {res['public_b']}^{res['private_a']} mod {res['p']} = {res['shared_a']}")
    print(f"  B computes K_B = (Y_A)^b mod p = {res['public_a']}^{res['private_b']} mod {res['p']} = {res['shared_b']}")
    print(f"  Verification Result: {'MATCH - Both parties derived identical shared secret!' if res['match'] else 'MISMATCH!'}")

    print_subheading("Security Observation: Man-in-the-Middle (MITM) Risk")
    print("  * Diffie-Hellman is a KEY-AGREEMENT protocol, NOT an encryption algorithm itself.")
    print("    The derived shared secret is typically fed into a KDF to key AES/HMAC.")
    print("  * Unauthenticated Diffie-Hellman is vulnerable to Man-in-the-Middle (MITM)")
    print("    attacks: an active attacker (Mallory) can intercept Y_A and Y_B and establish")
    print("    separate shared secrets with A and B. Production protocols (TLS, IPsec, SSH)")
    print("    prevent MITM by authenticating public values with digital signatures / X.509 certificates.")


def run_demo() -> list[dict]:
    """Run two Diffie-Hellman test cases (classic small prime + larger prime)."""
    print_banner(
        "MODULE F: DIFFIE-HELLMAN KEY EXCHANGE DEMONSTRATION",
        "Public Key Agreement Over an Insecure Channel"
    )
    cases = [
        ("Case 1 (Textbook Verification)", 23, 5, 6, 15),
        ("Case 2 (TUF Campus Link Simulation)", 353, 3, 97, 233),
    ]
    results = []
    for title, p, g, a, b in cases:
        print(f"\n>>> {title}")
        res = diffie_hellman_exchange(p, g, a, b)
        display_dh_result(res)
        results.append(res)
    return results


def interactive_menu() -> None:
    """Interactive CLI menu for Module F."""
    while True:
        print_banner(
            "MODULE F: DIFFIE-HELLMAN KEY EXCHANGE",
            "Establish a shared secret without transmitting it directly"
        )
        print("  1. Run built-in Diffie-Hellman demonstrations (2 test cases)")
        print("  2. Enter custom parameters (prime p, primitive root g, private keys a & b)")
        print("  0. Back to Main Menu")

        choice = input("\nSelect an option [0-2]: ").strip()
        try:
            if choice == "1":
                run_demo()
            elif choice == "2":
                p = prompt_int("Enter public prime p", default=353, min_val=5)
                g = prompt_int("Enter primitive root g (alpha)", default=3, min_val=2, max_val=p - 1)
                a = prompt_int("Enter Participant A private key a", default=97, min_val=1, max_val=p - 2)
                b = prompt_int("Enter Participant B private key b", default=233, min_val=1, max_val=p - 2)
                res = diffie_hellman_exchange(p, g, a, b)
                display_dh_result(res)
            elif choice == "0":
                return
            else:
                print("  [!] Invalid selection. Choose 0-2.")
        except Exception as exc:
            print(f"  [!] Error: {exc}")
