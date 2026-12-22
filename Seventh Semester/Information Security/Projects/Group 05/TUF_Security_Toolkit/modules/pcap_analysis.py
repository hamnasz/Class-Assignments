"""
Module A - Traffic Analysis (companion to Wireshark)
Reads a classic libpcap (.pcap) file, decodes Ethernet / ARP / IPv4 / TCP / UDP / ICMP / DNS /
DHCP / HTTP, lists packets in a Wireshark-like table (No., Time, Source, Destination, Protocol,
Length, Info) and evaluates a subset of Wireshark display-filter syntax.

This is a teaching aid that lets the instructor verify the filters used in Wireshark.
Only open capture files you are authorised to analyse.
Supported filter terms (examples):
    tcp | udp | arp | icmp | dns | dhcp | http
    ip.addr == 192.168.10.100      ip.src == ...      ip.dst == ...
    tcp.port == 80    udp.port == 53    tcp.dstport == 80    tcp.srcport == ...
    tcp.flags.syn == 1    tcp.flags.ack == 1    tcp.flags.fin == 1    tcp.flags.rst == 1
    http.response.code == 404    http.request.method == "GET"
    and / or / not (also && || !) and parentheses.  Operators: == != > < >= <=
"""
import re
import struct

# --------------------------------------------------------------------------------------------
# Reading and decoding
# --------------------------------------------------------------------------------------------
def read_pcap(path: str) -> list:
    """Return a list of (timestamp, frame_bytes) from a classic .pcap file."""
    try:
        with open(path, "rb") as fh:
            data = fh.read()
    except OSError as exc:
        raise ValueError(f"cannot open capture '{path}': {exc.strerror}") from exc
    if len(data) < 24:
        raise ValueError("file is too short to be a pcap capture")
    magic = struct.unpack("<I", data[:4])[0]
    if magic in (0xA1B2C3D4, 0xA1B23C4D):
        end, nano = "<", magic == 0xA1B23C4D
    elif magic in (0xD4C3B2A1, 0x4D3CB2A1):
        end, nano = ">", magic == 0x4D3CB2A1
    elif data[:4] == b"\x0a\x0d\x0d\x0a":
        raise ValueError("pcapng files are not supported by this reader; in Wireshark use "
                         "File > Save As > 'Wireshark/tcpdump - pcap' or use the sample .pcap")
    else:
        raise ValueError("not a pcap file (bad magic number)")
    pos, out = 24, []
    while pos + 16 <= len(data):
        sec, frac, incl, _orig = struct.unpack(end + "IIII", data[pos:pos + 16])
        pos += 16
        frame = data[pos:pos + incl]
        pos += incl
        out.append((sec + frac / (1e9 if nano else 1e6), frame))
    return out


def _ip(b: bytes) -> str:
    return ".".join(str(x) for x in b)


def _mac(b: bytes) -> str:
    return ":".join(f"{x:02x}" for x in b)


def _dns_name(msg: bytes, pos: int) -> tuple:
    labels, jumped, end = [], False, pos
    while pos < len(msg):
        ln = msg[pos]
        if ln == 0:
            pos += 1
            break
        if ln & 0xC0 == 0xC0:
            ptr = ((ln & 0x3F) << 8) | msg[pos + 1]
            if not jumped:
                end = pos + 2
            pos, jumped = ptr, True
            continue
        labels.append(msg[pos + 1:pos + 1 + ln].decode("ascii", "replace"))
        pos += 1 + ln
    return ".".join(labels), (end if jumped else pos)


def decode_packet(no: int, ts: float, t0: float, frame: bytes) -> dict:
    """Decode one frame into a dict of display columns and filterable fields."""
    p = {"no": no, "time": ts - t0, "len": len(frame), "protos": {"frame"}, "src": "", "dst": "",
         "protocol": "Ethernet", "info": "", "f": {}}
    f = p["f"]
    if len(frame) < 14:
        p["info"] = "Malformed frame"
        return p
    p["protos"].add("eth")
    p["src"], p["dst"] = _mac(frame[6:12]), _mac(frame[0:6])
    etype, payload = struct.unpack("!H", frame[12:14])[0], frame[14:]
    if etype == 0x0806 and len(payload) >= 28:                           # ---- ARP
        op = struct.unpack("!H", payload[6:8])[0]
        smac, sip, tmac, tip = _mac(payload[8:14]), _ip(payload[14:18]), _mac(payload[18:24]), _ip(payload[24:28])
        p["protos"].add("arp")
        p["protocol"] = "ARP"
        f["arp.opcode"] = op
        p["info"] = (f"Who has {tip}? Tell {sip}" if op == 1 else f"{sip} is at {smac}")
    elif etype == 0x0800 and len(payload) >= 20:                         # ---- IPv4
        ihl = (payload[0] & 0x0F) * 4
        proto, src, dst = payload[9], _ip(payload[12:16]), _ip(payload[16:20])
        p["src"], p["dst"] = src, dst
        f["ip.src"], f["ip.dst"], f["ip.proto"], f["ip.ttl"] = src, dst, proto, payload[8]
        f["ip.addr"] = (src, dst)
        p["protos"].add("ip")
        body = payload[ihl:]
        if proto == 1 and len(body) >= 8:                                 # ICMP
            p["protos"].add("icmp")
            p["protocol"] = "ICMP"
            f["icmp.type"] = body[0]
            kind = {8: "Echo (ping) request", 0: "Echo (ping) reply"}.get(body[0], f"type {body[0]}")
            p["info"] = f"{kind} id=0x{struct.unpack('!H', body[4:6])[0]:04x}, seq={struct.unpack('!H', body[6:8])[0]}"
        elif proto == 17 and len(body) >= 8:                              # UDP
            sp, dp = struct.unpack("!HH", body[:4])
            data = body[8:]
            f["udp.srcport"], f["udp.dstport"], f["udp.port"] = sp, dp, (sp, dp)
            p["protos"].add("udp")
            p["protocol"] = "UDP"
            p["info"] = f"{sp} → {dp} Len={len(data)}"
            if 53 in (sp, dp) and len(data) >= 12:                        # DNS
                tid, flags, qd, an = struct.unpack("!HHHH", data[:8])
                name, _ = _dns_name(data, 12)
                p["protos"].add("dns")
                p["protocol"] = "DNS"
                f["dns.qry.name"] = name
                if flags & 0x8000:
                    ip = _ip(data[-4:]) if an else ""
                    p["info"] = f"Standard query response 0x{tid:04x} A {name} A {ip}"
                else:
                    p["info"] = f"Standard query 0x{tid:04x} A {name}"
            elif {sp, dp} == {67, 68} and len(data) >= 241:               # DHCP
                p["protos"].add("dhcp")
                p["protos"].add("bootp")
                p["protocol"] = "DHCP"
                mt = data[240:].split(b"\x35\x01")[1][0] if b"\x35\x01" in data[240:] else 0
                name = {1: "Discover", 2: "Offer", 3: "Request", 5: "ACK"}.get(mt, str(mt))
                f["dhcp.option.dhcp"] = mt
                p["info"] = f"DHCP {name} - Transaction ID 0x{struct.unpack('!I', data[4:8])[0]:08x}"
        elif proto == 6 and len(body) >= 20:                              # TCP
            sp, dp, seq, ack, off, fl = struct.unpack("!HHIIBB", body[:14])
            hl = (off >> 4) * 4
            data = body[hl:]
            names = [("FIN", 0x01), ("SYN", 0x02), ("RST", 0x04), ("PSH", 0x08), ("ACK", 0x10), ("URG", 0x20)]
            flagtxt = ", ".join(n for n, b in names if fl & b)
            f.update({"tcp.srcport": sp, "tcp.dstport": dp, "tcp.port": (sp, dp), "tcp.seq": seq,
                      "tcp.ack": ack, "tcp.len": len(data), "tcp.flags.fin": int(bool(fl & 1)),
                      "tcp.flags.syn": int(bool(fl & 2)), "tcp.flags.rst": int(bool(fl & 4)),
                      "tcp.flags.push": int(bool(fl & 8)), "tcp.flags.ack": int(bool(fl & 16))})
            p["protos"].add("tcp")
            p["protocol"] = "TCP"
            p["info"] = f"{sp} → {dp} [{flagtxt}] Seq={seq} Ack={ack} Len={len(data)}"
            if data.startswith(b"GET ") or data.startswith(b"POST ") or data.startswith(b"HTTP/1."):
                text = data.decode("latin-1", "replace")
                first = text.split("\r\n", 1)[0]
                p["protos"].add("http")
                p["protocol"] = "HTTP"
                p["info"] = first
                if first.startswith("HTTP/"):
                    parts = first.split(" ", 2)
                    f["http.response.code"] = int(parts[1]) if len(parts) > 1 and parts[1].isdigit() else 0
                else:
                    f["http.request.method"] = first.split(" ")[0]
                    f["http.request.uri"] = first.split(" ")[1] if " " in first else ""
            elif dp == 443 or sp == 443:
                if data[:1] == b"\x16":
                    p["protocol"] = "TLS"
                    p["protos"].add("tls")
                    p["info"] = "Client Hello (placeholder bytes)"
    else:
        p["info"] = f"EtherType 0x{etype:04x}"
    return p


def load_capture(path: str) -> list:
    raw = read_pcap(path)
    if not raw:
        return []
    t0 = raw[0][0]
    return [decode_packet(i + 1, ts, t0, fr) for i, (ts, fr) in enumerate(raw)]


# --------------------------------------------------------------------------------------------
# Display-filter engine (subset of Wireshark syntax)
# --------------------------------------------------------------------------------------------
_TOKEN = re.compile(r'\s*(?:(==|!=|>=|<=|>|<|\(|\)|&&|\|\||!)|("[^"]*")|([A-Za-z0-9_.:\-]+))')


def _tokenize(expr: str) -> list:
    pos, out = 0, []
    expr = expr.strip()
    while pos < len(expr):
        m = _TOKEN.match(expr, pos)
        if not m or m.end() == pos:
            raise ValueError(f"unexpected character near: {expr[pos:pos + 10]!r}")
        pos = m.end()
        tok = m.group(1) or m.group(2) or m.group(3)
        out.append({"&&": "and", "||": "or", "!": "not"}.get(tok, tok.lower() if tok.lower() in ("and", "or", "not") else tok))
    return out


class _Parser:
    def __init__(self, toks):
        self.t, self.i = toks, 0

    def peek(self):
        return self.t[self.i] if self.i < len(self.t) else None

    def take(self):
        tok = self.peek()
        self.i += 1
        return tok

    def parse(self):
        node = self.p_or()
        if self.peek() is not None:
            raise ValueError(f"unexpected token {self.peek()!r}")
        return node

    def p_or(self):
        n = self.p_and()
        while self.peek() == "or":
            self.take()
            n = ("or", n, self.p_and())
        return n

    def p_and(self):
        n = self.p_not()
        while self.peek() == "and":
            self.take()
            n = ("and", n, self.p_not())
        return n

    def p_not(self):
        if self.peek() == "not":
            self.take()
            return ("not", self.p_not())
        return self.p_atom()

    def p_atom(self):
        tok = self.take()
        if tok is None:
            raise ValueError("incomplete filter expression")
        if tok == "(":
            n = self.p_or()
            if self.take() != ")":
                raise ValueError("missing closing parenthesis")
            return n
        if tok in (")", "==", "!=", ">", "<", ">=", "<=", "and", "or"):
            raise ValueError(f"unexpected token {tok!r}")
        if self.peek() in ("==", "!=", ">", "<", ">=", "<="):
            op = self.take()
            val = self.take()
            if val is None or val in ("(", ")", "and", "or", "not"):
                raise ValueError(f"missing value after {op}")
            return ("cmp", tok.lower(), op, val)
        return ("proto", tok.lower())


def compile_filter(expr: str):
    """Parse a display filter; raises ValueError with a readable message when invalid."""
    if not expr or not expr.strip():
        return ("true",)
    return _Parser(_tokenize(expr)).parse()


def _coerce(val: str, sample):
    val = val.strip('"')
    if isinstance(sample, int):
        try:
            return int(val)
        except ValueError:
            raise ValueError(f"expected a number but got {val!r}")
    return val


def _cmp(a, op, b):
    return {"==": a == b, "!=": a != b, ">": a > b, "<": a < b, ">=": a >= b, "<=": a <= b}[op]


def _eval(node, pkt) -> bool:
    kind = node[0]
    if kind == "true":
        return True
    if kind == "and":
        return _eval(node[1], pkt) and _eval(node[2], pkt)
    if kind == "or":
        return _eval(node[1], pkt) or _eval(node[2], pkt)
    if kind == "not":
        return not _eval(node[1], pkt)
    if kind == "proto":
        return node[1] in pkt["protos"]
    _, field, op, val = node
    if field not in pkt["f"]:
        if field in _KNOWN_FIELDS:
            return op == "!="
        raise ValueError(f"unknown field {field!r}")
    cur = pkt["f"][field]
    if isinstance(cur, tuple):                                  # ip.addr / tcp.port / udp.port
        vals = [_coerce(val, c) for c in cur]
        hits = [_cmp(c, "==", v) for c, v in zip(cur, vals)]
        return (not any(hits)) if op == "!=" else any(hits)
    return _cmp(cur, op, _coerce(val, cur))


_KNOWN_FIELDS = {"ip.src", "ip.dst", "ip.addr", "ip.proto", "ip.ttl", "tcp.srcport", "tcp.dstport",
                 "tcp.port", "tcp.seq", "tcp.ack", "tcp.len", "tcp.flags.fin", "tcp.flags.syn",
                 "tcp.flags.rst", "tcp.flags.push", "tcp.flags.ack", "udp.srcport", "udp.dstport",
                 "udp.port", "http.response.code", "http.request.method", "http.request.uri",
                 "dns.qry.name", "icmp.type", "arp.opcode", "dhcp.option.dhcp"}


def apply_filter(packets: list, expr: str) -> list:
    """Return the packets that match the display filter (raises ValueError if it is invalid)."""
    tree = compile_filter(expr)
    return [p for p in packets if _eval(tree, p)]


# --------------------------------------------------------------------------------------------
# Presentation
# --------------------------------------------------------------------------------------------
HEADER = f"{'No.':>4}  {'Time':>9}  {'Source':<17} {'Destination':<17} {'Protocol':<8} {'Len':>4}  Info"


def format_packet(p: dict) -> str:
    return (f"{p['no']:>4}  {p['time']:>9.6f}  {p['src']:<17} {p['dst']:<17} {p['protocol']:<8} "
            f"{p['len']:>4}  {p['info']}")


def print_packets(packets: list, limit: int = 0):
    print(HEADER)
    print("-" * 110)
    for p in (packets[:limit] if limit else packets):
        print(format_packet(p))


def protocol_summary(packets: list) -> dict:
    out = {}
    for p in packets:
        out[p["protocol"]] = out.get(p["protocol"], 0) + 1
    return out


# The five (or more) filters used in the project report
DEMO_FILTERS = [
    ("tcp", "Protocol filter - all TCP segments (handshakes, HTTP, TLS)"),
    ("udp.port == 53", "Port filter - DNS queries and responses"),
    ("ip.addr == 93.184.216.34", "IP filter - everything to/from the web server"),
    ("tcp.flags.syn == 1 and tcp.flags.ack == 0", "TCP-flag filter - connection attempts (SYN only)"),
    ("http.response.code == 404", "HTTP response-code filter - 'Not Found' replies"),
    ("arp or icmp", "Logical OR filter - ARP and ICMP packets"),
    ("not (tcp or udp)", "Logical NOT filter - everything that is not TCP/UDP"),
]


def demo_traffic(path: str, show=True, filters=None) -> dict:
    pk = load_capture(path)
    res = {"total": len(pk), "protocols": protocol_summary(pk), "filters": {}}
    if show:
        print("\n=== Module A: Traffic Analysis of an authorised / sample capture ===")
        print(f"Capture file : {path}")
        print(f"Packets      : {len(pk)}")
        print("Protocols    : " + ", ".join(f"{k}={v}" for k, v in sorted(res['protocols'].items())))
        print("\nFirst 12 packets:")
        print_packets(pk, 12)
    for expr, why in (filters or DEMO_FILTERS):
        hits = apply_filter(pk, expr)
        res["filters"][expr] = [p["no"] for p in hits]
        if show:
            print(f"\nFilter: {expr}")
            print(f"Meaning: {why}   -> {len(hits)} packet(s)")
            print_packets(hits, 8)
            if len(hits) > 8:
                print(f"   ... {len(hits) - 8} more")
    return res
