"""Pattern 1 - Workload distribution.

Runs REAL HTTP servers on localhost (no simulation of time): four small
"admission portal" servers and a load balancer that forwards requests to them.
Each server can work on SLOTS requests at once and needs WORK seconds for each.
"""
import http.client
import statistics
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

SLOTS = 4        # requests one server can process at the same time
WORK = 0.020     # seconds of work per request
CLIENTS = 32     # students sending requests at the same time
REQUESTS = 1200  # requests per experiment


class QuietServer(ThreadingHTTPServer):
    daemon_threads = True
    request_queue_size = 128

    def handle_error(self, request, client_address):
        pass  # a client that hung up is not interesting here


class Backend:
    """One application server."""

    def __init__(self, name, work=WORK):
        self.name, self.work, self.served = name, work, 0
        slots, lock, me = threading.Semaphore(SLOTS), threading.Lock(), self

        class Handler(BaseHTTPRequestHandler):
            def do_GET(self):
                if self.path != "/health":
                    with slots:
                        time.sleep(me.work)
                    with lock:
                        me.served += 1
                body = me.name.encode()
                self.send_response(200)
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)

            def log_message(self, *args):
                pass

        self.httpd = QuietServer(("127.0.0.1", 0), Handler)
        self.port = self.httpd.server_address[1]
        self.alive = True
        threading.Thread(target=self.httpd.serve_forever, args=(0.02,), daemon=True).start()

    def kill(self):
        if self.alive:
            self.alive = False
            self.httpd.shutdown()
            self.httpd.server_close()


def fetch(port, path="/apply", timeout=5):
    conn = http.client.HTTPConnection("127.0.0.1", port, timeout=timeout)
    try:
        conn.request("GET", path)
        res = conn.getresponse()
        res.read()
        return res.status
    finally:
        conn.close()


class LoadBalancer:
    """HTTP load balancer with round robin or least connections routing."""

    def __init__(self, backends, policy="round_robin", health_checks=True, retries=1,
                 check_every=0.2):
        self.backends, self.policy, self.retries = backends, policy, retries
        self.healthy = {b.name: True for b in backends}
        self.active = {b.name: 0 for b in backends}
        self.lock, self.turn, self.running = threading.Lock(), 0, True
        lb = self

        class Handler(BaseHTTPRequestHandler):
            def do_GET(self):
                self.send_response(lb.forward(self.path))
                self.send_header("Content-Length", "0")
                self.end_headers()

            def log_message(self, *args):
                pass

        self.httpd = QuietServer(("127.0.0.1", 0), Handler)
        self.port = self.httpd.server_address[1]
        threading.Thread(target=self.httpd.serve_forever, args=(0.02,), daemon=True).start()
        if health_checks:
            threading.Thread(target=self._check_loop, args=(check_every,), daemon=True).start()

    def _check_loop(self, every):
        while self.running:
            for b in self.backends:
                try:
                    ok = fetch(b.port, "/health", timeout=1) == 200
                except OSError:
                    ok = False
                self.healthy[b.name] = ok
            time.sleep(every)

    def _choose(self, tried):
        with self.lock:
            pool = [b for b in self.backends if self.healthy[b.name] and b.name not in tried]
            if not pool:
                return None
            self.turn += 1
            if self.policy == "least_connections":
                low = min(self.active[b.name] for b in pool)
                pool = [b for b in pool if self.active[b.name] == low]
            chosen = pool[self.turn % len(pool)]
            self.active[chosen.name] += 1
            return chosen

    def forward(self, path):
        """Send the request to one server; retry on another one if it fails.

        Only safe because GET /apply is idempotent. A payment would need an
        idempotency key before it could be retried."""
        tried = set()
        for _ in range(self.retries + 1):
            b = self._choose(tried)
            if b is None:
                break
            try:
                return fetch(b.port, path)
            except (OSError, http.client.HTTPException):
                tried.add(b.name)
            finally:
                with self.lock:
                    self.active[b.name] -= 1
        return 502

    def stop(self):
        self.running = False
        self.httpd.shutdown()
        self.httpd.server_close()


def run_load(port, on_half=None):
    done, lock = [0], threading.Lock()

    def one(_):
        t = time.perf_counter()
        try:
            ok = fetch(port) == 200
        except (OSError, http.client.HTTPException):
            ok = False
        took = (time.perf_counter() - t) * 1000
        with lock:
            done[0] += 1
            half = done[0] == REQUESTS // 3
        if half and on_half:
            on_half()
        return ok, took

    start = time.perf_counter()
    with ThreadPoolExecutor(CLIENTS) as ex:
        out = list(ex.map(one, range(REQUESTS)))
    wall = time.perf_counter() - start
    times = sorted(t for ok, t in out if ok)
    good = len(times)
    return {
        "requests": REQUESTS,
        "failed": REQUESTS - good,
        "success_pct": round(100 * good / REQUESTS, 2),
        "p50_ms": round(statistics.median(times), 1),
        "p95_ms": round(times[int(0.95 * good) - 1], 1),
        "throughput_rps": round(good / wall, 1),
    }


def experiment(n, policy="round_robin", health=True, retries=1, kill=False, slow=False):
    servers = [Backend(f"app-{i + 1}", WORK * 5 if slow and i == 0 else WORK) for i in range(n)]
    lb = LoadBalancer(servers, policy, health, retries)
    try:
        res = run_load(lb.port, servers[-1].kill if kill else None)
        res["per_server"] = {b.name: b.served for b in servers}
        return res
    finally:
        lb.stop()
        for b in servers:
            b.kill()


CASES = {
    "one_server": dict(n=1),
    "four_servers": dict(n=4),
    "crash_no_checks": dict(n=4, kill=True, health=False, retries=0),
    "crash_checks_only": dict(n=4, kill=True, health=True, retries=0),
    "crash_checks_retry": dict(n=4, kill=True, health=True, retries=1),
    "slow_round_robin": dict(n=4, slow=True, policy="round_robin"),
    "slow_least_conn": dict(n=4, slow=True, policy="least_connections"),
}


def run(trials=3):
    """Each case runs `trials` times; the trial with the median p95 is reported."""
    out = {}
    for name, kw in CASES.items():
        runs = sorted((experiment(**kw) for _ in range(trials)), key=lambda r: r["p95_ms"])
        out[name] = runs[len(runs) // 2]
        out[name]["failed_all_trials"] = [r["failed"] for r in runs]
    return out
