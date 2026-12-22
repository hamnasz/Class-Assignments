# TUF Security Toolkit

CS-418 Information Security semester project, The University of Faisalabad (BSAI-7A)

- Hafiza Tehreem (2023-BS-AI-026)
- Amna Shehzad (2023-BS-AI-027)
- Instructor: Mr. Shakeel

A Tkinter application that demonstrates hashing, classical ciphers, DES round-function and
sub-key generation, and Diffie-Hellman key exchange. All of it is for learning only.

## Requirements

- Windows 10/11 (also runs on Linux/macOS)
- Python 3.8 or newer from https://www.python.org. Tkinter comes with the standard Windows installer.
- No extra packages. The toolkit uses only the Python standard library (`hashlib`, `zlib`, `tkinter`, `unittest`).

## Folder structure

```
TUF_Security_Toolkit/
├── main.py              Tkinter GUI (start here)
├── modules/
│   ├── hashing.py       Module B - SHA-512, MD5, CRC32, comparison
│   ├── classical.py     Module C - Caesar, Columnar Transposition, Playfair
│   ├── des_demo.py      Modules D and E - DES round function, sub-key generation
│   └── dh.py            Module F - Diffie-Hellman key exchange
├── tests/
│   └── test_toolkit.py  Automated tests (17 test cases)
└── README.md
```

## How to run

1. Open Command Prompt in the `TUF_Security_Toolkit` folder.
   (In File Explorer, type `cmd` in the address bar and press Enter.)
2. Start the application:

   ```
   python main.py
   ```

3. Run the automated tests (optional):

   ```
   python -m unittest discover -s tests -v
   ```

## Using each module

| Tab | What to do |
|---|---|
| A. Wireshark | Lists the display filters used in the report. Open the capture in Wireshark and type a filter in the filter bar. |
| B. Hashing | Type a message. **Generate Hashes** shows SHA-512, MD5 and CRC32. **Compare with Unchanged Copy** shows MATCH. **Modify One Character and Compare** changes the character at the given position and shows NOT MATCH. **Compare Two Files...** checks two files. |
| C. Classical Ciphers | Choose a cipher, enter text and key (shift number for Caesar, keyword for the others). Use **Encrypt**, **Decrypt** or **Encrypt then Decrypt (Round Trip)**. |
| D. DES Round | Enter a 32-bit binary right half and a 48-bit binary round key (spaces allowed), then click **Run Round Function**. |
| E. DES Sub-keys | Enter a 64-bit key as 16 hex digits and the number of rounds (1-16), then click **Generate Sub-keys**. |
| F. Diffie-Hellman | Enter p, alpha and the two private values, then click **Run Key Exchange**. |

Invalid input (wrong bit length, non-prime p, etc.) shows an error message and the program keeps running.

## Conventions

- **Caesar:** only letters are shifted. Case, digits, spaces and punctuation stay unchanged.
- **Columnar Transposition:** follows the Lab 7 code. All characters are kept, and the last row is padded with `X`. Columns are read in alphabetical order of the keyword; repeated letters are read left to right. Decryption removes trailing `X`.
- **Playfair:** letters only, J is treated as I, and the filler is `X` (`Q` when the repeated or last letter is itself X). Decryption shows the prepared plaintext with fillers kept.
- **DES tables:** the standard tables from FIPS PUB 46-3, the same ones used in the lab manual.

## Security note

Caesar, Columnar, Playfair and DES are not secure for real data. MD5 and CRC32 are not suitable for
password storage or protection against attackers. Diffie-Hellman without authentication is open to
man-in-the-middle attacks.
