# Screenshot Checklist

Take every screenshot yourself on your own Windows laptop (Win + Shift + S) and save it in `screenshots/` with the file name below. Then replace the matching placeholder box in Report 2, Chapter 13 (click the box, delete it, Insert > Pictures).

Never use edited or fake screenshots. Use only the synthetic sample capture, an instructor-provided capture, or your own authorised traffic.

| # | File name | What must be visible | How to produce it | Done |
|---|---|---|---|---|
| 1 | `01_main_menu.png` | Full main menu | `python main.py` | [ ] |
| 2a | `02a_wireshark_packet_list.png` | Wireshark packet list with all columns (No., Time, Source, Destination, Protocol, Length, Info) | Wireshark > File > Open > `sample_data/tuf_sample_traffic.pcap` | [ ] |
| 2b | `02b_filter_port80.png` | Filter bar `tcp.port == 80` + results + "Displayed: 25" | Type filter, press Enter | [ ] |
| 2c | `02c_filter_ip.png` | `ip.addr == 192.168.10.50` (Displayed: 31) | | [ ] |
| 2d | `02d_filter_or.png` | `arp \|\| icmp` (Displayed: 8) | | [ ] |
| 2e | `02e_filter_404.png` | `http.response.code == 404` (packet 23) | | [ ] |
| 2f | `02f_filter_syn.png` | `tcp.flags.syn == 1 && tcp.flags.ack == 0` (packets 15, 31, 35) | | [ ] |
| 2g | `02g_http_post.png` (optional) | Packet 25 details with the clear-text form fields expanded | Click packet 25, expand "HTML Form URL Encoded" | [ ] |
| 2h | `02h_own_ping.png` (optional) | Your own `ping` captured on your own authorised interface, filter `icmp` | Start capture, run `ping 8.8.8.8`, stop | [ ] |
| 2i | `02i_python_filters.png` | Python Module A running the recommended filters | Menu 1 -> Enter -> 3 | [ ] |
| 3 | `03_hashing.png` | Original vs modified file: NOT MATCH; avalanche bits | Menu 2 -> 2 (defaults); Menu 2 -> 3 | [ ] |
| 4 | `04_caesar.png` | Key, arithmetic, ciphertext, recovered plaintext | Menu 3 (defaults), and a second message/key | [ ] |
| 5 | `05_columnar.png` | Matrix, column order, ciphertext, recovered plaintext | Menu 4 | [ ] |
| 6 | `06_playfair.png` | Key square, digraphs, rules, ciphertext, decrypted text | Menu 5 | [ ] |
| 7 | `07_des_round.png` | All 4 stages, S-box table, stage lengths 32-48-48-32-32; test vectors PASS | Menu 6 -> 1 (Enter, Enter); Menu 6 -> 2 | [ ] |
| 8 | `08_des_keys.png` | PC-1, C0, D0 and rounds (scroll for all 16) | Menu 7 -> Enter | [ ] |
| 9 | `09_diffie_hellman.png` | Public values, both secrets, MATCH; MITM result | Menu 8 -> 1; Menu 8 -> 3 | [ ] |
| 10 | `10_tests.png` | `Ran 56 tests ... OK` | `python main.py --test` | [ ] |

Also record in Report 2 (Section 4.2) the Windows version and Python version you used, e.g. from `python --version`.
