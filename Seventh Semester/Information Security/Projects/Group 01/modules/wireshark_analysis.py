"""
Module A - Wireshark Traffic Analysis (companion tool).

The main evidence for Module A is produced in Wireshark itself (screenshots of
the packet list and display filters). This module lets the same capture file be
inspected from the Python application so that results can be cross-checked:

  * reads .pcap and .pcapng files using only the Python standard library
  * decodes Ethernet, ARP, IPv4, IPv6 (basic), ICMP, TCP, UDP, DNS, DHCP, HTTP
  * prints the Wireshark-style packet list:
        No. | Time | Source | Destination | Protocol | Length | Info
  * evaluates a subset of Wireshark display-filter syntax, e.g.
        tcp, ip.addr == 192.168.10.50, tcp.port == 80, dns || arp,
        !arp, http.response.code == 404, tcp.flags.syn == 1 && tcp.flags.ack == 0

ETHICS: analyse only your own traffic, instructor-provided captures, or the
synthetic sample in sample_data/. Never capture other people's traffic without
written permission.
"""

import ipaddress
import os
import re
import struct

# ----------------------------------------------------------------------------
# 1. Capture file readers
# ----------------------------------------------------------------------------

LINKTYPE_ETHERNET = 1


def read_capture(path):
    """Return a list of (timestamp_seconds_float, raw_bytes, orig_len)."""
    if not os.path.isfile(path):
        raise FileNotFoundError(f"Capture file not found: {path}")
    with open(path, "rb") as fh:
        data = fh.read()
    if len(data) < 24:
        raise ValueError("File is too small to be a pcap/pcapng capture.")
    magic = data[:4]
    if magic == b"\x0a\x0d\x0d\x0a":
        return _read_pcapng(data)
    return _read_pcap(data)


def _read_pcap(data):
    magic_le = struct.unpack("<I", data[:4])[0]
    if magic_le in (0xA1B2C3D4, 0xA1B23C4D):
        endian = "<"
    elif magic_le in (0xD4C3B2A1, 0x4D3CB2A1):
        endian = ">"
    else:
        raise ValueError("Not a pcap or pcapng file (unknown magic number).")
    nano = struct.unpack(endian + "I", data[:4])[0] == 0xA1B23C4D
    linktype = struct.unpack(endian + "I", data[20:24])[0]
    if linktype != LINKTYPE_ETHERNET:
        raise ValueError(f"Only Ethernet captures are supported (linktype {linktype}).")
    packets, off = [], 24
    while off + 16 <= len(data):
        sec, frac, incl, orig = struct.unpack(endian + "IIII", data[off:off + 16])
        off += 16
        raw = data[off:off + incl]
        off += incl
        packets.append((sec + frac / (1e9 if nano else 1e6), raw, orig))
    return packets


def _read_pcapng(data):
    packets, off, endian, tsres = [], 0, "<", []
    while off + 12 <= len(data):
        btype_raw = data[off:off + 4]
        if btype_raw == b"\x0a\x0d\x0d\x0a":                  # Section Header
            bom = data[off + 8:off + 12]
            endian = "<" if bom == b"\x4d\x3c\x2b\x1a" else ">"
            tsres = []
        btype, blen = struct.unpack(endian + "II", data[off:off + 8])
        if blen < 12 or off + blen > len(data):
            break
        body = data[off + 8:off + blen - 4]
        if btype == 1:                                          # Interface Description
            linktype = struct.unpack(endian + "H", body[:2])[0]
            res = 1e-6
            opt = 8
            while opt + 4 <= len(body):                         # look for if_tsresol
                code, olen = struct.unpack(endian + "HH", body[opt:opt + 4])
                if code == 0:
                    break
                if code == 9 and olen >= 1:
                    v = body[opt + 4]
                    res = 2 ** -(v & 0x7F) if v & 0x80 else 10 ** -v
                opt += 4 + ((olen + 3) // 4) * 4
            tsres.append((linktype, res))
        elif btype == 6:                                        # Enhanced Packet
            iface, th, tl, cap, orig = struct.unpack(endian + "IIIII", body[:20])
            linktype, res = tsres[iface] if iface < len(tsres) else (1, 1e-6)
            if linktype == LINKTYPE_ETHERNET:
                packets.append((((th << 32) | tl) * res, body[20:20 + cap], orig))
        elif btype == 3:                                        # Simple Packet
            orig = struct.unpack(endian + "I", body[:4])[0]
            packets.append((0.0, body[4:4 + orig], orig))
        off += blen
    return packets


# ----------------------------------------------------------------------------
# 2. Protocol decoders  (fields use Wireshark field names where possible)
# ----------------------------------------------------------------------------

def _mac(b):
    return ":".join(f"{x:02x}" for x in b)


def _ip4(b):
    return ".".join(str(x) for x in b)


def _dns_name(buf, off, depth=0):
    labels = []
    while off < len(buf) and depth < 10:
        length = buf[off]
        if length == 0:
            off += 1
            break
        if length & 0xC0 == 0xC0:                       # compression pointer
            ptr = ((length & 0x3F) << 8) | buf[off + 1]
            name, _ = _dns_name(buf, ptr, depth + 1)
            labels.append(name)
            off += 2
            break
        labels.append(buf[off + 1:off + 1 + length].decode("ascii", "replace"))
        off += 1 + length
    return ".".join(l for l in labels if l), off


DNS_TYPES = {1: "A", 2: "NS", 5: "CNAME", 12: "PTR", 15: "MX", 16: "TXT", 28: "AAAA", 33: "SRV", 65: "HTTPS"}
DHCP_TYPES = {1: "Discover", 2: "Offer", 3: "Request", 4: "Decline", 5: "ACK", 6: "NAK", 7: "Release", 8: "Inform"}
ICMP_TYPES = {0: "Echo (ping) reply", 3: "Destination unreachable", 8: "Echo (ping) request", 11: "Time exceeded"}
HTTP_METHODS = ("GET ", "POST ", "PUT ", "DELETE ", "HEAD ", "OPTIONS ", "PATCH ")


def _decode_dns(payload, f, info):
    if len(payload) < 12:
        return info
    tid, flags, qd, an = struct.unpack("!HHHH", payload[:8])
    f["dns"] = True
    f["dns.id"] = tid
    f["dns.flags.response"] = (flags >> 15) & 1
    f["dns.count.answers"] = an
    off, qname, qtype = 12, "", 0
    if qd:
        qname, off = _dns_name(payload, off)
        if off + 4 <= len(payload):
            qtype = struct.unpack("!H", payload[off:off + 2])[0]
            off += 4
        f["dns.qry.name"] = qname
    tname = DNS_TYPES.get(qtype, str(qtype))
    if f["dns.flags.response"]:
        answers = []
        for _ in range(an):
            _, off = _dns_name(payload, off)
            if off + 10 > len(payload):
                break
            atype, _, _, rdlen = struct.unpack("!HHIH", payload[off:off + 10])
            off += 10
            if atype == 1 and rdlen == 4:
                answers.append(_ip4(payload[off:off + 4]))
            off += rdlen
        if answers:
            f["dns.a"] = answers
        return f"Standard query response 0x{tid:04x} {tname} {qname}" + \
            ("".join(f" A {a}" for a in answers))
    return f"Standard query 0x{tid:04x} {tname} {qname}"


def _decode_dhcp(payload, f):
    if len(payload) < 240 or payload[236:240] != b"\x63\x82\x53\x63":
        return None
    f["dhcp"] = True
    f["bootp"] = True
    xid = struct.unpack("!I", payload[4:8])[0]
    off, mtype = 240, None
    while off < len(payload):
        code = payload[off]
        if code == 255:
            break
        if code == 0:
            off += 1
            continue
        olen = payload[off + 1]
        if code == 53 and olen >= 1:
            mtype = payload[off + 2]
        off += 2 + olen
    if mtype is not None:
        f["dhcp.option.dhcp"] = mtype
    return f"DHCP {DHCP_TYPES.get(mtype, 'Message')} - Transaction ID 0x{xid:08x}"


def _decode_http(payload, f):
    try:
        text = payload.decode("latin-1")
    except Exception:
        return None
    first = text.split("\r\n", 1)[0]
    if text.startswith(HTTP_METHODS):
        parts = first.split(" ")
        f["http"] = True
        f["http.request"] = True
        f["http.request.method"] = parts[0]
        f["http.request.uri"] = parts[1] if len(parts) > 1 else ""
        m = re.search(r"\r\nHost: *([^\r\n]+)", text, re.I)
        if m:
            f["http.host"] = m.group(1).strip()
        return first
    if text.startswith("HTTP/1."):
        parts = first.split(" ", 2)
        f["http"] = True
        f["http.response"] = True
        if len(parts) > 1 and parts[1].isdigit():
            f["http.response.code"] = int(parts[1])
        return first
    return None


def decode_packet(number, ts, raw, orig_len):
    """Decode one frame into a dict of fields plus summary columns."""
    f = {"frame": True, "frame.number": number, "frame.len": orig_len, "eth": True}
    pkt = {"no": number, "time": ts, "length": orig_len, "fields": f,
           "src": "", "dst": "", "protocol": "ETH", "info": ""}
    if len(raw) < 14:
        pkt["info"] = "Truncated frame"
        return pkt
    f["eth.dst"], f["eth.src"] = _mac(raw[0:6]), _mac(raw[6:12])
    etype = struct.unpack("!H", raw[12:14])[0]
    off = 14
    if etype == 0x8100 and len(raw) >= 18:                 # 802.1Q VLAN
        f["vlan"] = True
        f["vlan.id"] = struct.unpack("!H", raw[14:16])[0] & 0x0FFF
        etype = struct.unpack("!H", raw[16:18])[0]
        off = 18
    f["eth.type"] = etype
    f["eth.addr"] = [f["eth.src"], f["eth.dst"]]
    pkt["src"], pkt["dst"] = f["eth.src"], f["eth.dst"]

    if etype == 0x0806 and len(raw) >= off + 28:           # ARP
        a = raw[off:off + 28]
        op = struct.unpack("!H", a[6:8])[0]
        spa, tpa = _ip4(a[14:18]), _ip4(a[24:28])
        f.update({"arp": True, "arp.opcode": op, "arp.src.proto_ipv4": spa,
                  "arp.dst.proto_ipv4": tpa, "arp.src.hw_mac": _mac(a[8:14])})
        pkt["protocol"] = "ARP"
        if pkt["dst"] == "ff:ff:ff:ff:ff:ff":
            pkt["dst"] = "Broadcast"
        pkt["info"] = (f"Who has {tpa}? Tell {spa}" if op == 1
                       else f"{spa} is at {_mac(a[8:14])}")
        return pkt

    if etype == 0x86DD and len(raw) >= off + 40:           # IPv6 (basic)
        h = raw[off:off + 40]
        src = str(ipaddress.IPv6Address(h[8:24]))
        dst = str(ipaddress.IPv6Address(h[24:40]))
        f.update({"ipv6": True, "ipv6.src": src, "ipv6.dst": dst, "ipv6.addr": [src, dst],
                  "ipv6.nxt": h[6]})
        pkt.update(src=src, dst=dst, protocol="IPv6", info=f"Next header {h[6]}")
        return pkt

    if etype != 0x0800 or len(raw) < off + 20:
        pkt["info"] = f"Ethertype 0x{etype:04x}"
        return pkt

    # ---- IPv4 ----
    ihl = (raw[off] & 0x0F) * 4
    total_len, = struct.unpack("!H", raw[off + 2:off + 4])
    ttl, proto = raw[off + 8], raw[off + 9]
    src, dst = _ip4(raw[off + 12:off + 16]), _ip4(raw[off + 16:off + 20])
    f.update({"ip": True, "ip.src": src, "ip.dst": dst, "ip.addr": [src, dst],
              "ip.proto": proto, "ip.ttl": ttl, "ip.len": total_len})
    pkt.update(src=src, dst=dst, protocol="IPv4", info=f"IP protocol {proto}")
    l4 = off + ihl
    end = min(len(raw), off + total_len) if total_len else len(raw)

    if proto == 1 and end - l4 >= 4:                       # ICMP
        itype, code = raw[l4], raw[l4 + 1]
        f.update({"icmp": True, "icmp.type": itype, "icmp.code": code})
        pkt["protocol"] = "ICMP"
        info = ICMP_TYPES.get(itype, f"Type {itype}")
        if itype in (0, 8) and end - l4 >= 8:
            ident, seq = struct.unpack("!HH", raw[l4 + 4:l4 + 8])
            info += f"  id=0x{ident:04x}, seq={seq}, ttl={ttl}"
        pkt["info"] = info
        return pkt

    if proto == 6 and end - l4 >= 20:                      # TCP
        sp, dp, seq, ack, offres, flags, win = struct.unpack("!HHIIBBH", raw[l4:l4 + 16])
        hlen = (offres >> 4) * 4
        payload = raw[l4 + hlen:end]
        names = [("fin", 0x01), ("syn", 0x02), ("reset", 0x04), ("push", 0x08),
                 ("ack", 0x10), ("urg", 0x20)]
        f.update({"tcp": True, "tcp.srcport": sp, "tcp.dstport": dp, "tcp.port": [sp, dp],
                  "tcp.seq_raw": seq, "tcp.ack_raw": ack, "tcp.window_size_value": win,
                  "tcp.flags": flags, "tcp.len": len(payload)})
        for n, bit in names:
            f[f"tcp.flags.{n}"] = 1 if flags & bit else 0
        pkt["protocol"] = "TCP"
        flag_txt = ", ".join(n.upper() if n != "reset" else "RST"
                             for n, bit in [("fin", 1), ("syn", 2), ("reset", 4), ("push", 8), ("ack", 16)]
                             if flags & bit)
        flag_txt = flag_txt.replace("PUSH", "PSH")
        pkt["info"] = f"{sp} -> {dp} [{flag_txt}] Seq={seq} Ack={ack} Win={win} Len={len(payload)}"
        if payload and (80 in (sp, dp) or 8080 in (sp, dp)):
            line = _decode_http(payload, f)
            if line:
                pkt["protocol"], pkt["info"] = "HTTP", line
        if 443 in (sp, dp):
            f["tls.port"] = True
        return pkt

    if proto == 17 and end - l4 >= 8:                      # UDP
        sp, dp, ulen = struct.unpack("!HHH", raw[l4:l4 + 6])
        payload = raw[l4 + 8:end]
        f.update({"udp": True, "udp.srcport": sp, "udp.dstport": dp,
                  "udp.port": [sp, dp], "udp.length": ulen})
        pkt["protocol"] = "UDP"
        pkt["info"] = f"{sp} -> {dp} Len={len(payload)}"
        if 53 in (sp, dp):
            pkt["protocol"], pkt["info"] = "DNS", _decode_dns(payload, f, pkt["info"])
        elif {sp, dp} & {67, 68}:
            line = _decode_dhcp(payload, f)
            if line:
                pkt["protocol"], pkt["info"] = "DHCP", line
        return pkt
    return pkt


def load_packets(path):
    """Read and decode a capture file. Time is relative to the first packet."""
    frames = read_capture(path)
    if not frames:
        return []
    t0 = frames[0][0]
    return [decode_packet(i, ts - t0, raw, orig)
            for i, (ts, raw, orig) in enumerate(frames, start=1)]


# ----------------------------------------------------------------------------
# 3. Display-filter engine (subset of Wireshark syntax)
# ----------------------------------------------------------------------------

class FilterError(ValueError):
    pass


_TOKEN_RE = re.compile(r"""
    \s*(?:
      (?P<lp>\() | (?P<rp>\)) |
      (?P<op>==|!=|>=|<=|>|<|&&|\|\||!) |
      (?P<str>"[^"]*") |
      (?P<word>[A-Za-z0-9_.:/\-]+)
    )""", re.X)

_WORD_OPS = {"eq": "==", "ne": "!=", "gt": ">", "lt": "<", "ge": ">=", "le": "<=",
             "contains": "contains", "and": "&&", "or": "||", "not": "!"}


def _tokenize(text):
    pos, tokens = 0, []
    text = text.strip()
    while pos < len(text):
        m = _TOKEN_RE.match(text, pos)
        if not m or m.end() == pos:
            raise FilterError(f"Unexpected character at position {pos + 1}: '{text[pos:]}'")
        pos = m.end()
        kind = m.lastgroup
        val = m.group(kind)
        if kind == "word" and val.lower() in _WORD_OPS:
            kind, val = "op", _WORD_OPS[val.lower()]
        tokens.append((kind, val))
    return tokens


COMPARE_OPS = ("==", "!=", ">", "<", ">=", "<=", "contains")


class _Parser:
    """Recursive-descent parser producing a nested tuple tree."""

    def __init__(self, tokens):
        self.t, self.i = tokens, 0

    def peek(self):
        return self.t[self.i] if self.i < len(self.t) else (None, None)

    def take(self):
        tok = self.peek()
        self.i += 1
        return tok

    def parse(self):
        if not self.t:
            raise FilterError("Empty filter.")
        node = self.or_expr()
        if self.i != len(self.t):
            raise FilterError(f"Unexpected token '{self.peek()[1]}'")
        return node

    def or_expr(self):
        node = self.and_expr()
        while self.peek() == ("op", "||"):
            self.take()
            node = ("or", node, self.and_expr())
        return node

    def and_expr(self):
        node = self.not_expr()
        while self.peek() == ("op", "&&"):
            self.take()
            node = ("and", node, self.not_expr())
        return node

    def not_expr(self):
        if self.peek() == ("op", "!"):
            self.take()
            return ("not", self.not_expr())
        return self.primary()

    def primary(self):
        kind, val = self.take()
        if kind == "lp":
            node = self.or_expr()
            if self.take()[0] != "rp":
                raise FilterError("Missing closing parenthesis.")
            return node
        if kind != "word":
            raise FilterError(f"Expected a field or protocol name, got '{val}'")
        field = val.lower()
        nk, nv = self.peek()
        if nk == "op" and nv in COMPARE_OPS:
            self.take()
            vk, vv = self.take()
            if vk not in ("word", "str"):
                raise FilterError(f"Missing value after '{nv}'")
            return ("cmp", field, nv, vv.strip('"'))
        return ("exists", field)


def _convert(raw, sample):
    """Convert filter text to the type of the field value."""
    if isinstance(sample, bool):
        return raw.lower() in ("1", "true")
    if isinstance(sample, int):
        try:
            return int(raw, 0)
        except ValueError:
            raise FilterError(f"'{raw}' is not a number")
    return raw


def _compare(value, op, raw):
    if op == "contains":
        return raw.lower() in str(value).lower()
    # IP address / CIDR comparison
    if isinstance(value, str) and re.fullmatch(r"[0-9a-fA-F:.]+", value) and ("." in value or "::" in value):
        try:
            addr = ipaddress.ip_address(value)
            if "/" in raw:
                net = ipaddress.ip_network(raw, strict=False)
                result = addr in net
                return result if op == "==" else (not result if op == "!=" else False)
            other = ipaddress.ip_address(raw)
            return {"==": addr == other, "!=": addr != other, ">": addr > other,
                    "<": addr < other, ">=": addr >= other, "<=": addr <= other}[op]
        except ValueError:
            pass
    target = _convert(raw, value)
    if isinstance(value, str):
        value, target = value.lower(), str(target).lower()
    try:
        return {"==": value == target, "!=": value != target, ">": value > target,
                "<": value < target, ">=": value >= target, "<=": value <= target}[op]
    except TypeError:
        return False


def _evaluate(node, fields):
    kind = node[0]
    if kind == "or":
        return _evaluate(node[1], fields) or _evaluate(node[2], fields)
    if kind == "and":
        return _evaluate(node[1], fields) and _evaluate(node[2], fields)
    if kind == "not":
        return not _evaluate(node[1], fields)
    if kind == "exists":
        return node[1] in fields
    _, field, op, raw = node
    if field not in fields:
        return False
    value = fields[field]
    values = value if isinstance(value, list) else [value]
    if op == "!=":       # Wireshark 3.6+ semantics: true only if ALL values differ
        return all(_compare(v, "!=", raw) for v in values)
    return any(_compare(v, op, raw) for v in values)


def compile_filter(text):
    """Parse a display filter. Raises FilterError (a ValueError) if invalid."""
    return _Parser(_tokenize(text)).parse()


def apply_filter(packets, text):
    tree = compile_filter(text)
    return [p for p in packets if _evaluate(tree, p["fields"])]


# ----------------------------------------------------------------------------
# 4. Output helpers
# ----------------------------------------------------------------------------

def format_packet_table(packets, limit=None):
    header = f"{'No.':>4}  {'Time':>9}  {'Source':<17} {'Destination':<17} {'Protocol':<8} {'Length':>6}  Info"
    lines = [header, "-" * len(header) + "-" * 30]
    shown = packets if limit is None else packets[:limit]
    for p in shown:
        info = p["info"] if len(p["info"]) <= 70 else p["info"][:67] + "..."
        lines.append(f"{p['no']:>4}  {p['time']:9.6f}  {p['src']:<17.17} {p['dst']:<17.17} "
                     f"{p['protocol']:<8} {p['length']:>6}  {info}")
    if limit is not None and len(packets) > limit:
        lines.append(f"... {len(packets) - limit} more packets")
    return "\n".join(lines)


def protocol_statistics(packets):
    stats = {}
    for p in packets:
        stats[p["protocol"]] = stats.get(p["protocol"], 0) + 1
    return dict(sorted(stats.items(), key=lambda kv: -kv[1]))


def packet_details(packet):
    lines = [f"Frame {packet['no']}: {packet['length']} bytes, time {packet['time']:.6f}s",
             f"Summary: {packet['protocol']}  {packet['info']}", "Decoded fields:"]
    for k, v in packet["fields"].items():
        if v is True:
            continue
        lines.append(f"   {k:<24} = {v}")
    return "\n".join(lines)


# Recommended filters for the demonstration (protocol, IP, port, logical, flags, HTTP)
DEMO_FILTERS = [
    ("Protocol filter", "tcp", "All TCP segments"),
    ("Protocol filter", "dns", "DNS queries and responses"),
    ("IP address filter", "ip.addr == 192.168.10.50", "Traffic to or from the lab web server"),
    ("Source IP filter", "ip.src == 192.168.10.25", "Packets sent by the student PC"),
    ("Port filter", "tcp.port == 80", "HTTP traffic on TCP port 80"),
    ("Logical OR filter", "arp || icmp", "ARP or ICMP packets"),
    ("Logical NOT filter", "!(arp || dns || dhcp)", "Everything except ARP, DNS and DHCP"),
    ("HTTP request filter", "http.request.method == \"GET\"", "HTTP GET requests"),
    ("HTTP response-code filter", "http.response.code == 404", "HTTP 404 Not Found responses"),
    ("TCP SYN flag filter", "tcp.flags.syn == 1 && tcp.flags.ack == 0", "Connection attempts (SYN only)"),
    ("TCP SYN/ACK filter", "tcp.flags.syn == 1 && tcp.flags.ack == 1", "Server replies in the 3-way handshake"),
    ("TCP RST filter", "tcp.flags.reset == 1", "Refused / reset connections"),
]


def default_capture_path():
    here = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    return os.path.join(here, "sample_data", "tuf_sample_traffic.pcap")


def run_demo_filters(packets, out=print):
    for title, expr, meaning in DEMO_FILTERS:
        result = apply_filter(packets, expr)
        out(f"\n[{title}]  {expr}")
        out(f"Purpose: {meaning} -> {len(result)} matching packet(s)")
        if result:
            out(format_packet_table(result, limit=8))


def run_interactive(ask):
    default = default_capture_path()
    print("\nUse only authorised captures (your own PC, instructor files, or the")
    print("synthetic sample in sample_data/).")
    path = ask(f"Capture file (.pcap/.pcapng) [{default}]: ").strip().strip('"') or default
    try:
        packets = load_packets(path)
    except (OSError, ValueError) as err:
        print(f"[ERROR] {err}")
        return
    print(f"Loaded {len(packets)} packets from {os.path.basename(path)}")
    while True:
        print("\n  1. Show packet list   2. Apply a display filter   3. Run recommended filters")
        print("  4. Protocol statistics   5. Packet details   0. Back to main menu")
        c = ask("Choice: ").strip()
        if c == "1":
            print(format_packet_table(packets))
        elif c == "2":
            expr = ask("Display filter (e.g. tcp.port == 80 && ip.src == 192.168.10.25): ")
            try:
                res = apply_filter(packets, expr)
            except FilterError as err:
                print(f"[INVALID FILTER] {err}")
                continue
            print(f"{len(res)} of {len(packets)} packets match '{expr}'")
            print(format_packet_table(res))
        elif c == "3":
            run_demo_filters(packets)
        elif c == "4":
            for proto, n in protocol_statistics(packets).items():
                print(f"   {proto:<8} {n:4d} packets")
        elif c == "5":
            raw = ask(f"Packet number (1-{len(packets)}): ").strip()
            if raw.isdigit() and 1 <= int(raw) <= len(packets):
                print(packet_details(packets[int(raw) - 1]))
            else:
                print("[ERROR] Invalid packet number.")
        elif c == "0":
            return
        else:
            print("[ERROR] Invalid choice.")
