#!/usr/bin/env python3
"""Builds Report 1 and Report 2 (.docx) from the real program output, test results and screenshots."""
import json
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
sys.path.insert(0, ROOT)
sys.path.insert(0, HERE)

from docx.shared import Pt, Inches, RGBColor                         # noqa: E402
from docx_helpers import Doc, title_page, pdf_page_texts, find_pages  # noqa: E402
from modules import pcap_analysis as pa                               # noqa: E402
from modules import des_keygen as dk                                  # noqa: E402
from modules import des_round as dr                                   # noqa: E402
from modules import diffie_hellman as dh                              # noqa: E402

SHOT = os.path.join(ROOT, "screenshots")
DIA = os.path.join(HERE, "diagrams")
OUTDIR = os.path.join(ROOT, "docs")
PCAP = os.path.join(ROOT, "sample_data", "tuf_sample_capture.pcap")
TESTS = json.load(open(os.path.join(ROOT, "tests", "test_results.json")))

TITLE_ROWS = [
    ("Course", "Information Security (CS-418)"),
    ("Project title", "Design and Implementation of a Secure University Information Environment"),
    ("Group members", "[Student Name 1]   [Student Name 2]"),
    ("Registration numbers", "[Reg. No. 1]   [Reg. No. 2]"),
    ("Section", "BSAI-7A / BSAI-7C   (Amin Campus / Saleem Campus - delete as applicable)"),
    ("Instructor", "[Instructor Name]"),
    ("Submission date", "{date}"),
]


def shots(doc, tag, module, terminal_hint, web_hint):
    """Two empty screenshot boxes for a module: terminal run and web-UI run."""
    doc.shot_box(f"{tag}-T", f"{module} - running in the terminal (python3 main.py)", terminal_hint)
    doc.shot_box(f"{tag}-W", f"{module} - running in the web front-end (python3 webapp.py)", web_hint)


def S(name):
    return os.path.join(SHOT, name)


def D(name):
    return os.path.join(DIA, name)


# =============================================================================================
# REPORT 1
# =============================================================================================
def build_report1(pages=None):
    doc = Doc("TUF | CS-418 Information Security | Report 1")
    title_page(doc, "SEMESTER PROJECT  -  REPORT 1",
               "Requirements Analysis, Available Resources and Proposed Security Design",
               "Design and Implementation of a Secure University Information Environment",
               [(k, v.format(date="21 December 2026 (Initial Report)")) for k, v in TITLE_ROWS])
    doc.h(1, "Table of Contents", page_break=True)
    doc.toc.pop()          # the heading itself is not listed
    doc.toc_placeholder()

    # ---------------------------------------------------------------------------------------
    doc.h(1, "1. Introduction", page_break=True)
    doc.p("Universities store and exchange information that matters a great deal to the people who depend on them: "
          "student records, faculty details, examination material, research documents and administrative data. This "
          "information is created, stored and moved by computers, applications and network connections. If it is "
          "modified, exposed or made unavailable at the wrong moment, the university faces privacy, integrity and "
          "availability problems - a leaked question paper, an altered result or an exam-week portal outage each "
          "damage trust in the institution.", align="justify")
    doc.p("This project designs and implements a small, educational information-security environment for The "
          "University of Faisalabad (TUF). It combines two kinds of practical work from the CS-418 laboratory manual: "
          "(1) examining network traffic with Wireshark, and (2) a Python security toolkit that demonstrates hashing, "
          "classical ciphers, the internal stages of DES, and Diffie-Hellman key agreement.", align="justify")
    doc.p("The project is an academic simulation. All work uses only the group's own devices, instructor-provided "
          "sample data, or networks for which permission has been given. No real student data, credentials or "
          "university systems are involved.", align="justify")
    doc.p("**Purpose of Report 1.** This report establishes the requirements, available resources and proposed design. "
          "Report 2 documents the implemented toolkit, its test results and the supporting evidence.", align="justify")

    doc.h(1, "2. Project Objectives")
    doc.p("The project has seven objectives. For each one the table states how its achievement will be shown at the "
          "final demonstration.", keep=True)
    doc.table(["#", "Objective", "Evidence of achievement"], [
        ["O1", "Understand the security goals of confidentiality, integrity and availability (CIA).",
         "CIA mapping in Section 3.1; security observations in Report 2."],
        ["O2", "Analyse captured network packets and apply Wireshark display filters.",
         "Packet-list screenshots for at least five filters (Module A)."],
        ["O3", "Calculate and compare file or message hash values to demonstrate integrity checking.",
         "MATCH / NOT MATCH output for unchanged and modified input (Module B)."],
        ["O4", "Implement and test Caesar, Columnar Transposition and Playfair cipher operations.",
         "Plaintext, key, intermediate steps, ciphertext and recovered plaintext (Module C)."],
        ["O5", "Demonstrate the DES round function and DES sub-key generation for learning purposes.",
         "Stage-by-stage binary output with bit lengths (Modules D and E)."],
        ["O6", "Implement Diffie-Hellman key agreement and show that both parties derive the same secret.",
         "Public values and matching shared keys; man-in-the-middle demonstration (Module F)."],
        ["O7", "Document results, limitations and security observations.",
         "Report 2 sections on testing, observations and limitations."],
    ], [0.5, 3.4, 2.4], align_center_cols=(0,))

    # ---------------------------------------------------------------------------------------
    doc.h(1, "3. Requirements Analysis")
    doc.p("Requirements are divided into functional requirements (what the system does) and non-functional "
          "requirements (how well, and under what rules, it does it). Each requirement is traceable to a module "
          "(Section 5) and to a test (Section 7).")

    doc.h(2, "3.1 Security goals and the university context")
    doc.p("The CIA triad gives the project its vocabulary. The table links typical university assets to the goal that "
          "matters most for them and to the toolkit module that demonstrates a related technique.", keep=True)
    doc.table(["University asset", "Main threat", "Security goal", "Demonstrated by"], [
        ["Student records, results", "Unauthorised reading of private data", "Confidentiality",
         "Module C / D (ciphers, DES concepts)"],
        ["Examination papers in transit", "Interception on the network", "Confidentiality",
         "Module A (traffic analysis), Module F (key agreement)"],
        ["Result sheets, notices, circulars", "Silent modification", "Integrity", "Module B (hash comparison)"],
        ["Software and document downloads", "Corruption or tampering", "Integrity", "Module B (SHA-512, MD5, CRC32)"],
        ["Online portal and timetable system", "Outage or overload in exam week", "Availability",
         "Module A (spotting abnormal traffic such as repeated SYN or RST packets)"],
        ["Secure sessions between users and servers", "Impersonation, man-in-the-middle", "Authentication / confidentiality",
         "Module F (unauthenticated DH and its weakness)"],
    ], [1.7, 1.7, 1.3, 1.6], size=9)

    doc.h(2, "3.2 Functional requirements")
    doc.table(["ID", "The system must ...", "Module", "Test"], [
        ["FR1", "Allow a user to enter text (or a file) and generate its hash with SHA-512 and MD5; CRC32 may be included as an additional checksum.", "B", "T2"],
        ["FR2", "Compare two hash values and report whether the content appears unchanged (MATCH / NOT MATCH).", "B", "T2"],
        ["FR3", "Provide encryption and decryption demonstrations for the Caesar, Columnar Transposition and Playfair ciphers.", "C", "T3-T5"],
        ["FR4", "Demonstrate the DES round function: 32-bit expansion to 48 bits, XOR with the round key, S-box substitution and permutation.", "D", "T6"],
        ["FR5", "Demonstrate DES key generation: PC-1 parity drop, two 28-bit halves, circular left shifts and PC-2 compression to round sub-keys.", "E", "T7"],
        ["FR6", "Implement Diffie-Hellman key exchange using public parameters and two private values, and compare the shared keys computed by both participants.", "F", "T8"],
        ["FR7", "Use a captured (or instructor-approved) packet capture in Wireshark and apply protocol, port, IP-address, HTTP/response-code and TCP-flag filters as appropriate.", "A", "T1"],
        ["FR8", "Display understandable outputs that allow the instructor to verify the results.", "All", "T1-T8"],
        ["FR9", "(Optional enhancement) Offer the same six modules through a browser-based front-end that runs on the user's own computer and reuses the same module code.", "Web UI", "T1-T8 (same modules)"],
    ], [0.5, 4.2, 0.8, 0.8], size=9.5, align_center_cols=(0, 2, 3))

    doc.h(2, "3.3 Non-functional requirements")
    doc.table(["ID", "Quality", "Requirement", "How it will be verified"], [
        ["NFR1", "Usability", "A clear menu (terminal) and an optional browser interface with one tab per module, pre-filled example inputs and readable output.", "Menu and web-interface walk-through during the demonstration."],
        ["NFR2", "Reliability", "Valid inputs give repeatable results; invalid inputs are handled without crashing.", "Repeat-run tests and invalid-input tests (non-hex key, composite p, empty keyword, missing file)."],
        ["NFR3", "Security / ethics", "No capturing, scanning, decrypting or testing of traffic or systems without permission.", "Only the sample capture and own test data are used; declaration in Report 2."],
        ["NFR4", "Maintainability", "One function or module per security feature, with comments.", "Source-code structure (one Python module per feature)."],
        ["NFR5", "Performance", "Runs on an ordinary student computer without special hardware.", "Every demonstration completes in well under a second on a laptop."],
        ["NFR6", "Documentation", "Report explains design, algorithms, test cases, outputs and known limitations.", "Report 2 structure and test table."],
    ], [0.55, 1.05, 2.6, 2.1], size=9.5, align_center_cols=(0,))

    doc.h(2, "3.4 Constraints and assumptions")
    doc.bullets([
        "**Group size and time:** two students; Report 1 due 21 December 2026 and the final project on 22 December 2026.",
        "**Tools:** Python 3 standard library only for the toolkit, so it runs on any lab computer without installation.",
        "**Data:** only non-sensitive, invented sample data is used. The sample packet capture is generated by a script "
        "from reserved/private addresses; the group may substitute its own authorised capture.",
        "**Algorithms:** classical ciphers, DES, MD5 and CRC32 are included for learning. They are not suitable for protecting real confidential information.",
    ])

    # ---------------------------------------------------------------------------------------
    doc.h(1, "4. Available Resources")
    doc.h(2, "4.1 Hardware resources")
    doc.bullets([
        "Desktop computer or laptop for development and testing.",
        "Network interface and an authorised network connection for Wireshark packet capture.",
        "A web browser (Chrome, Edge or Firefox) on the same computer for the optional front-end.",
        "USB storage or a project folder for source code, test files and screenshots.",
    ])
    doc.h(2, "4.2 Software resources")
    doc.table(["Resource", "Use in the project"], [
        ["Python 3", "Implementation of all cryptographic demonstrations and the menu program."],
        ["Visual Studio Code / IDLE / PyCharm", "Editing, running and debugging the code."],
        ["Wireshark", "Packet capture and traffic analysis; display filters."],
        ["Python standard library (hashlib, zlib, struct, re, itertools ...)", "Hashing, CRC32, pcap parsing, filter parsing. No third-party package is needed to run the toolkit."],
        ["Web browser + HTML/CSS/JavaScript (no external libraries)", "Optional front-end served locally by Python's built-in http.server module."],
        ["Word processor", "Preparation of Report 1, Report 2 and the user guide."],
    ], [2.6, 3.7])
    doc.p("Python 3 and Wireshark are recommended because they directly support the practical activities in the "
          "CS-418 lab manual.")
    doc.h(2, "4.3 Data resources and project plan")
    doc.table(["Date", "Activity", "Output"], [
        ["16 Dec 2026", "Read the project brief; set up the folder structure; identify requirements", "This report (draft)"],
        ["16-18 Dec", "Implement Modules B, C, F; prepare the Wireshark capture and filters", "Working code, first screenshots"],
        ["18-20 Dec", "Implement Modules D and E; build the test suite", "Test table T1-T8"],
        ["21 Dec 2026", "Submit Report 1", "Report 1"],
        ["21-22 Dec", "Final testing, screenshots, user guide, Report 2", "Documentation"],
        ["22 Dec 2026", "Submit final running project with documentation and demonstrate", "Code + Report 2"],
    ], [1.1, 3.6, 1.6], size=9.5)

    # ---------------------------------------------------------------------------------------
    doc.h(1, "5. Proposed Security Design")
    doc.p("The proposed design is a modular security toolkit supported by a controlled traffic-analysis activity. Each "
          "module performs one task and produces evidence that can be checked during the final demonstration. A "
          "menu-driven program lets the instructor select and test each module independently.", align="justify")
    doc.image(D("architecture.png"), "Figure 1: Modular architecture of the TUF security toolkit", 6.2)

    doc.h(2, "5.1 Module A - Traffic analysis (Wireshark)")
    doc.p("Students capture packets from their own computer or use a supplied sample capture file. They identify the "
          "packet number, time, source, destination, protocol, length and information fields, then apply display filters: "
          "protocol filters, IP-address filters, port filters, logical OR / NOT filters, HTTP-related and response-code "
          "filters, and TCP SYN / ACK flag filters when the capture contains matching traffic.", align="justify")
    doc.bullets([
        "**Input:** a .pcap file (own capture or instructor sample) and a display-filter expression.",
        "**Processing:** the packet list is decoded; the filter selects matching packets. A companion Python viewer "
        "reproduces the same filters so the instructor can verify Wireshark results.",
        "**Output:** packet table and an explanation of what each filter reveals.",
        "**Safety:** only authorised traffic is captured; protocols are reported only when actually present in the capture.",
    ])
    doc.h(2, "5.2 Module B - Hashing and integrity")
    doc.p("The module accepts a message or a test file and calculates SHA-512 and MD5 values (and optionally CRC32). "
          "The user changes one character, or modifies a copy of a test file, and the hash is calculated again. The "
          "values are compared and the avalanche effect and purpose of integrity checking are explained. MD5 and "
          "CRC32 are presented as learning demonstrations, not as secure password-storage or modern security choices.",
          align="justify")
    doc.h(2, "5.3 Module C - Classical ciphers")
    doc.p("Caesar, Columnar Transposition and Playfair ciphers are demonstrated with the plaintext, key, intermediate "
          "steps, ciphertext and recovered plaintext shown for each. For Playfair the design includes the 5x5 key "
          "matrix, letter pairing, repeated-letter handling and a fixed I/J convention (every J is treated as I).",
          align="justify")
    doc.h(2, "5.4 Module D - DES round function")
    doc.p("Using binary strings and the standard tables, the module shows the DES f-function stages: expansion of the "
          "32-bit right half to 48 bits, XOR with a 48-bit round key, S-box substitution of eight 6-bit blocks to 32 "
          "bits, and the final (P) permutation. The bit length after every stage is printed.", align="justify")
    doc.image(D("des_round.png"), "Figure 2: DES round function with bit lengths (planned design)", 6.0)
    doc.h(2, "5.5 Module E - DES sub-key generation")
    doc.p("From a 64-bit key the module applies PC-1 (dropping the parity bits to give 56 bits), splits the result into "
          "two 28-bit halves, applies the round-dependent circular left shifts and compresses with PC-2 to a 48-bit "
          "sub-key. All 16 rounds are generated. DES is included for educational study only and must not be presented "
          "as suitable for protecting modern sensitive data.", align="justify")
    doc.h(2, "5.6 Module F - Diffie-Hellman key exchange")
    doc.p("The module uses a public prime p and primitive root alpha, two private values and the corresponding public "
          "values to calculate a shared secret independently at both ends, then confirms that the two secrets match. "
          "The report will explain that Diffie-Hellman is a key-agreement method (not an encryption algorithm) and "
          "that the unauthenticated version is vulnerable to a man-in-the-middle attack; the design therefore also "
          "includes a short demonstration of that attack.", align="justify")
    doc.image(D("diffie_hellman.png"), "Figure 3: Diffie-Hellman exchange (planned design)", 5.6)

    doc.h(2, "5.7 Optional browser front-end")
    doc.p("To make the toolkit easier to demonstrate, the design adds a thin web front-end on top of the same modules. "
          "A small Python program (`webapp.py`, standard library only) starts a server that listens on the user's own "
          "computer (127.0.0.1) and serves one HTML page (`web/index.html`). The page has a tab for each module "
          "(A-F) and one for the automated tests. When the user presses a button, the page sends the inputs to the "
          "server as JSON, the server calls the existing module functions, and the result is shown on the page. "
          "No module code is duplicated or modified, so the terminal menu and the web interface always give identical results.",
          align="justify")
    doc.bullets([
        "**Input:** the same message, key, binary string or parameters as the terminal program, with example values pre-filled; a capture or test file can be uploaded.",
        "**Output:** the same step-by-step text, with MATCH / OK shown in green and NOT MATCH / errors in red, and a sortable-style packet table for Module A.",
        "**Security design:** the server accepts connections from the local computer only, validates every input (invalid input shows an error message instead of a crash), never runs user-supplied code, and limits upload size. It is a teaching aid and is not intended to be exposed to a network.",
    ])
    doc.image(D("architecture.png"), "Figure 4: Updated architecture - terminal menu and web front-end share the same modules", 6.2)

    doc.h(2, "5.8 Design risks and mitigations")
    doc.table(["Risk", "Impact", "Mitigation"], [
        ["Wrong table value in DES (a single mistyped S-box entry breaks the cipher)", "Incorrect demonstration", "Verify the DES tables against the published FIPS 46-3 worked example and an independent implementation."],
        ["Invalid user input (non-hex key, composite p, empty keyword)", "Program crash", "Validate every input and show a clear message; test invalid inputs."],
        ["Capturing traffic without permission", "Policy and legal breach", "Use own device, sample capture or instructor-provided data only."],
        ["Students mistaking learning algorithms for secure ones", "False sense of security", "State limitations beside each module and in the report."],
        ["Web front-end reachable from other computers", "Unauthorised use of the demo server", "Bind to 127.0.0.1 only, reject requests addressed to other hosts, no persistent data, validate all input."],
        ["Real capture lacks some protocols", "Required filter cannot be demonstrated", "Use a sample capture containing ARP, DHCP, DNS, ICMP, TCP, HTTP; mention only protocols actually present."],
    ], [2.4, 1.4, 2.5], size=9.5)

    # ---------------------------------------------------------------------------------------
    doc.h(1, "6. Proposed Workflow")
    doc.image(D("workflow.png"), "Figure 5: Proposed workflow of the toolkit", 6.2)
    doc.numbered([
        "Start the application (`python3 main.py` for the terminal menu, or `python3 webapp.py` for the browser interface) and select a module.",
        "Enter the required message, file, key, binary input or Diffie-Hellman parameters (or press Enter to use the built-in sample values).",
        "Run the selected operation and display the result.",
        "Repeat the operation with a changed input or a second test case.",
        "Save screenshots and record observations for the final report.",
    ])

    doc.h(1, "7. Test and Evidence Plan")
    doc.table(["Test ID", "Module", "Test / expected result", "Evidence required"], [
        ["T1", "Wireshark", "A valid filter displays matching packets when present.", "Filter and packet-list screenshot"],
        ["T2", "Hashing", "Unchanged input gives the same hash; modified input gives a different hash.", "Hash comparison screenshot"],
        ["T3", "Caesar", "Decryption recovers the original plaintext.", "Input, key, cipher, plaintext output"],
        ["T4", "Transposition", "Decryption recovers the original plaintext using the same key.", "Matrix and output screenshot"],
        ["T5", "Playfair", "Decryption recovers the prepared plaintext, accounting for filler conventions.", "Key matrix and output screenshot"],
        ["T6", "DES round", "Stage lengths are 32 -> 48 -> 48 -> 32 -> 32 bits.", "Intermediate binary outputs"],
        ["T7", "DES key", "PC-1, halves, shifts and PC-2 produce a 48-bit sub-key.", "Intermediate key-generation output"],
        ["T8", "Diffie-Hellman", "Both participants calculate the same shared secret.", "Public values and matching shared keys"],
    ], [0.6, 1.1, 2.9, 1.7], size=9.5, align_center_cols=(0,))

    doc.h(1, "8. Outcome")
    doc.p("The analysis establishes the requirements, resources and proposed design for a practical information-security "
          "project. The design combines the course's Wireshark and cryptography lab activities in one organised academic "
          "project, with every requirement traceable to a module and a test. Report 2 implements the modules, tests "
          "their outputs and provides documentation and evidence.", align="justify")

    doc.h(1, "References")
    refs = REFERENCES
    for i, r in enumerate(refs, 1):
        doc.p(f"[{i}] {r}", size=10, after=3)
    return doc


# =============================================================================================
REFERENCES = [
    "National Institute of Standards and Technology, FIPS PUB 46-3: Data Encryption Standard (DES), 1999 (withdrawn 2005). Source of the IP, E, P, PC-1, PC-2 tables, S-boxes and shift schedule.",
    "NIST, FIPS PUB 180-4: Secure Hash Standard (SHS), 2015. Source of the SHA-512 test vector for 'abc'.",
    "R. Rivest, RFC 1321: The MD5 Message-Digest Algorithm, IETF, 1992.",
    "X. Wang and H. Yu, 'How to Break MD5 and Other Hash Functions', EUROCRYPT 2005, LNCS 3494.",
    "W. Diffie and M. E. Hellman, 'New Directions in Cryptography', IEEE Transactions on Information Theory, 22(6), 1976.",
    "W. Stallings, Cryptography and Network Security: Principles and Practice, Pearson (classical ciphers, DES, Diffie-Hellman).",
    "The University of Faisalabad, CS-418 Information Security Lab Manual (Wireshark, hashing, classical ciphers, DES, Diffie-Hellman exercises).",
    "Wireshark Foundation, Wireshark User's Guide and Display Filter Reference, https://www.wireshark.org/docs/.",
    "libpcap capture file format, https://wiki.wireshark.org/Development/LibpcapFileFormat.",
    "IETF: RFC 826 (ARP), RFC 791 (IPv4), RFC 792 (ICMP), RFC 793 / 9293 (TCP), RFC 768 (UDP), RFC 1035 (DNS), RFC 2131 (DHCP), RFC 9110 (HTTP semantics) - used when decoding and explaining packets.",
    "Python Software Foundation, Python 3 documentation: hashlib, zlib, struct, re modules, https://docs.python.org/3/.",
    "'Playfair cipher', Wikipedia - the worked example with key 'PLAYFAIR EXAMPLE' used as an independent test vector (test T5.4).",
    "NIST SP 800-131A Rev. 2: Transitions: Recommendation for Transitioning the Use of Cryptographic Algorithms and Key Lengths, 2019 - status of DES and MD5.",
    "OpenSSL / the Python 'cryptography' package - used only inside the test suite as an independent DES reference (optional; the toolkit itself needs only the standard library).",
]


# =============================================================================================
# REPORT 2
# =============================================================================================
def build_report2(pages=None):
    doc = Doc("TUF | CS-418 Information Security | Report 2 and Documentation")
    title_page(doc, "SEMESTER PROJECT  -  REPORT 2 AND FINAL DOCUMENTATION",
               "Project Draft and Security Implementation",
               "Design and Implementation of a Secure University Information Environment",
               [(k, v.format(date="22 December 2026 (Final Running Project)")) for k, v in TITLE_ROWS],
               note="Source code, sample capture, screenshots and test suite are submitted together with this document.")
    doc.h(1, "Table of Contents", page_break=True)
    doc.toc.pop()
    doc.toc_placeholder()

    pk = pa.load_capture(PCAP)

    # ---- 1 ---------------------------------------------------------------------------------
    doc.h(1, "1. Introduction and Objectives", page_break=True)
    doc.p("Report 1 analysed the requirements for a small educational information-security environment for The "
          "University of Faisalabad and proposed a modular design. This report documents the next stage: the working "
          "Python toolkit, the Wireshark traffic-analysis activity, the test results and the evidence that the "
          "toolkit behaves correctly.", align="justify")
    doc.p("The toolkit is menu-driven and needs only Python 3 and its standard library. It contains six modules "
          "(A-F), an optional browser front-end that runs on the user's own computer, a sample packet capture, a test "
          "suite of 52 automated tests, and rendered output screenshots. All of it is academic simulation: no real "
          "data, accounts or university systems are used.", align="justify")
    doc.h(2, "1.1 Project objectives")
    doc.bullets([
        "Understand the security goals of confidentiality, integrity and availability.",
        "Analyse captured network packets and apply Wireshark display filters.",
        "Calculate and compare hash values to demonstrate integrity checking.",
        "Implement and test Caesar, Columnar Transposition and Playfair cipher operations.",
        "Demonstrate key steps of the DES round function and DES sub-key generation.",
        "Implement Diffie-Hellman key agreement and show that both parties derive the same shared secret.",
        "Document the results, limitations and security observations of the implemented components.",
        "Provide an optional web front-end so every module can be demonstrated from a browser as well as from the terminal.",
    ])
    doc.h(2, "1.2 Summary of results")
    n_pass = sum(t["pass"] for t in TESTS)
    doc.table(["Item", "Result"], [
        ["Modules implemented", "A (traffic analysis), B (hashing), C (classical ciphers), D (DES round), E (DES sub-keys), F (Diffie-Hellman)"],
        ["User interfaces", "Terminal menu (main.py) and browser front-end (webapp.py + web/index.html), both calling the same modules"],
        ["Automated tests", f"{n_pass} of {len(TESTS)} passed (T1-T8 groups)"],
        ["Independent verification", "DES checked against the FIPS 46-3 worked example and 300 random vectors vs OpenSSL; SHA-512 / MD5 / CRC32 against published test vectors; Playfair against a published example"],
        ["Sample capture", f"{len(pk)} packets: ARP, DHCP, DNS, ICMP, TCP, HTTP (200 and 404), TLS-like session"],
        ["Defects found and fixed during testing", "3 (see Section 4.3)"],
    ], [1.9, 4.4], bold_first_col=True)

    # ---- 2 ---------------------------------------------------------------------------------
    doc.h(1, "2. Requirements and Proposed Design")
    doc.p("The requirements and design were set out in Report 1. The architecture is repeated below, followed by a "
          "traceability matrix that links every functional requirement to the module that implements it and the tests "
          "that verify it.", align="justify")
    doc.image(D("architecture.png"), "Figure 1: Modular architecture of the toolkit", 6.2)
    doc.table(["Requirement", "Implemented in", "Verified by"], [
        ["FR1 Hash text/file with SHA-512, MD5 (CRC32)", "modules/hashing_module.py", "T2.1-T2.7"],
        ["FR2 Compare hashes, report MATCH / NOT MATCH", "hashing_module.compare_hashes", "T2.1, T2.2, T2.6"],
        ["FR3 Caesar, Columnar Transposition, Playfair", "modules/classical_ciphers.py", "T3.x, T4.x, T5.x"],
        ["FR4 DES round function stages", "modules/des_round.py", "T6.1-T6.4"],
        ["FR5 DES sub-key generation", "modules/des_keygen.py", "T7.1-T7.7"],
        ["FR6 Diffie-Hellman and shared-key comparison", "modules/diffie_hellman.py", "T8.1-T8.6"],
        ["FR7 Wireshark filters (protocol, port, IP, HTTP code, TCP flag)", "Wireshark + modules/pcap_analysis.py", "T1.1-T1.10"],
        ["FR8 Understandable, verifiable output", "main.py menu; each demo_* function", "All screenshots"],
        ["FR9 Browser front-end for all modules (optional)", "webapp.py, web/index.html", "Endpoint tests (Section 3.9), screenshots S*-W"],
        ["NFR2 Invalid input handled without crashing", "validate_* / ValueError handling; main.safe()", "T1.9, T2.7, T4.5, T6.4, T7.6-7, T8.3-4"],
    ], [2.8, 2.2, 1.3], size=9)

    # ---- 3 ---------------------------------------------------------------------------------
    doc.h(1, "3. Implementation Details")
    doc.h(2, "3.1 Environment and structure")
    doc.p("The toolkit is written in Python 3 using only standard-library modules (hashlib, zlib, struct, re, string). "
          "Each security feature lives in its own module with small, commented functions, so a single feature can be "
          "read, tested or modified in isolation.", align="justify")
    doc.code("""TUF_Security_Toolkit/
|-- main.py                    terminal menu program (+ --demo / --module options)
|-- webapp.py                  browser front-end server (python3 webapp.py)
|-- web/index.html             browser front-end page (tabs for modules A-F and tests)
|-- modules/
|   |-- pcap_analysis.py       Module A  pcap reader, decoder, display-filter engine
|   |-- hashing_module.py      Module B  SHA-512, MD5, CRC32, compare
|   |-- classical_ciphers.py   Module C  Caesar, Columnar Transposition, Playfair
|   |-- des_tables.py          DES tables (IP, FP, E, P, PC-1, PC-2, S-boxes, shifts)
|   |-- des_round.py           Module D  f-function (+ full DES used only for verification)
|   |-- des_keygen.py          Module E  16 sub-keys with intermediate values
|   |-- diffie_hellman.py      Module F  key agreement + man-in-the-middle demo
|   `-- make_sample_pcap.py    builds the synthetic sample capture
|-- sample_data/               tuf_sample_capture.pcap, sample_notice.txt
|-- tests/                     run_tests.py, make_screenshots.py, test_results.json
|-- screenshots/               rendered output images used in this report
`-- docs/                      report builder scripts and diagrams""")

    # ---- Module A --------------------------------------------------------------------------
    doc.h(2, "3.2 Module A - Wireshark traffic analysis")
    doc.p("**Purpose.** Capture traffic from an authorised interface (or open an instructor-provided capture), identify "
          "the source, destination, protocol, length and information of packets, and apply display filters.",
          align="justify")
    doc.p("**Capture used.** To keep the project safe and repeatable, the group's capture file "
          "`sample_data/tuf_sample_capture.pcap` is generated by `modules/make_sample_pcap.py`. It is a standard "
          f"libpcap file with {len(pk)} packets that opens in Wireshark. It uses private addresses (192.168.10.0/24), "
          "reserved documentation addresses and the reserved domain example.com. It was built by a script, not "
          "sniffed from a live network, so it contains no real user data. Groups may replace it with their own "
          "authorised capture; the toolkit's pcap viewer accepts any classic .pcap file.", align="justify")
    doc.p("**Companion viewer.** `pcap_analysis.py` reads the pcap file, decodes Ethernet, ARP, IPv4, TCP, UDP, ICMP, "
          "DNS, DHCP and HTTP, and lists packets with the same columns as Wireshark's packet list (No., Time, Source, "
          "Destination, Protocol, Length, Info). It includes a small parser for Wireshark display-filter syntax:", align="justify")
    doc.code("""expr    := or_expr
or_expr := and_expr { ('or' | '||') and_expr }
and_expr:= not_expr { ('and' | '&&') not_expr }
not_expr:= ('not' | '!') not_expr | atom
atom    := '(' expr ')' | field op value | protocol_name
op      := '==' | '!=' | '>' | '<' | '>=' | '<='""")
    doc.p("Supported fields include `ip.addr`, `ip.src`, `ip.dst`, `tcp.port`, `udp.port`, `tcp.srcport`, `tcp.dstport`, "
          "`tcp.flags.syn/ack/fin/rst`, `http.response.code`, `http.request.method` and `dns.qry.name`. Invalid filters "
          "produce a readable error instead of a crash.", align="justify")

    doc.h(3, "Packets and protocols actually present")
    udp_n = len(pa.apply_filter(pk, "udp"))
    summ = pa.protocol_summary(pk)
    doc.table(["Protocol", "Packets", "Packet numbers / remarks"], [
        ["DHCP (UDP 67/68)", summ.get("DHCP", 0), "1-4: Discover, Offer, Request, ACK"],
        ["ARP", summ.get("ARP", 0), "5-6: 'Who has 192.168.10.1?' and the reply"],
        ["DNS (UDP 53)", summ.get("DNS", 0), "7-10: two lookups, www.example.com and secure.example.com"],
        ["ICMP", summ.get("ICMP", 0), "11-16: three echo requests and replies (ping)"],
        ["TCP (all)", len(pa.apply_filter(pk, "tcp")),
         "17-41, 43: two web sessions on port 80 (17-36), a SYN to closed port 8081 answered by RST (37-38), and a port-443 session (39-43)"],
        ["HTTP (inside TCP)", summ.get("HTTP", 0), "20, 22, 30, 32: GET /index.html, 200 OK, GET /missing.html, 404 Not Found"],
        ["TLS-like (inside TCP)", summ.get("TLS", 0), "42: placeholder 'Client Hello' bytes - no real encrypted data"],
    ], [1.6, 0.8, 3.9], size=9.5, align_center_cols=(1,))
    doc.p(f"HTTP and TLS-like packets are also TCP, so the table counts them inside the TCP row. Of the {len(pk)} packets, {udp_n} are UDP (DHCP and DNS) and "
          f"{len(pa.apply_filter(pk, 'tcp'))} are TCP. Other protocols such as FTP, SMTP or IPv6 are not present and "
          "are therefore not discussed.", align="justify")
    doc.image(S("A0_capture_overview.png"), "Figure 2: Packet list of the sample capture (toolkit viewer; same columns as Wireshark)", 6.3)
    doc.h(3, "Reading a packet")
    doc.p("Take packet 17: its **number** is 17 and its **time** 2.286 s after the first packet; the **source** is the "
          "client 192.168.10.100 and the **destination** the web server 93.184.216.34; the **protocol** is TCP; the "
          "**length** is 54 bytes (14 Ethernet + 20 IP + 20 TCP header, no data); the **info** field shows port 49152 to "
          "port 80 with only the SYN flag set - the first step of the TCP three-way handshake. Packets 18 (SYN, ACK) and "
          "19 (ACK) complete it, packet 20 carries the HTTP request `GET /index.html`, packet 22 the response `200 OK`, and "
          "packets 24-26 close the connection with FIN/ACK.", align="justify")

    doc.h(3, "Display filters applied")
    filt_expl = {
        "tcp": ("Protocol filter", "27 packets: every TCP segment - handshakes, the two HTTP exchanges, the reset and the port-443 session. Shows which traffic is connection-oriented."),
        "udp.port == 53": ("Port filter", "4 packets (7-10): DNS queries and responses. The client resolves www.example.com to 93.184.216.34 and secure.example.com to 203.0.113.50 before connecting."),
        "ip.addr == 93.184.216.34": ("IP-address filter", "22 packets: all traffic to or from the web server, matching either source or destination - one complete conversation history with that host."),
        "tcp.flags.syn == 1 and tcp.flags.ack == 0": ("TCP-flag filter + logical AND", "4 packets (17, 27, 37, 39): connection attempts. Counting SYN-only packets is how scans and floods are spotted; here all four are normal client connections, one to closed port 8081."),
        "http.response.code == 404": ("HTTP response-code filter", "1 packet (32): the server's 'Not Found' reply to GET /missing.html. A burst of 404s in a real capture can indicate probing for hidden pages."),
        "arp or icmp": ("Logical OR filter", "8 packets: ARP address resolution (5-6) and ping (11-16) - local-network and diagnostic traffic that is not TCP/UDP."),
        "not (tcp or udp)": ("Logical NOT filter", "8 packets: the same set obtained by excluding TCP and UDP - everything that is neither, which confirms the OR result."),
    }
    rows = []
    for i, (expr, _) in enumerate(pa.DEMO_FILTERS, 1):
        kind, expl = filt_expl[expr]
        rows.append([f"F{i}", f"`{expr}`", kind, expl])
    doc.table(["#", "Filter", "Type", "What the result shows"], rows, [0.4, 1.7, 1.1, 3.1], size=8.5, align_center_cols=(0,))
    for i, (expr, _) in enumerate(pa.DEMO_FILTERS, 1):
        doc.image(S(f"A{i}_filter_{i}.png"), f"Figure {2 + i}: Filter F{i} - {expr}", 6.3)
    doc.placeholder("Wireshark GUI evidence (to be added by the group)", [
        "The seven images above are produced by the toolkit's viewer from the sample capture. For the demonstration, also open "
        "`sample_data/tuf_sample_capture.pcap` (or your own authorised capture) in Wireshark, type each filter F1-F7 in the display-filter bar "
        "and insert one screenshot per filter here. The packet numbers and counts in this report are the values you should see.",
        "Step-by-step instructions are in Appendix B."])
    shots(doc, "A", "Module A", "Run `python3 main.py`, choose A, press Enter for the sample capture, then type a filter such as `tcp.flags.syn == 1 and tcp.flags.ack == 0`.",
          "Open the 'A - Traffic (Wireshark)' tab, click one of the filter buttons (or type your own) and press 'Apply filter'. Include the packet table and the summary line.")

    # ---- Module B --------------------------------------------------------------------------
    doc.h(2, "3.3 Module B - Hashing and integrity verification")
    doc.p("**Algorithm.** (1) Read a message (or a small file) as bytes. (2) Compute SHA-512 (512-bit digest, 128 hex "
          "characters), MD5 (128-bit, 32 hex) and CRC32 (32-bit, 8 hex) with `hashlib` and `zlib`. (3) Compute the same "
          "values for an unchanged copy and compare them. (4) Change one character (or flip one bit of a file copy) and "
          "compute again. (5) Print MATCH or NOT MATCH for each algorithm and count how many output bits changed.",
          align="justify")
    doc.code("""def compare_hashes(h1, h2):
    return "MATCH" if h1.strip().lower() == h2.strip().lower() else "NOT MATCH\"""")
    doc.image(S("B1_hashing_text.png"), "Figure 10: Module B - message hashing, unchanged copy and one-character change", 6.3)
    doc.image(S("B2_hashing_file.png"), "Figure 11: Module B - file integrity check (first byte of a copy flipped)", 6.3)
    doc.p("**Explanation.** Changing only the last character of the message (92 to 93) changed 234 of the 512 SHA-512 "
          "bits (45.7%) and 69 of 128 MD5 bits: this is the **avalanche effect** - a good hash changes about half of its "
          "output bits for any input change, so modification is obvious even when the change is tiny. Integrity checking "
          "means publishing or storing the hash of the original and recomputing it later; a mismatch proves the content "
          "changed.", align="justify")
    doc.p("**Limitations.** MD5 has practical collision attacks [4], so an attacker can craft two different files with "
          "the same MD5; it must not be used for adversarial integrity protection or password storage. CRC32 is an "
          "error-detecting code designed for accidental corruption and is trivially forged. Both appear here for "
          "comparison only. SHA-512 is a modern hash but, because it is fast, is also unsuitable on its own for "
          "storing passwords (a salted, deliberately slow function such as bcrypt, scrypt or Argon2 should be used).",
          align="justify")

    shots(doc, "B", "Module B", "Run `python3 main.py`, choose B, option 1, press Enter for the default message. Show the MATCH / NOT MATCH lines.",
          "Open the 'B - Hashing' tab and press 'Hash message'. Optionally also upload a small file and press 'Hash file'.")

    # ---- Module C --------------------------------------------------------------------------
    doc.h(2, "3.4 Module C - Classical ciphers")
    doc.h(3, "Caesar cipher")
    doc.p("Each letter is shifted forward by the key k (mod 26): C = (P + k) mod 26; decryption uses -k. Case is "
          "preserved, and spaces, digits and punctuation pass through unchanged. Any integer shift is accepted "
          "(a shift of 29 behaves like 3).", align="justify")
    doc.code("""def _caesar(text, shift):
    for ch in text:
        if ch.isascii() and ch.isalpha():
            base = ord("A") if ch.isupper() else ord("a")
            out.append(chr((ord(ch) - base + shift) % 26 + base))
        else:
            out.append(ch)""")
    doc.image(S("C1_caesar.png"), "Figure 12: Caesar cipher - two plaintexts with shifts 3 and 11", 6.0)
    doc.h(3, "Columnar transposition")
    doc.p("**Algorithm.** (1) Remove non-letters and upper-case the text. (2) Write the message row-wise under the "
          "keyword, one letter per column. (3) Pad the last row with `X` so every row is full (padding is always `X`, "
          "so encryption and decryption are consistent). (4) Number the keyword letters alphabetically (ties are broken left "
          "to right). (5) Read the columns top to bottom in that numbered order to produce the ciphertext. Decryption "
          "rebuilds the columns from the ciphertext length (every column has the same height) and reads the matrix "
          "row-wise. The recovered text still contains the padding X characters; this is the standard convention for "
          "this cipher and is stated in the output.", align="justify")
    doc.image(S("C2_transposition.png"), "Figure 13: Columnar transposition - matrix, column order, ciphertext and recovered plaintext", 6.0)
    doc.h(3, "Playfair cipher")
    doc.p("**Key matrix.** The keyword's letters (duplicates removed) are written first in a 5x5 grid, followed by the "
          "remaining letters of the alphabet. **I/J convention:** I and J share one cell and every J in the "
          "message or keyword is treated as I. **Digraph preparation:** the text is split into pairs; if two letters in a "
          "pair are identical an `X` is inserted between them (BALLOON becomes BA LX LO ON); if one letter is left over, "
          "`X` is appended (ABC becomes AB CX). **Encryption rules:** same row - take the letter to the right; same "
          "column - take the letter below; otherwise form a rectangle and swap columns. Decryption moves left / up. "
          "The recovered text is the *prepared* plaintext, so it contains the inserted filler X and I in place of J.",
          align="justify")
    doc.image(S("C3_playfair.png"), "Figure 14: Playfair cipher - key matrix, digraphs, ciphertext and recovered plaintext", 6.0)
    doc.p("Correctness was additionally checked against an independent published example: key 'PLAYFAIR EXAMPLE' and "
          "plaintext 'Hide the gold in the tree stump' gives BMODZBXDNABEKUDMUIXMMOUVIF [12] (test T5.4). "
          "All three ciphers are for learning only: Caesar has just 25 usable keys and falls to brute force, "
          "transposition preserves letter frequencies, and Playfair is broken by digraph frequency analysis.",
          align="justify")

    shots(doc, "C", "Module C", "Run `python3 main.py`, choose C and take one screenshot for each cipher (Caesar, Transposition, Playfair), showing the recovered plaintext.",
          "Open the 'C - Classical ciphers' tab, choose each cipher in turn, press 'Run', and also try 'Decrypt a ciphertext' once.")

    # ---- Module D --------------------------------------------------------------------------
    doc.h(2, "3.5 Module D - DES round function")
    doc.image(D("des_round.png"), "Figure 15: DES round function (f-function) with bit lengths", 6.0)
    doc.p("The function takes the 32-bit right half R and a 48-bit round key K and produces 32 bits. Implementation "
          "steps (all on binary strings, using the tables in `des_tables.py`):", align="justify")
    doc.numbered([
        "**Expansion (E):** each output bit i copies input bit E[i]; 32 bits become 48 (some bits are used twice).",
        "**XOR:** the 48-bit expanded value is XORed with the round key.",
        "**S-boxes:** the result is divided into eight 6-bit blocks. For each block the first and last bits give the row (0-3) and the four middle bits give the column (0-15); the table entry is a 4-bit output. 8 x 4 = 32 bits.",
        "**Permutation (P):** the 32 bits are rearranged using the P table.",
    ])
    r0 = dr.round_function(dr.DEFAULT_R, dr.DEFAULT_K1)
    g = lambda b, n: " ".join(b[i:i + n] for i in range(0, len(b), n))
    doc.table(["Stage", "Value (binary)", "Bits"], [
        ["Input R", g(r0["input32"], 4), "32"],
        ["After expansion E", g(r0["expanded48"], 6), "48"],
        ["Round key K1", g(r0["key48"], 6), "48"],
        ["After XOR", g(r0["xor48"], 6), "48"],
        ["After S-boxes", g(r0["sbox_out32"], 4), "32"],
        ["After permutation P (f output)", g(r0["output32"], 4), "32"],
    ], [1.8, 4.0, 0.5], size=9, align_center_cols=(2,))
    doc.image(S("D1_des_round.png"), "Figure 16: Module D output - each stage with its bit length", 6.2)
    doc.p("The example is the classic worked example (R0 and K1 of key 133457799BBCDFF1); its published result "
          "0010 0011 0100 1010 1010 1001 1011 1011 is reproduced exactly. To prove that the whole table set is correct "
          "(not only the values this example touches), the module also contains a complete DES block encryption that "
          "was tested against the FIPS worked example (plaintext 0123456789ABCDEF, key 133457799BBCDFF1 gives "
          "85E813540F0AB405) and against 300 random vectors from OpenSSL. DES is shown for education only: its 56-bit key is "
          "far too short and it was withdrawn by NIST [1][13].", align="justify")

    shots(doc, "D", "Module D", "Run `python3 main.py`, choose D and press Enter twice to use the textbook example. Show the bit lengths 32 -> 48 -> 48 -> 32 -> 32.",
          "Open the 'D - DES round' tab and press 'Run round function' with the pre-filled values.")

    # ---- Module E --------------------------------------------------------------------------
    doc.h(2, "3.6 Module E - DES sub-key generation")
    doc.image(D("des_keygen.png"), "Figure 17: DES sub-key generation", 6.2)
    doc.numbered([
        "Take a 64-bit key (16 hex characters). Check that each byte has odd parity (informational: DES ignores the 8 parity bits).",
        "**PC-1:** select 56 of the 64 bits in a defined order - this drops the parity bits.",
        "Split into two 28-bit halves C0 and D0.",
        "For round i, rotate C and D left by the scheduled number of positions and apply **PC-2** to the 56 bits C|D to select a 48-bit sub-key Ki.",
    ])
    doc.table(["Round", "1", "2", "3", "4", "5", "6", "7", "8", "9", "10", "11", "12", "13", "14", "15", "16"],
              [["Left shift"] + [str(s) for s in dk.SHIFTS]], [0.8] + [0.34] * 16, size=8.5,
              align_center_cols=tuple(range(1, 17)))
    doc.p("The shifts sum to 28, so after round 16 both halves are back to C0 and D0 (verified by test T7.5).")
    doc.image(S("E1_des_keygen_start.png"), "Figure 18: Module E output - key, PC-1, halves and rounds 1-4", 6.3)
    doc.image(S("E2_des_keygen_end.png"), "Figure 19: Module E output - rounds 15 and 16", 6.0)
    doc.p("The generated sub-keys K1 and K16 match the published values for this key; all 16 sub-keys are listed in "
          "Appendix C.", align="justify")

    shots(doc, "E", "Module E", "Run `python3 main.py`, choose E and press Enter for the default key. Show PC-1, C0/D0 and at least rounds 1 and 16.",
          "Open the 'E - DES sub-keys' tab and press 'Generate sub-keys'; scroll the output so that round 1 and round 16 are both visible if possible.")

    # ---- Module F --------------------------------------------------------------------------
    doc.h(2, "3.7 Module F - Diffie-Hellman key exchange")
    doc.image(D("diffie_hellman.png"), "Figure 20: Diffie-Hellman key agreement", 5.7)
    doc.p("**Steps implemented.** (1) Choose public prime p and primitive root alpha (the program checks that p is "
          "prime and that alpha is a primitive root, i.e. alpha^((p-1)/q) is not 1 mod p for each prime factor q of "
          "p-1). (2) Enter private values a (Alice) and b (Bob), with 1 <= a, b <= p-2. (3) Compute public values "
          "A = alpha^a mod p and B = alpha^b mod p with fast modular exponentiation. (4) Exchange only A and B. (5) "
          "Alice computes B^a mod p and Bob computes A^b mod p. (6) Compare: both equal alpha^(ab) mod p.", align="justify")
    d1 = dh.run_exchange(23, 5, 6, 15)
    doc.table(["Quantity", "Value (p = 23, alpha = 5)"], [
        ["Alice private a / Bob private b", "6 / 15 (never transmitted)"],
        ["Alice public A = 5^6 mod 23", str(d1["A"])],
        ["Bob public B = 5^15 mod 23", str(d1["B"])],
        ["Alice's secret B^a = 19^6 mod 23", str(d1["secret_A"])],
        ["Bob's secret A^b = 8^15 mod 23", str(d1["secret_B"])],
        ["Match?", "YES - both secrets are 2"],
    ], [3.2, 3.1], size=9.5)
    doc.image(S("F1_diffie_hellman.png"), "Figure 21: Module F output with p = 23 (key exchange and man-in-the-middle demonstration)", 6.2)
    doc.image(S("F2_diffie_hellman_big.png"), "Figure 22: Module F output with a larger prime (p = 353, alpha = 3)", 6.2)
    doc.h(3, "Key agreement, not encryption - and the man-in-the-middle risk")
    doc.p("The shared secret is never sent over the network; an eavesdropper who sees p, alpha, A and B must solve the "
          "discrete-logarithm problem to recover it, which is infeasible for large primes (the small numbers here are "
          "only for hand-checking; real systems use 2048-bit or larger primes or elliptic curves). Diffie-Hellman only "
          "*agrees* on a key; it does not encrypt or decrypt data by itself - the agreed key would then be used by a "
          "symmetric cipher.", align="justify")
    doc.p("Diffie-Hellman also does **not authenticate** either party. In a man-in-the-middle attack Mallory replaces "
          "both public values with her own M = alpha^m mod p. Alice and Bob then each share a key with Mallory (18 and "
          "7 in the demonstration) and not with each other, so Mallory can read and alter every message while both "
          "victims see a 'successful' exchange. The defence is to authenticate the public values with digital "
          "signatures or certificates (as TLS does) or a pre-shared secret.", align="justify")
    doc.image(D("mitm.png"), "Figure 23: Man-in-the-middle attack on unauthenticated Diffie-Hellman", 6.0)

    shots(doc, "F", "Module F", "Run `python3 main.py`, choose F and press Enter for each prompt. Show the public values, the matching shared secrets and the man-in-the-middle part.",
          "Open the 'F - Diffie-Hellman' tab and press 'Run exchange'. Optionally repeat with p = 353, alpha = 3, a = 97, b = 233.")

    # ---- Menu / error handling ---------------------------------------------------------------
    doc.h(2, "3.8 Main menu and input validation")
    doc.p("`main.py` presents the modules A-F as a menu. Every prompt offers a sensible default so the instructor can "
          "press Enter to run the sample data, and every input is validated; errors are reported as a readable "
          "message and the menu continues. Closing the input stream (Ctrl-D) exits cleanly.", align="justify")
    doc.image(S("00_main_menu.png"), "Figure 24: Main menu", 5.2)
    doc.image(S("X1_error_handling.png"), "Figure 25: Invalid inputs are rejected with clear messages (no crash)", 6.3)

    # ---- 3.9 web front-end ---------------------------------------------------------------------
    doc.h(2, "3.9 Web front-end")
    doc.p("**Purpose.** The browser interface lets the same six modules be demonstrated without typing menu choices, "
          "and makes the packet table and the colour-coded results easier to read. It is optional: the terminal menu "
          "remains the primary interface and every result is identical in both.", align="justify")
    doc.p("**How it works.** `webapp.py` uses Python's built-in `http.server` module, so nothing needs to be installed. "
          "It serves the single page `web/index.html` and exposes a small JSON interface. When a button is pressed the "
          "page posts the inputs to the server; the server calls the existing module function (for example "
          "`hashing_module.run_demo` or `diffie_hellman.demo_dh`), captures the text that the function prints and "
          "returns it to the page. Errors raised by the validation code are returned as messages and displayed in a red box. "
          "No existing module was modified.", align="justify")
    doc.table(["Request path", "Module", "Inputs", "Calls"], [
        ["/api/pcap", "A", "display filter; optional uploaded .pcap", "pcap_analysis.load_capture, apply_filter"],
        ["/api/hash", "B", "message, optional second message, or uploaded file", "hashing_module.run_demo, run_file_demo"],
        ["/api/cipher", "C", "cipher, action, text, key", "classical_ciphers.demo_*, *_decrypt"],
        ["/api/desround", "D", "32-bit R, 48-bit key (binary)", "des_round.demo_round"],
        ["/api/deskey", "E", "64-bit key (16 hex characters)", "des_keygen.demo_keygen"],
        ["/api/dh", "F", "p, alpha, a, b, m", "diffie_hellman.demo_dh"],
        ["/api/tests", "Tests", "none", "runs tests/run_tests.py"],
    ], [1.2, 0.7, 2.2, 2.2], size=9, align_center_cols=(1,))
    doc.p("**Security design.** The server listens on 127.0.0.1 only, so other computers cannot reach it; it rejects "
          "requests addressed to any other host name, limits the size of uploads (20 MB), stores nothing between requests "
          "and never evaluates user input as code (inputs are parsed as text or integers by the same validated functions "
          "used by the terminal program). It has no login and handles one user at a time, so it is a teaching tool "
          "and must not be exposed on a real network.", align="justify")
    doc.p("**Verification.** All seven request paths were exercised automatically with valid and invalid input (for "
          "example an invalid display filter, a non-hexadecimal DES key, a composite prime, an empty message and a "
          "non-numeric shift): valid requests returned the expected results and every invalid request returned a "
          "readable error without stopping the server. A request addressed to a foreign host name was refused (HTTP 403) "
          "and an unknown path returned HTTP 404.", align="justify")
    doc.shot_box("W0", "Web front-end home page (Module A tab showing the sample capture)",
                 "Run `python3 webapp.py`, wait for the browser to open, and capture the whole window including the tab bar and the packet table.")
    doc.shot_box("W1", "Terminal showing the web server started",
                 "Capture the terminal line 'TUF Security Toolkit web UI running at http://127.0.0.1:8000'.", 1.0)

    # ---- 4 -------------------------------------------------------------------------------------
    doc.h(1, "4. Testing, Screenshots and Results")
    doc.h(2, "4.1 Test method")
    doc.p("Tests are automated in `tests/run_tests.py`. Each test has an input, an expected result, the actual result "
          "and a pass/fail status. Expected results come from independent sources wherever possible: published test "
          "vectors (FIPS 180 for SHA-512, RFC 1321 for MD5, the standard CRC-32 check value, FIPS 46 for DES, a "
          "published Playfair example) and OpenSSL for DES. Only safe, non-sensitive sample data is used.", align="justify")
    by_mod = {}
    for t in TESTS:
        by_mod.setdefault(t["id"].split(".")[0], []).append(t["pass"])
    names = {"T1": "Wireshark / pcap", "T2": "Hashing", "T3": "Caesar", "T4": "Transposition", "T5": "Playfair",
             "T6": "DES round and tables", "T7": "DES sub-keys", "T8": "Diffie-Hellman"}
    doc.table(["Group", "Module", "Tests", "Passed", "Status"],
              [[k, names[k], len(v), sum(v), "PASS" if all(v) else "FAIL"] for k, v in sorted(by_mod.items())] +
              [["", "**Total**", len(TESTS), sum(t["pass"] for t in TESTS), "PASS" if all(t["pass"] for t in TESTS) else "FAIL"]],
              [0.7, 2.6, 0.9, 0.9, 0.9], align_center_cols=(0, 2, 3, 4))

    doc.h(2, "4.2 Full test table")
    def tr(s, n):
        s = str(s).replace("\n", " ")
        return s if len(s) <= n else s[:n - 3] + "..."
    rows = [[t["id"], t["module"], tr(t["input"], 70), tr(t["expected"], 55), tr(t["actual"], 60),
             "PASS" if t["pass"] else "FAIL"] for t in TESTS]
    doc.table(["ID", "Module", "Input", "Expected result", "Actual result", "Result"], rows,
              [0.45, 0.85, 1.75, 1.45, 1.55, 0.5], size=7.5, align_center_cols=(0, 5))
    doc.image(S("T1_test_results_part1.png"), "Figure 26: Test-suite output (part 1)", 6.3)
    doc.image(S("T2_test_results_part2.png"), "Figure 27: Test-suite output (part 2) - all tests pass", 6.3)

    doc.shot_box("T-T", "Automated tests in the terminal (python3 tests/run_tests.py)", "Show the last lines ending with '52 of 52 tests passed'.", 1.4)
    doc.shot_box("T-W", "Automated tests in the web front-end ('Run tests' tab)", "Press 'Run all tests' and capture the table and the final line.", 1.4)

    doc.h(2, "4.3 Defects found and fixed during testing")
    doc.p("Testing found three real defects, all fixed and now covered by tests. They are recorded because they show "
          "why independent verification matters:", keep=True)
    doc.table(["#", "Defect", "How it was found", "Fix"], [
        ["1", "One S-box entry was mistyped (last row of S-box 8). The first 9 DES rounds still matched the published worked example, but the final ciphertext was wrong.",
         "Full-DES comparison with the FIPS example and OpenSSL; round-by-round comparison located round 10.", "Row corrected; 300 random vectors now match OpenSSL (T6.5, T6.6)."],
        ["2", "Transposition cipher crashed with a division by zero when the keyword contained no letters.",
         "Invalid-input test T4.5.", "Keyword validated in encryption and decryption; clear ValueError message."],
        ["3", "The main menu looped forever when the input stream closed (end of input).",
         "Scripted run of the menu with piped input.", "EOF now exits the program cleanly."],
    ], [0.35, 2.6, 1.9, 1.45], size=9, align_center_cols=(0,))

    doc.h(2, "4.4 Evidence index")
    doc.p("Each implemented module has at least one screenshot of a successful run:", keep=True)
    doc.table(["Test", "Module", "Evidence (figure)"], [
        ["T1", "Wireshark", "Figures 2-9 (packet list and filters F1-F7) + Wireshark GUI screenshots to be inserted"],
        ["T2", "Hashing", "Figures 10-11"], ["T3", "Caesar", "Figure 12"], ["T4", "Transposition", "Figure 13"],
        ["T5", "Playfair", "Figure 14"], ["T6", "DES round", "Figures 15-16"],
        ["T7", "DES sub-keys", "Figures 18-19"], ["T8", "Diffie-Hellman", "Figures 21-22"],
        ["All", "Test suite / validation", "Figures 24-27"],
        ["Web", "Browser front-end", "Screenshots W0-W1, A-W to F-W, T-W (to be inserted by the group; list in Appendix D)"],
    ], [0.7, 1.7, 3.9], size=9.5, align_center_cols=(0,))

    # ---- 5 -------------------------------------------------------------------------------------
    doc.h(1, "5. Security Observations, Limitations and Conclusion")
    doc.h(2, "5.1 Security observations")
    doc.bullets([
        "**Integrity:** hashing detects any change, even a single character, but a hash alone does not prove *who* made the change; an attacker who can alter the data can also alter an unprotected hash. Keyed constructions (HMAC) or digital signatures are needed for that.",
        "**Weak algorithms:** MD5 and CRC32 must not be used for password storage or against active attackers; SHA-512 is a sound hash but too fast for password storage on its own.",
        "**Classical ciphers:** Caesar (25 keys), transposition (letters keep their frequencies) and Playfair (digraph statistics) all fall to simple cryptanalysis.",
        "**DES:** the 56-bit key can be searched exhaustively with modern hardware; it is studied because its structure (permutations, S-boxes, key schedule) underlies later ciphers.",
        "**Diffie-Hellman:** secure against passive eavesdroppers when parameters are large, but unauthenticated exchange is exposed to man-in-the-middle attack (Section 3.7).",
        "**Web interface:** binding to the loopback address, rejecting foreign host names, validating all input and never evaluating input as code reduce the attack surface of the demo server; it still has no authentication, which is why it is for local use only.",
        "**Network traffic:** the capture shows plaintext HTTP, so a path, headers and content could be read by anyone on the network, whereas the port-443 session would hide the content. Unencrypted DNS and ARP reveal host names and addresses. Wireshark filters let defenders spot unusual SYN, RST and 404 patterns.",
    ])
    doc.h(2, "5.2 Limitations")
    doc.bullets([
        "The sample capture is synthetic. It is valid and opens in Wireshark but does not contain the variety, noise or encryption of a real network capture; the TLS-like session carries placeholder bytes.",
        "The pcap viewer reads classic .pcap files only (not .pcapng) and implements a subset of Wireshark's display-filter language; Wireshark remains the reference tool. Wireshark can save a capture as .pcap via File > Save As.",
        "Columnar transposition pads with `X`, so the recovered text includes padding and cannot distinguish padding from a genuine final X. Playfair outputs the prepared plaintext (J replaced by I, filler X inserted).",
        "The DES module demonstrates the f-function and key schedule; it is not a general-purpose encryption tool (no modes of operation, padding or key management).",
        "Diffie-Hellman uses small primes for hand-verification, not for security. Primitive-root and primality checks use trial division, which is only suitable for small numbers.",
        "The web front-end is a local teaching aid: single user, no login, no encryption (plain HTTP on 127.0.0.1) and uploads limited to 20 MB. It must not be exposed on a network or the internet.",
        "The screenshots in this report are the toolkit's real output rendered to images; Wireshark GUI screenshots and live-terminal screenshots must be added by the group from its own run.",
    ])
    doc.h(2, "5.3 Ethical and academic compliance")
    doc.p("No traffic was captured from, and no tests were run against, any system or person without permission. The "
          "only network data used is the script-generated sample capture and (optionally) the group's own authorised "
          "capture. No accounts, private communications or university systems were accessed. Algorithms were "
          "implemented from the published standards and course lab manual; the sources of tables, test vectors and "
          "reference implementations are listed in the References. No code was copied from tutorials. "
          "Every group member must understand the code and be able to explain and modify a small part during the demonstration.",
          align="justify")
    doc.h(2, "5.4 Conclusion")
    doc.p("The project met its objectives: a modular, menu-driven Python toolkit demonstrates hashing and integrity "
          "checking, three classical ciphers, the DES round function and key schedule, and Diffie-Hellman key "
          "agreement with its man-in-the-middle weakness, supported by a documented Wireshark traffic-analysis "
          f"activity. All {len(TESTS)} automated tests pass, results were checked against independent references, and the "
          "defects found were fixed. The work links the CS-418 laboratory exercises to the real security goals of a "
          "university - protecting confidentiality, integrity and availability of its information - while stating "
          "clearly which techniques are only for learning.", align="justify")

    # ---- 6 -------------------------------------------------------------------------------------
    doc.h(1, "6. User Guide")
    doc.h(2, "6.1 Requirements and starting the program")
    doc.bullets([
        "Python 3.8 or newer (tested with Python 3.13). No extra packages are needed to run the toolkit.",
        "Wireshark (optional but expected for Module A's evidence).",
        "Open a terminal in the `TUF_Security_Toolkit` folder and run `python3 main.py` (on Windows: `python main.py`).",
    ])
    doc.code("""python3 main.py                  # interactive menu
python3 main.py --demo           # run every module with built-in sample data
python3 main.py --module D       # run one module's demo (A, B, C, D, E or F)
python3 webapp.py                # browser front-end at http://127.0.0.1:8000
python3 webapp.py --port 9000    # use another port if 8000 is busy
python3 webapp.py --no-browser   # start the server without opening a browser
python3 tests/run_tests.py       # run the 52 automated tests
python3 modules/make_sample_pcap.py   # regenerate the sample capture""")
    doc.p("At each prompt, text in square brackets is the default; press Enter to accept it.")
    doc.h(2, "6.2 Using each module")
    doc.table(["Menu", "What to enter", "What you see"], [
        ["A  Traffic analysis", "Capture path (Enter = sample). Then a display filter such as `tcp`, `udp.port == 53`, `ip.addr == 93.184.216.34`, `tcp.flags.syn == 1 and tcp.flags.ack == 0`, `http.response.code == 404`, `arp or icmp`. Type `all` to list everything, `demo` for the seven report filters, Enter to leave.",
         "Packet table (No., Time, Source, Destination, Protocol, Len, Info) and the number of matching packets."],
        ["B  Hashing", "1 = type a message, or 2 = give a file path. Optionally type a second message to compare.",
         "SHA-512, MD5, CRC32 for original, unchanged copy and modified input; MATCH / NOT MATCH; avalanche statistics."],
        ["C  Classical ciphers", "1 Caesar (text, integer shift), 2 Transposition (text, keyword), 3 Playfair (text, keyword). Then `d` to decrypt a ciphertext you type.",
         "Plaintext, key, matrix / digraphs, ciphertext, recovered plaintext and OK check."],
        ["D  DES round", "32-bit binary R and 48-bit binary round key (Enter = textbook example).",
         "Each stage in binary with its bit length (32 -> 48 -> 48 -> 32 -> 32), including every S-box row/column lookup."],
        ["E  DES sub-keys", "A 64-bit key as 16 hex characters (Enter = 133457799BBCDFF1).",
         "PC-1 result, C0/D0, and C, D and the 48-bit sub-key for all 16 rounds."],
        ["F  Diffie-Hellman", "Prime p, primitive root alpha, private a and b (Enter = 23, 5, 6, 15).",
         "Public values, both shared secrets, MATCH check, and a man-in-the-middle demonstration."],
    ], [1.2, 2.9, 2.2], size=9)
    doc.h(2, "6.3 Using the web front-end")
    doc.numbered([
        "Open a terminal in the `TUF_Security_Toolkit` folder and run `python3 webapp.py`. Your browser opens at http://127.0.0.1:8000 (if it does not, type that address into the address bar).",
        "Click a tab: A Traffic, B Hashing, C Classical ciphers, D DES round, E DES sub-keys, F Diffie-Hellman, or Run tests.",
        "Every field is pre-filled with the textbook example; change any value if you wish and press the blue button (Apply filter, Hash message, Run, Run round function, Generate sub-keys, Run exchange, Run all tests).",
        "Module A: click a filter button to try one of the seven report filters, or type your own; upload a `.pcap` file to analyse your own authorised capture.",
        "Module B: type a message (and optionally a second one), or upload any file to see a modified copy produce a different hash.",
        "Read the result in the dark output panel (green = MATCH / OK, red = NOT MATCH / error). A red message above the panel explains any invalid input.",
        "Press Ctrl+C in the terminal to stop the server.",
    ])
    doc.p("The web page and the terminal menu call exactly the same module code, so results are identical.")
    doc.h(2, "6.4 Troubleshooting")
    doc.table(["Message", "Meaning / action"], [
        ["Input error: key must be exactly 16 hex characters", "DES keys need 16 characters from 0-9 and A-F."],
        ["Input error: alpha = 4 is not a primitive root of p = 23", "Choose a primitive root, e.g. 5 for p = 23, or 3 for p = 353."],
        ["Input error: keyword must contain at least one letter", "Transposition and Playfair keywords must include letters."],
        ["cannot open capture ... / pcapng files are not supported", "Check the path; in Wireshark use File > Save As and choose the .pcap format."],
        ["unknown field 'xyz'", "The viewer supports a subset of Wireshark fields; see the list in Section 3.2."],
        ["Cannot start on port 8000", "Another program uses the port; run `python3 webapp.py --port 9000` and open http://127.0.0.1:9000."],
        ["Browser page does not open", "Open http://127.0.0.1:8000 manually. The page only works while the terminal running webapp.py stays open."],
        ["'Cannot reach the local server' on the page", "The server was stopped; restart `python3 webapp.py` and reload the page."],
    ], [2.8, 3.5], size=9.5)

    # ---- 7 -------------------------------------------------------------------------------------
    doc.h(1, "7. Deliverables Checklist")
    doc.table(["Deliverable required by the project brief", "Status / location"], [
        ["Report 1: requirements, resources, proposed design, workflow", "Report 1 document"],
        ["Report 2: implementation, modules, algorithms, test results", "This document"],
        ["Complete runnable Python source code with clear names and comments", "TUF_Security_Toolkit/ (main.py, modules/)"],
        ["Wireshark capture file (.pcap), if permitted to be shared", "sample_data/tuf_sample_capture.pcap (synthetic; own capture may be added)"],
        ["At least one screenshot per implemented module, incl. successful test outputs", "screenshots/ and Section 3-4 (Wireshark GUI screenshots to be added by the group)"],
        ["Test table: input, expected, actual, pass/fail", "Section 4.2 and tests/test_results.json"],
        ["Short user guide", "Section 6 (terminal menu and web front-end)"],
        ["Optional browser front-end (webapp.py, web/index.html)", "TUF_Security_Toolkit/ and Section 3.9"],
        ["Screenshots of each module running (terminal and browser)", "Boxes S*-T and S*-W; list in Appendix D (to be inserted by the group)"],
        ["References for external code, tables, libraries, learning material", "References"],
        ["Title page, table of contents, introduction, design, implementation, testing, observations, references", "This document's structure"],
    ], [3.8, 2.5], size=9.5)

    # ---- References ------------------------------------------------------------------------------
    doc.h(1, "References")
    for i, r in enumerate(REFERENCES, 1):
        doc.p(f"[{i}] {r}", size=10, after=3)

    # ---- Appendices --------------------------------------------------------------------------------
    doc.h(1, "Appendix A: Source Code Index", page_break=True)
    def loc(p):
        return sum(1 for _ in open(os.path.join(ROOT, p), encoding="utf-8"))
    files = [("main.py", "Menu program; --demo and --module options; input validation wrapper"),
             ("webapp.py", "Local web server (http.server): JSON endpoints for modules A-F and the tests"),
             ("web/index.html", "Single-page browser interface: one tab per module, packet table, colour-coded output"),
             ("modules/pcap_analysis.py", "read_pcap, decode_packet, compile_filter / apply_filter, demo_traffic"),
             ("modules/hashing_module.py", "sha512_hex, md5_hex, crc32_hex, compare_hashes, run_demo, run_file_demo"),
             ("modules/classical_ciphers.py", "caesar_*, transposition_*, playfair_* and demo_* functions"),
             ("modules/des_tables.py", "IP, FP, E, P, PC-1, PC-2, SHIFTS, S-boxes (FIPS 46-3)"),
             ("modules/des_round.py", "round_function, sbox_lookup, xor_bits, demo_round; des_encrypt_hex (verification only)"),
             ("modules/des_keygen.py", "generate_subkeys, permute, left_shift, check_parity, demo_keygen"),
             ("modules/diffie_hellman.py", "is_prime, is_primitive_root, run_exchange, run_mitm, demo_dh"),
             ("modules/make_sample_pcap.py", "Builds the synthetic sample capture (Ethernet/IP/TCP/UDP frames with checksums)"),
             ("tests/run_tests.py", f"{len(TESTS)} automated tests; writes tests/test_results.json"),
             ("tests/make_screenshots.py", "Renders real program output to the PNG screenshots in this report")]
    doc.table(["File", "Lines", "Main contents"], [[f, loc(f), d] for f, d in files], [2.1, 0.6, 3.6], size=9,
              align_center_cols=(1,))
    doc.p("Key excerpt - the DES round function (modules/des_round.py):", keep=True)
    doc.code('''def round_function(right32, subkey48):
    expanded = permute(right32, E)              # 32 -> 48 bits
    xored    = xor_bits(expanded, subkey48)     # 48 bits
    blocks   = [xored[i:i + 6] for i in range(0, 48, 6)]
    sbox_out = ""
    for i, blk in enumerate(blocks):            # eight 6-bit blocks -> 8 x 4 bits
        row = int(blk[0] + blk[5], 2)
        col = int(blk[1:5], 2)
        sbox_out += format(SBOXES[i][row][col], "04b")
    return permute(sbox_out, P)                 # 32 bits''', size=8.5)
    doc.p("Key excerpt - Diffie-Hellman (modules/diffie_hellman.py):", keep=True)
    doc.code('''def public_value(g, private, p):
    return pow(g, private, p)                   # alpha^a mod p (fast modular exponentiation)

def shared_secret(other_public, own_private, p):
    return pow(other_public, own_private, p)    # B^a mod p  ==  A^b mod p''', size=8.5)

    doc.h(1, "Appendix B: Capturing the Wireshark Evidence")
    doc.p("Use only your own computer, the supplied sample file, or a network you have permission to monitor.", keep=True)
    doc.numbered([
        "Open Wireshark and choose File > Open, select `sample_data/tuf_sample_capture.pcap` (or start a capture on your own interface, browse one or two pages, ping the gateway, then stop and save as .pcap).",
        "Identify the columns No., Time, Source, Destination, Protocol, Length and Info; click a packet and expand its layers in the details pane.",
        "Type each filter into the display-filter bar (it turns green when valid) and press Enter: tcp  |  udp.port == 53  |  ip.addr == 93.184.216.34  |  tcp.flags.syn == 1 && tcp.flags.ack == 0  |  http.response.code == 404  |  arp || icmp  |  !(tcp || udp).",
        "Take one screenshot per filter showing the filter bar and the resulting packet list; insert it in Section 3.2 beside the matching toolkit figure.",
        "With the sample file the counts should be 27, 4, 22, 4, 1, 8 and 8 packets. A capture of your own will give different numbers - cite only protocols that are really present.",
    ])
    doc.h(1, "Appendix C: All 16 DES Sub-keys")
    kg = dk.generate_subkeys(dk.hex_to_bits(dk.DEFAULT_KEY_HEX))
    gg = lambda b, n: " ".join(b[i:i + n] for i in range(0, len(b), n))
    doc.p(f"Key = {dk.DEFAULT_KEY_HEX}; PC-1 output = {gg(kg['key56'], 7)}", size=10)
    doc.table(["Round", "Shift", "C (28 bits)", "D (28 bits)", "Sub-key Ki (48 bits)"],
              [[r["round"], r["shift"], gg(r["C"], 7), gg(r["D"], 7), gg(r["subkey"], 6)] for r in kg["rounds"]],
              [0.5, 0.45, 1.45, 1.45, 2.45], size=7.5, align_center_cols=(0, 1))

    doc.h(1, "Appendix D: Screenshot Checklist")
    doc.p("Insert each screenshot into the matching framed box in Sections 3 and 4, then delete the grey hint text. "
          "T = terminal (`python3 main.py`), W = web front-end (`python3 webapp.py`).", keep=True)
    doc.table(["ID", "What to capture", "Suggested input"], [
        ["A-T / A-W", "Module A packet list with a filter applied", "tcp.flags.syn == 1 and tcp.flags.ack == 0  (expect 4 packets)"],
        ["B-T / B-W", "Module B hashes, MATCH for the copy and NOT MATCH for the change", "default message"],
        ["C-T / C-W", "Module C: Caesar, Transposition and Playfair (3 images each if possible)", "defaults"],
        ["D-T / D-W", "Module D stages with bit lengths", "defaults (textbook example)"],
        ["E-T / E-W", "Module E: PC-1, halves and rounds 1 and 16", "key 133457799BBCDFF1"],
        ["F-T / F-W", "Module F: public values, equal shared secrets, MITM", "p=23, alpha=5, a=6, b=15"],
        ["T-T / T-W", "Automated tests: '52 of 52 tests passed'", "-"],
        ["W0, W1", "Web front-end home page and the terminal with the server running", "-"],
        ["Wireshark F1-F7", "Wireshark GUI with each display filter (Appendix B)", "see Appendix B"],
    ], [1.2, 3.2, 1.9], size=9.5)

    return doc


def build(builder, name, date_title_start=1):
    path = os.path.join(OUTDIR, name)
    doc = builder()
    doc.fill_toc({}, 0)
    doc.save(path)
    pdf, texts = pdf_page_texts(path)
    pages = find_pages(texts, doc.toc, 2)
    missing = [t for _l, t in doc.toc if t not in pages]
    if missing:
        print("WARNING headings not found in PDF text:", missing)
    doc2 = builder()
    doc2.fill_toc(pages, 0)
    doc2.save(path)
    pdf, texts = pdf_page_texts(path)
    pages2 = find_pages(texts, doc2.toc, 2)
    if pages2 != pages:
        print("page numbers shifted after TOC fill; rebuilding once more")
        doc3 = builder()
        doc3.fill_toc(pages2, 0)
        doc3.save(path)
    print(f"{name}: {len(texts) - 1} pages")


if __name__ == "__main__":
    build(build_report1, "Report1_Requirements_and_Design.docx")
    build(build_report2, "Report2_Implementation_and_Documentation.docx")
