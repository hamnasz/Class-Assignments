"""
Module A: Wireshark Traffic Analysis Helper (CS-418 PBL)
Reads the authorized academic capture file (`captures/tuf_campus_traffic.pcap`)
and applies genuine Wireshark display filters via `tshark` (with graceful
fallback summary if tshark is unavailable).
"""

import os
import shutil
import subprocess
from toolkit.utils import print_banner, print_subheading, prompt_non_empty, get_project_root


DEFAULT_PCAP = os.path.join(get_project_root(), "captures", "tuf_campus_traffic.pcap")

PRESET_FILTERS = [
    ("Protocol Filter (HTTP)", "http", "Displays HTTP requests and responses to the TUF portal."),
    ("Protocol Filter (DNS)", "dns", "Displays DNS name resolution queries and responses."),
    ("IP Address Filter", "ip.addr == 192.168.10.25", "Displays all packets to/from student workstation 192.168.10.25."),
    ("Port Filter (TCP Port 80)", "tcp.port == 80", "Displays TCP traffic on HTTP port 80 including handshake/FIN."),
    ("HTTP Response-Code Filter", "http.response.code == 200", "Displays successful HTTP 200 OK server responses."),
    ("TCP Flag Filter (SYN only)", "tcp.flags.syn == 1 and tcp.flags.ack == 0", "Identifies initial TCP connection attempts (SYN packets)."),
    ("Logical OR Filter (ARP or ICMP)", "arp or icmp", "Displays LAN address resolution (ARP) and ping diagnostics (ICMP)."),
    ("Protocol Filter (DHCP)", "dhcp", "Displays dynamic IP assignment (Discover/Offer/Request/ACK)."),
]


def find_tshark() -> str | None:
    """Locate tshark executable on PATH or standard Windows Wireshark install folder."""
    path = shutil.which("tshark")
    if path:
        return path
    win_default = r"C:\Program Files\Wireshark\tshark.exe"
    if os.path.isfile(win_default):
        return win_default
    return None


def run_tshark_filter(pcap_path: str, display_filter: str = "") -> list[dict]:
    """
    Execute tshark on `pcap_path` with an optional Wireshark display filter.
    Returns a list of packet dicts with No, Time, Source, Destination, Protocol, Length, Info.
    """
    tshark = find_tshark()
    if not tshark:
        raise FileNotFoundError(
            "tshark was not found. Install Wireshark or open the .pcap file directly in Wireshark."
        )
    if not os.path.isfile(pcap_path):
        raise FileNotFoundError(f"Capture file not found: {pcap_path}")

    cmd = [
        tshark,
        "-r", pcap_path,
        "-T", "fields",
        "-E", "separator=\t",
        "-e", "frame.number",
        "-e", "frame.time_relative",
        "-e", "_ws.col.Source",
        "-e", "_ws.col.Destination",
        "-e", "_ws.col.Protocol",
        "-e", "frame.len",
        "-e", "_ws.col.Info",
    ]
    if display_filter:
        cmd.extend(["-Y", display_filter])

    proc = subprocess.run(cmd, capture_output=True, text=True, check=False)
    if proc.returncode != 0:
        raise RuntimeError(f"tshark error: {proc.stderr.strip()}")

    packets = []
    for line in proc.stdout.splitlines():
        if not line.strip():
            continue
        parts = line.split("\t")
        while len(parts) < 7:
            parts.append("")
        packets.append({
            "no": parts[0],
            "time": f"{float(parts[1]):.6f}" if parts[1] else "0.000000",
            "src": parts[2],
            "dst": parts[3],
            "proto": parts[4],
            "len": parts[5],
            "info": parts[6],
        })
    return packets


def print_packet_table(packets: list[dict], title: str = "Packet List") -> None:
    """Display packets in a Wireshark-style tabular layout."""
    print_subheading(f"{title} ({len(packets)} matching packet(s))")
    if not packets:
        print("  (No packets matched this display filter.)")
        return
    header = f"{'No.':<4} {'Time':<10} {'Source':<18} {'Destination':<18} {'Proto':<8} {'Len':<5} Info"
    print(header)
    print("-" * len(header) + "-" * 24)
    for p in packets:
        info_short = p["info"][:48] + ("..." if len(p["info"]) > 48 else "")
        print(
            f"{p['no']:<4} {p['time']:<10} {p['src']:<18} {p['dst']:<18} "
            f"{p['proto']:<8} {p['len']:<5} {info_short}"
        )


def run_demo() -> dict:
    """Run all preset display filters on the authorized TUF campus capture and return counts."""
    print_banner(
        "MODULE A: WIRESHARK TRAFFIC ANALYSIS (AUTHORIZED CAMPUS CAPTURE)",
        f"Capture File: {DEFAULT_PCAP}"
    )
    all_pkts = run_tshark_filter(DEFAULT_PCAP)
    print_packet_table(all_pkts, "All Captured Packets (Unfiltered)")

    results = {"total_packets": len(all_pkts), "filters": {}}
    for label, flt, desc in PRESET_FILTERS:
        matched = run_tshark_filter(DEFAULT_PCAP, flt)
        results["filters"][flt] = len(matched)
        print_packet_table(matched, f"{label} -> Filter: {flt}")
        print(f"  Observation: {desc}")
    return results


def interactive_menu() -> None:
    """Interactive CLI menu for Module A."""
    while True:
        print_banner(
            "MODULE A: WIRESHARK TRAFFIC ANALYSIS",
            "Inspect authorized campus PCAP and test Wireshark display filters"
        )
        print("  1. View all packets in tuf_campus_traffic.pcap")
        print("  2. Run all 8 preset Wireshark display filters (Full Demo)")
        print("  3. Apply a custom Wireshark display filter")
        print("  0. Back to Main Menu")

        choice = input("\nSelect an option [0-3]: ").strip()
        try:
            if choice == "1":
                pkts = run_tshark_filter(DEFAULT_PCAP)
                print_packet_table(pkts, "All Captured Packets")
            elif choice == "2":
                run_demo()
            elif choice == "3":
                flt = prompt_non_empty("Enter Wireshark display filter", "tcp.flags.syn == 1")
                pkts = run_tshark_filter(DEFAULT_PCAP, flt)
                print_packet_table(pkts, f"Custom Filter: {flt}")
            elif choice == "0":
                return
            else:
                print("  [!] Invalid selection. Choose 0-3.")
        except Exception as exc:
            print(f"  [!] Error: {exc}")
