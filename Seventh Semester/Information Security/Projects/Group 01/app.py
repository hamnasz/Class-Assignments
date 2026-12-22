"""
Simple local web frontend server for:
  Secure University Information Environment - Information Security (CS-418)
  The University of Faisalabad

Uses ONLY the Python 3 standard library. No packages need to be installed.

Run by double-clicking Start_Frontend.bat, or from a terminal:
    python app.py
"""

import base64
import contextlib
import io
import json
import os
import socket
import sys
import tempfile
import threading
import traceback
import unittest
import webbrowser
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import urlparse

ROOT = os.path.dirname(os.path.abspath(__file__))
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)

from modules import (
    wireshark_analysis as wa,
    hashing,
    caesar_cipher as caesar,
    columnar_transposition as columnar,
    playfair_cipher as playfair,
    des_round,
    des_key_generation as deskey,
    diffie_hellman as dh,
    demo,
)
from modules.bitutils import bin_to_hex

FRONTEND_INDEX = os.path.join(ROOT, "frontend", "index.html")
SAMPLE_DIR = os.path.join(ROOT, "sample_data")
MAX_BODY_BYTES = 25 * 1024 * 1024  # 25 MB

# In-memory state for Module A (current loaded capture)
CAPTURE_LOCK = threading.Lock()
CAPTURE_STATE = {
    "filename": "",
    "is_sample": True,
    "packets": [],
}


def _init_sample_capture():
    path = wa.default_capture_path()
    packets = wa.load_packets(path)
    with CAPTURE_LOCK:
        CAPTURE_STATE["filename"] = os.path.basename(path)
        CAPTURE_STATE["is_sample"] = True
        CAPTURE_STATE["packets"] = packets


def _demo_filters_json():
    return [
        {"title": title, "expr": expr, "meaning": meaning}
        for title, expr, meaning in wa.DEMO_FILTERS
    ]


def _packet_summary_response(packets, filename, is_sample):
    return {
        "filename": filename,
        "is_sample": is_sample,
        "count": len(packets),
        "stats": wa.protocol_statistics(packets),
        "demo_filters": _demo_filters_json(),
        "packets": packets,
    }


def _list_sample_text_files():
    if not os.path.isdir(SAMPLE_DIR):
        return []
    return sorted(
        f for f in os.listdir(SAMPLE_DIR)
        if f.lower().endswith(".txt") and os.path.isfile(os.path.join(SAMPLE_DIR, f))
    )


def _compare_detail(h1, h2):
    out = []
    cmp = hashing.compare_hashes(h1, h2)
    for alg in ("SHA-512", "MD5", "CRC32"):
        diff, total, pct = hashing.bit_difference(h1[alg], h2[alg])
        out.append({
            "alg": alg,
            "hash1": h1[alg],
            "hash2": h2[alg],
            "status": cmp[alg],
            "bits_changed": diff,
            "bits_total": total,
            "percent_changed": round(pct, 1),
        })
    return out


def _safe_sample_path(filename):
    name = os.path.basename(str(filename).strip())
    if not name or name != filename:
        raise ValueError("Invalid sample filename.")
    full = os.path.join(SAMPLE_DIR, name)
    if not os.path.isfile(full):
        raise FileNotFoundError(f"Sample file not found: {name}")
    return full


def _short_num(n):
    s = str(n)
    if len(s) <= 64:
        return s
    return f"{s[:24]}...{s[-24:]}"


def _api_caesar(body):
    mode = body.get("mode", "encrypt")
    text = str(body.get("text", ""))
    shift_raw = str(body.get("shift", "3"))
    include_brute = bool(body.get("brute_force", False))
    k = caesar.parse_shift(shift_raw)

    if mode == "decrypt":
        result = caesar.decrypt(text, k)
        step_dir = -k
        sign = "-"
    else:
        result = caesar.encrypt(text, k)
        step_dir = k
        sign = "+"

    steps = []
    for c in text:
        if c.isalpha() and c.isascii():
            base = 65 if c.isupper() else 97
            p = ord(c) - base
            out_ch = caesar._shift_char(c, step_dir)
            out_idx = (p + step_dir) % 26
            steps.append({
                "in": c,
                "p": p,
                "op": f"({p} {sign} {k}) mod 26 = {out_idx}",
                "out": out_ch,
            })
            if len(steps) >= 40:
                break

    bf = []
    if include_brute:
        target = result if mode == "encrypt" else text
        bf = [{"shift": s, "text": g} for s, g in caesar.brute_force(target)]

    roundtrip = (caesar.decrypt(result, k) == text) if mode == "encrypt" else (caesar.encrypt(result, k) == text)
    return {
        "mode": mode,
        "shift": k,
        "input": text,
        "output": result,
        "steps": steps,
        "total_letters": sum(1 for c in text if c.isalpha() and c.isascii()),
        "roundtrip": roundtrip,
        "brute_force": bf,
    }


def _api_columnar(body):
    mode = body.get("mode", "encrypt")
    text = str(body.get("text", ""))
    key = columnar.validate_key(str(body.get("key", "")))
    order = columnar.column_order(key)
    ranks = columnar.key_ranks(key)

    if mode == "decrypt":
        pad_raw = body.get("pad_len", None)
        pad_len = None
        if pad_raw is not None and str(pad_raw).strip() != "":
            pad_len = int(pad_raw)
            if pad_len < 0:
                raise ValueError("Padding length cannot be negative.")
        plain, matrix = columnar.decrypt(text, key, pad_len)
        return {
            "mode": "decrypt",
            "key": key,
            "ranks": ranks,
            "column_order": [{"col": i + 1, "letter": key[i]} for i in order],
            "prepared": columnar.prepare(text),
            "matrix": matrix,
            "pad_len": pad_len,
            "output": plain,
        }

    cipher, matrix, pad_len = columnar.encrypt(text, key)
    return {
        "mode": "encrypt",
        "key": key,
        "ranks": ranks,
        "column_order": [{"col": i + 1, "letter": key[i]} for i in order],
        "prepared": columnar.prepare(text),
        "matrix": matrix,
        "pad_len": pad_len,
        "output": cipher,
    }


def _api_playfair(body):
    mode = body.get("mode", "encrypt")
    text = str(body.get("text", ""))
    key = str(body.get("key", ""))
    if not playfair._clean(key):
        raise ValueError("Keyword must contain at least one letter (A-Z).")

    if mode == "decrypt":
        prepared, square, steps = playfair.decrypt(text, key)
        return {
            "mode": "decrypt",
            "key": key.upper(),
            "square": square,
            "steps": [{"in": a, "rule": r, "out": b} for a, r, b in steps],
            "output": prepared,
            "fillers_removed": playfair.remove_fillers(prepared),
        }

    cipher, square, steps = playfair.encrypt(text, key)
    return {
        "mode": "encrypt",
        "key": key.upper(),
        "square": square,
        "steps": [{"in": a, "rule": r, "out": b} for a, r, b in steps],
        "output": cipher,
    }


def _api_des_round(body):
    r_in = str(body.get("r", des_round.DEFAULT_R_HEX)).strip() or des_round.DEFAULT_R_HEX
    k_in = str(body.get("k", des_round.DEFAULT_K_BIN)).strip() or des_round.DEFAULT_K_BIN
    res = des_round.round_function(r_in, k_in)
    return {
        "R_bin": res["R"],
        "R_hex": bin_to_hex(res["R"]),
        "K_bin": res["K"],
        "K_hex": bin_to_hex(res["K"]),
        "expanded_bin": res["expanded"],
        "expanded_hex": bin_to_hex(res["expanded"]),
        "xored_bin": res["xored"],
        "xored_hex": bin_to_hex(res["xored"]),
        "sboxes": res["sboxes"],
        "sbox_output_bin": res["sbox_output"],
        "sbox_output_hex": bin_to_hex(res["sbox_output"]),
        "output_bin": res["output"],
        "output_hex": bin_to_hex(res["output"]),
        "stage_lengths": des_round.stage_lengths(res),
    }


def _api_des_verify():
    vectors = [
        ("0123456789ABCDEF", "133457799BBCDFF1", "85E813540F0AB405"),
        ("0000000000000000", "0000000000000000", "8CA64DE9C1B123A7"),
        ("FFFFFFFFFFFFFFFF", "FFFFFFFFFFFFFFFF", "7359B2163E4EDC58"),
    ]
    rows = []
    for pt, key, expected in vectors:
        got = des_round.des_encrypt_block(pt, key)
        back = des_round.des_encrypt_block(got, key, decrypt=True)
        rows.append({
            "key": key,
            "plaintext": pt,
            "expected": expected,
            "ciphertext": got,
            "decrypted": back,
            "pass": got == expected and back == pt,
        })
    return {"vectors": rows, "all_pass": all(r["pass"] for r in rows)}


def _api_des_block(body):
    mode = body.get("mode", "encrypt")
    block = str(body.get("block", "0123456789ABCDEF")).strip()
    key = str(body.get("key", deskey.DEFAULT_KEY_HEX)).strip()
    out = des_round.des_encrypt_block(block, key, decrypt=(mode == "decrypt"))
    return {"mode": mode, "input": block.upper(), "key": key.upper(), "output": out}


def _api_des_subkeys(body):
    key_raw = str(body.get("key", deskey.DEFAULT_KEY_HEX)).strip() or deskey.DEFAULT_KEY_HEX
    res = deskey.generate_subkeys(key_raw)
    rounds = []
    for r in res["rounds"]:
        rounds.append({
            "round": r["round"],
            "shift": r["shift"],
            "C": r["C"],
            "D": r["D"],
            "K": r["K"],
            "K_hex": bin_to_hex(r["K"]),
        })
    return {
        "key_bin": res["key64"],
        "key_hex": bin_to_hex(res["key64"]),
        "pc1": res["pc1"],
        "C0": res["C0"],
        "D0": res["D0"],
        "total_shifts": sum(r["shift"] for r in res["rounds"]),
        "rounds": rounds,
    }


def _api_dh_exchange(body):
    mode = body.get("mode", "custom")
    if mode == "rfc3526":
        p, g = dh.RFC3526_P_2048, dh.RFC3526_G
        a, b = dh.random_private(p), dh.random_private(p)
    else:
        p = int(str(body.get("p", "23")).strip())
        g = int(str(body.get("g", "5")).strip())
        a = int(str(body.get("a", "6")).strip())
        b = int(str(body.get("b", "15")).strip())

    r = dh.exchange(p, g, a, b)
    return {
        "mode": mode,
        "p": str(r["p"]),
        "p_short": _short_num(r["p"]),
        "p_bits": r["p"].bit_length(),
        "g": str(r["g"]),
        "a": str(r["a"]),
        "a_short": _short_num(r["a"]),
        "b": str(r["b"]),
        "b_short": _short_num(r["b"]),
        "A": str(r["A"]),
        "A_short": _short_num(r["A"]),
        "B": str(r["B"]),
        "B_short": _short_num(r["B"]),
        "secret_A": str(r["secret_A"]),
        "secret_A_short": _short_num(r["secret_A"]),
        "secret_B": str(r["secret_B"]),
        "secret_B_short": _short_num(r["secret_B"]),
        "match": r["match"],
    }


def _api_dh_mitm(body):
    p = int(str(body.get("p", "23")).strip())
    g = int(str(body.get("g", "5")).strip())
    a = int(str(body.get("a", "6")).strip())
    b = int(str(body.get("b", "15")).strip())
    m = int(str(body.get("m", "13")).strip())
    dh.validate_parameters(p, g, a, b)
    if not 1 < m < p - 1:
        raise ValueError("Mallory's private value m must satisfy 1 < m < p-1.")
    r = dh.simulate_mitm(p, g, a, b, m)
    return {
        "p": str(p),
        "g": str(g),
        "a": str(a),
        "b": str(b),
        "m": str(m),
        "A": str(r["A"]),
        "B": str(r["B"]),
        "M": str(r["M"]),
        "alice_key": str(r["alice_key"]),
        "bob_key": str(r["bob_key"]),
        "mallory_alice": str(r["mallory_alice"]),
        "mallory_bob": str(r["mallory_bob"]),
        "alice_bob_match": r["alice_key"] == r["bob_key"],
    }


def _api_run_tests():
    buf = io.StringIO()
    suite = unittest.defaultTestLoader.discover(os.path.join(ROOT, "tests"), top_level_dir=ROOT)
    result = unittest.TextTestRunner(stream=buf, verbosity=2).run(suite)
    return {
        "ok": result.wasSuccessful(),
        "total": result.testsRun,
        "failures": len(result.failures),
        "errors": len(result.errors),
        "skipped": len(result.skipped),
        "output": buf.getvalue(),
    }


def _api_run_demo():
    buf = io.StringIO()
    with contextlib.redirect_stdout(buf):
        demo.run_all()
    return {"output": buf.getvalue()}


class AppHandler(BaseHTTPRequestHandler):
    server_version = "SUIEFrontend/1.0"

    def log_message(self, format, *args):
        # Keep console output clean and readable
        pass

    def _send_json(self, payload, status=HTTPStatus.OK):
        raw = json.dumps(payload).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(raw)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(raw)

    def _send_html(self, path):
        with open(path, "rb") as fh:
            data = fh.read()
        self.send_response(HTTPStatus.OK)
        self.send_header("Content-Type", "text/html; charset=utf-8")
        self.send_header("Content-Length", str(len(data)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(data)

    def _read_json(self):
        length = int(self.headers.get("Content-Length", "0"))
        if length > MAX_BODY_BYTES:
            raise ValueError("Request payload is too large (max 25 MB).")
        if length == 0:
            return {}
        raw = self.rfile.read(length)
        return json.loads(raw.decode("utf-8"))

    def do_GET(self):
        path = urlparse(self.path).path
        try:
            if path in ("/", "/index.html"):
                if not os.path.isfile(FRONTEND_INDEX):
                    return self._send_json({"error": "frontend/index.html not found"}, HTTPStatus.NOT_FOUND)
                return self._send_html(FRONTEND_INDEX)

            if path == "/api/health":
                return self._send_json({
                    "ok": True,
                    "title": "Secure University Information Environment",
                    "sample_text_files": _list_sample_text_files(),
                })

            if path == "/api/wireshark/state":
                with CAPTURE_LOCK:
                    return self._send_json(_packet_summary_response(
                        CAPTURE_STATE["packets"],
                        CAPTURE_STATE["filename"],
                        CAPTURE_STATE["is_sample"],
                    ))

            if path == "/api/hashing/samples":
                return self._send_json({"files": _list_sample_text_files()})

            if path == "/api/des/verify":
                return self._send_json(_api_des_verify())

            if path == "/api/tests":
                return self._send_json(_api_run_tests())

            if path == "/api/demo":
                return self._send_json(_api_run_demo())

            return self._send_json({"error": f"Unknown endpoint: {path}"}, HTTPStatus.NOT_FOUND)
        except Exception as err:
            return self._send_json({"error": str(err)}, HTTPStatus.INTERNAL_SERVER_ERROR)

    def do_POST(self):
        path = urlparse(self.path).path
        try:
            body = self._read_json()

            if path == "/api/wireshark/load_sample":
                _init_sample_capture()
                with CAPTURE_LOCK:
                    return self._send_json(_packet_summary_response(
                        CAPTURE_STATE["packets"],
                        CAPTURE_STATE["filename"],
                        CAPTURE_STATE["is_sample"],
                    ))

            if path == "/api/wireshark/upload":
                filename = os.path.basename(str(body.get("filename", "upload.pcap"))) or "upload.pcap"
                content_b64 = str(body.get("content_b64", ""))
                data = base64.b64decode(content_b64)
                suffix = os.path.splitext(filename)[1] or ".pcap"
                tmp_path = None
                try:
                    with tempfile.NamedTemporaryFile(delete=False, suffix=suffix) as tmp:
                        tmp.write(data)
                        tmp_path = tmp.name
                    packets = wa.load_packets(tmp_path)
                finally:
                    if tmp_path and os.path.exists(tmp_path):
                        os.remove(tmp_path)
                with CAPTURE_LOCK:
                    CAPTURE_STATE["filename"] = filename
                    CAPTURE_STATE["is_sample"] = False
                    CAPTURE_STATE["packets"] = packets
                return self._send_json(_packet_summary_response(packets, filename, False))

            if path == "/api/wireshark/filter":
                expr = str(body.get("expr", "")).strip()
                with CAPTURE_LOCK:
                    all_packets = list(CAPTURE_STATE["packets"])
                if not expr:
                    return self._send_json({
                        "expr": "",
                        "count": len(all_packets),
                        "total": len(all_packets),
                        "packets": all_packets,
                    })
                matched = wa.apply_filter(all_packets, expr)
                return self._send_json({
                    "expr": expr,
                    "count": len(matched),
                    "total": len(all_packets),
                    "packets": matched,
                })

            if path == "/api/hashing/text":
                t1 = str(body.get("text1", ""))
                t2_raw = body.get("text2", "")
                t2 = t1 if t2_raw == "" else str(t2_raw)
                h1, h2 = hashing.hash_text(t1), hashing.hash_text(t2)
                return self._send_json({
                    "label1": "Message 1",
                    "label2": "Message 2",
                    "hashes1": h1,
                    "hashes2": h2,
                    "comparison": _compare_detail(h1, h2),
                    "overall_match": h1["SHA-512"] == h2["SHA-512"],
                })

            if path == "/api/hashing/sample_files":
                f1 = _safe_sample_path(body.get("file1", "student_record.txt"))
                f2 = _safe_sample_path(body.get("file2", "student_record_modified.txt"))
                h1, h2 = hashing.hash_file(f1), hashing.hash_file(f2)
                return self._send_json({
                    "label1": os.path.basename(f1),
                    "label2": os.path.basename(f2),
                    "hashes1": h1,
                    "hashes2": h2,
                    "comparison": _compare_detail(h1, h2),
                    "overall_match": h1["SHA-512"] == h2["SHA-512"],
                })

            if path == "/api/hashing/bytes":
                name1 = os.path.basename(str(body.get("name1", "File 1")))
                name2 = os.path.basename(str(body.get("name2", "File 2")))
                d1 = base64.b64decode(str(body.get("data1_b64", "")))
                d2 = base64.b64decode(str(body.get("data2_b64", "")))
                h1, h2 = hashing.hash_bytes(d1), hashing.hash_bytes(d2)
                return self._send_json({
                    "label1": name1,
                    "label2": name2,
                    "hashes1": h1,
                    "hashes2": h2,
                    "comparison": _compare_detail(h1, h2),
                    "overall_match": h1["SHA-512"] == h2["SHA-512"],
                })

            if path == "/api/hashing/avalanche":
                t1 = str(body.get("text1", "Grade: A"))
                t2 = str(body.get("text2", "Grade: B"))
                h1, h2 = hashing.hash_text(t1), hashing.hash_text(t2)
                return self._send_json({
                    "text1": t1,
                    "text2": t2,
                    "comparison": _compare_detail(h1, h2),
                    "overall_match": h1["SHA-512"] == h2["SHA-512"],
                })

            if path == "/api/caesar":
                return self._send_json(_api_caesar(body))

            if path == "/api/columnar":
                return self._send_json(_api_columnar(body))

            if path == "/api/playfair":
                return self._send_json(_api_playfair(body))

            if path == "/api/des/round":
                return self._send_json(_api_des_round(body))

            if path == "/api/des/block":
                return self._send_json(_api_des_block(body))

            if path == "/api/des/subkeys":
                return self._send_json(_api_des_subkeys(body))

            if path == "/api/dh/exchange":
                return self._send_json(_api_dh_exchange(body))

            if path == "/api/dh/mitm":
                return self._send_json(_api_dh_mitm(body))

            if path == "/api/shutdown":
                self._send_json({"ok": True, "message": "Server shutting down."})
                threading.Thread(target=self.server.shutdown, daemon=True).start()
                return

            return self._send_json({"error": f"Unknown endpoint: {path}"}, HTTPStatus.NOT_FOUND)
        except (ValueError, FileNotFoundError, wa.FilterError, json.JSONDecodeError) as err:
            return self._send_json({"error": str(err)}, HTTPStatus.BAD_REQUEST)
        except Exception as err:
            traceback.print_exc()
            return self._send_json({"error": f"Unexpected error: {err}"}, HTTPStatus.INTERNAL_SERVER_ERROR)


def _find_free_port(start=8765, end=8795):
    for port in range(start, end + 1):
        with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
            try:
                sock.bind(("127.0.0.1", port))
                return port
            except OSError:
                continue
    return 0


def main():
    _init_sample_capture()
    port = _find_free_port()
    server = ThreadingHTTPServer(("127.0.0.1", port), AppHandler)
    actual_port = server.server_address[1]
    url = f"http://127.0.0.1:{actual_port}/"

    print("=" * 64)
    print("  SECURE UNIVERSITY INFORMATION ENVIRONMENT - WEB FRONTEND")
    print("  The University of Faisalabad | CS-418 Information Security")
    print("=" * 64)
    print(f"\n  Running locally at: {url}")
    print("  Keep this window open while using the app.")
    print("  Close this window (or click Quit in the app) to stop.\n", flush=True)

    if "--no-browser" not in sys.argv:
        threading.Timer(0.4, lambda: webbrowser.open(url)).start()

    try:
        server.serve_forever()
    except KeyboardInterrupt:
        print("\nStopping server...")
    finally:
        server.server_close()


if __name__ == "__main__":
    main()
