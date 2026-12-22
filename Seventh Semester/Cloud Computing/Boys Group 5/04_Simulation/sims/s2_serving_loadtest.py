"""S2 - EarlyAlert model serving through a real local REST API (FastAPI + Uvicorn) and a laptop load test.

Question: can a small CPU REST service serve EarlyAlert risk predictions with authentication, role checks, input
validation, a champion/challenger traffic split, one-call rollback and pseudonymised logs - and how much latency and
throughput headroom does ONE worker leave against the 300 ms online p95 target?

What this script does
1. Makes sure S1's registry and joblib models exist (runs sims/s1_earlyalert_mlops.py if they do not).
2. Checks every synthetic student row passes the API input contract (so the load test produces no spurious 422s).
3. Starts sims/serving/app.py with Uvicorn on 127.0.0.1:8085 (1 worker) as a subprocess and waits for /healthz.
4. httpx async client: warm-up 100; closed-loop load at 1, 8 and 32 concurrent clients x 600 single predictions;
   20 batch calls x 1,000 rows; sample request/response pairs; contract checks (401/403/404/409/422); a release drill
   (promote, then rollback) with verification predictions; exports the OpenAPI schema to results/s2_openapi.json.
5. Stops the server and confirms the port is free; checks the JSON logs hold no raw student keys or tokens; checks
   API probabilities equal the offline joblib models; writes figures, tables and results/s2_serving_api.json.

Honesty: synthetic students (S1 generator); timings are measured on a MacBook Air M2 laptop over loopback (no real
network; client and server share the machine); the only modelled numbers (end-to-end latency with a modelled
campus-to-cloud round trip, weekly batch time extrapolated from measured calls) are labelled as such. No prices used.

Run:  cd 04_Simulation && python3 sims/s2_serving_loadtest.py
"""
from __future__ import annotations

import asyncio
import importlib.util
import json
import math
import os
import pathlib
import signal
import socket
import subprocess
import sys
import time

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))
from common import (ARTIFACTS, FIGURES, PALETTE, RESULTS, ROOT, TABLES, load_assumptions, machine_info,  # noqa: E402
                    rng, save_result, savefig, style)

import joblib  # noqa: E402
import numpy as np  # noqa: E402
import pandas as pd  # noqa: E402

KEY = "s2_serving_api"
SIMS = pathlib.Path(__file__).resolve().parent
SERVING_DIR = SIMS / "serving"
S1_SCRIPT = SIMS / "s1_earlyalert_mlops.py"
S1_RESULT = RESULTS / "s1_earlyalert.json"
REGISTRY = ARTIFACTS / "earlyalert" / "registry.json"
LOG_PATH = ARTIFACTS / "serving_logs.jsonl"
SERVING_ART = ARTIFACTS / "serving"
UVICORN_LOG = SERVING_ART / "uvicorn.log"
OPENAPI_OUT = RESULTS / "s2_openapi.json"

HOST, PORT = "127.0.0.1", 8085  # task spec: loopback only
BASE = f"http://{HOST}:{PORT}"
WARMUP_N, WARMUP_C = 100, 8  # task spec: warm-up 100 (concurrency 8 is our choice; not part of any statistic)
LEVELS = [1, 8, 32]  # task spec
N_PER_LEVEL = 600  # task spec
BATCH_ROWS, BATCH_N = 1000, 20  # task spec
SLO_MS = 300.0  # SPEC: EarlyAlert online p95 <= 300 ms (an end-to-end target)
BATCH_WINDOW_MIN = 30.0  # SPEC: weekly batch scoring must finish inside a 30-minute window
# ASSUMPTION (extra, generous upper bound): at the busiest moment every advisor opens one student profile per minute.
ADVISOR_PROFILE_OPENS_PER_MIN = 1.0
# Deployment choice made before measuring: math libraries pinned to 1 thread in the server process, as in a small
# serving container; avoids oversubscription between FastAPI's thread pool and OpenMP/BLAS threads.
SERVER_THREAD_PINS = {"OMP_NUM_THREADS": "1", "OPENBLAS_NUM_THREADS": "1", "MKL_NUM_THREADS": "1",
                      "VECLIB_MAXIMUM_THREADS": "1"}
LOOPBACK_LABEL = "measured on a MacBook Air M2 laptop (local), loopback 127.0.0.1 - no real network"

sys.path.insert(0, str(SERVING_DIR))
import app as api  # noqa: E402  (schema, config and constants only; the server runs in its own process)

DEMO = api.CONFIG
TOKEN = {t["role"]: t["token"] for t in DEMO["tokens"]}
ADV = {"Authorization": f"Bearer {TOKEN['advisor']}"}
ADM = {"Authorization": f"Bearer {TOKEN['admin']}"}
MASK = {TOKEN["advisor"]: "<advisor demo token>", TOKEN["admin"]: "<admin demo token>"}
KEEP_RESPONSE_HEADERS = ("content-type", "x-request-id", "x-server-time-ms", "www-authenticate")
FEATURES = api.FEATURES


# ----------------------------------------------------------------------------------------------- small helpers
def r3(x):
    return None if x is None or (isinstance(x, float) and math.isnan(x)) else float(round(float(x), 3))


def stats_ms(a) -> dict:
    a = np.asarray(a, dtype=float)
    a = a[~np.isnan(a)]
    if a.size == 0:
        return {}
    return {"p50": r3(np.percentile(a, 50)), "p95": r3(np.percentile(a, 95)), "p99": r3(np.percentile(a, 99)),
            "mean": r3(a.mean()), "min": r3(a.min()), "max": r3(a.max()), "n": int(a.size)}


def port_has_listener() -> bool:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.settimeout(0.5)
        return s.connect_ex((HOST, PORT)) == 0


def port_bindable() -> bool:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        try:
            s.bind((HOST, PORT))
            return True
        except OSError:
            return False


def ps_value(pid: int, field: str) -> str:
    return subprocess.run(["ps", "-o", f"{field}=", "-p", str(pid)], capture_output=True, text=True).stdout.strip()


def cpu_seconds(pid: int) -> float:
    """Cumulative user+system CPU time of a process from `ps -o time=` ([[dd-]hh:]mm:ss.ss)."""
    s = ps_value(pid, "time")
    if not s:
        return float("nan")
    days = 0
    if "-" in s:
        d, s = s.split("-", 1)
        days = int(d)
    parts = [float(p) for p in s.split(":")]
    secs = 0.0
    for p in parts:
        secs = secs * 60 + p
    return days * 86400 + secs


def rss_mb(pid: int) -> float | None:
    s = ps_value(pid, "rss")
    return round(int(s) / 1024, 1) if s.isdigit() else None


def mask_headers(h: dict) -> dict:
    out = {}
    for k, v in h.items():
        if k.lower() == "authorization":
            scheme, _, tok = v.partition(" ")
            v = f"{scheme} {MASK.get(tok, '<redacted>')}" if tok else v
        out[k] = v
    return out


def pick_headers(h) -> dict:
    return {k: h[k] for k in KEEP_RESPONSE_HEADERS if k in h}


def row_payload(row) -> dict:
    """API request body for one synthetic student (row: dict or pandas Series with the data-file columns)."""
    d = {"student_key": str(row["student_key"])}
    for f in FEATURES:
        v = row[f]
        d[f] = str(v) if f == "program" else (int(v) if f in ("forum_posts", "credit_load") else float(v))
    return d


# ----------------------------------------------------------------------------------------------- preparation
def ensure_s1() -> bool:
    """Run S1 if its registry or any registered artifact is missing. Returns True if S1 had to be run."""
    def ok():
        if not REGISTRY.exists():
            return False
        reg = json.loads(REGISTRY.read_text())
        return all((ROOT / m["artifact"]["path"]).exists() for m in reg.get("versions", {}).values())

    if ok():
        return False
    print("[s1] registry/models missing -> running sims/s1_earlyalert_mlops.py first", flush=True)
    r = subprocess.run([sys.executable, str(S1_SCRIPT)], cwd=str(ROOT), capture_output=True, text=True, timeout=900)
    if r.returncode != 0 or not ok():
        raise RuntimeError("S1 failed:\n" + r.stdout[-1500:] + r.stderr[-2500:])
    return True


def clean_own_outputs():
    """Delete only this script's outputs (never results/results.json or other simulations' files)."""
    for p in list(FIGURES.glob("s2_*")) + list(TABLES.glob("s2_*")) + [OPENAPI_OUT, LOG_PATH]:
        if p.exists():
            p.unlink()
    if SERVING_ART.exists():
        for p in SERVING_ART.iterdir():
            p.unlink()


def offline_cutoffs(models: dict, va: pd.DataFrame) -> dict:
    out = {}
    for v, m in models.items():
        pv = np.sort(m.predict_proba(va)[:, 1])[::-1]
        out[v] = tuple(float(pv[int(round(s * len(va))) - 1]) for s in api.BAND_SHARES)
    return out


def band_of(cut: tuple, p: float) -> str:
    return "high" if p >= cut[0] else "medium" if p >= cut[1] else "low"


# ----------------------------------------------------------------------------------------------- server control
def start_server(loop_impl: str, http_impl: str):
    SERVING_ART.mkdir(parents=True, exist_ok=True)
    cmd = [sys.executable, "-m", "uvicorn", "app:app", "--app-dir", str(SERVING_DIR), "--host", HOST,
           "--port", str(PORT), "--workers", "1", "--loop", loop_impl, "--http", http_impl, "--no-access-log",
           "--log-level", "warning", "--timeout-graceful-shutdown", "5"]
    env = {**os.environ, **SERVER_THREAD_PINS, "PYTHONUNBUFFERED": "1"}
    fh = open(UVICORN_LOG, "w")
    proc = subprocess.Popen(cmd, cwd=str(ROOT), env=env, stdout=fh, stderr=subprocess.STDOUT)
    return proc, fh, cmd


def wait_healthy(proc, t_spawn: float, timeout_s: float = 90.0) -> float:
    import httpx
    with httpx.Client(base_url=BASE, trust_env=False, timeout=2.0) as c:
        while time.perf_counter() - t_spawn < timeout_s:
            if proc.poll() is not None:
                raise RuntimeError("server exited during startup:\n" + UVICORN_LOG.read_text()[-3000:])
            try:
                if c.get("/healthz").status_code == 200:
                    return time.perf_counter() - t_spawn
            except httpx.TransportError:
                pass
            time.sleep(0.05)
    raise RuntimeError("server did not become healthy in time:\n" + UVICORN_LOG.read_text()[-3000:])


def stop_server(proc, fh) -> dict:
    info = {"pid": proc.pid}
    if proc.poll() is None:
        proc.send_signal(signal.SIGTERM)
        try:
            proc.wait(timeout=15)
            info["stopped_by"] = "SIGTERM (graceful)"
        except subprocess.TimeoutExpired:
            proc.kill()
            proc.wait(timeout=10)
            info["stopped_by"] = "SIGKILL after 15 s"
    info.setdefault("stopped_by", "already exited")
    info["exit_code"] = proc.returncode
    fh.close()
    t0 = time.time()
    while port_has_listener() and time.time() - t0 < 10:
        time.sleep(0.1)
    info["port_free_after_stop"] = (not port_has_listener()) and port_bindable()
    return info


# ----------------------------------------------------------------------------------------------- load phases
async def closed_loop(client, path: str, bodies: list[bytes], ids: list[str], conc: int, headers: dict) -> dict:
    """`conc` workers each send their next request as soon as the previous one returns. Response bodies are kept as
    bytes and parsed after the phase so client-side JSON work does not sit inside the timed window."""
    n = len(bodies)
    lat = np.full(n, np.nan)
    status = np.zeros(n, dtype=int)
    raw: list = [None] * n
    hdr_ms = np.full(n, np.nan)
    errors: list[str] = []
    nxt = 0

    async def worker():
        nonlocal nxt
        while nxt < n:
            i = nxt
            nxt += 1
            t0 = time.perf_counter()
            try:
                r = await client.post(path, content=bodies[i], headers={**headers, "X-Request-ID": ids[i],
                                                                        "Content-Type": "application/json"})
                lat[i] = (time.perf_counter() - t0) * 1000
                status[i] = r.status_code
                raw[i] = r.content
                hdr_ms[i] = float(r.headers.get("x-server-time-ms", "nan"))
            except Exception as e:  # counted as an error, never retried
                lat[i] = (time.perf_counter() - t0) * 1000
                status[i] = -1
                errors.append(f"{ids[i]}: {type(e).__name__}: {str(e)[:120]}")

    t_wall = time.perf_counter()
    await asyncio.gather(*(worker() for _ in range(conc)))
    wall = time.perf_counter() - t_wall
    parsed = [json.loads(b) if s == 200 else None for b, s in zip(raw, status)]
    return {"lat": lat, "status": status, "parsed": parsed, "hdr_ms": hdr_ms, "wall_s": wall, "errors": errors,
            "raw_first": raw[0], "req_bytes": int(np.mean([len(b) for b in bodies])),
            "resp_bytes": int(np.mean([len(b) for b in raw if b is not None])) if any(b is not None for b in raw)
            else None}


def summarise_phase(res: dict, conc: int, champion: str | None, challenger: str | None) -> dict:
    ok = res["status"] == 200
    parsed = [p for p in res["parsed"] if p is not None]
    versions = pd.Series([p["model_version"] for p in parsed]).value_counts().to_dict() if parsed else {}
    aliases = pd.Series([p["model_alias"] for p in parsed]).value_counts().to_dict() if parsed else {}
    n = len(res["status"])
    out = {"concurrency": conc, "requests": n, "ok": int(ok.sum()), "errors": int((~ok).sum()),
           "error_examples": res["errors"][:5], "status_counts": pd.Series(res["status"]).value_counts().to_dict(),
           "client_ms": stats_ms(res["lat"]),
           "server_handler_ms": stats_ms([p["latency_ms"] for p in parsed]),
           "server_total_ms": stats_ms(res["hdr_ms"]),
           # time the client waited that the app's own timer did not see (socket, event loop, client side)
           "outside_app_timer_ms": stats_ms(res["lat"] - res["hdr_ms"]),
           "wall_s": r3(res["wall_s"]), "throughput_req_s": r3(n / res["wall_s"]),
           # closed loop: mean latency = concurrency / throughput (Little's law)
           "littles_law_mean_ms": r3(conc / (n / res["wall_s"]) * 1000),
           "versions_served": {str(k): int(v) for k, v in versions.items()},
           "aliases_served": {str(k): int(v) for k, v in aliases.items()},
           "request_bytes_mean": res["req_bytes"], "response_bytes_mean": res["resp_bytes"]}
    if challenger is not None and parsed:
        out["challenger_share"] = r3(sum(1 for p in parsed if p["model_alias"] == "challenger") / len(parsed))
    out["client_quantiles_ms"] = [r3(np.nanpercentile(res["lat"], q)) for q in range(0, 101)]
    out["status_counts"] = {str(k): int(v) for k, v in out["status_counts"].items()}
    return out


async def exercise(t4p: list[dict], sample_rows: dict, s1_example: dict | None, ranking: list, pid: int) -> dict:
    """All HTTP work against the running server. t4p = request payloads of the synthetic T4 (test-term) students."""
    import httpx
    out: dict = {"phases": {}, "samples": {}, "checks": []}
    limits = httpx.Limits(max_connections=64, max_keepalive_connections=64)
    async with httpx.AsyncClient(base_url=BASE, trust_env=False, timeout=httpx.Timeout(30.0), limits=limits) as client:

        async def send(method, path, headers=None, body=None, raw_body=None):
            hdrs = dict(headers or {})
            content = raw_body
            if body is not None:
                content = json.dumps(body).encode()
            if content is not None:
                hdrs.setdefault("Content-Type", "application/json")
            t0 = time.perf_counter()
            r = await client.request(method, path, content=content, headers=hdrs)
            ms = (time.perf_counter() - t0) * 1000
            try:
                rb = r.json()
            except ValueError:
                rb = r.text[:500]
            return r, rb, ms, hdrs

        async def capture(name, desc, method, path, headers=None, body=None):
            r, rb, ms, hdrs = await send(method, path, headers, body)
            out["samples"][name] = {"description": desc,
                                    "request": {"method": method, "path": path, "headers": mask_headers(hdrs),
                                                "body": body},
                                    "response": {"status": r.status_code, "headers": pick_headers(r.headers),
                                                 "body": rb},
                                    "client_ms": r3(ms)}
            return r, rb

        def check(name, expected, observed, extra_ok=True, detail=""):
            out["checks"].append({"check": name, "expected_status": expected, "observed_status": observed,
                                  "passed": bool(observed == expected and extra_ok), "detail": detail})

        # ---- what is being served, and the published contract
        r, models_before, _, _ = await send("GET", "/v1/models", ADV)
        check("GET /v1/models with the advisor token", 200, r.status_code)
        out["models_before"] = models_before
        champion = models_before["serving"]["champion"]
        challenger = models_before["serving"]["challenger"]
        r, openapi, _, _ = await send("GET", "/openapi.json")
        out["openapi"] = openapi

        # ---- deterministic request rows and ids (rows: synthetic T4 students; ids: fixed names, never chosen)
        g = rng("s2_loadtest_rows")
        idx_all = g.integers(0, len(t4p), size=WARMUP_N + N_PER_LEVEL * len(LEVELS))
        payloads = [json.dumps(t4p[i]).encode() for i in idx_all]
        pos = 0

        # ---- warm-up (not in any statistic)
        res = await closed_loop(client, "/v1/earlyalert/predict", payloads[:WARMUP_N],
                                [f"warmup-{i:04d}" for i in range(WARMUP_N)], WARMUP_C, ADV)
        out["phases"]["warmup"] = summarise_phase(res, WARMUP_C, champion, challenger)
        pos = WARMUP_N
        print(f"[warm-up] {WARMUP_N} requests, errors {out['phases']['warmup']['errors']}", flush=True)

        # ---- closed-loop levels
        out["level_rows"], out["level_lat"] = {}, {}
        for c in LEVELS:
            ids = [f"lt-c{c:02d}-{i:04d}" for i in range(N_PER_LEVEL)]
            cpu0 = cpu_seconds(pid)
            res = await closed_loop(client, "/v1/earlyalert/predict", payloads[pos:pos + N_PER_LEVEL], ids, c, ADV)
            cpu1 = cpu_seconds(pid)
            s = summarise_phase(res, c, champion, challenger)
            s["server_cpu_s"] = r3(cpu1 - cpu0)
            s["server_cpu_ms_per_request"] = r3((cpu1 - cpu0) * 1000 / N_PER_LEVEL)
            s["meets_300ms_p95_on_loopback"] = bool(s["client_ms"]["p95"] <= SLO_MS)
            out["phases"][f"c{c}"] = s
            out["level_rows"][c] = {"t4_index": idx_all[pos:pos + N_PER_LEVEL].tolist(), "parsed": res["parsed"]}
            out["level_lat"][c] = res["lat"]
            pos += N_PER_LEVEL
            print(f"[c={c:>2}] p50 {s['client_ms']['p50']:.1f} ms  p95 {s['client_ms']['p95']:.1f} ms  "
                  f"p99 {s['client_ms']['p99']:.1f} ms  {s['throughput_req_s']:.0f} req/s  errors {s['errors']}",
                  flush=True)

        # ---- batch endpoint: 20 sequential calls x 1,000 distinct synthetic students each
        gb = rng("s2_batch_rows")
        batch_idx = [gb.choice(len(t4p), size=BATCH_ROWS, replace=False) for _ in range(BATCH_N)]
        batch_bodies = [{"rows": [t4p[i] for i in ix]} for ix in batch_idx]
        batch_bytes = [json.dumps(b).encode() for b in batch_bodies]
        cpu0 = cpu_seconds(pid)
        res = await closed_loop(client, "/v1/earlyalert/predict:batch", batch_bytes,
                                [f"lt-batch-{i:02d}" for i in range(BATCH_N)], 1, ADV)
        cpu1 = cpu_seconds(pid)
        s = summarise_phase(res, 1, champion, None)
        s["rows_per_request"] = BATCH_ROWS
        s["rows_per_s"] = r3(BATCH_N * BATCH_ROWS / res["wall_s"])
        s["server_cpu_s"] = r3(cpu1 - cpu0)
        s["server_cpu_ms_per_row"] = r3((cpu1 - cpu0) * 1000 / (BATCH_N * BATCH_ROWS))
        s["request_kb_mean"] = r3(s["request_bytes_mean"] / 1024)
        s["response_kb_mean"] = r3((s["response_bytes_mean"] or 0) / 1024)
        out["phases"]["batch"] = s
        out["batch_first"] = {"t4_index": batch_idx[0].tolist(), "body": batch_bodies[0],
                              "response": res["parsed"][0], "status": int(res["status"][0]),
                              "server_time_ms": float(res["hdr_ms"][0]), "client_ms": float(res["lat"][0])}
        print(f"[batch] {BATCH_N} x {BATCH_ROWS} rows: p50 {s['client_ms']['p50']:.0f} ms, "
              f"{s['rows_per_s']:.0f} rows/s, errors {s['errors']}", flush=True)

        # ---- sample request/response pairs (deterministic ids; tokens masked when stored)
        a, b = sample_rows["A"], sample_rows["B"]
        await capture("predict_student_A", "Normal prediction, advisor token. Student A: a synthetic T4 student drawn "
                      "at random from those the serving champion scores in the high band (pre-declared rule).",
                      "POST", "/v1/earlyalert/predict", {**ADV, "X-Request-ID": "sample-predict-a"}, a)
        await capture("predict_student_B", "Normal prediction, advisor token. Student B: a synthetic T4 student drawn "
                      "at random from those the serving champion scores in the low band (pre-declared rule).",
                      "POST", "/v1/earlyalert/predict", {**ADV, "X-Request-ID": "sample-predict-b"}, b)
        r, _ = await capture("error_401_no_token", "No Authorization header (body is valid) -> 401.",
                             "POST", "/v1/earlyalert/predict", {"X-Request-ID": "sample-401"}, a)
        check("predict without a token", 401, r.status_code, "www-authenticate" in r.headers)
        r, _ = await capture("error_403_wrong_role", "Advisor token on the admin-only rollback route -> 403.",
                             "POST", "/admin/rollback", {**ADV, "X-Request-ID": "sample-403"})
        check("advisor calls POST /admin/rollback (admin only)", 403, r.status_code)
        r, rb = await capture("error_422_invalid_attendance", "attendance_rate = 1.7 (a share must be 0-1), advisor "
                              "token -> 422 with a field-level message.", "POST", "/v1/earlyalert/predict",
                              {**ADV, "X-Request-ID": "sample-422"}, {**a, "attendance_rate": 1.7})
        check("attendance_rate = 1.7", 422, r.status_code,
              isinstance(rb, dict) and any(e.get("field") == "attendance_rate" for e in rb.get("errors", [])))

        # ---- further contract checks (not stored as samples)
        r, _, _, _ = await send("GET", "/healthz")
        check("GET /healthz needs no token", 200, r.status_code)
        r, _, _, _ = await send("POST", "/v1/earlyalert/predict", {"Authorization": "Bearer not-a-real-token"}, a)
        check("predict with an unknown token", 401, r.status_code)
        r, _, _, _ = await send("POST", "/v1/earlyalert/predict", {"Authorization": "Basic YWJjOmRlZg=="}, a)
        check("predict with a non-Bearer scheme", 401, r.status_code)
        r, _, _, _ = await send("POST", "/v1/earlyalert/predict", {**ADV, "X-Model-Version": champion}, a)
        check("advisor uses the X-Model-Version override (admin only)", 403, r.status_code)
        r, _, _, _ = await send("POST", "/v1/earlyalert/predict", ADV, {**a, "gender": "F"})
        check("extra field 'gender' (evaluation-only attribute)", 422, r.status_code)
        r, _, _, _ = await send("POST", "/v1/earlyalert/predict", ADV, {**a, "student_key": "12345"})
        check("student_key that is not a pseudonymised key", 422, r.status_code)
        r, _, _, _ = await send("POST", "/v1/earlyalert/predict:batch", ADV, {"rows": [a] * (BATCH_ROWS + 1)})
        check(f"batch with {BATCH_ROWS + 1} rows", 422, r.status_code)
        r, _, _, _ = await send("POST", "/v1/earlyalert/predict:batch", ADV, {"rows": []})
        check("batch with 0 rows", 422, r.status_code)
        r, _, _, _ = await send("POST", "/v1/earlyalert/predict", {**ADM, "X-Model-Version": "v9"}, a)
        check("admin pins an unknown version (v9)", 422, r.status_code)
        r, _, _, _ = await send("GET", "/v1/does-not-exist", ADV)
        check("unknown path", 404, r.status_code)
        r = await client.post("/v1/earlyalert/predict", content=json.dumps(a).encode(), headers=ADV)  # no Content-Type
        check("JSON body sent without 'Content-Type: application/json'", 422, r.status_code, "Content-Type" in r.text)

        # ---- the S1 worked example through the API (admin pins S1's model with the override header)
        if s1_example:
            body = {"student_key": s1_example["student_key"].split(" ")[0],
                    **{f: s1_example["inputs"][f] for f in FEATURES}}
            r, rb = await capture("s1_solved_example_pinned", f"S1's worked example posted with X-Model-Version: "
                                  f"{s1_example['model']} (admin) - the API must reproduce S1's probability, band and "
                                  f"top factors.", "POST", "/v1/earlyalert/predict",
                                  {**ADM, "X-Model-Version": s1_example["model"], "X-Request-ID": "sample-s1-example"},
                                  body)
            same = False
            detail = "no response"
            if r.status_code == 200:
                api_top = [(f["feature"], f["contribution_pp"]) for f in rb["top_factors"]]
                s1_top = [(f["feature"], f["contribution_pp"]) for f in s1_example["top_factors"][:len(api_top)]]
                same = (abs(rb["risk_probability"] - s1_example["risk_probability"]) < 1e-9
                        and rb["risk_band"] == s1_example["risk_band"]
                        and [f for f, _ in api_top] == [f for f, _ in s1_top]
                        and all(abs(x - y) <= 0.006 for (_, x), (_, y) in zip(api_top, s1_top)))
                detail = (f"API {rb['risk_probability']} {rb['risk_band']} {api_top} vs S1 "
                          f"{s1_example['risk_probability']} {s1_example['risk_band']} {s1_top}")
            check("S1 worked example reproduced through the API", 200, r.status_code, same, detail)
            out["s1_example_parity"] = {"passed": bool(same), "detail": detail}

        # ---- release drill: rollback refused (no previous) -> promote -> verify -> rollback -> verify
        r, rb, _, _ = await send("POST", "/admin/rollback", {**ADM, "X-Request-ID": "drill-rollback-early"})
        check("rollback when there is no previous version", 409, r.status_code)
        target = challenger or next(v for v in ranking if v != champion)
        r, rb_p = await capture("admin_promote", f"Release drill step 1 (admin): point the serving champion alias at "
                                f"{target}. The old champion stays loaded as the rollback target.",
                                "POST", "/admin/promote", {**ADM, "X-Request-ID": "drill-promote"}, {"version": target})
        promote_ms = out["samples"]["admin_promote"]["client_ms"]
        r2, rb2, _, _ = await send("POST", "/v1/earlyalert/predict", {**ADV, "X-Request-ID": "drill-after-promote"}, b)
        served_after_promote = rb2.get("model_version") if r2.status_code == 200 else None
        check(f"promote {target}, next prediction served by {target}", 200, r.status_code,
              served_after_promote == target, f"served {served_after_promote}")
        r, rb_r = await capture("admin_rollback", "Release drill step 2 (admin): POST /admin/rollback moves the serving "
                                "champion alias back to the previous version.", "POST", "/admin/rollback",
                                {**ADM, "X-Request-ID": "drill-rollback"})
        rollback_ms = out["samples"]["admin_rollback"]["client_ms"]
        r3_, rb3 = await capture("predict_after_rollback", "Advisor prediction right after the rollback: served by the "
                                 "restored version.", "POST", "/v1/earlyalert/predict",
                                 {**ADV, "X-Request-ID": "drill-after-rollback"}, b)
        served_after_rollback = rb3.get("model_version") if r3_.status_code == 200 else None
        check(f"rollback, next prediction served by {champion} again", 200, r.status_code,
              served_after_rollback == champion, f"served {served_after_rollback}")
        out["drill"] = {"initial_champion": champion, "initial_challenger": challenger, "promoted": target,
                        "served_after_promote": served_after_promote,
                        "rolled_back_to": (rb_r.get("champion") or {}).get("to") if isinstance(rb_r, dict) else None,
                        "served_after_rollback": served_after_rollback,
                        "promote_applied_in_ms_server": rb_p.get("applied_in_ms") if isinstance(rb_p, dict) else None,
                        "rollback_applied_in_ms_server": rb_r.get("applied_in_ms") if isinstance(rb_r, dict) else None,
                        "promote_call_client_ms": promote_ms, "rollback_call_client_ms": rollback_ms}
        r, out["models_after"], _, _ = await send("GET", "/v1/models", ADM)
    return out


# ----------------------------------------------------------------------------------------------- log analysis
def analyse_logs(sent_keys: set) -> dict:
    text = LOG_PATH.read_text() if LOG_PATH.exists() else ""
    lines = text.splitlines()
    recs, bad = [], 0
    for ln in lines:
        try:
            recs.append(json.loads(ln))
        except ValueError:
            bad += 1
    req = [r for r in recs if r.get("event") == "request"]
    pred_ok = [r for r in req if r.get("path") == "/v1/earlyalert/predict" and r.get("status") == 200]
    secrets = [t["token"] for t in DEMO["tokens"]] + [DEMO["log_hash_key"]]
    per_phase = {}
    for name, prefix in [("warmup", "warmup-"), *[(f"c{c}", f"lt-c{c:02d}-") for c in LEVELS], ("batch", "lt-batch-")]:
        sel = [r for r in req if str(r.get("request_id", "")).startswith(prefix)]
        per_phase[name] = {"log_lines": len(sel), "server_ms": stats_ms([r["server_ms"] for r in sel])}
    example = next((r for r in pred_ok if str(r.get("request_id", "")).startswith("lt-c01-")), None)
    return {"file": str(LOG_PATH.relative_to(ROOT)), "lines": len(lines), "invalid_json_lines": bad,
            "events": pd.Series([r.get("event") for r in recs]).value_counts().to_dict() if recs else {},
            "request_lines_by_status": {str(k): int(v) for k, v in
                                        pd.Series([r.get("status") for r in req]).value_counts().items()},
            "lines_containing_psk_prefix": sum("psk-" in ln for ln in lines),
            "raw_student_keys_found": sum(1 for k in sent_keys if k in text),
            "distinct_student_keys_sent": len(sent_keys),
            "token_or_key_strings_found": sum(text.count(s) for s in secrets),
            "predict_200_lines_with_hmac": sum(1 for r in pred_ok if len(str(r.get("student_key_hmac", ""))) == 16),
            "predict_200_lines": len(pred_ok),
            "fields_in_predict_lines": sorted(set().union(*[set(r) for r in pred_ok])) if pred_ok else [],
            "per_phase": per_phase, "example_predict_line": example}


# ----------------------------------------------------------------------------------------------- figures
def fig_latency(lv: dict) -> None:
    plt = style()
    fig, ax = plt.subplots(figsize=(7.5, 4))
    x = np.arange(len(LEVELS))
    w = 0.26
    series = [("p50", PALETTE["slate"]), ("p95", PALETTE["red"]), ("p99", PALETTE["ink"])]
    top = max(lv[c]["client_ms"]["p99"] for c in LEVELS)
    ymax = max(SLO_MS * 1.18, top * 1.18)
    for k, (name, col) in enumerate(series):
        vals = [lv[c]["client_ms"][name] for c in LEVELS]
        bars = ax.bar(x + (k - 1) * w, vals, w, color=col, label=f"{name}" + (" (SLO metric)" if name == "p95" else ""),
                      zorder=3)
        for bar, v in zip(bars, vals):
            ax.text(bar.get_x() + bar.get_width() / 2, v + ymax * 0.012, f"{v:.0f}" if v >= 10 else f"{v:.1f}",
                    ha="center", va="bottom", fontsize=8.5, color=col, fontweight="bold" if name == "p95" else None,
                    zorder=5, bbox=dict(facecolor="white", edgecolor="none", pad=0.4, alpha=0.85))
    ax.axhline(SLO_MS, color=PALETTE["ink"], ls="--", lw=1.2, zorder=2)
    ax.text(-0.45, SLO_MS + ymax * 0.015, "EarlyAlert target: p95 ≤ 300 ms (end-to-end)",
            ha="left", va="bottom", fontsize=9, color=PALETTE["ink"])
    ax.set_xticks(x, [f"{c} client" + ("s" if c > 1 else "") for c in LEVELS])
    ax.set_xlim(-0.5, len(LEVELS) - 0.5)
    ax.set_ylim(0, ymax)
    ax.set_xlabel(f"concurrent clients, closed loop ({N_PER_LEVEL} requests each)")
    ax.set_ylabel("client-side latency (ms)")
    ax.set_title("EarlyAlert API latency by concurrency (laptop loopback)")
    ax.legend(loc="upper left", ncols=3, fontsize=9)
    fig.text(0.01, -0.035, "Measured on a MacBook Air M2 laptop: 1 Uvicorn worker on 127.0.0.1, client on the same "
             "machine, no real network.\nThese loopback bars neither show that the cloud target is met nor that it is "
             "missed: campus-to-cloud delay is not included.", fontsize=8, color=PALETTE["slate"], ha="left", va="top")
    savefig(fig, "s2_latency_by_concurrency")
    plt.close(fig)


def fig_throughput(lv: dict, peak_rps: float, best_c: int, advisors: int) -> None:
    plt = style()
    fig, ax = plt.subplots(figsize=(7.5, 4))
    x = np.arange(len(LEVELS))
    vals = [lv[c]["throughput_req_s"] for c in LEVELS]
    cols = [PALETTE["red"] if c == best_c else PALETTE["slate"] for c in LEVELS]
    bars = ax.bar(x, vals, 0.55, color=cols, zorder=3)
    ymax = max(vals) * 1.2
    for bar, v, c in zip(bars, vals, LEVELS):
        ax.text(bar.get_x() + bar.get_width() / 2, v + ymax * 0.012, f"{v:.0f} req/s", ha="center", va="bottom",
                fontsize=9.5, color=PALETTE["red"] if c == best_c else PALETTE["ink"],
                fontweight="bold" if c == best_c else None)
    ax.axhline(peak_rps, color=PALETTE["grey1"], ls="--", lw=1.2, zorder=4)
    ax.annotate(f"advisor peak\n{peak_rps:.1f} req/s\n(assumption)", xy=(1.0, peak_rps),
                xycoords=("axes fraction", "data"), xytext=(6, 2), textcoords="offset points", ha="left",
                va="bottom", fontsize=8.5, color=PALETTE["slate"], annotation_clip=False)
    ax.set_xticks(x, [f"{c} client" + ("s" if c > 1 else "") for c in LEVELS])
    ax.set_ylim(0, ymax)
    ax.set_xlabel(f"concurrent clients, closed loop ({N_PER_LEVEL} single predictions each)")
    ax.set_ylabel("completed requests per second")
    ax.set_title("EarlyAlert API throughput, one worker (laptop loopback)")
    fig.text(0.01, -0.035, "Measured on a MacBook Air M2 laptop: 1 Uvicorn worker on 127.0.0.1, client on the same "
             f"machine, no real network. Red = highest measured rate.\nPeak line: {advisors} advisors x "
             f"{ADVISOR_PROFILE_OPENS_PER_MIN:g} profile opened per minute (scenario upper bound).", fontsize=8,
             color=PALETTE["slate"], ha="left", va="top")
    savefig(fig, "s2_throughput")
    plt.close(fig)


# ----------------------------------------------------------------------------------------------- tables
def endpoint_rows(openapi: dict) -> list[dict]:
    roles = DEMO["roles"]
    rows = [
        ("GET", "/healthz", "none (public probe)", "200", "-",
         "liveness and readiness: models loaded, current serving aliases"),
        ("GET", "/v1/models", ", ".join(roles["GET /v1/models"]), "200", "401, 403",
         "registered versions with test metrics and gate results; registry and serving aliases; alias history"),
        ("POST", "/v1/earlyalert/predict", ", ".join(roles["POST /v1/earlyalert/predict"]), "200", "401, 403, 422",
         "one student -> risk probability, risk band, top 3 factors; 90/10 champion/challenger split by request-id "
         "hash; X-Model-Version pins a version (admin only)"),
        ("POST", "/v1/earlyalert/predict:batch", ", ".join(roles["POST /v1/earlyalert/predict:batch"]), "200",
         "401, 403, 422", f"1 to {api.MAX_BATCH} students in one call; always the champion unless pinned"),
        ("POST", "/admin/promote", ", ".join(roles["POST /admin/promote"]), "200", "401, 403, 409, 422",
         "point the serving champion alias at another version (demo addition so rollback has a previous version)"),
        ("POST", "/admin/rollback", ", ".join(roles["POST /admin/rollback"]), "200", "401, 403, 409",
         "move the serving champion alias back to the previous version; effective on the next request"),
    ]
    documented = {(m.upper(), p) for p, ops in openapi["paths"].items() for m in ops}
    listed = {(m, p) for m, p, *_ in rows}
    if documented != listed:
        raise RuntimeError(f"endpoint table out of sync with the OpenAPI schema: {documented ^ listed}")
    return [{"method": m, "path": p, "roles": r, "success": s, "error_codes": e, "purpose": d}
            for m, p, r, s, e, d in rows]


# ----------------------------------------------------------------------------------------------- main
def main():
    t_run = time.perf_counter()
    A = load_assumptions()
    s1_ran = ensure_s1()
    clean_own_outputs()
    reg = json.loads(REGISTRY.read_text())
    s1_example = ((json.loads(S1_RESULT.read_text()).get("results") or {}).get("solved_example")
                  if S1_RESULT.exists() else None)

    # ---- data + offline copies of the models (for parity checks and the sample-student rule)
    dv = reg["data_version"]
    df = pd.read_csv(ROOT / dv["file"])
    t4 = df[df.term.isin(dv["split"]["test"]["terms"])].reset_index(drop=True)
    va = df[df.term.isin(dv["split"]["validation"]["terms"])].reset_index(drop=True)
    t4p = [row_payload(r) for r in t4.to_dict("records")]
    models = {v: joblib.load(ROOT / m["artifact"]["path"]) for v, m in reg["versions"].items()}
    cut = offline_cutoffs(models, va)
    aliases0, interim, basis = api.initial_aliases(reg)

    def auc_key(v):
        m = reg["versions"][v].get("metrics_test_T4") or {}
        return (m.get("roc_auc", 0.0), m.get("pr_auc", 0.0))

    ranking = sorted(reg["versions"], key=auc_key, reverse=True)

    # ---- every synthetic row must satisfy the API contract (else the load test would measure 422s)
    bad_rows = 0
    for rec in df[["student_key"] + FEATURES].to_dict("records"):
        try:
            api.StudentFeatures.model_validate(rec)
        except Exception:
            bad_rows += 1
    if bad_rows:
        raise RuntimeError(f"{bad_rows} synthetic rows violate the API input contract")
    print(f"[contract] all {len(df):,} synthetic rows pass the API input schema", flush=True)

    # ---- sample students: pre-declared rule on the serving champion's offline score, fixed rng stream
    p_champ = models[aliases0.champion].predict_proba(t4)[:, 1]
    gs = rng("s2_sample_students")
    hi_idx = np.flatnonzero(p_champ >= cut[aliases0.champion][0])
    lo_idx = np.flatnonzero(p_champ < cut[aliases0.champion][1])
    sample_rows = {"A": t4p[int(gs.choice(hi_idx))], "B": t4p[int(gs.choice(lo_idx))]}

    # ---- server on 127.0.0.1:8085 (never kill anything this script did not start)
    if port_has_listener():
        raise RuntimeError(f"{HOST}:{PORT} is already in use - not killing a process this script did not start")
    loop_impl = "uvloop" if importlib.util.find_spec("uvloop") else "asyncio"
    http_impl = "httptools" if importlib.util.find_spec("httptools") else "h11"
    load_before = [round(x, 2) for x in os.getloadavg()]
    t_spawn = time.perf_counter()
    proc, fh, cmd = start_server(loop_impl, http_impl)

    def _sigterm(*_):
        raise SystemExit("terminated")

    old_handler = signal.signal(signal.SIGTERM, _sigterm)
    try:
        startup_s = wait_healthy(proc, t_spawn)
        rss_start = rss_mb(proc.pid)
        print(f"[server] pid {proc.pid} healthy after {startup_s:.2f} s (RSS {rss_start} MB)", flush=True)
        ex = asyncio.run(exercise(t4p, sample_rows, s1_example, ranking, proc.pid))
        rss_end = rss_mb(proc.pid)
        cpu_total = cpu_seconds(proc.pid)
    finally:
        stop_info = stop_server(proc, fh)
        signal.signal(signal.SIGTERM, old_handler)
    load_after = [round(x, 2) for x in os.getloadavg()]
    print(f"[server] stopped ({stop_info['stopped_by']}), port free: {stop_info['port_free_after_stop']}", flush=True)
    if not stop_info["port_free_after_stop"]:
        raise RuntimeError(f"{HOST}:{PORT} still busy after stopping the server")

    # ---- OpenAPI export
    OPENAPI_OUT.write_text(json.dumps(ex["openapi"], indent=2))
    oa = ex["openapi"]
    n_ops = sum(1 for ops in oa["paths"].values() for m in ops if m in ("get", "post", "put", "delete", "patch"))
    endpoints = endpoint_rows(oa)

    # ---- serving log: privacy and completeness
    sent_keys = {r["student_key"] for r in t4p}
    if s1_example:
        sent_keys.add(s1_example["student_key"].split(" ")[0])
    logs = analyse_logs(sent_keys)
    startup_event = next((json.loads(ln) for ln in LOG_PATH.read_text().splitlines()
                          if '"event":"startup"' in ln), {})

    # ---- a phase where more than 5 % of requests failed means the set-up is broken, not that the server is slow
    broken = {k: f"{v['errors']}/{v['requests']} failed, status {v['status_counts']}, e.g. {v['error_examples'][:2]}"
              for k, v in ex["phases"].items() if v["errors"] > 0.05 * v["requests"]}
    if broken or ex["batch_first"]["response"] is None:
        raise RuntimeError(f"load phases failed (nothing published): {broken}")

    # ---- parity: API probabilities and bands vs the offline joblib models (same rows, same version)
    by_v: dict = {}
    for c in LEVELS:
        lr = ex["level_rows"][c]
        for i, p in zip(lr["t4_index"], lr["parsed"]):
            if p is not None:
                by_v.setdefault(p["model_version"], []).append((i, p["risk_probability"], p["risk_band"]))
    max_diff, band_mismatch, n_cmp = 0.0, 0, 0
    for v, items in by_v.items():
        off = models[v].predict_proba(t4.iloc[[i for i, _, _ in items]])[:, 1]
        for (_, prob, band), po in zip(items, off):
            max_diff = max(max_diff, abs(prob - float(po)))
            band_mismatch += int(band != band_of(cut[v], float(po)))
            n_cmp += 1
    bfirst = ex["batch_first"]
    vb = bfirst["response"]["model_version"]
    off_b = models[vb].predict_proba(t4.iloc[bfirst["t4_index"]])[:, 1]
    api_b = np.array([x["risk_probability"] for x in bfirst["response"]["results"]])
    max_diff_b = float(np.abs(api_b - off_b).max())
    band_mismatch_b = int(sum(x["risk_band"] != band_of(cut[vb], float(po))
                              for x, po in zip(bfirst["response"]["results"], off_b)))
    parity = {"single_predictions_compared": n_cmp, "versions_compared": sorted(by_v),
              "max_abs_diff_single": round(max_diff, 6), "band_mismatches_single": band_mismatch,
              "batch_rows_compared": int(len(api_b)), "max_abs_diff_batch": round(max_diff_b, 6),
              "band_mismatches_batch": band_mismatch_b,
              "tolerance": "the API rounds probabilities to 4 decimals, so differences up to 0.00005 are rounding",
              "passed": bool(max_diff <= 5.0001e-5 and max_diff_b <= 5.0001e-5 and band_mismatch == 0
                             and band_mismatch_b == 0)}

    # ---- gate: never publish results if the API contract or an evidence check failed
    checks = ex["checks"]
    problems = [f"contract check failed: {c}" for c in checks if not c["passed"]]
    if not parity["passed"]:
        problems.append(f"API/offline parity failed: {parity}")
    if logs["lines_containing_psk_prefix"] or logs["raw_student_keys_found"] or logs["token_or_key_strings_found"]:
        problems.append("privacy check failed on the serving log")
    if logs["invalid_json_lines"]:
        problems.append("serving log has invalid JSON lines")
    for name in ["warmup", *[f"c{c}" for c in LEVELS], "batch"]:
        want = WARMUP_N if name == "warmup" else BATCH_N if name == "batch" else N_PER_LEVEL
        if logs["per_phase"][name]["log_lines"] != want:
            problems.append(f"log lines for {name}: {logs['per_phase'][name]['log_lines']} != {want}")
    band_check = (ex["models_before"].get("serving") or {}).get("band_check_vs_registry")
    if band_check and not band_check.get("match"):
        problems.append(f"recomputed risk-band cut-offs differ from the registry: {band_check}")
    if problems:
        raise RuntimeError("S2 evidence checks failed:\n" + "\n".join(problems))

    # ---- derived numbers (modelled ones are labelled as such)
    lv = {c: ex["phases"][f"c{c}"] for c in LEVELS}
    bt = ex["phases"]["batch"]
    advisors = A["scenario"]["advisors"]["value"]
    students = A["scenario"]["students"]["value"]
    peak_rps = advisors * ADVISOR_PROFILE_OPENS_PER_MIN / 60.0
    best_c = max(LEVELS, key=lambda c: lv[c]["throughput_req_s"])
    capacity = lv[best_c]["throughput_req_s"]
    total_errors = sum(lv[c]["errors"] for c in LEVELS) + bt["errors"]
    n_split = sum(sum(lv[c]["aliases_served"].values()) for c in LEVELS)
    n_chal = sum(lv[c]["aliases_served"].get("challenger", 0) for c in LEVELS)
    split = {"expected_challenger_share": round(1 - api.CHAMPION_PCT / 100, 2),
             "observed_challenger_share": r3(n_chal / n_split) if n_split else None,
             "predictions": n_split, "to_challenger": n_chal,
             "by_level": {f"c{c}": lv[c].get("challenger_share") for c in LEVELS},
             "versions_served_by_level": {f"c{c}": lv[c]["versions_served"] for c in LEVELS},
             "rule": "bucket = sha256(request_id) mod 100; bucket >= 90 -> challenger (batch calls: champion only)"}

    # modelled (assumption): one campus-to-cloud round trip added to every measured request (warm keep-alive
    # connection; TLS handshakes, API gateway and token validation are not modelled)
    rtt = A["network"]["rtt_campus_to_cloud_ms"]
    mu = math.log(rtt["value"]["median"])
    sigma = math.log(rtt["value"]["p95"] / rtt["value"]["median"]) / 1.6448536269514722
    g_rtt = rng("s2_rtt_model")
    e2e = {}
    for c in LEVELS:
        lat = np.asarray(ex["level_lat"][c], dtype=float)
        tot = lat + g_rtt.lognormal(mu, sigma, size=lat.size)
        e2e[f"c{c}"] = {"p50": r3(np.percentile(tot, 50)), "p95": r3(np.percentile(tot, 95)),
                        "p99": r3(np.percentile(tot, 99)), "p95_within_300ms": bool(np.percentile(tot, 95) <= SLO_MS)}
    batch_calls = math.ceil(students / BATCH_ROWS)
    weekly_batch_s = batch_calls * bt["client_ms"]["mean"] / 1000.0

    # ---- tables
    rows = []
    for c in LEVELS:
        s = lv[c]
        rows.append({"phase": f"single predict, {c} concurrent", "endpoint": "POST /v1/earlyalert/predict",
                     "concurrency": c, "requests": s["requests"], "rows_per_request": 1, "errors": s["errors"],
                     "p50_ms": s["client_ms"]["p50"], "p95_ms": s["client_ms"]["p95"], "p99_ms": s["client_ms"]["p99"],
                     "mean_ms": s["client_ms"]["mean"], "max_ms": s["client_ms"]["max"],
                     "throughput_req_s": s["throughput_req_s"], "rows_per_s": s["throughput_req_s"],
                     "server_handler_p50_ms": s["server_handler_ms"]["p50"],
                     "server_handler_p95_ms": s["server_handler_ms"]["p95"],
                     "server_total_p50_ms": s["server_total_ms"]["p50"], "server_total_p95_ms": s["server_total_ms"]["p95"],
                     "server_cpu_ms_per_request": s["server_cpu_ms_per_request"],
                     "challenger_share": s.get("challenger_share"),
                     "p95_within_300ms_on_loopback": s["meets_300ms_p95_on_loopback"],
                     "littles_law_mean_ms": s["littles_law_mean_ms"],
                     "outside_app_timer_p95_ms": s["outside_app_timer_ms"].get("p95"),
                     "modelled_e2e_p95_ms_with_wan_rtt": e2e[f"c{c}"]["p95"], "label": LOOPBACK_LABEL})
    rows.append({"phase": f"batch, {BATCH_ROWS} rows per call", "endpoint": "POST /v1/earlyalert/predict:batch",
                 "concurrency": 1, "requests": bt["requests"], "rows_per_request": BATCH_ROWS, "errors": bt["errors"],
                 "p50_ms": bt["client_ms"]["p50"], "p95_ms": bt["client_ms"]["p95"], "p99_ms": bt["client_ms"]["p99"],
                 "mean_ms": bt["client_ms"]["mean"], "max_ms": bt["client_ms"]["max"],
                 "throughput_req_s": bt["throughput_req_s"], "rows_per_s": bt["rows_per_s"],
                 "server_handler_p50_ms": bt["server_handler_ms"]["p50"],
                 "server_handler_p95_ms": bt["server_handler_ms"]["p95"],
                 "server_total_p50_ms": bt["server_total_ms"]["p50"], "server_total_p95_ms": bt["server_total_ms"]["p95"],
                 "server_cpu_ms_per_request": r3(bt["server_cpu_s"] * 1000 / bt["requests"]),
                 "challenger_share": None, "p95_within_300ms_on_loopback": None,
                 "littles_law_mean_ms": bt["littles_law_mean_ms"],
                 "outside_app_timer_p95_ms": bt["outside_app_timer_ms"].get("p95"),
                 "modelled_e2e_p95_ms_with_wan_rtt": None, "label": LOOPBACK_LABEL})
    pd.DataFrame(rows).to_csv(TABLES / "s2_latency.csv", index=False)
    pd.DataFrame(endpoints).to_csv(TABLES / "s2_endpoints.csv", index=False)
    pd.DataFrame(checks).to_csv(TABLES / "s2_checks.csv", index=False)

    # ---- figures
    fig_latency(lv)
    fig_throughput(lv, peak_rps, best_c, advisors)

    # ---- samples (fixed order; batch sample truncated in both directions; tokens already masked)
    resp = bfirst["response"]
    batch_sample = {
        "description": f"Batch call, advisor token: {BATCH_ROWS} synthetic T4 students in one request (the first of "
                       f"the {BATCH_N} load-test calls). Request and response truncated to the first 2 rows.",
        "request": {"method": "POST", "path": "/v1/earlyalert/predict:batch",
                    "headers": mask_headers({**ADV, "X-Request-ID": "lt-batch-00",
                                             "Content-Type": "application/json"}),
                    "body": {"rows": bfirst["body"]["rows"][:2],
                             "_truncated": f"{BATCH_ROWS - 2} more rows not shown"}},
        "response": {"status": bfirst["status"], "headers": {"x-request-id": "lt-batch-00",
                                                              "x-server-time-ms": f"{bfirst['server_time_ms']:.3f}"},
                     "body": {**{k: v for k, v in resp.items() if k != "results"}, "results": resp["results"][:2],
                              "_truncated": f"{len(resp['results']) - 2} more results not shown"}},
        "client_ms": r3(bfirst["client_ms"])}
    order = ["predict_student_A", "predict_student_B", "batch_truncated", "error_401_no_token", "error_403_wrong_role",
             "error_422_invalid_attendance", "s1_solved_example_pinned", "admin_promote", "admin_rollback",
             "predict_after_rollback"]
    all_samples = {**ex["samples"], "batch_truncated": batch_sample}
    samples = {k: all_samples[k] for k in order if k in all_samples}

    # ---- payload
    import fastapi
    import httpx
    import pydantic
    import starlette
    import uvicorn
    versions_txt = (f"FastAPI {fastapi.__version__}, Starlette {starlette.__version__}, pydantic {pydantic.__version__}, "
                    f"Uvicorn {uvicorn.__version__}, httpx {httpx.__version__}")
    lean = {k: {kk: vv for kk, vv in v.items() if kk != "client_quantiles_ms"} for k, v in ex["phases"].items()}
    p95s = [lv[c]["client_ms"]["p95"] for c in LEVELS]
    pass_n = sum(c["passed"] for c in checks)
    drill = ex["drill"]
    runtime_s = time.perf_counter() - t_run

    # verdicts are computed from this run's numbers, never written in advance
    def side(v):
        return "within" if v <= SLO_MS else "above"

    ok_levels = [c for c in LEVELS if lv[c]["client_ms"]["p95"] <= SLO_MS and e2e[f"c{c}"]["p95"] <= SLO_MS]
    highest_ok = max(ok_levels) if ok_levels else None
    l32 = lv[LEVELS[-1]]
    tail_x = l32["client_ms"]["p95"] / l32["client_ms"]["mean"]
    out32 = l32["outside_app_timer_ms"]
    key_findings = [
        f"On the laptop over loopback, one Uvicorn worker served {N_PER_LEVEL} single predictions per level with "
        f"client-side p95 of {p95s[0]:.1f} / {p95s[1]:.1f} / {p95s[2]:.0f} ms at 1 / 8 / {LEVELS[-1]} concurrent "
        f"clients and {total_errors} errors; at {LEVELS[-1]} clients the p95 was {side(p95s[2])} the 300 ms target, "
        f"because {LEVELS[-1]} closed-loop clients saturate one worker (mean latency = {LEVELS[-1]} / "
        f"{l32['throughput_req_s']:.0f} req/s = {l32['littles_law_mean_ms']:.0f} ms by Little's law, p95 "
        f"{tail_x:.1f}x the mean).",
        f"With one modelled campus-to-cloud round trip added (median {rtt['value']['median']:g} ms, p95 "
        f"{rtt['value']['p95']:g} ms; assumption), the modelled "
        f"end-to-end p95 is {e2e['c1']['p95']:.0f} ms at 1 client ({side(e2e['c1']['p95'])} 300 ms), "
        f"{e2e['c8']['p95']:.0f} ms at 8 ({side(e2e['c8']['p95'])}) and {e2e[f'c{LEVELS[-1]}']['p95']:.0f} ms at "
        f"{LEVELS[-1]} ({side(e2e[f'c{LEVELS[-1]}']['p95'])}); real advisor traffic (at most {peak_rps:.1f} req/s) is "
        f"closest to the 1-client level, and " + (f"the highest tested level within 300 ms on both measures was "
                                                   f"{highest_ok} client{'s' if highest_ok != 1 else ''}."
                                                   if highest_ok else "no tested level stayed within 300 ms on both "
                                                   "measures."),
        f"Peak measured throughput was {capacity:.0f} requests/s at {best_c} clients, about {capacity / peak_rps:.0f}x a "
        f"generous advisor peak of {peak_rps:.1f} requests/s (assumption), at about "
        f"{lv[1]['server_cpu_ms_per_request']:.1f} ms of server CPU per prediction including the top-3 factors; a "
        f"{BATCH_ROWS:,}-student batch call took {bt['client_ms']['p50']:.0f} ms (p50 of {BATCH_N}), so all "
        f"{students:,} students take about {weekly_batch_s:.1f} s against the {BATCH_WINDOW_MIN:.0f}-minute weekly "
        f"window (linear extrapolation).",
        f"The request-id hash sent {split['observed_challenger_share']:.1%} of {n_split:,} predictions to the "
        f"challenger (target 10 %); in the release drill the rollback call took {drill['rollback_call_client_ms']:.1f} ms "
        f"and the very next prediction was served by {drill['served_after_rollback']} again, with no restart.",
        f"All {pass_n} of {len(checks)} contract checks passed (401 without or with a bad token, 403 for the wrong role, "
        f"422 for attendance_rate = 1.7 and other bad inputs, 409 for a rollback with no previous version); the "
        f"{logs['lines']:,}-line JSON log held 0 raw student keys and 0 tokens, and API probabilities matched the "
        f"offline joblib models to within rounding (max difference {max(max_diff, max_diff_b):.5f}).",
    ]
    if interim:
        key_findings.append(f"S1 promoted no champion (no version passed every gate), so this demo served "
                            f"{aliases0.champion} as an interim champion and {aliases0.challenger} as challenger by a "
                            f"fixed rule; it exercises the serving mechanics only and is not a promotion decision.")

    limitations = [
        f"All timings are laptop loopback measurements with the load generator on the same MacBook Air M2: no network, "
        f"TLS, API gateway or JWT validation, and other processes were running (1-minute load average "
        f"{load_before[0]} before, {load_after[0]} after), so a cloud CPU replica will behave differently.",
        f"Closed-loop load at fixed concurrency is a stress test, not real advisor traffic: at {LEVELS[-1]} clients most "
        f"of the wait sat outside the app's own timer (server-side p95 {l32['server_total_ms']['p95']:.0f} ms vs "
        f"client p95 {p95s[2]:.0f} ms) and its cause (event loop, the same-machine load generator or background load) "
        f"was not isolated; tails vary between runs, and p99 rests on the 6 slowest of {N_PER_LEVEL} requests.",
        ("The 90/10 split and the promote/rollback drill ran on an interim champion chosen by a fixed rule because S1 "
         "promoted none; the serving alias state lives in one demo process (a real deployment keeps aliases in the "
         "registry and routes traffic at the managed endpoint)." if interim else
         "The serving alias state lives in one demo process; a real deployment keeps aliases in the registry and "
         "routes traffic at the managed endpoint."),
        "Bearer tokens are static demo values and the log is a local JSONL file; production needs SSO-issued JWTs, the "
        "log-hashing key in Secret Manager, and Cloud Logging with retention rules.",
        "The end-to-end figures add one modelled round trip per request and ignore connection setup and gateway "
        "overhead; the weekly batch time is a linear extrapolation of measured 1,000-row calls.",
    ]

    labels = {
        "measured_on_laptop": ("client-side latency (p50/p95/p99/mean/max), throughput (requests/s, rows/s), error "
                               "counts, server-side latency_ms and x-server-time-ms, server CPU per request, startup "
                               "time, RSS memory, promote/rollback call times - " + LOOPBACK_LABEL + "; client and "
                               "server share the laptop; load averages recorded in results.load_average"),
        "computed_on_synthetic_data": ("risk probabilities, bands, top factors, champion/challenger shares, parity with "
                                       "the offline models - synthetic students from the S1 generator"),
        "modelled": ("results.end_to_end_modelled (measured loopback latency + one campus-to-cloud round trip drawn "
                     f"from assumptions.json, lognormal median {rtt['value']['median']:g} ms / p95 "
                     f"{rtt['value']['p95']:g} ms) and results.weekly_batch_estimate "
                     "(linear extrapolation of measured calls) - modelled (assumption), not cloud measurements"),
        "prices": "none - S2 uses no prices",
        "demo_only": ("bearer tokens and the log-hashing key are demo values (not secrets, not OIDC/JWT); the serving "
                      "alias state is local to this demo" + ("; interim champion because S1 promoted none"
                                                             if interim else "")),
    }

    setup = {
        "server": {"software": versions_txt, "host": HOST, "port": PORT, "workers": 1, "event_loop": loop_impl,
                   "http_parser": http_impl, "access_log": "off (the app writes its own structured JSON log)",
                   "handlers": ("prediction endpoints are sync functions run in FastAPI's thread pool (the documented "
                                "pattern for blocking CPU work); health, models and admin endpoints are async"),
                   "math_thread_pins": SERVER_THREAD_PINS,
                   "command": " ".join(["python3", *cmd[1:]]).replace(str(ROOT) + "/", ""),
                   "app": "sims/serving/app.py", "demo_config": "sims/serving/demo_config.json"},
        "client": {"library": "httpx AsyncClient (trust_env=False, keep-alive, HTTP/1.1), same laptop",
                   "pattern": "closed loop: each of N concurrent workers sends its next request as soon as the "
                              "previous one returns; response bodies parsed after each phase",
                   "warmup": {"requests": WARMUP_N, "concurrency": WARMUP_C, "in_statistics": False},
                   "levels": LEVELS, "requests_per_level": N_PER_LEVEL,
                   "batch": {"calls": BATCH_N, "rows_per_call": BATCH_ROWS, "concurrency": 1,
                             "rows": "1,000 distinct T4 students per call"},
                   "rows": "synthetic T4 (test-term) students from S1's data file; rng streams s2_loadtest_rows, "
                           "s2_batch_rows, s2_sample_students",
                   "request_ids": "fixed names (warmup-0000, lt-c08-0123, lt-batch-07, ...); the split follows from "
                                  "their hashes, they were not chosen to hit 10 %"},
        "registry": {"file": "artifacts/earlyalert/registry.json (read-only for S2)", "created": reg.get("created"),
                     "model_name": reg.get("model_name"), "aliases": reg.get("aliases"),
                     "versions": {v: reg["versions"][v].get("algorithm") for v in reg["versions"]}},
        "serving_aliases_at_start": {"champion": aliases0.champion, "challenger": aliases0.challenger,
                                     "interim_champion": interim, "basis": basis},
        "api_contract": {"auth": "Authorization: Bearer <demo token>; 401 missing/invalid, 403 wrong role",
                         "roles": DEMO["roles"],
                         "validation_ranges": {f: [lo, hi] for f, (lo, hi, _) in api.FEATURE_SPEC.items()},
                         "program_values": list(api.ead.PROGRAMS), "student_key_pattern": api.STUDENT_KEY_PATTERN,
                         "extra_fields": "forbidden (evaluation-only attributes are rejected with 422)",
                         "max_batch_rows": api.MAX_BATCH, "traffic_split_pct": DEMO["traffic_split_pct"],
                         "top_factors": f"top {api.TOP_K} by |contribution|; S1 method: ablation of one feature to the "
                                        "training median (mode for program), one predict_proba call per request",
                         "risk_bands": "per version: high = top 20 %, medium = next 20 % of validation-term scores",
                         "logging": "artifacts/serving_logs.jsonl, one JSON line per request; student key as "
                                    "HMAC-SHA256 (16 hex); no raw ids, tokens, bodies or feature values"},
        "scenario_from_config": {"advisors": A["scenario"]["advisors"], "students": A["scenario"]["students"],
                                 "rtt_campus_to_cloud_ms": A["network"]["rtt_campus_to_cloud_ms"]},
        "targets_from_spec": {"online_p95_ms": SLO_MS, "batch_window_min": BATCH_WINDOW_MIN,
                              "source": "_build/common/SPEC.md section 2 (EarlyAlert latency)", "status": "assumption"},
        "extra_assumptions": [
            {"name": "advisor_peak_profile_opens_per_min", "value": ADVISOR_PROFILE_OPENS_PER_MIN,
             "unit": "profile opens per advisor per minute, all advisors at once", "status": "assumption",
             "note": "generous upper bound, used only for the headroom ratio"},
            {"name": "server_math_threads", "value": 1, "status": "assumption (deployment choice made before "
             "measuring)", "note": "OMP/OpenBLAS/MKL/vecLib pinned to 1 thread in the server process"},
            {"name": "api_validation_ranges", "value": {f: [lo, hi] for f, (lo, hi, _) in api.FEATURE_SPEC.items()},
             "status": "assumption (API design)", "note": "physically plausible bounds, wider than the synthetic data"},
            {"name": "interim_champion_rule", "value": "if the registry champion alias is empty: interim champion = "
             "registry challenger; serving challenger = next version by test ROC-AUC passing all non-fairness gates",
             "status": "assumption (demo rule)", "applied_in_this_run": interim},
            {"name": "batch_routing", "value": "batch calls always use the champion (one caseload, one model)",
             "status": "assumption (design choice)"},
            {"name": "modelled_round_trips_per_request", "value": 1, "status": "assumption",
             "note": "warm keep-alive connection; TLS handshake, gateway and token validation not modelled"},
            {"name": "weekly_batch_extrapolation", "value": f"{batch_calls} calls x mean measured batch latency",
             "status": "assumption"},
        ],
        "rng_streams": ["s2_loadtest_rows", "s2_batch_rows", "s2_sample_students", "s2_rtt_model"],
        "s1_was_run_by_s2": s1_ran,
    }

    results = {
        "serving": {"registry_aliases": reg.get("aliases"),
                    "serving_aliases_at_start": setup["serving_aliases_at_start"],
                    "ranking_by_test_roc_auc": ranking,
                    "risk_band_cutoffs": {x["version"]: x["risk_band_cutoffs"]
                                          for x in ex["models_before"]["versions"]},
                    "band_check_vs_registry": band_check},
        "server": {"startup_s": r3(startup_s), "app_load_s": startup_event.get("load_s"),
                   "rss_mb_after_start": rss_start, "rss_mb_at_end": rss_end, "cpu_s_total": r3(cpu_total),
                   "stop": stop_info},
        "phases": lean,
        "traffic_split": split,
        "capacity": {"max_throughput_req_s": capacity, "at_concurrency": best_c,
                     "generous_peak_demand_req_s": r3(peak_rps), "headroom_x": r3(capacity / peak_rps),
                     "highest_level_within_300ms_loopback_and_modelled_e2e": highest_ok,
                     "label": "measured capacity on the laptop vs a scenario demand bound (assumption)"},
        "weekly_batch_estimate": {"students": students, "calls_of_1000": batch_calls,
                                  "seconds": r3(weekly_batch_s), "window_min": BATCH_WINDOW_MIN,
                                  "label": "modelled: linear extrapolation of measured laptop calls"},
        "end_to_end_modelled": {"by_level_ms": e2e, "rtt_assumption": rtt,
                                "label": "modelled (assumption): measured loopback latency + one modelled "
                                         "campus-to-cloud round trip; not a cloud measurement"},
        "rollback_drill": drill,
        "contract_checks": {"total": len(checks), "passed": pass_n, "list": checks},
        "parity_with_offline_models": parity,
        "s1_example_parity": ex.get("s1_example_parity"),
        "logs": logs,
        "openapi": {"file": "results/s2_openapi.json", "paths": list(oa["paths"]), "operations": n_ops,
                    "schemas": sorted((oa.get("components") or {}).get("schemas", {}))},
        "endpoints": endpoints,
        "samples": samples,
        "models_after_drill": {"serving": {k: ex["models_after"]["serving"][k]
                                           for k in ("champion", "challenger", "rollback_target", "history")}},
        "machine": machine_info(),
        "load_average": {"before_1_5_15": load_before, "after_1_5_15": load_after},
        "runtime_s": r3(runtime_s),
    }

    cats = [f"{c} client" + ("s" if c > 1 else "") for c in LEVELS]
    chart_data = {
        "s2_latency_by_concurrency": {
            "type": "grouped bar", "categories": cats, "x_label": f"concurrent clients, closed loop "
            f"({N_PER_LEVEL} requests each)", "y_label": "client-side latency (ms)",
            "series": [{"name": "p50", "values": [lv[c]["client_ms"]["p50"] for c in LEVELS], "color": PALETTE["slate"]},
                       {"name": "p95", "values": p95s, "color": PALETTE["red"], "highlight": True,
                        "note": "SLO metric"},
                       {"name": "p99", "values": [lv[c]["client_ms"]["p99"] for c in LEVELS], "color": PALETTE["ink"]}],
            "reference_lines": [{"name": "EarlyAlert target p95 <= 300 ms (end-to-end)", "value": SLO_MS}],
            "label": LOOPBACK_LABEL},
        "s2_throughput": {
            "type": "bar", "categories": cats, "y_label": "completed requests per second",
            "series": [{"name": "requests/s", "values": [lv[c]["throughput_req_s"] for c in LEVELS],
                        "colors": [PALETTE["red"] if c == best_c else PALETTE["slate"] for c in LEVELS]}],
            "highlight_category": cats[LEVELS.index(best_c)], "highlight_meaning": "highest measured rate",
            "reference_lines": [{"name": "generous advisor peak (assumption)", "value": r3(peak_rps)}],
            "label": LOOPBACK_LABEL},
        "latency_quantiles_ms": {"quantiles_pct": list(range(0, 101)),
                                 "series": {cats[k]: ex["phases"][f"c{c}"]["client_quantiles_ms"]
                                            for k, c in enumerate(LEVELS)}, "label": LOOPBACK_LABEL},
        "server_vs_client_p50_ms": {"categories": cats,
                                    "series": [{"name": "server handler", "values": [lv[c]["server_handler_ms"]["p50"]
                                                                                     for c in LEVELS]},
                                               {"name": "server total", "values": [lv[c]["server_total_ms"]["p50"]
                                                                                   for c in LEVELS]},
                                               {"name": "client", "values": [lv[c]["client_ms"]["p50"] for c in LEVELS]}],
                                    "label": LOOPBACK_LABEL},
        "batch": {"rows_per_call": BATCH_ROWS, "calls": BATCH_N, "p50_ms": bt["client_ms"]["p50"],
                  "p95_ms": bt["client_ms"]["p95"], "p99_ms": bt["client_ms"]["p99"], "rows_per_s": bt["rows_per_s"],
                  "label": LOOPBACK_LABEL},
        "end_to_end_modelled_p95_ms": {"categories": cats, "values": [e2e[f"c{c}"]["p95"] for c in LEVELS],
                                       "label": "modelled (assumption), not measured"},
    }

    payload = {
        "title": "S2 - EarlyAlert model-serving API (FastAPI + Uvicorn) and laptop load test",
        "question": ("Can a small CPU REST service serve EarlyAlert risk predictions with authentication, role checks, "
                     "input validation, a 90/10 champion/challenger split, one-call rollback and pseudonymised logs - "
                     "and how much latency and throughput headroom does one worker leave against the 300 ms online "
                     "p95 target?"),
        "setup": setup, "results": results, "chart_data": chart_data,
        "figures": ["s2_latency_by_concurrency", "s2_throughput"],
        "tables": ["s2_latency", "s2_endpoints", "s2_checks"],
        "key_findings": key_findings, "limitations": limitations, "labels": labels,
    }
    # nothing published may contain a demo token or the log-hashing key (samples are masked; verify it)
    secrets = [t["token"] for t in DEMO["tokens"]] + [DEMO["log_hash_key"]]
    checked = [OPENAPI_OUT] + [TABLES / f"{t}.csv" for t in payload["tables"]]
    blob = json.dumps(payload, default=str) + "".join(p.read_text() for p in checked)
    leaks = sum(blob.count(x) for x in secrets)
    if leaks:
        raise RuntimeError(f"{leaks} demo token/key strings would be published - masking failed")
    results["published_files_secret_check"] = {"checked": ["results/s2_serving_api.json"] +
                                               [str(p.relative_to(ROOT)) for p in checked],
                                               "token_or_key_strings_found": 0}
    out = save_result(KEY, payload)
    print(f"[done] {out.relative_to(ROOT)} in {runtime_s:.1f} s; checks {pass_n}/{len(checks)}; "
          f"challenger share {split['observed_challenger_share']}; capacity {capacity:.0f} req/s", flush=True)
    for k in key_findings:
        print(" -", k)


if __name__ == "__main__":
    main()
