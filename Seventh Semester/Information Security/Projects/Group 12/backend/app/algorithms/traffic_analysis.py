"""Module A - Offline reading of PCAP and PCAPNG files.

Only header information is reported. Payload content, URL query strings and
anything that could be a credential are deliberately left out. Nothing here
opens a network interface or sends a packet.
"""

import ipaddress
import struct
from collections import Counter
from io import BytesIO

import dpkt

from app.validation.errors import InputError

MAX_PACKETS = 5000
SIZE_BUCKETS = ((0, 79), (80, 159), (160, 319), (320, 639), (640, 1279), (1280, None))
TCP_FLAGS = (("SYN", 0x02), ("ACK", 0x10), ("PSH", 0x08), ("FIN", 0x01), ("RST", 0x04), ("URG", 0x20))
HTTP_METHODS = (b"GET ", b"POST ", b"PUT ", b"HEAD ", b"DELETE ", b"OPTIONS ", b"PATCH ")
ICMP_TYPES = {
    0: "Echo (ping) reply",
    3: "Destination unreachable",
    5: "Redirect",
    8: "Echo (ping) request",
    11: "Time exceeded",
}
ICMP6_TYPES = {
    128: "Echo (ping) request",
    129: "Echo (ping) reply",
    133: "Router solicitation",
    134: "Router advertisement",
    135: "Neighbor solicitation",
    136: "Neighbor advertisement",
}
DHCP_TYPES = {
    1: "Discover", 2: "Offer", 3: "Request", 4: "Decline", 5: "ACK", 6: "NAK", 7: "Release", 8: "Inform",
}
DNS_TYPES = {1: "A", 2: "NS", 5: "CNAME", 12: "PTR", 15: "MX", 16: "TXT", 28: "AAAA", 33: "SRV", 65: "HTTPS"}
TLS_RECORDS = {20: "Change Cipher Spec", 21: "Alert", 22: "Handshake", 23: "Application Data"}

# What dpkt can raise when a packet is cut short or malformed.
PARSE_ERRORS = (dpkt.dpkt.Error, struct.error, IndexError, ValueError, AttributeError)


def _mac(raw: bytes) -> str:
    return ":".join(f"{byte:02x}" for byte in raw)


def _open_reader(data: bytes):
    """Pick the reader from the file signature, not from the file name."""
    if len(data) < 24:
        raise InputError("This file is too small to be a packet capture.", "file")
    magic = data[:4]
    try:
        if magic == b"\x0a\x0d\x0d\x0a":
            return dpkt.pcapng.Reader(BytesIO(data)), "PCAPNG"
        if magic in (b"\xd4\xc3\xb2\xa1", b"\xa1\xb2\xc3\xd4", b"\x4d\x3c\xb2\xa1", b"\xa1\xb2\x3c\x4d"):
            return dpkt.pcap.Reader(BytesIO(data)), "PCAP"
    except PARSE_ERRORS as error:
        raise InputError("The capture header is damaged and cannot be read.", "file") from error
    raise InputError("This is not a PCAP or PCAPNG file. Save the capture from Wireshark and try again.", "file")


def _network_layer(raw: bytes, link_type: int, record: dict[str, object]):
    """Remove the link-layer header and return the ARP, IPv4 or IPv6 object."""
    if link_type == dpkt.pcap.DLT_EN10MB:
        frame = dpkt.ethernet.Ethernet(raw)
        record["source"], record["destination"] = _mac(frame.src), _mac(frame.dst)
        record["details"].update({"Source MAC": _mac(frame.src), "Destination MAC": _mac(frame.dst)})
        if isinstance(frame.data, bytes):
            record["protocol"] = "Ethernet"
            record["info"] = f"EtherType 0x{frame.type:04x}"
            return None
        return frame.data
    if link_type in (dpkt.pcap.DLT_NULL, dpkt.pcap.DLT_LOOP):
        raw = raw[4:]
    elif link_type == dpkt.pcap.DLT_LINUX_SLL:
        return dpkt.sll.SLL(raw).data
    elif link_type not in (12, 14, 101, 228, 229):  # raw IP link types
        record["info"] = f"Unsupported link type {link_type}"
        return None
    return dpkt.ip6.IP6(raw) if raw[0] >> 4 == 6 else dpkt.ip.IP(raw)


def _describe_dns(payload: bytes) -> str | None:
    try:
        message = dpkt.dns.DNS(payload)
    except PARSE_ERRORS:
        return None
    if not message.qd and not message.an:
        return None
    kind = "response" if message.qr else "query"
    if not message.qd:
        return f"Standard {kind}, {len(message.an)} answer(s)"
    question = message.qd[0]
    text = f"Standard {kind} {DNS_TYPES.get(question.type, question.type)} {question.name}"
    return f"{text}, {len(message.an)} answer(s)" if message.qr else text


def _describe_dhcp(payload: bytes) -> str | None:
    try:
        message = dpkt.dhcp.DHCP(payload)
    except PARSE_ERRORS:
        return None
    for code, value in message.opts:
        if code == 53 and value:
            return f"DHCP {DHCP_TYPES.get(value[0], 'message')}"
    return None


def _describe_http(payload: bytes, record: dict[str, object]) -> str | None:
    """Return the request or status line without the query string."""
    first_line = payload.split(b"\r\n", 1)[0][:300].decode("ascii", "replace")
    parts = first_line.split(" ")
    if payload.startswith(b"HTTP/1.") and len(parts) >= 2 and parts[1].isdigit():
        record["http_status"] = int(parts[1])
        return first_line
    if payload.startswith(HTTP_METHODS) and len(parts) == 3 and parts[2].startswith("HTTP/"):
        return f"{parts[0]} {parts[1].split('?', 1)[0]} {parts[2]}"
    return None


def _read_tcp(segment: dpkt.tcp.TCP, record: dict[str, object]) -> None:
    flags = [name for name, mask in TCP_FLAGS if segment.flags & mask]
    payload = bytes(segment.data)
    record.update(protocol="TCP", source_port=segment.sport, destination_port=segment.dport, tcp_flags=flags)
    record["info"] = (
        f"{segment.sport} -> {segment.dport} [{', '.join(flags) or 'none'}] "
        f"Seq={segment.seq} Ack={segment.ack} Win={segment.win} Len={len(payload)}"
    )
    record["details"].update(
        {
            "Source port": segment.sport,
            "Destination port": segment.dport,
            "TCP flags": ", ".join(flags) or "none",
            "Sequence number": segment.seq,
            "Acknowledgment number": segment.ack,
            "Window": segment.win,
            "TCP payload length": len(payload),
        }
    )
    http = _describe_http(payload, record)
    if http:
        record.update(protocol="HTTP", info=http)
    elif len(payload) >= 5 and payload[0] in TLS_RECORDS and payload[1] == 3 and payload[2] <= 4:
        record.update(protocol="TLS", info=f"TLS {TLS_RECORDS[payload[0]]} (content not shown)")


def _read_udp(datagram: dpkt.udp.UDP, record: dict[str, object]) -> None:
    payload = bytes(datagram.data)
    ports = {datagram.sport, datagram.dport}
    record.update(protocol="UDP", source_port=datagram.sport, destination_port=datagram.dport)
    record["info"] = f"{datagram.sport} -> {datagram.dport} Len={len(payload)}"
    record["details"].update(
        {
            "Source port": datagram.sport,
            "Destination port": datagram.dport,
            "UDP payload length": len(payload),
        }
    )
    if ports & {53, 5353}:
        text = _describe_dns(payload)
        if text:
            record.update(protocol="MDNS" if 5353 in ports else "DNS", info=text)
    elif ports & {67, 68}:
        text = _describe_dhcp(payload)
        if text:
            record.update(protocol="DHCP", info=text)


def _read_packet(raw: bytes, link_type: int, record: dict[str, object]) -> None:
    """Fill ``record`` with the highest protocol that can be identified."""
    network = _network_layer(raw, link_type, record)
    if isinstance(network, dpkt.arp.ARP):
        sender, target = str(ipaddress.ip_address(network.spa)), str(ipaddress.ip_address(network.tpa))
        record.update(protocol="ARP", source=sender, destination=target, layers=["ARP"])
        record["info"] = (
            f"Who has {target}? Tell {sender}" if network.op == 1 else f"{sender} is at {_mac(network.sha)}"
        )
        return
    if isinstance(network, dpkt.ip.IP):
        version, ttl, fragment_offset = "IPv4", network.ttl, network.offset
    elif isinstance(network, dpkt.ip6.IP6):
        version, ttl, fragment_offset = "IPv6", network.hlim, 0
    else:
        return
    record.update(
        protocol=version,
        source=str(ipaddress.ip_address(network.src)),
        destination=str(ipaddress.ip_address(network.dst)),
        info=f"IP protocol number {network.p}",
        layers=[version],
    )
    record["details"].update({"IP version": version, "TTL / hop limit": ttl})
    transport = network.data
    if fragment_offset:
        record["info"] = "Later fragment of an IP packet"
    elif isinstance(transport, dpkt.tcp.TCP):
        record["layers"].append("TCP")
        _read_tcp(transport, record)
    elif isinstance(transport, dpkt.udp.UDP):
        record["layers"].append("UDP")
        _read_udp(transport, record)
    elif isinstance(transport, (dpkt.icmp.ICMP, dpkt.icmp6.ICMP6)):
        is_v4 = isinstance(transport, dpkt.icmp.ICMP)
        names = ICMP_TYPES if is_v4 else ICMP6_TYPES
        record["protocol"] = "ICMP" if is_v4 else "ICMPv6"
        record["info"] = names.get(transport.type, f"Type {transport.type}, code {transport.code}")
    if record["protocol"] not in record["layers"]:
        record["layers"].append(record["protocol"])


def _build_timeline(packets: list[dict[str, object]], start: float, duration: float) -> list[dict[str, object]]:
    """Count packets and bytes in up to 24 equal time slots."""
    slots = min(24, len(packets)) if duration else 1
    width = duration / slots
    timeline = [{"start": round(i * width, 6), "packets": 0, "bytes": 0} for i in range(slots)]
    for packet in packets:
        index = min(int((packet["epoch"] - start) / width), slots - 1) if width else 0
        timeline[index]["packets"] += 1
        timeline[index]["bytes"] += packet["length"]
    return timeline


def _summarize(packets: list[dict[str, object]]) -> dict[str, object]:
    lengths = [packet["length"] for packet in packets]
    times = [packet["epoch"] for packet in packets]
    duration = max(times) - min(times)
    counts = Counter(packet["protocol"] for packet in packets)
    return {
        "packet_count": len(packets),
        "duration_seconds": round(duration, 6),
        "total_bytes": sum(lengths),
        "average_length": round(sum(lengths) / len(lengths), 1),
        "smallest_length": min(lengths),
        "largest_length": max(lengths),
        "endpoint_count": len({p["source"] for p in packets} | {p["destination"] for p in packets}),
        "protocols": [
            {"protocol": name, "count": count, "percent": round(100 * count / len(packets), 1)}
            for name, count in counts.most_common()
        ],
        "sizes": [
            {
                "label": f"{low}-{high}" if high else f"{low}+",
                "count": sum(1 for n in lengths if n >= low and (high is None or n <= high)),
            }
            for low, high in SIZE_BUCKETS
        ],
        "timeline": _build_timeline(packets, min(times), duration),
    }


def parse_capture(data: bytes, file_name: str) -> dict[str, object]:
    """Read a capture file and return packet rows plus summary statistics."""
    reader, file_format = _open_reader(data)
    link_type = reader.datalink()
    packets: list[dict[str, object]] = []
    truncated, damaged = False, False
    iterator = iter(reader)
    while True:
        try:
            timestamp, raw = next(iterator)
        except StopIteration:
            break
        except PARSE_ERRORS:
            damaged = True
            break
        if len(packets) == MAX_PACKETS:
            truncated = True
            break
        epoch = float(timestamp)
        first_time = packets[0]["epoch"] if packets else epoch
        record: dict[str, object] = {
            "number": len(packets) + 1,
            "time": round(epoch - first_time, 6),
            "epoch": epoch,
            "source": "unknown",
            "destination": "unknown",
            "protocol": "Unknown",
            "length": len(raw),
            "info": "Not decoded",
            "source_port": None,
            "destination_port": None,
            "tcp_flags": [],
            "http_status": None,
            "layers": [],
            "details": {},
        }
        try:
            _read_packet(raw, link_type, record)
        except PARSE_ERRORS:
            record["info"] = "Malformed or unsupported packet"
        packets.append(record)
    if not packets:
        raise InputError("The capture file contains no readable packets.", "file")
    return {
        "file_name": file_name,
        "file_format": file_format,
        "file_size": len(data),
        "truncated": truncated,
        "damaged": damaged,
        "packet_limit": MAX_PACKETS,
        "summary": _summarize(packets),
        "packets": packets,
    }
