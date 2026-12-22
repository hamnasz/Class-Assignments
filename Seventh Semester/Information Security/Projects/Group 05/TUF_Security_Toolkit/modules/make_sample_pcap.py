"""
Generates sample_data/tuf_sample_capture.pcap - a SYNTHETIC, instructor-style capture that is
built entirely by this script (no real network was sniffed, no real user data inside).
It uses private RFC 1918 addresses and the reserved domain example.com so it is safe to share.

Protocols contained: ARP, DHCP (UDP 67/68), DNS (UDP 53), ICMP echo, TCP handshake + HTTP
(200 OK and 404 Not Found), TCP RST, and a TLS-like TCP 443 session.
The file is a valid libpcap file and opens in Wireshark. Students who capture their own
authorised traffic should use that capture for the final submission instead.
"""
import struct
import sys
import os

MAC_CLIENT = bytes.fromhex("02005e100a64")   # locally administered MACs
MAC_GW = bytes.fromhex("02005e100a01")
MAC_BCAST = b"\xff" * 6
IP_CLIENT, IP_GW, IP_WEB, IP_DNS, IP_TLS = ("192.168.10.100", "192.168.10.1", "93.184.216.34",
                                            "192.168.10.1", "203.0.113.50")


def ip_b(s):
    return bytes(int(x) for x in s.split("."))


def checksum(data: bytes) -> int:
    if len(data) % 2:
        data += b"\x00"
    s = sum(struct.unpack("!%dH" % (len(data) // 2), data))
    while s >> 16:
        s = (s & 0xFFFF) + (s >> 16)
    return ~s & 0xFFFF


def eth(dst, src, etype, payload):
    return dst + src + struct.pack("!H", etype) + payload


_ipid = [1000]


def ipv4(src, dst, proto, payload):
    _ipid[0] += 1
    hdr = struct.pack("!BBHHHBBH4s4s", 0x45, 0, 20 + len(payload), _ipid[0], 0x4000, 64, proto, 0,
                      ip_b(src), ip_b(dst))
    hdr = hdr[:10] + struct.pack("!H", checksum(hdr)) + hdr[12:]
    return hdr + payload


def tcp(src, dst, sport, dport, seq, ack, flags, payload=b""):
    hdr = struct.pack("!HHIIBBHHH", sport, dport, seq, ack, 5 << 4, flags, 64240, 0, 0)
    pseudo = ip_b(src) + ip_b(dst) + struct.pack("!BBH", 0, 6, len(hdr) + len(payload))
    c = checksum(pseudo + hdr + payload)
    return hdr[:16] + struct.pack("!H", c) + hdr[18:] + payload


def udp(src, dst, sport, dport, payload):
    ln = 8 + len(payload)
    hdr = struct.pack("!HHHH", sport, dport, ln, 0)
    pseudo = ip_b(src) + ip_b(dst) + struct.pack("!BBH", 0, 17, ln)
    c = checksum(pseudo + hdr + payload) or 0xFFFF
    return struct.pack("!HHHH", sport, dport, ln, c) + payload


def icmp_echo(kind, ident, seq, data=b"abcdefghijklmnopqrstuvwabcdefghi"):
    h = struct.pack("!BBHHH", kind, 0, 0, ident, seq) + data
    return h[:2] + struct.pack("!H", checksum(h)) + h[4:]


def arp(op, smac, sip, tmac, tip):
    return struct.pack("!HHBBH", 1, 0x0800, 6, 4, op) + smac + ip_b(sip) + tmac + ip_b(tip)


def dns_name(n):
    return b"".join(bytes([len(p)]) + p.encode() for p in n.split(".")) + b"\x00"


def dns_query(tid, name):
    return struct.pack("!HHHHHH", tid, 0x0100, 1, 0, 0, 0) + dns_name(name) + struct.pack("!HH", 1, 1)


def dns_response(tid, name, ip):
    return (struct.pack("!HHHHHH", tid, 0x8180, 1, 1, 0, 0) + dns_name(name) + struct.pack("!HH", 1, 1)
            + b"\xc0\x0c" + struct.pack("!HHIH", 1, 1, 300, 4) + ip_b(ip))


def dhcp(msg_type, xid, client_mac, yiaddr="0.0.0.0", server=False):
    op = 2 if server else 1
    fixed = struct.pack("!BBBBIHH4s4s4s4s", op, 1, 6, 0, xid, 0, 0x8000, b"\0" * 4, ip_b(yiaddr),
                        b"\0" * 4, b"\0" * 4) + client_mac + b"\0" * 10 + b"\0" * 192
    opts = b"\x63\x82\x53\x63" + bytes([53, 1, msg_type])
    if server:
        opts += bytes([54, 4]) + ip_b(IP_GW) + bytes([51, 4]) + struct.pack("!I", 86400)
    return fixed + opts + b"\xff"


def build():
    pkts, t = [], [1_765_800_000.000000]   # 2025-12-15 12:00:00 UTC (arbitrary fixed time)

    def add(frame, dt=0.01):
        t[0] += dt
        pkts.append((t[0], frame))

    # --- DHCP (DORA) --------------------------------------------------------------------------
    add(eth(MAC_BCAST, MAC_CLIENT, 0x0800, ipv4("0.0.0.0", "255.255.255.255", 17,
        udp("0.0.0.0", "255.255.255.255", 68, 67, dhcp(1, 0x3903F326, MAC_CLIENT)))), 0.0)
    add(eth(MAC_CLIENT, MAC_GW, 0x0800, ipv4(IP_GW, "192.168.10.100", 17,
        udp(IP_GW, "192.168.10.100", 67, 68, dhcp(2, 0x3903F326, MAC_CLIENT, IP_CLIENT, True)))))
    add(eth(MAC_BCAST, MAC_CLIENT, 0x0800, ipv4("0.0.0.0", "255.255.255.255", 17,
        udp("0.0.0.0", "255.255.255.255", 68, 67, dhcp(3, 0x3903F326, MAC_CLIENT)))))
    add(eth(MAC_CLIENT, MAC_GW, 0x0800, ipv4(IP_GW, "192.168.10.100", 17,
        udp(IP_GW, "192.168.10.100", 67, 68, dhcp(5, 0x3903F326, MAC_CLIENT, IP_CLIENT, True)))))
    # --- ARP ------------------------------------------------------------------------------------
    add(eth(MAC_BCAST, MAC_CLIENT, 0x0806, arp(1, MAC_CLIENT, IP_CLIENT, b"\0" * 6, IP_GW)), 0.2)
    add(eth(MAC_CLIENT, MAC_GW, 0x0806, arp(2, MAC_GW, IP_GW, MAC_CLIENT, IP_CLIENT)))
    # --- DNS ------------------------------------------------------------------------------------
    for tid, name, ip, sp in [(0x1a2b, "www.example.com", IP_WEB, 53211), (0x3c4d, "secure.example.com", IP_TLS, 53212)]:
        add(eth(MAC_GW, MAC_CLIENT, 0x0800, ipv4(IP_CLIENT, IP_DNS, 17, udp(IP_CLIENT, IP_DNS, sp, 53, dns_query(tid, name)))), 0.1)
        add(eth(MAC_CLIENT, MAC_GW, 0x0800, ipv4(IP_DNS, IP_CLIENT, 17, udp(IP_DNS, IP_CLIENT, 53, sp, dns_response(tid, name, ip)))), 0.02)
    # --- ICMP ping --------------------------------------------------------------------------------
    for i in range(1, 4):
        add(eth(MAC_GW, MAC_CLIENT, 0x0800, ipv4(IP_CLIENT, IP_GW, 1, icmp_echo(8, 1, i))), 0.5)
        add(eth(MAC_CLIENT, MAC_GW, 0x0800, ipv4(IP_GW, IP_CLIENT, 1, icmp_echo(0, 1, i))), 0.002)

    # --- TCP / HTTP session helper -----------------------------------------------------------------
    def tcp_pkt(c2s, sport, dport, ip_s, ip_d, seq, ack, flags, payload=b""):
        src, dst = (ip_s, ip_d) if c2s else (ip_d, ip_s)
        sp, dp = (sport, dport) if c2s else (dport, sport)
        m_dst, m_src = (MAC_GW, MAC_CLIENT) if c2s else (MAC_CLIENT, MAC_GW)
        return eth(m_dst, m_src, 0x0800, ipv4(src, dst, 6, tcp(src, dst, sp, dp, seq, ack, flags, payload)))

    SYN, ACK, PSH, FIN, RST = 0x02, 0x10, 0x08, 0x01, 0x04

    def http_exchange(sport, path, status_line, body, start):
        cs, ss = 1000 + start, 5000 + start
        req = (f"GET {path} HTTP/1.1\r\nHost: www.example.com\r\nUser-Agent: TUF-Lab/1.0\r\n"
               f"Accept: */*\r\nConnection: close\r\n\r\n").encode()
        resp = (f"HTTP/1.1 {status_line}\r\nContent-Type: text/html\r\nContent-Length: {len(body)}\r\n"
                f"Connection: close\r\n\r\n").encode() + body
        add(tcp_pkt(True, sport, 80, IP_CLIENT, IP_WEB, cs, 0, SYN), 0.3)
        add(tcp_pkt(False, sport, 80, IP_CLIENT, IP_WEB, ss, cs + 1, SYN | ACK), 0.03)
        add(tcp_pkt(True, sport, 80, IP_CLIENT, IP_WEB, cs + 1, ss + 1, ACK), 0.001)
        add(tcp_pkt(True, sport, 80, IP_CLIENT, IP_WEB, cs + 1, ss + 1, PSH | ACK, req), 0.002)
        add(tcp_pkt(False, sport, 80, IP_CLIENT, IP_WEB, ss + 1, cs + 1 + len(req), ACK), 0.03)
        add(tcp_pkt(False, sport, 80, IP_CLIENT, IP_WEB, ss + 1, cs + 1 + len(req), PSH | ACK, resp), 0.01)
        add(tcp_pkt(True, sport, 80, IP_CLIENT, IP_WEB, cs + 1 + len(req), ss + 1 + len(resp), ACK), 0.001)
        add(tcp_pkt(True, sport, 80, IP_CLIENT, IP_WEB, cs + 1 + len(req), ss + 1 + len(resp), FIN | ACK), 0.01)
        add(tcp_pkt(False, sport, 80, IP_CLIENT, IP_WEB, ss + 1 + len(resp), cs + 2 + len(req), FIN | ACK), 0.03)
        add(tcp_pkt(True, sport, 80, IP_CLIENT, IP_WEB, cs + 2 + len(req), ss + 2 + len(resp), ACK), 0.001)

    http_exchange(49152, "/index.html", "200 OK", b"<html><body><h1>TUF Lab Test Page</h1></body></html>", 0)
    http_exchange(49153, "/missing.html", "404 Not Found", b"<html><body>404 - page not found</body></html>", 100000)

    # --- TCP connection to a closed port -> RST ---------------------------------------------------
    add(tcp_pkt(True, 49160, 8081, IP_CLIENT, IP_WEB, 7000, 0, SYN), 0.4)
    add(tcp_pkt(False, 49160, 8081, IP_CLIENT, IP_WEB, 0, 7001, RST | ACK), 0.02)

    # --- TLS-like session on 443 (payload is placeholder bytes, no real certificate/data) ---------
    cs, ss = 9000, 19000
    add(tcp_pkt(True, 49170, 443, IP_CLIENT, IP_TLS, cs, 0, SYN), 0.4)
    add(tcp_pkt(False, 49170, 443, IP_CLIENT, IP_TLS, ss, cs + 1, SYN | ACK), 0.03)
    add(tcp_pkt(True, 49170, 443, IP_CLIENT, IP_TLS, cs + 1, ss + 1, ACK), 0.001)
    hello = b"\x16\x03\x01\x00\x30" + bytes(range(48))
    add(tcp_pkt(True, 49170, 443, IP_CLIENT, IP_TLS, cs + 1, ss + 1, PSH | ACK, hello), 0.002)
    add(tcp_pkt(False, 49170, 443, IP_CLIENT, IP_TLS, ss + 1, cs + 1 + len(hello), ACK), 0.03)
    return pkts


def write_pcap(path, pkts):
    with open(path, "wb") as fh:
        fh.write(struct.pack("<IHHiIII", 0xA1B2C3D4, 2, 4, 0, 0, 65535, 1))
        for ts, frame in pkts:
            sec = int(ts)
            fh.write(struct.pack("<IIII", sec, int(round((ts - sec) * 1e6)), len(frame), len(frame)) + frame)


if __name__ == "__main__":
    out = sys.argv[1] if len(sys.argv) > 1 else os.path.join(os.path.dirname(__file__), "..", "sample_data",
                                                             "tuf_sample_capture.pcap")
    os.makedirs(os.path.dirname(os.path.abspath(out)), exist_ok=True)
    pk = build()
    write_pcap(out, pk)
    print(f"wrote {len(pk)} packets to {os.path.abspath(out)}")
