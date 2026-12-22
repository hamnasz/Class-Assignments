#!/usr/bin/env python3
"""
Web front-end for the TUF Information Security Toolkit (CS-418).

Run:   python3 webapp.py            -> opens http://127.0.0.1:8000 in your browser
       python3 webapp.py --port 9000 --no-browser

It only IMPORTS the existing modules (no existing file is modified) and needs nothing but the
Python standard library. The server listens on 127.0.0.1 (your own computer) only.
Educational use only: use authorised data and networks.
"""
import argparse
import base64
import contextlib
import io
import json
import os
import subprocess
import sys
import tempfile
import threading
import webbrowser
from http.server import BaseHTTPRequestHandler, HTTPServer

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)

from modules import hashing_module as hm          # noqa: E402
from modules import classical_ciphers as cc       # noqa: E402
from modules import des_round as dr               # noqa: E402
from modules import des_keygen as dk              # noqa: E402
from modules import diffie_hellman as dh          # noqa: E402
from modules import pcap_analysis as pa           # noqa: E402

SAMPLE_PCAP = os.path.join(HERE, "sample_data", "tuf_sample_capture.pcap")
INDEX = os.path.join(HERE, "web", "index.html")
MAX_BODY = 20 * 1024 * 1024


def capture(func, *a, **k) -> str:
    buf = io.StringIO()
    with contextlib.redirect_stdout(buf):
        func(*a, **k)
    return buf.getvalue()


def as_int(d, key, default=None):
    v = d.get(key, "")
    if v in ("", None):
        if default is None:
            raise ValueError(f"'{key}' is required")
        return default
    try:
        return int(str(v).strip())
    except ValueError:
        raise ValueError(f"'{key}' must be a whole number")


# --------------------------------------------------------------------------- API handlers
def api_hash(d):
    if d.get("file_b64"):
        raw = base64.b64decode(d["file_b64"])
        with tempfile.NamedTemporaryFile(delete=False) as fh:
            fh.write(raw)
            name = fh.name
        try:
            out = capture(hm.run_file_demo, name)
        finally:
            os.unlink(name)
        return {"output": out.replace(name, d.get("file_name", "uploaded file"))}
    msg = d.get("message", "")
    if not msg:
        raise ValueError("message must not be empty")
    out = capture(hm.run_demo, msg)
    other = d.get("other", "")
    if other:
        r = hm.compare_hashes(hm.sha512_hex(msg.encode()), hm.sha512_hex(other.encode()))
        out += f"\nSHA-512 comparison with the second message: {r}\n"
    return {"output": out}


def api_cipher(d):
    cipher, action = d.get("cipher"), d.get("action", "demo")
    text, key = d.get("text", ""), d.get("key", "")
    if cipher == "caesar":
        shift = as_int(d, "key")
        if action == "decrypt":
            return {"output": f"Ciphertext: {text}\nShift     : {shift}\nPlaintext : {cc.caesar_decrypt(text, shift)}\n"}
        return {"output": capture(cc.demo_caesar, text, shift)}
    if cipher == "transposition":
        if action == "decrypt":
            return {"output": f"Ciphertext: {text}\nKeyword   : {key}\nPlaintext : {cc.transposition_decrypt(text, key)}   (padding X included)\n"}
        return {"output": capture(cc.demo_transposition, text, key)}
    if cipher == "playfair":
        if action == "decrypt":
            return {"output": f"Ciphertext: {text}\nKeyword   : {key}\nPlaintext : {cc.playfair_decrypt(text, key)}   (J->I, filler X kept)\n"}
        return {"output": capture(cc.demo_playfair, text, key)}
    raise ValueError("unknown cipher")


def api_desround(d):
    return {"output": capture(dr.demo_round, d.get("r", dr.DEFAULT_R), d.get("k", dr.DEFAULT_K1))}


def api_deskey(d):
    return {"output": capture(dk.demo_keygen, d.get("key", dk.DEFAULT_KEY_HEX))}


def api_dh(d):
    p, g, a, b = as_int(d, "p"), as_int(d, "g"), as_int(d, "a"), as_int(d, "b")
    m = as_int(d, "m", 13)
    return {"output": capture(dh.demo_dh, p, g, a, b, m=m)}


def api_pcap(d):
    path, tmp = SAMPLE_PCAP, None
    if d.get("pcap_b64"):
        with tempfile.NamedTemporaryFile(delete=False, suffix=".pcap") as fh:
            fh.write(base64.b64decode(d["pcap_b64"]))
            path = tmp = fh.name
    try:
        pk = pa.load_capture(path)
        hits = pa.apply_filter(pk, d.get("filter", ""))
    finally:
        if tmp:
            os.unlink(tmp)
    rows = [{"no": p["no"], "time": round(p["time"], 6), "src": p["src"], "dst": p["dst"],
             "protocol": p["protocol"], "len": p["len"], "info": p["info"]} for p in hits]
    return {"total": len(pk), "matched": len(hits), "rows": rows,
            "protocols": pa.protocol_summary(pk),
            "filters": [{"expr": e, "why": w} for e, w in pa.DEMO_FILTERS]}


def api_tests(_d):
    r = subprocess.run([sys.executable, os.path.join(HERE, "tests", "run_tests.py")],
                       capture_output=True, text=True, timeout=120, cwd=HERE)
    return {"output": r.stdout + r.stderr}


ROUTES = {"/api/hash": api_hash, "/api/cipher": api_cipher, "/api/desround": api_desround,
          "/api/deskey": api_deskey, "/api/dh": api_dh, "/api/pcap": api_pcap, "/api/tests": api_tests}


class Handler(BaseHTTPRequestHandler):
    def _send(self, code, body: bytes, ctype="application/json"):
        self.send_response(code)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("X-Content-Type-Options", "nosniff")
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self):
        if self.path in ("/", "/index.html"):
            with open(INDEX, "rb") as fh:
                self._send(200, fh.read(), "text/html; charset=utf-8")
        else:
            self._send(404, b'{"ok":false,"error":"not found"}')

    def do_POST(self):
        fn = ROUTES.get(self.path)
        if not fn:
            return self._send(404, b'{"ok":false,"error":"not found"}')
        # basic protection: only accept requests from the page served by this server
        host = self.headers.get("Host", "")
        if not (host.startswith("127.0.0.1") or host.startswith("localhost")):
            return self._send(403, b'{"ok":false,"error":"forbidden"}')
        try:
            n = int(self.headers.get("Content-Length", "0"))
            if n > MAX_BODY:
                raise ValueError("request too large")
            data = json.loads(self.rfile.read(n) or b"{}")
            res = fn(data)
            res["ok"] = True
        except ValueError as exc:
            res = {"ok": False, "error": str(exc)}
        except Exception as exc:                       # never crash the server
            res = {"ok": False, "error": f"{type(exc).__name__}: {exc}"}
        self._send(200, json.dumps(res).encode())

    def log_message(self, *a):
        pass


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--port", type=int, default=8000)
    ap.add_argument("--no-browser", action="store_true")
    args = ap.parse_args()
    try:
        srv = HTTPServer(("127.0.0.1", args.port), Handler)
    except OSError as exc:
        print(f"Cannot start on port {args.port}: {exc.strerror}. Try: python3 webapp.py --port 9000")
        return 1
    url = f"http://127.0.0.1:{args.port}"
    print(f"TUF Security Toolkit web UI running at {url}   (Ctrl+C to stop)")
    if not args.no_browser:
        threading.Timer(0.6, lambda: webbrowser.open(url)).start()
    try:
        srv.serve_forever()
    except KeyboardInterrupt:
        print("\nStopped.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
