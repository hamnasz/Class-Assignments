from io import BytesIO

import dpkt
import pytest

from app.algorithms import traffic_analysis
from app.algorithms.traffic_analysis import parse_capture
from app.services.samples import SAMPLE_PATH, is_synthetic
from app.validation.errors import InputError


def write_pcap(frames, linktype=1):
    buffer = BytesIO()
    writer = dpkt.pcap.Writer(buffer, linktype=linktype)
    for i, frame in enumerate(frames):
        writer.writepkt(frame, ts=100.0 + i)
    return buffer.getvalue()


@pytest.fixture(scope="module")
def sample():
    return parse_capture(SAMPLE_PATH.read_bytes(), "sample.pcap")


def test_sample_contents(sample):
    assert sample["summary"]["packet_count"] == 28
    counts = {p["protocol"]: p["count"] for p in sample["summary"]["protocols"]}
    assert counts == {"TCP": 14, "ICMP": 4, "HTTP": 4, "DHCP": 2, "ARP": 2, "DNS": 2}
    assert [p["http_status"] for p in sample["packets"] if p["http_status"]] == [200, 404]


def test_summary_is_consistent(sample):
    summary, packets = sample["summary"], sample["packets"]
    for key in ("sizes", "protocols"):
        assert sum(item["count"] for item in summary[key]) == len(packets)
    assert sum(t["packets"] for t in summary["timeline"]) == len(packets)
    assert sum(t["bytes"] for t in summary["timeline"]) == summary["total_bytes"]


def test_tcp_handshake_flags(sample):
    flags = [p["tcp_flags"] for p in sample["packets"] if 50017 in (p["source_port"], p["destination_port"])]
    assert flags[:3] == [["SYN"], ["SYN", "ACK"], ["ACK"]]


def test_pcapng_gives_the_same_packets(sample):
    buffer = BytesIO()
    writer = dpkt.pcapng.Writer(buffer)
    for ts, frame in dpkt.pcap.Reader(BytesIO(SAMPLE_PATH.read_bytes())):
        writer.writepkt(frame, ts=float(ts))
    result = parse_capture(buffer.getvalue(), "sample.pcapng")
    assert result["file_format"] == "PCAPNG"
    assert [p["info"] for p in result["packets"]] == [p["info"] for p in sample["packets"]]


def test_query_strings_are_not_shown():
    segment = dpkt.tcp.TCP(sport=50000, dport=80, data=b"GET /login?password=secret HTTP/1.1\r\n\r\n")
    ip = dpkt.ip.IP(src=b"\x01" * 4, dst=b"\x02" * 4, p=6, data=segment)
    ip.len = len(ip)
    result = parse_capture(write_pcap([bytes(dpkt.ethernet.Ethernet(data=ip, type=0x0800))]), "x")
    assert result["packets"][0]["info"] == "GET /login HTTP/1.1"
    assert "secret" not in str(result)


def test_malformed_packets_are_kept_as_rows():
    frames = [b"\x00", b"\xff" * 40, b"\x00" * 12 + b"\x08\x00" + b"\x45"]
    assert parse_capture(write_pcap(frames), "x")["summary"]["packet_count"] == 3


def test_damaged_ending_keeps_earlier_packets():
    result = parse_capture(SAMPLE_PATH.read_bytes()[:-5], "cut")
    assert result["summary"]["packet_count"] >= 27


def test_packet_limit(monkeypatch):
    monkeypatch.setattr(traffic_analysis, "MAX_PACKETS", 10)
    result = parse_capture(SAMPLE_PATH.read_bytes(), "x")
    assert result["truncated"] and len(result["packets"]) == 10


@pytest.mark.parametrize("data", [
    b"", b"hello", b"%PDF-1.7" + b"0" * 100, write_pcap([]), b"\x0a\x0d\x0d\x0a" + b"\xff" * 40,
])
def test_rejects_files_that_are_not_captures(data):
    with pytest.raises(InputError):
        parse_capture(data, "x")


def test_synthetic_file_is_recognised_by_content():
    data = SAMPLE_PATH.read_bytes()
    assert is_synthetic(data) and not is_synthetic(data + b"0")
