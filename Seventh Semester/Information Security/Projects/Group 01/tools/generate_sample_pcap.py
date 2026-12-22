"""
generate_sample_pcap.py - builds sample_data/tuf_sample_traffic.pcap

This is a SYNTHETIC capture created by a script (no real network was
monitored). It imitates a small private TUF lab network so the Wireshark
module can be practised safely:

    192.168.10.1   lab gateway / DNS / DHCP server
    192.168.10.25  student PC
    192.168.10.31  second lab PC
    192.168.10.50  lab web portal (portal.tuf-lab.local)

Traffic included: DHCP (4-way), ARP, DNS, ICMP ping, TCP 3-way handshake,
HTTP GET (200 and 404), an HTTP POST login form sent in clear text, a TCP
reset from a closed port, and FIN connection teardown.

The file opens normally in Wireshark. Run:  python tools/generate_sample_pcap.py
"""

import os
import struct

BASE_TIME = 1797328800          # 2026-12-15 10:00:00 UTC (fixed so output is repeatable)

MAC = {
    "gw": bytes.fromhex("020000aa0001"),
    "pc1": bytes.fromhex("020000aa0025"),
    "pc2": bytes.fromhex("020000aa0031"),
    "web": bytes.fromhex("020000aa0050"),
    "bcast": b"\xff" * 6,
}
IP = {"gw": "192.168.10.1", "pc1": "192.168.10.25", "pc2": "192.168.10.31",
      "web": "192.168.10.50", "zero": "0.0.0.0", "bcast": "255.255.255.255"}


def ip_bytes(a):
    return bytes(int(x) for x in a.split("."))


def checksum(data):
    if len(data) % 2:
        data += b"\x00"
    s = sum(struct.unpack(f"!{len(data) // 2}H", data))
    while s >> 16:
        s = (s & 0xFFFF) + (s >> 16)
    return (~s) & 0xFFFF


def ethernet(dst, src, etype, payload):
    return dst + src + struct.pack("!H", etype) + payload


_ip_id = [0x1000]


def ipv4(src, dst, proto, payload, ttl=64):
    _ip_id[0] += 1
    hdr = struct.pack("!BBHHHBBH4s4s", 0x45, 0, 20 + len(payload), _ip_id[0], 0x4000,
                      ttl, proto, 0, ip_bytes(src), ip_bytes(dst))
    hdr = hdr[:10] + struct.pack("!H", checksum(hdr)) + hdr[12:]
    return hdr + payload


def _pseudo(src, dst, proto, length):
    return ip_bytes(src) + ip_bytes(dst) + struct.pack("!BBH", 0, proto, length)


def udp(src, dst, sp, dp, payload):
    seg = struct.pack("!HHHH", sp, dp, 8 + len(payload), 0) + payload
    c = checksum(_pseudo(src, dst, 17, len(seg)) + seg) or 0xFFFF
    return seg[:6] + struct.pack("!H", c) + seg[8:]


def tcp(src, dst, sp, dp, seq, ack, flags, payload=b"", win=64240):
    seg = struct.pack("!HHIIBBHHH", sp, dp, seq, ack, 5 << 4, flags, win, 0, 0) + payload
    c = checksum(_pseudo(src, dst, 6, len(seg)) + seg)
    return seg[:16] + struct.pack("!H", c) + seg[18:]


def icmp_echo(itype, ident, seq, data=b"TUF-lab-ping-data-0123456789abcdef"):
    msg = struct.pack("!BBHHH", itype, 0, 0, ident, seq) + data
    return msg[:2] + struct.pack("!H", checksum(msg)) + msg[4:]


def arp(op, smac, sip, tmac, tip):
    return struct.pack("!HHBBH6s4s6s4s", 1, 0x0800, 6, 4, op, smac, ip_bytes(sip), tmac, ip_bytes(tip))


def dns_name(name):
    return b"".join(bytes([len(p)]) + p.encode() for p in name.split(".")) + b"\x00"


def dns_query(tid, name):
    return struct.pack("!HHHHHH", tid, 0x0100, 1, 0, 0, 0) + dns_name(name) + struct.pack("!HH", 1, 1)


def dns_response(tid, name, addr):
    q = dns_name(name) + struct.pack("!HH", 1, 1)
    ans = b"\xc0\x0c" + struct.pack("!HHIH", 1, 1, 300, 4) + ip_bytes(addr)
    return struct.pack("!HHHHHH", tid, 0x8180, 1, 1, 0, 0) + q + ans


def dhcp(op, xid, mtype, chaddr, yiaddr="0.0.0.0", server="192.168.10.1"):
    body = struct.pack("!BBBBIHH4s4s4s4s16s64s128s", op, 1, 6, 0, xid, 0, 0x8000,
                       ip_bytes("0.0.0.0"), ip_bytes(yiaddr), ip_bytes("0.0.0.0"),
                       ip_bytes("0.0.0.0"), chaddr + b"\x00" * 10, b"\x00" * 64, b"\x00" * 128)
    opts = b"\x63\x82\x53\x63" + bytes([53, 1, mtype])
    if mtype in (2, 5):
        opts += bytes([54, 4]) + ip_bytes(server) + bytes([51, 4]) + struct.pack("!I", 86400)
        opts += bytes([1, 4]) + ip_bytes("255.255.255.0") + bytes([3, 4]) + ip_bytes(server)
        opts += bytes([6, 4]) + ip_bytes(server)
    if mtype == 3:
        opts += bytes([50, 4]) + ip_bytes(yiaddr) + bytes([54, 4]) + ip_bytes(server)
    opts += b"\xff"
    return body + opts


class Capture:
    def __init__(self):
        self.frames, self.t = [], 0.0

    def add(self, frame, dt=0.001):
        self.t += dt
        self.frames.append((self.t, frame))

    def write(self, path):
        with open(path, "wb") as fh:
            fh.write(struct.pack("<IHHiIII", 0xA1B2C3D4, 2, 4, 0, 0, 65535, 1))
            for t, frame in self.frames:
                sec = BASE_TIME + int(t)
                usec = int(round((t - int(t)) * 1_000_000))
                fh.write(struct.pack("<IIII", sec, usec, len(frame), len(frame)))
                fh.write(frame)


def ip_frame(dmac, smac, src, dst, proto, payload):
    return ethernet(dmac, smac, 0x0800, ipv4(src, dst, proto, payload))


class TcpSession:
    """Keeps track of sequence numbers for one client/server connection."""

    def __init__(self, cap, cmac, cip, cport, smac, sip, sport, cisn, sisn):
        self.cap = cap
        self.c = (cmac, cip, cport)
        self.s = (smac, sip, sport)
        self.cseq, self.sseq = cisn, sisn

    def send(self, from_client, flags, payload=b"", dt=0.002):
        a, b = (self.c, self.s) if from_client else (self.s, self.c)
        seq = self.cseq if from_client else self.sseq
        ack = self.sseq if from_client else self.cseq
        if not flags & 0x10:
            ack = 0
        seg = tcp(a[1], b[1], a[2], b[2], seq, ack, flags, payload)
        self.cap.add(ip_frame(b[0], a[0], a[1], b[1], 6, seg), dt)
        inc = len(payload) + (1 if flags & 0x03 else 0)       # SYN/FIN use 1 seq
        if from_client:
            self.cseq += inc
        else:
            self.sseq += inc

    def handshake(self):
        self.send(True, 0x02)           # SYN
        self.send(False, 0x12)          # SYN, ACK
        self.send(True, 0x10)           # ACK

    def close(self):
        self.send(True, 0x11)           # FIN, ACK
        self.send(False, 0x11)          # FIN, ACK
        self.send(True, 0x10)           # ACK


def http_response(code, reason, body):
    body = body.encode()
    return (f"HTTP/1.1 {code} {reason}\r\nServer: TUF-Lab-Portal/1.0\r\n"
            f"Content-Type: text/html\r\nContent-Length: {len(body)}\r\n"
            f"Connection: keep-alive\r\n\r\n").encode() + body


def build():
    cap = Capture()
    g, p1, p2, w = MAC["gw"], MAC["pc1"], MAC["pc2"], MAC["web"]

    # 1. DHCP: student PC obtains its address
    xid = 0x3903F326
    cap.add(ip_frame(MAC["bcast"], p1, IP["zero"], IP["bcast"], 17,
                     udp(IP["zero"], IP["bcast"], 68, 67, dhcp(1, xid, 1, p1))), 0.0)
    cap.add(ip_frame(MAC["bcast"], g, IP["gw"], IP["bcast"], 17,
                     udp(IP["gw"], IP["bcast"], 67, 68, dhcp(2, xid, 2, p1, IP["pc1"]))), 0.010)
    cap.add(ip_frame(MAC["bcast"], p1, IP["zero"], IP["bcast"], 17,
                     udp(IP["zero"], IP["bcast"], 68, 67, dhcp(1, xid, 3, p1, IP["pc1"]))), 0.004)
    cap.add(ip_frame(MAC["bcast"], g, IP["gw"], IP["bcast"], 17,
                     udp(IP["gw"], IP["bcast"], 67, 68, dhcp(2, xid, 5, p1, IP["pc1"]))), 0.008)

    # 2. ARP for the gateway
    cap.add(ethernet(MAC["bcast"], p1, 0x0806, arp(1, p1, IP["pc1"], b"\x00" * 6, IP["gw"])), 0.050)
    cap.add(ethernet(p1, g, 0x0806, arp(2, g, IP["gw"], p1, IP["pc1"])), 0.001)

    # 3. DNS lookup of the lab portal
    cap.add(ip_frame(g, p1, IP["pc1"], IP["gw"], 17,
                     udp(IP["pc1"], IP["gw"], 53111, 53, dns_query(0x1a2b, "portal.tuf-lab.local"))), 0.020)
    cap.add(ip_frame(p1, g, IP["gw"], IP["pc1"], 17,
                     udp(IP["gw"], IP["pc1"], 53, 53111, dns_response(0x1a2b, "portal.tuf-lab.local", IP["web"]))), 0.003)

    # 4. ARP for the web server, then ICMP ping (2 requests / 2 replies)
    cap.add(ethernet(MAC["bcast"], p1, 0x0806, arp(1, p1, IP["pc1"], b"\x00" * 6, IP["web"])), 0.010)
    cap.add(ethernet(p1, w, 0x0806, arp(2, w, IP["web"], p1, IP["pc1"])), 0.001)
    for seq in (1, 2):
        cap.add(ip_frame(w, p1, IP["pc1"], IP["web"], 1, icmp_echo(8, 0x0001, seq)), 0.200 if seq == 2 else 0.005)
        cap.add(ip_frame(p1, w, IP["web"], IP["pc1"], 1, icmp_echo(0, 0x0001, seq)), 0.001)

    # 5. HTTP session: handshake, GET 200, GET 404, POST login, teardown
    s = TcpSession(cap, p1, IP["pc1"], 51514, w, IP["web"], 80, 1000, 5000)
    s.handshake()
    host = "Host: portal.tuf-lab.local\r\nUser-Agent: TUF-Lab-Browser/1.0\r\n"
    s.send(True, 0x18, f"GET /index.html HTTP/1.1\r\n{host}\r\n".encode())
    s.send(False, 0x10)
    s.send(False, 0x18, http_response(200, "OK", "<html><body><h1>TUF Lab Portal</h1></body></html>"))
    s.send(True, 0x10)
    s.send(True, 0x18, f"GET /results.html HTTP/1.1\r\n{host}\r\n".encode(), dt=0.300)
    s.send(False, 0x18, http_response(404, "Not Found", "<html><body>Page not found</body></html>"))
    s.send(True, 0x10)
    form = "username=student01&password=NotARealPassword"
    s.send(True, 0x18, (f"POST /login HTTP/1.1\r\n{host}Content-Type: application/x-www-form-urlencoded\r\n"
                        f"Content-Length: {len(form)}\r\n\r\n{form}").encode(), dt=0.400)
    s.send(False, 0x18, http_response(200, "OK", "<html><body>Welcome student01</body></html>"))
    s.send(True, 0x10)
    s.close()

    # 6. Connection attempt to closed port 443 -> RST
    t = TcpSession(cap, p1, IP["pc1"], 51515, w, IP["web"], 443, 9000, 0)
    t.send(True, 0x02, dt=0.100)
    seg = tcp(IP["web"], IP["pc1"], 443, 51515, 0, 9001, 0x14)       # RST, ACK
    cap.add(ip_frame(p1, w, IP["web"], IP["pc1"], 6, seg), 0.001)

    # 7. Second lab PC: DNS lookup and a short HTTP request
    cap.add(ip_frame(g, p2, IP["pc2"], IP["gw"], 17,
                     udp(IP["pc2"], IP["gw"], 50020, 53, dns_query(0x3c4d, "portal.tuf-lab.local"))), 0.150)
    cap.add(ip_frame(p2, g, IP["gw"], IP["pc2"], 17,
                     udp(IP["gw"], IP["pc2"], 53, 50020, dns_response(0x3c4d, "portal.tuf-lab.local", IP["web"]))), 0.002)
    u = TcpSession(cap, p2, IP["pc2"], 49822, w, IP["web"], 80, 20000, 70000)
    u.handshake()
    u.send(True, 0x18, b"GET /timetable.html HTTP/1.1\r\nHost: portal.tuf-lab.local\r\n\r\n")
    u.send(False, 0x18, http_response(200, "OK", "<html><body>Timetable</body></html>"))
    u.send(True, 0x10)
    u.close()
    return cap


def main():
    here = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    out = os.path.join(here, "sample_data", "tuf_sample_traffic.pcap")
    cap = build()
    cap.write(out)
    print(f"Wrote {len(cap.frames)} packets to {out}")


if __name__ == "__main__":
    main()
