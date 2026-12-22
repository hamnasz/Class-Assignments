"""
===============================================================================
  Design and Implementation of a Secure University Information Environment
  The University of Faisalabad (TUF) — Amin & Saleem Campuses
  Course: Information Security (CS-418) | Program: BSAI-7A
===============================================================================
Main Menu Entry Point for the Modular Python Security Toolkit.
Run with: python main.py
"""

import sys
from toolkit.utils import print_banner
from toolkit import (
    module_a_wireshark,
    module_b_hashing,
    module_c_ciphers,
    module_d_des_round,
    module_e_des_keygen,
    module_f_diffie_hellman,
)


def run_all_demos() -> None:
    """Run every module's standardized demonstration sequentially."""
    module_a_wireshark.run_demo()
    module_b_hashing.run_demo()
    module_c_ciphers.run_demo()
    module_d_des_round.run_demo()
    module_e_des_keygen.run_demo()
    module_f_diffie_hellman.run_demo()


def main() -> None:
    """Display the main interactive menu and dispatch to selected modules."""
    while True:
        print_banner(
            "TUF SECURE UNIVERSITY INFORMATION ENVIRONMENT — CS-418 TOOLKIT",
            "The University of Faisalabad (Amin & Saleem Campuses) | Academic Simulation"
        )
        print("  [1] Module A — Wireshark Traffic Analysis (Authorized Campus PCAP)")
        print("  [2] Module B — Hashing & Integrity Verification (SHA-512, MD5, CRC32)")
        print("  [3] Module C — Classical Ciphers (Caesar, Columnar Transposition, Playfair)")
        print("  [4] Module D — DES Round Function Demonstration (32->48->48->32->32)")
        print("  [5] Module E — DES Sub-key Generation Demonstration (16 Rounds)")
        print("  [6] Module F — Diffie-Hellman Key Exchange Demonstration")
        print("  [7] Run Full Automated Demonstration (All Modules A-F)")
        print("  [0] Exit")

        choice = input("\nSelect a module [0-7]: ").strip()
        if choice == "1":
            module_a_wireshark.interactive_menu()
        elif choice == "2":
            module_b_hashing.interactive_menu()
        elif choice == "3":
            module_c_ciphers.interactive_menu()
        elif choice == "4":
            module_d_des_round.interactive_menu()
        elif choice == "5":
            module_e_des_keygen.interactive_menu()
        elif choice == "6":
            module_f_diffie_hellman.interactive_menu()
        elif choice == "7":
            run_all_demos()
        elif choice == "0":
            print("\nExiting TUF Information Security Toolkit. Stay secure!")
            sys.exit(0)
        else:
            print("  [!] Invalid option. Please enter a number from 0 to 7.")


if __name__ == "__main__":
    main()
