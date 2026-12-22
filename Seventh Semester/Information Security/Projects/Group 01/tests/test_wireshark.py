"""Tests for Module A - capture reader and display-filter engine."""
import os
import tempfile
import unittest

from modules import wireshark_analysis as wa


class TestCaptureAndFilters(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.p = wa.load_packets(wa.default_capture_path())

    def count(self, expr):
        return len(wa.apply_filter(self.p, expr))

    def test_capture_loaded(self):
        self.assertEqual(len(self.p), 43)
        self.assertEqual(self.p[0]["time"], 0.0)

    def test_protocol_filters(self):
        self.assertEqual(self.count("tcp"), 27)
        self.assertEqual(self.count("dns"), 4)
        self.assertEqual(self.count("arp"), 4)
        self.assertEqual(self.count("dhcp"), 4)
        self.assertEqual(self.count("icmp"), 4)
        self.assertEqual(self.count("http"), 8)

    def test_ip_and_port_filters(self):
        self.assertEqual(self.count("ip.addr == 192.168.10.50"), 31)
        self.assertEqual(self.count("ip.src == 192.168.10.25"), 14)
        self.assertEqual(self.count("tcp.port == 80"), 25)
        self.assertEqual(self.count("udp.port == 53"), 4)
        self.assertEqual(self.count("ip.addr == 192.168.10.0/24"), 37)   # DHCP 0.0.0.0 packets excluded

    def test_logical_filters(self):
        self.assertEqual(self.count("arp || icmp"), 8)
        self.assertEqual(self.count("!(arp || dns || dhcp)"), 31)
        self.assertEqual(self.count("tcp and ip.src == 192.168.10.31"), 6)
        self.assertEqual(self.count("not tcp"), 16)

    def test_http_filters(self):
        self.assertEqual(self.count("http.request"), 4)
        self.assertEqual(self.count('http.request.method == "POST"'), 1)
        self.assertEqual([x["no"] for x in wa.apply_filter(self.p, "http.response.code == 404")], [23])

    def test_tcp_flag_filters(self):
        self.assertEqual([x["no"] for x in wa.apply_filter(self.p, "tcp.flags.syn == 1 && tcp.flags.ack == 0")],
                         [15, 31, 35])
        self.assertEqual(self.count("tcp.flags.syn == 1 && tcp.flags.ack == 1"), 2)
        self.assertEqual(self.count("tcp.flags.reset == 1"), 1)
        self.assertEqual(self.count("tcp.flags.fin == 1"), 4)

    def test_invalid_filters(self):
        for bad in ("tcp.port ==", "(tcp", "ip.addr == 1.2.3.4 &&", "", "tcp $ udp"):
            with self.assertRaises(wa.FilterError):
                wa.apply_filter(self.p, bad)

    def test_bad_file(self):
        with self.assertRaises(FileNotFoundError):
            wa.load_packets("missing_capture.pcap")
        with tempfile.TemporaryDirectory() as d:
            path = os.path.join(d, "junk.pcap")
            with open(path, "wb") as fh:
                fh.write(b"this is not a capture file at all")
            with self.assertRaises(ValueError):
                wa.load_packets(path)


if __name__ == "__main__":
    unittest.main()
