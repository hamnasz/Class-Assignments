# Secure University Information Environment

**The University of Faisalabad (TUF) - Information Security (CS-418) Semester Project**

Group: Manan Tanveer (2023-BS-AI-173), Haziq Mustafa (2023-BS-AI-181), Daniyal (2023-BS-AI-183), Hassan Shahbaz (2023-BS-AI-159)

A menu-driven Python toolkit that demonstrates the CS-418 lab topics: Wireshark traffic analysis, hashing and integrity verification, classical ciphers, the DES round function, DES sub-key generation, and Diffie-Hellman key exchange. Every module shows its intermediate steps so results can be checked by hand.

> **Educational use only.** Classical ciphers, MD5, CRC32 and DES are **not** secure for real data. Analyse only your own traffic, instructor-provided captures, or the synthetic sample included here.

---

## 1. Features

| Menu | Module | What it does |
|---|---|---|
| 1 | A - Wireshark Traffic Analysis | Reads `.pcap` / `.pcapng`, prints the Wireshark packet list (No., Time, Source, Destination, Protocol, Length, Info), evaluates Wireshark-style display filters (protocol, IP, CIDR, port, `&&` `||` `!`, HTTP method/response code, TCP flags), statistics, packet details |
| 2 | B - Hashing & Integrity | SHA-512, MD5, CRC32 of text or files; MATCH / NOT MATCH; one-byte modified copy; avalanche effect (bits changed) |
| 3 | C - Caesar Cipher | Encrypt/decrypt with any integer shift, letter arithmetic, brute-force attack |
| 4 | C - Columnar Transposition | Matrix, column reading order, X padding, encrypt/decrypt |
| 5 | C - Playfair | 5x5 square (I/J combined), X/Q fillers, digraph rules, encrypt/decrypt |
| 6 | D - DES Round Function | Expansion E (32->48), XOR with round key, 8 S-boxes (48->32), permutation P; full 16-round DES checked against standard test vectors |
| 7 | E - DES Sub-key Generation | PC-1, C0/D0, circular shifts, PC-2, all 16 round keys |
| 8 | F - Diffie-Hellman | Small-number and 2048-bit (RFC 3526) exchanges, parameter validation, man-in-the-middle simulation |
| 9 | Demonstration | Runs every module with sample inputs |
| T | Tests | Runs the 56 automated unit tests |

## 2. Folder Structure

```
secure_university_environment/
|-- main.py                      Menu, --demo and --test
|-- requirements.txt             Standard library only (optional extras listed)
|-- README.md
|-- modules/
|   |-- wireshark_analysis.py    Module A
|   |-- hashing.py               Module B
|   |-- caesar_cipher.py         Module C
|   |-- columnar_transposition.py
|   |-- playfair_cipher.py
|   |-- des_round.py             Module D (+ full DES for verification)
|   |-- des_key_generation.py    Module E
|   |-- des_tables.py            Standard DES tables (FIPS 46-3)
|   |-- bitutils.py              Permute / XOR / shift helpers
|   |-- diffie_hellman.py        Module F
|   `-- demo.py                  Non-interactive demonstration
|-- tests/                       56 unittest cases
|-- tools/
|   |-- generate_sample_pcap.py  Re-creates the synthetic capture
|   `-- run_test_cases.py        Runs TC-xx cases -> docs/TESTING.md
|-- sample_data/
|   |-- tuf_sample_traffic.pcap  Synthetic TUF lab capture (43 packets)
|   |-- student_record.txt       Original test file
|   |-- student_record_copy.txt  Identical copy
|   `-- student_record_modified.txt   One character changed (A -> B)
|-- diagrams/                    8 PNG diagrams (+ Graphviz sources in src/)
|-- docs/                        TESTING.md, test logs, demo output, screenshot checklist
`-- screenshots/                 Put your screenshots here
```

## 3. Requirements and Installation

- **Python 3.8 or later.** Windows: download from python.org and tick **"Add python.exe to PATH"**.
- **No packages need to be installed.** The application uses only the Python standard library (`hashlib`, `zlib`, `struct`, `ipaddress`, `re`, `secrets`, `unittest`).
- Optional: `pip install -r requirements.txt` installs `pytest` (alternative test runner) and `cryptography` (enables one extra test that cross-checks our DES against an independent implementation).
- **Wireshark** (with Npcap on Windows) for the GUI part of Module A.

```
cd secure_university_environment
python --version
```

On some Windows systems use `py` instead of `python`.

## 4. Running

```
python main.py            # interactive menu
python main.py --demo     # run all modules with sample inputs
python main.py --test     # run the automated tests
```

At every prompt, pressing **Enter** uses the default example value shown in `[brackets]`. Invalid input prints an `[ERROR]` message and returns to the menu; Ctrl+C also returns to the menu.

## 5. Using Each Module (with example inputs and outputs)

**1 - Wireshark.** Press Enter to load `sample_data/tuf_sample_traffic.pcap` (or type the path of your own authorised capture). Then: `1` packet list, `2` type a filter, `3` run the 12 recommended filters, `4` statistics, `5` packet details, `0` back.

```
Display filter: tcp.flags.syn == 1 && tcp.flags.ack == 0
3 of 43 packets match ...   (packets 15, 31, 35)
```

Other examples: `tcp` (27), `dns` (4), `ip.addr == 192.168.10.50` (31), `tcp.port == 80` (25), `arp || icmp` (8), `!(arp || dns || dhcp)` (31), `http.request.method == "GET"` (3), `http.response.code == 404` (packet 23), `tcp.flags.reset == 1` (1), `ip.addr == 192.168.10.0/24` (37).

The same file opens in Wireshark (File > Open); the "Displayed:" count in the status bar should equal the count from the program.

**2 - Hashing.** Option 2 with defaults compares `student_record.txt` with `student_record_modified.txt`:

```
Integrity result:
  SHA-512 : NOT MATCH
  MD5     : NOT MATCH
  CRC32   : NOT MATCH
=> The file has been MODIFIED (integrity check failed).
```

Option 3 (avalanche): `Grade: A` vs `Grade: B` -> 269 of 512 SHA-512 bits changed (52.5%).

**3 - Caesar.** `ATTACKATDAWN`, shift `3` -> `DWWDFNDWGDZQ`.

**4 - Columnar Transposition.** `WE ARE DISCOVERED FLEE AT ONCE`, keyword `ZEBRAS` -> `EVLNXACDTXESEAXROFOXDEECXWIREE` (5 padding X).

**5 - Playfair.** `Hide the gold in the tree stump`, keyword `PLAYFAIR EXAMPLE` -> `BMODZBXDNABEKUDMUIXMMOUVIF`. Convention: I/J share a cell, X splits doubled letters (Q if the letter is X), X pads odd length.

**6 - DES Round Function.** Option 1, press Enter twice (R = `F0AAF0AA`, K = K1 of key `133457799BBCDFF1`):

```
Stage lengths: 32 -> 48 -> 48 -> 32 -> 32 bits
f(R, K) = 0010 0011 0100 1010 1010 1001 1011 1011  hex 234AA9BB
```

Option 2 verifies full DES: key `133457799BBCDFF1`, plaintext `0123456789ABCDEF` -> `85E813540F0AB405` (PASS).

**7 - DES Key Generation.** Press Enter for key `133457799BBCDFF1` -> K1 = `1B02EFFC7072`, ..., K16 = `CB3D8B0E17F5`; C16 = C0 and D16 = D0.

**8 - Diffie-Hellman.** Option 1 with defaults: p = 23, alpha = 5, a = 6, b = 15 -> A = 8, B = 19, both secrets = 2 (MATCH). Option 2 uses the 2048-bit RFC 3526 group with random private values. Option 3 shows Mallory ending up with a different key for each side.

## 6. Testing

```
python main.py --test                 # 56 unit tests (or: python -m unittest discover -s tests -v)
python tools/run_test_cases.py        # documented test cases TC-xx -> docs/TESTING.md
python main.py --demo > docs/demo_output.txt
```

Tests use published reference values: SHA-512/MD5 of "abc" (FIPS 180-4, RFC 1321), CRC-32 check value, standard DES test vectors and the intermediate values of Grabbe's DES example, Wikipedia Playfair/transposition examples, and textbook Diffie-Hellman values. Latest results: **56/56 unit tests OK; 44 documented cases passed, 0 failed, 2 pending** (the pending ones are the manual Wireshark GUI checks). See `docs/TESTING.md`.

## 7. The Sample Capture

`sample_data/tuf_sample_traffic.pcap` is **synthetic**: it was generated by `tools/generate_sample_pcap.py`; no real network was monitored. It simulates a private lab network (192.168.10.0/24) with DHCP, ARP, DNS, ICMP, TCP handshakes, HTTP GET (200 and 404), a clear-text HTTP POST login (with a fake password, to show why HTTPS is needed), a TCP RST from closed port 443, and FIN teardown.

## 8. Limitations

- Classical ciphers, MD5, CRC32 and DES are for learning only. DES works on a single 64-bit block (no modes of operation or padding).
- Diffie-Hellman is unauthenticated (vulnerable to MITM by design, to demonstrate the risk); primitive roots are verified only for p up to 10^12.
- Module A decodes a limited set of protocols, supports a subset of Wireshark's filter syntax, shows raw TCP sequence numbers and cannot capture live traffic (use Wireshark for that).
- Playfair `remove_fillers()` is best-effort; the prepared plaintext is always recovered exactly.
- Columnar decryption without a known pad count removes trailing X letters automatically.
- Automated tests were run on a Linux development machine; run `python main.py --test` on your own Windows laptop before the demonstration.
- Do not open and re-save the `sample_data/*.txt` files in an editor: changed line endings change their hashes.
