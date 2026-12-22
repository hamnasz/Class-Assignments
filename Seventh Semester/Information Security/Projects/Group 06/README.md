# Design and Implementation of a Secure University Information Environment
**The University of Faisalabad (TUF) — Amin & Saleem Campuses**  
**Course:** Information Security (CS-418) | **Program:** BSAI-7A | **Semester PBL Project**

---

## Project Structure

```text
PBL/
├── main.py                                   # Interactive menu-driven CLI (Modules A–F)
├── run_all_tests.py                          # Automated verification suite (Tests T1–T8)
├── Report_1_Requirements_and_Design.docx     # Initial Report (Requirements, Resources, Design)
├── Report_2_Final_Project_Documentation.docx # Final Report (Implementation, Tests, Screenshots, Guide)
├── captures/
│   └── tuf_campus_traffic.pcap               # Authorized 23-packet simulated campus capture
├── sample_data/
│   ├── tuf_notice_original.txt               # Safe academic notice (original)
│   └── tuf_notice_tampered.txt               # 1-byte modified copy (avalanche demo)
├── screenshots/                              # Diagrams & genuine module execution screenshots
└── toolkit/
    ├── __init__.py
    ├── utils.py                              # Shared input validation & formatting helpers
    ├── module_a_wireshark.py                 # Module A: Wireshark / tshark display filter analysis
    ├── module_b_hashing.py                   # Module B: SHA-512, MD5, CRC32 & avalanche check
    ├── module_c_ciphers.py                   # Module C: Caesar, Columnar Transposition, Playfair
    ├── module_d_des_round.py                 # Module D: DES Round Function (32->48->48->32->32)
    ├── module_e_des_keygen.py                # Module E: DES Sub-key Generation (16 Rounds)
    └── module_f_diffie_hellman.py            # Module F: Diffie-Hellman Key Exchange
```

---

## Quick Start

1. **Run the Interactive Toolkit** (no extra pip dependencies required — Python 3 standard library only):
   ```powershell
   cd "D:\University\Information Security\PBL"
   python main.py
   ```
2. **Run the Automated T1–T8 Verification Suite**:
   ```powershell
   python run_all_tests.py
   ```
3. **Inspect the Capture in Wireshark GUI**:
   Open `captures\tuf_campus_traffic.pcap` in Wireshark and test display filters such as:
   - `http`
   - `dns`
   - `ip.addr == 192.168.10.25`
   - `tcp.port == 80`
   - `http.response.code == 200`
   - `tcp.flags.syn == 1 and tcp.flags.ack == 0`
   - `arp or icmp`
   - `dhcp`

---

## Note Before Submission
Open `Report_1_Requirements_and_Design.docx` and `Report_2_Final_Project_Documentation.docx` and replace `[Group Partner Name] (2023-BS-AI-XXX)` on the Title Page with your second group member's name and registration number.
