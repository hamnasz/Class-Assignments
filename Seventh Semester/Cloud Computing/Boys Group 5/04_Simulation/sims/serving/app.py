"""EarlyAlert risk API - local FastAPI demo for simulation S2 (CCP "Cloud for AI").

Start it on the loopback interface only (the S2 load test does this for you and stops it afterwards):
    cd 04_Simulation
    python3 -m uvicorn app:app --app-dir sims/serving --host 127.0.0.1 --port 8085 --workers 1

Endpoints
---------
GET  /healthz                       liveness / readiness (no auth)
GET  /v1/models                     registry versions + registry aliases + serving aliases   (advisor, admin)
POST /v1/earlyalert/predict         one student -> risk probability, band, top factors        (advisor, admin)
POST /v1/earlyalert/predict:batch   up to 1,000 students in one call                          (advisor, admin)
POST /admin/promote                 move the serving champion alias to another version        (admin)  [demo addition:
                                    gives /admin/rollback a real previous version to return to]
POST /admin/rollback                move the serving champion alias back to the previous version (admin)

Design (everything is synthetic and local)
------------------------------------------
* Models, metrics and aliases come from the S1 file-based registry (artifacts/earlyalert/registry.json). This app
  NEVER writes that file. It keeps its own serving alias state (in memory, mirrored to
  artifacts/serving/alias_state.json) and rebuilds it from the registry at every start.
* If S1 promoted no champion (no version passed every gate), the app serves an INTERIM champion = the registry's
  challenger alias, and the serving challenger = the next version by test ROC-AUC that passed all non-fairness gates.
  This only lets the serving mechanics be exercised; a real deployment would wait for the human review.
* Traffic split: champion 90 % / challenger 10 %, decided by a deterministic hash of the request id (X-Request-ID
  header if valid, otherwise a generated id). Batch calls always use the champion so one caseload is scored by one
  model. The X-Model-Version header pins a version for testing (admin role only).
* Risk bands, per version: high = top 20 %, medium = next 20 % of that version's scores on the validation term
  (S1's rule; S1's registry stores the cut-offs for one model only). top_factors uses S1's method (feature ablation
  to the training median, mode for program), computed with one predict_proba call per request.
* Auth: bearer tokens from sims/serving/demo_config.json (demo values, not secrets). 401 = missing or invalid token,
  403 = wrong role. Input validation errors return 422 with field-level messages.
* Logs: one JSON line per request in artifacts/serving_logs.jsonl. The student key is replaced by a keyed hash
  (HMAC-SHA256, truncated); raw ids, tokens, request bodies and feature values are never logged.
"""
from __future__ import annotations

import hashlib
import hmac
import json
import os
import pathlib
import re
import sys
import threading
import time
import uuid
from contextlib import asynccontextmanager
from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Annotated, Literal

SERVING_DIR = pathlib.Path(__file__).resolve().parent
SIMS = SERVING_DIR.parent
if str(SIMS) not in sys.path:
    sys.path.insert(0, str(SIMS))

import joblib  # noqa: E402
import numpy as np  # noqa: E402
import pandas as pd  # noqa: E402
from fastapi import Depends, FastAPI, Header, Request  # noqa: E402
from fastapi.exceptions import RequestValidationError  # noqa: E402
from fastapi.responses import JSONResponse  # noqa: E402
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer  # noqa: E402
from pydantic import BaseModel, ConfigDict, Field  # noqa: E402
from starlette.datastructures import MutableHeaders  # noqa: E402
from starlette.exceptions import HTTPException as StarletteHTTPException  # noqa: E402

import earlyalert_data as ead  # noqa: E402  (the S1 joblib pipelines reference functions in this module)
from common import ARTIFACTS, ROOT  # noqa: E402

# ----------------------------------------------------------------------------------------------- configuration
CONFIG_PATH = SERVING_DIR / "demo_config.json"
CONFIG = json.loads(CONFIG_PATH.read_text())
REGISTRY_PATH = ARTIFACTS / "earlyalert" / "registry.json"
LOG_PATH = ARTIFACTS / "serving_logs.jsonl"
STATE_PATH = ARTIFACTS / "serving" / "alias_state.json"
API_VERSION = "1.0.0-demo"
MAX_BATCH = int(CONFIG["max_batch_rows"])
TOP_K = int(CONFIG["top_factors"])
CHAMPION_PCT = int(CONFIG["traffic_split_pct"]["champion"])
ROLES: dict[str, list[str]] = CONFIG["roles"]
REQUEST_ID_RE = re.compile(r"^[A-Za-z0-9._:-]{1,64}$")
STUDENT_KEY_PATTERN = r"^psk-[0-9a-f]{10}$"
FEATURES = list(ead.FEATURES)
BAND_SHARES = (0.20, 0.40)  # S1 rule: high = top 20 % of validation-term scores, medium = next 20 %
MATH_THREAD_VARS = ("OMP_NUM_THREADS", "OPENBLAS_NUM_THREADS", "MKL_NUM_THREADS", "VECLIB_MAXIMUM_THREADS")

# API input contract: (low, high, meaning). Physically plausible bounds, deliberately wider than the synthetic data.
FEATURE_SPEC = {
    "logins_per_week": (0, 100, "mean LMS logins per week, teaching weeks 1-6"),
    "active_minutes_per_week": (0, 1500, "mean LMS active minutes per week (the LMS caps a week at 1,500)"),
    "submission_rate": (0, 1, "share of assignments due in weeks 1-6 that were submitted"),
    "late_ratio": (0, 1, "share of submitted assignments that were late"),
    "quiz_avg": (0, 100, "average quiz score"),
    "forum_posts": (0, 200, "discussion-forum posts in weeks 1-6 (whole number)"),
    "attendance_rate": (0, 1, "share of in-person sessions attended in weeks 1-6"),
    "video_minutes_per_week": (0, 2000, "mean recorded-lecture minutes streamed per week"),
    "prior_cgpa": (0, 4, "cumulative GPA before this term"),
    "credit_load": (12, 21, "credit hours this term (whole number)"),
}
LABELS = {"logins_per_week": "LMS logins / week", "active_minutes_per_week": "LMS active minutes / week",
          "submission_rate": "Submission rate", "late_ratio": "Late-submission ratio", "quiz_avg": "Quiz average",
          "forum_posts": "Forum posts", "attendance_rate": "Attendance rate",
          "video_minutes_per_week": "Video minutes / week", "prior_cgpa": "Prior CGPA", "credit_load": "Credit load",
          "program": "Program"}
ProgramName = Literal["CS", "AI", "SE", "DS", "BBA", "PharmD"]
assert tuple(ProgramName.__args__) == tuple(ead.PROGRAMS), "program list out of sync with earlyalert_data"
assert set(FEATURE_SPEC) == set(ead.NUMERIC_FEATURES) and set(LABELS) == set(FEATURES)

EXAMPLE_ROW = {"student_key": "psk-0123456789", "logins_per_week": 4.0, "active_minutes_per_week": 122.9,
               "submission_rate": 0.875, "late_ratio": 0.143, "quiz_avg": 63.1, "forum_posts": 1,
               "attendance_rate": 0.875, "video_minutes_per_week": 50.3, "prior_cgpa": 2.93, "credit_load": 17,
               "program": "CS"}


def _num(name: str, *, integer: bool = False):
    lo, hi, meaning = FEATURE_SPEC[name]
    extra = {} if integer else {"allow_inf_nan": False}
    return Field(ge=lo, le=hi, description=f"{meaning}; allowed {lo} to {hi}", **extra)


# ----------------------------------------------------------------------------------------------- schemas
class StudentFeatures(BaseModel):
    """One student-term: LMS aggregates for teaching weeks 1-6 + prior CGPA + credit load + program, keyed by a
    pseudonymised student key. Unknown fields are rejected, so evaluation-only attributes (gender, first_gen,
    remote_connectivity) can never reach the model."""
    model_config = ConfigDict(extra="forbid", json_schema_extra={"examples": [EXAMPLE_ROW]})

    student_key: str = Field(pattern=STUDENT_KEY_PATTERN,
                             description="pseudonymised key issued by the campus edge server ('psk-' + 10 hex "
                                         "characters); raw student ids are not accepted")
    logins_per_week: float = _num("logins_per_week")
    active_minutes_per_week: float = _num("active_minutes_per_week")
    submission_rate: float = _num("submission_rate")
    late_ratio: float = _num("late_ratio")
    quiz_avg: float = _num("quiz_avg")
    forum_posts: int = _num("forum_posts", integer=True)
    attendance_rate: float = _num("attendance_rate")
    video_minutes_per_week: float = _num("video_minutes_per_week")
    prior_cgpa: float = _num("prior_cgpa")
    credit_load: int = _num("credit_load", integer=True)
    program: ProgramName = Field(description="degree program")


class BatchRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    rows: list[StudentFeatures] = Field(min_length=1, max_length=MAX_BATCH,
                                        description=f"1 to {MAX_BATCH} students scored in one call")


class Factor(BaseModel):
    feature: str
    label: str
    value: float | str
    reference_value: float | str = Field(description="training-term median (mode for program)")
    risk_if_set_to_reference: float
    contribution_pp: float = Field(description="risk now minus risk with only this feature at the reference value, "
                                               "in percentage points")
    effect: Literal["raises risk", "lowers risk"]


class PredictResponse(BaseModel):
    request_id: str
    model_name: str
    model_version: str
    model_alias: Literal["champion", "challenger", "override"]
    risk_probability: float
    risk_band: Literal["low", "medium", "high"]
    top_factors: list[Factor]
    latency_ms: float = Field(description="server-side time from request arrival to prediction ready (excludes "
                                          "response serialisation and network)")
    note: str


class BatchItem(BaseModel):
    student_key: str
    risk_probability: float
    risk_band: Literal["low", "medium", "high"]
    top_factors: list[Factor]


class BatchResponse(BaseModel):
    request_id: str
    model_name: str
    model_version: str
    model_alias: Literal["champion", "override"]
    n_rows: int
    band_counts: dict[str, int]
    results: list[BatchItem]
    latency_ms: float
    note: str


class PromoteRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    version: str | None = Field(default=None, description="version to promote; default = the current serving "
                                                          "challenger")


class ErrorItem(BaseModel):
    field: str
    problem: str
    type: str
    allowed: str | None = None
    received: float | None = None


class ErrorBody(BaseModel):
    error: str
    message: str
    request_id: str
    errors: list[ErrorItem] | None = None


ERRORS = {401: {"model": ErrorBody, "description": "missing or invalid bearer token"},
          403: {"model": ErrorBody, "description": "authenticated, but the role may not do this"},
          422: {"model": ErrorBody, "description": "input failed validation (field-level messages)"}}


# ----------------------------------------------------------------------------------------------- runtime state
@dataclass(frozen=True)
class Aliases:
    champion: str
    challenger: str | None


@dataclass(frozen=True)
class Principal:
    name: str
    role: str


class JsonlLog:
    """Append-only structured log, one JSON object per line (line-buffered, thread-safe)."""

    def __init__(self, path: pathlib.Path):
        self.path, self.lock, self.fh = path, threading.Lock(), None

    def open(self):
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.fh = open(self.path, "a", buffering=1, encoding="utf-8")

    def write(self, rec: dict):
        line = json.dumps(rec, separators=(",", ":"), default=str)
        with self.lock:
            if self.fh is None:
                self.open()
            self.fh.write(line + "\n")

    def close(self):
        with self.lock:
            if self.fh is not None:
                self.fh.close()
                self.fh = None


class ServingState:
    """Serving-side alias state. `stack` holds the champion lineage (push on promote, pop on rollback)."""

    def __init__(self):
        self.lock = threading.Lock()
        self.current: Aliases | None = None
        self.stack: list[str] = []
        self.history: list[dict] = []
        self.interim = False
        self.basis = ""

    def snapshot(self) -> dict:
        cur = self.current
        return {"champion": cur.champion, "challenger": cur.challenger,
                "traffic_split_pct": ({"champion": CHAMPION_PCT, "challenger": 100 - CHAMPION_PCT}
                                      if cur.challenger else {"champion": 100, "challenger": 0}),
                "rollback_target": self.stack[-2] if len(self.stack) > 1 else None,
                "interim_champion": self.interim, "basis": self.basis, "history": list(self.history)}

    def persist(self):
        STATE_PATH.parent.mkdir(parents=True, exist_ok=True)
        tmp = STATE_PATH.with_suffix(".tmp")
        tmp.write_text(json.dumps({"_note": "serving-side alias state of the S2 demo API; rebuilt from the S1 "
                                            "registry at every start; the registry file itself is never modified",
                                   "updated": _now(), **self.snapshot()}, indent=2))
        os.replace(tmp, STATE_PATH)


LOG = JsonlLog(LOG_PATH)
STATE = ServingState()
RT: dict = {}  # filled at startup: registry, models, cutoffs, reference, version_info, started, counters
_LOG_KEY = CONFIG["log_hash_key"].encode()
_TOKENS = [(hashlib.sha256(t["token"].encode()).digest(), t["role"], t["name"]) for t in CONFIG["tokens"]]


def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="milliseconds")


def _sha256(path: pathlib.Path) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def pseudonym(student_key: str) -> str:
    """Keyed hash used in logs instead of the student key (HMAC-SHA256, first 16 hex characters)."""
    return hmac.new(_LOG_KEY, student_key.encode(), hashlib.sha256).hexdigest()[:16]


def _lookup_token(token: str) -> Principal | None:
    digest = hashlib.sha256(token.encode()).digest()
    found = None
    for h, role, name in _TOKENS:  # compare against every entry in constant time
        if hmac.compare_digest(h, digest):
            found = Principal(name=name, role=role)
    return found


def _ctx(request: Request) -> dict:
    """Per-request context dict set up by RequestContextMiddleware (request id, timer, log fields)."""
    st = request.scope.setdefault("state", {})
    st.setdefault("log", {})
    st.setdefault("request_id", "req-" + uuid.uuid4().hex[:20])
    st.setdefault("t0", time.perf_counter())
    return st


def initial_aliases(reg: dict) -> tuple[Aliases, bool, str]:
    """Serving aliases from the registry. Rule (decided before any measurement):
    champion set -> registry aliases as they are; champion empty -> interim champion = registry challenger
    (else best test ROC-AUC) and serving challenger = next version by test ROC-AUC passing all non-fairness gates."""
    versions = reg["versions"]
    al = reg.get("aliases") or {}

    def key(v):
        m = versions[v].get("metrics_test_T4") or {}
        return (m.get("roc_auc", 0.0), m.get("pr_auc", 0.0))

    ranking = sorted(versions, key=key, reverse=True)
    champ = al.get("champion")
    if champ:
        chal = al.get("challenger") if al.get("challenger") not in (None, champ) else None
        return Aliases(champ, chal), False, "registry aliases used as they are"
    interim = al.get("challenger") or ranking[0]
    chal = next((v for v in ranking if v != interim and versions[v].get("passed_non_fairness_gates")), None)
    basis = (f"S1 promoted no champion (no version passed every gate; human review pending). Interim serving "
             f"champion = {interim} (registry challenger), serving challenger = {chal} (next version by test ROC-AUC "
             f"that passed all non-fairness gates). Demo only: the API mechanics are exercised, nothing is promoted "
             f"in the registry.")
    return Aliases(interim, chal), True, basis


def load_runtime():
    t0 = time.perf_counter()
    reg = json.loads(REGISTRY_PATH.read_text())
    models, info = {}, {}
    for v, meta in reg["versions"].items():
        path = ROOT / meta["artifact"]["path"]
        if _sha256(path) != meta["artifact"]["sha256"]:
            raise RuntimeError(f"artifact hash mismatch for {v} ({path}); refusing to serve it")
        models[v] = joblib.load(path)
        info[v] = {"version": v, "algorithm": meta.get("algorithm"), "registry_stage": meta.get("stage"),
                   "artifact_kb": meta["artifact"].get("size_kb"), "sha256": meta["artifact"]["sha256"][:12],
                   "sha256_verified": True, "passed_all_gates": meta.get("passed_all_gates"),
                   "failed_gates": meta.get("failed_gates", []),
                   "test_metrics_T4": {k: (meta.get("metrics_test_T4") or {}).get(k) for k in
                                       ("roc_auc", "pr_auc", "recall_at_capacity", "ece", "max_recall_gap",
                                        "max_fpr_gap")}}
    dv = reg["data_version"]
    data_path = ROOT / dv["file"]
    if _sha256(data_path) != dv["sha256"]:
        raise RuntimeError("data file hash differs from the registry's data_version; re-run S1 first")
    df = pd.read_csv(data_path)
    tr = df[df.term.isin(dv["split"]["train"]["terms"])]
    va = df[df.term.isin(dv["split"]["validation"]["terms"])].reset_index(drop=True)
    reference = {f: (float(tr[f].median()) if f in ead.NUMERIC_FEATURES else str(tr[f].mode().iloc[0]))
                 for f in FEATURES}
    cutoffs = {}
    for v, mdl in models.items():
        pv = np.sort(mdl.predict_proba(va)[:, 1])[::-1]
        cutoffs[v] = tuple(float(pv[int(round(s * len(va))) - 1]) for s in BAND_SHARES)
        info[v]["risk_band_cutoffs"] = {"high_if_probability_at_least": round(cutoffs[v][0], 4),
                                        "medium_if_probability_at_least": round(cutoffs[v][1], 4),
                                        "derived_on": "validation term " + "+".join(dv["split"]["validation"]["terms"])}
    rb = (reg.get("serving_contract") or {}).get("risk_bands") or {}
    stamped = rb.get("model")
    band_check = None
    if stamped in cutoffs:
        reg_c = [rb.get("high_if_probability_at_least"), rb.get("medium_if_probability_at_least")]
        rec_c = [round(c, 4) for c in cutoffs[stamped]]
        band_check = {"model": stamped, "registry": reg_c, "recomputed": rec_c, "match": reg_c == rec_c}
    RT.update({"registry": reg, "models": models, "info": info, "cutoffs": cutoffs, "reference": reference,
               "band_check": band_check, "load_s": time.perf_counter() - t0, "started": time.time(), "served": 0})
    aliases, interim, basis = initial_aliases(reg)
    with STATE.lock:
        STATE.current, STATE.stack, STATE.interim, STATE.basis = aliases, [aliases.champion], interim, basis
        STATE.history = [{"ts": _now(), "action": "init", "champion": aliases.champion,
                          "challenger": aliases.challenger, "by": "startup (from registry)"}]
        STATE.persist()


# ----------------------------------------------------------------------------------------------- scoring
def _route(request_id: str, override: str | None, who: Principal, *, split: bool) -> tuple[str, str, int | None]:
    """-> (version, alias, bucket). Deterministic: bucket = sha256(request_id) mod 100."""
    if override is not None:
        if who.role not in ROLES["X-Model-Version override header"]:
            raise ApiError(403, "forbidden", "The X-Model-Version override is for testing and is limited to the "
                                             "admin role.")
        if override not in RT["models"]:
            raise ApiError(422, "validation_error", f"X-Model-Version must be one of {sorted(RT['models'])}.",
                           errors=[{"field": "header:X-Model-Version", "problem": "unknown model version",
                                    "type": "unknown_version", "allowed": ", ".join(sorted(RT["models"]))}])
        return override, "override", None
    cur = STATE.current
    bucket = int(hashlib.sha256(request_id.encode()).hexdigest()[:8], 16) % 100
    if split and cur.challenger and bucket >= CHAMPION_PCT:
        return cur.challenger, "challenger", bucket
    return cur.champion, "champion", bucket


def _score(version: str, rows: list[StudentFeatures]) -> tuple[np.ndarray, np.ndarray]:
    """One predict_proba call for every row plus its 11 one-feature ablations -> (p (n,), p_ablated (n, 11))."""
    n, m = len(rows), len(FEATURES) + 1
    ref = RT["reference"]
    cols = {}
    for j, f in enumerate(FEATURES):
        if f == "program":
            base = np.array([r.program for r in rows], dtype=object)
        else:
            base = np.fromiter((getattr(r, f) for r in rows), dtype=float, count=n)
        col = np.repeat(base, m)
        col[1 + j::m] = ref[f]
        cols[f] = col
    p = RT["models"][version].predict_proba(pd.DataFrame(cols))[:, 1].reshape(n, m)
    return p[:, 0], p[:, 1:]


def _band(version: str, p: float) -> str:
    hi, med = RT["cutoffs"][version]
    return "high" if p >= hi else "medium" if p >= med else "low"


def _factors(row: StudentFeatures, p: float, p_alt: np.ndarray) -> list[dict]:
    contrib = (p - p_alt) * 100.0
    out = []
    for j in np.argsort(-np.abs(contrib), kind="stable"):
        c = float(contrib[j])
        if abs(c) < 0.005:  # rounds to 0.00 pp: not a factor (e.g. inputs a model does not use)
            break
        f = FEATURES[j]
        out.append({"feature": f, "label": LABELS[f], "value": getattr(row, f),
                    "reference_value": RT["reference"][f], "risk_if_set_to_reference": round(float(p_alt[j]), 4),
                    "contribution_pp": round(c, 2), "effect": "raises risk" if c > 0 else "lowers risk"})
        if len(out) == TOP_K:
            break
    return out


# ----------------------------------------------------------------------------------------------- errors
class ApiError(Exception):
    def __init__(self, status: int, error: str, message: str, *, errors: list | None = None,
                 headers: dict | None = None):
        super().__init__(message)
        self.status, self.error, self.message, self.errors, self.headers = status, error, message, errors, headers


def _friendly(err: dict) -> dict:
    loc = [x for x in err.get("loc", ()) if x != "body"]
    field = ""
    for part in loc:
        field += f"[{part}]" if isinstance(part, int) else (("." if field else "") + str(part))
    name = next((p for p in reversed(loc) if isinstance(p, str)), "")
    typ = err.get("type", "")
    item = {"field": field or "body", "problem": err.get("msg", "invalid"), "type": typ}
    if name in FEATURE_SPEC:
        lo, hi, meaning = FEATURE_SPEC[name]
        item["allowed"] = f"{lo} to {hi}: {meaning}"
    elif name == "program":
        item["allowed"] = ", ".join(ead.PROGRAMS)
    elif name == "student_key":
        item["allowed"] = "'psk-' + 10 hex characters (pseudonymised key from the campus edge)"
    if typ == "extra_forbidden":
        item["problem"] = ("unknown field: only student_key and the 11 model inputs are accepted; evaluation-only "
                           "attributes (gender, first_gen, remote_connectivity) are never model inputs")
    elif typ == "string_pattern_mismatch" and name == "student_key":
        item["problem"] = "student_key must be a pseudonymised key; raw student ids are not accepted"
    elif typ == "too_long" and name == "rows":
        item["problem"] = f"at most {MAX_BATCH} rows per request"
    elif typ == "json_invalid":
        item["problem"] = "request body is not valid JSON"
    elif typ == "model_attributes_type" and not loc:
        item["problem"] = "request body must be a JSON object sent with 'Content-Type: application/json'"
    inp = err.get("input")
    if isinstance(inp, (int, float)) and not isinstance(inp, bool):  # echo numbers only, never strings (ids)
        item["received"] = inp
    return item


# ----------------------------------------------------------------------------------------------- middleware
class RequestContextMiddleware:
    """Pure ASGI middleware: request id, server-side timer, one structured JSON log line per request."""

    def __init__(self, app):
        self.app = app

    @staticmethod
    def _incoming_id(scope) -> str | None:
        for k, v in scope.get("headers", ()):
            if k == b"x-request-id":
                s = v.decode("latin-1")
                # never adopt something that looks like a student key as a (logged) request id
                return s if REQUEST_ID_RE.match(s) and "psk-" not in s.lower() else None
        return None

    async def __call__(self, scope, receive, send):
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return
        t0 = time.perf_counter()
        st = scope.setdefault("state", {})
        rid = self._incoming_id(scope) or "req-" + uuid.uuid4().hex[:20]
        st.update({"t0": t0, "request_id": rid, "log": {}})
        seen = {}

        async def send_wrapper(message):
            if message["type"] == "http.response.start":
                seen["status"] = message["status"]
                seen["ms"] = (time.perf_counter() - t0) * 1000
                headers = MutableHeaders(scope=message)
                headers.append("x-request-id", rid)
                headers.append("x-server-time-ms", f"{seen['ms']:.3f}")
            await send(message)

        try:
            await self.app(scope, receive, send_wrapper)
        except Exception:
            seen.setdefault("status", 500)
            seen.setdefault("ms", (time.perf_counter() - t0) * 1000)
            raise
        finally:
            status = seen.get("status", 500)
            RT["served"] = RT.get("served", 0) + 1
            LOG.write({"ts": _now(), "level": "INFO" if status < 400 else "WARN" if status < 500 else "ERROR",
                       "event": "request", "request_id": rid, "method": scope.get("method"),
                       "path": scope.get("path"), "status": status, "server_ms": round(seen.get("ms", 0.0), 3),
                       **st.get("log", {})})


# ----------------------------------------------------------------------------------------------- app
@asynccontextmanager
async def lifespan(app: FastAPI):
    LOG.open()
    load_runtime()
    cur = STATE.current
    LOG.write({"ts": _now(), "level": "INFO", "event": "startup", "api_version": API_VERSION, "pid": os.getpid(),
               "models": {v: {"sha256": i["sha256"], "sha256_verified": i["sha256_verified"]}
                          for v, i in RT["info"].items()},
               "registry_aliases": RT["registry"].get("aliases"),
               "serving_aliases": {"champion": cur.champion, "challenger": cur.challenger},
               "interim_champion": STATE.interim, "band_check": RT["band_check"],
               "load_s": round(RT["load_s"], 3), "math_threads": {k: os.environ.get(k) for k in MATH_THREAD_VARS}})
    yield
    LOG.write({"ts": _now(), "level": "INFO", "event": "shutdown", "uptime_s": round(time.time() - RT["started"], 1),
               "requests_logged": RT.get("served", 0)})
    LOG.close()


app = FastAPI(
    title="EarlyAlert risk API (local demo)",
    version=API_VERSION,
    lifespan=lifespan,
    description=("Academic early-warning predictions for advisors (decision support: the model recommends, an advisor "
                 "decides). LOCAL DEMO for the CCP 'Cloud for AI' simulations: synthetic students, demo bearer tokens "
                 "(not secrets), models from the S1 file-based registry, served on 127.0.0.1 only. In the cloud design "
                 "this contract sits behind the API gateway (university SSO -> JWT) on a Vertex AI CPU endpoint."),
    openapi_tags=[{"name": "health"}, {"name": "models"}, {"name": "predictions"},
                  {"name": "admin", "description": "alias management (admin role)"}],
)
app.add_middleware(RequestContextMiddleware)
_bearer = HTTPBearer(auto_error=False, scheme_name="DemoBearer",
                     description="Demo bearer token from sims/serving/demo_config.json (local demo only, not a secret)")


def require(route_key: str):
    allowed = tuple(ROLES[route_key])

    async def _dep(request: Request,
                   cred: Annotated[HTTPAuthorizationCredentials | None, Depends(_bearer)]) -> Principal:
        ctx = _ctx(request)
        if cred is None:
            raise ApiError(401, "unauthorized", "Missing bearer token: send 'Authorization: Bearer <token>'.",
                           headers={"WWW-Authenticate": 'Bearer realm="earlyalert"'})
        who = _lookup_token(cred.credentials)
        if who is None:
            raise ApiError(401, "unauthorized", "Invalid bearer token.",
                           headers={"WWW-Authenticate": 'Bearer realm="earlyalert", error="invalid_token"'})
        ctx["log"].update({"role": who.role, "principal": who.name})
        if who.role not in allowed:
            raise ApiError(403, "forbidden", f"Role '{who.role}' may not call {route_key} "
                                             f"(allowed roles: {', '.join(allowed)}).")
        return who

    return _dep


@app.exception_handler(ApiError)
async def _api_error(request: Request, exc: ApiError):
    ctx = _ctx(request)
    ctx["log"]["error"] = exc.error
    body = {"error": exc.error, "message": exc.message, "request_id": ctx["request_id"]}
    if exc.errors:
        body["errors"] = exc.errors
    return JSONResponse(body, status_code=exc.status, headers=exc.headers)


@app.exception_handler(RequestValidationError)
async def _validation_error(request: Request, exc: RequestValidationError):
    ctx = _ctx(request)
    items = [_friendly(e) for e in exc.errors()]
    ctx["log"].update({"error": "validation_error", "error_fields": [i["field"] for i in items][:20],
                       "error_types": sorted({i["type"] for i in items})})  # field names only, never values
    parts = [f"{i['field']}: {i['problem']}" + (f", received {i['received']}" if "received" in i else "")
             + (f" (allowed {i['allowed']})" if i.get("allowed") else "") for i in items[:3]]
    msg = (f"{len(items)} input problem{'s' if len(items) != 1 else ''}: " + "; ".join(parts)
           + (" ..." if len(items) > 3 else ""))
    return JSONResponse({"error": "validation_error", "message": msg, "request_id": ctx["request_id"],
                         "errors": items[:50]}, status_code=422)


@app.exception_handler(StarletteHTTPException)
async def _http_error(request: Request, exc: StarletteHTTPException):
    ctx = _ctx(request)
    code = {404: "not_found", 405: "method_not_allowed"}.get(exc.status_code, "http_error")
    ctx["log"]["error"] = code
    return JSONResponse({"error": code, "message": str(exc.detail), "request_id": ctx["request_id"]},
                        status_code=exc.status_code, headers=getattr(exc, "headers", None))


XModelVersion = Annotated[str | None, Header(description="pin a model version for testing (admin role only)")]
XRequestId = Annotated[str | None, Header(description="optional client request id (1-64 chars of A-Z a-z 0-9 . _ : -); "
                                                      "it drives the deterministic 90/10 champion/challenger split")]
NOTE = "Decision support only: an advisor reviews the case before any outreach (human in the loop)."


@app.get("/healthz", tags=["health"], summary="Liveness and readiness (no auth)")
async def healthz():
    cur = STATE.current
    return {"status": "ok", "api_version": API_VERSION, "model_name": RT["registry"]["model_name"],
            "models_loaded": sorted(RT["models"]), "champion": cur.champion, "challenger": cur.challenger,
            "interim_champion": STATE.interim, "uptime_s": round(time.time() - RT["started"], 1)}


@app.get("/v1/models", tags=["models"], summary="Registered versions, registry aliases and serving aliases",
         responses={401: ERRORS[401], 403: ERRORS[403]})
async def list_models(who: Annotated[Principal, Depends(require("GET /v1/models"))]):
    reg = RT["registry"]
    with STATE.lock:
        serving = STATE.snapshot()
    alias_of = {serving["champion"]: "champion"}
    if serving["challenger"]:
        alias_of[serving["challenger"]] = "challenger"
    return {"model_name": reg["model_name"],
            "registry": {"file": "artifacts/earlyalert/registry.json", "created": reg.get("created"),
                         "aliases": reg.get("aliases"), "promotion_policy": reg.get("promotion_policy"),
                         "note": "read-only for this API"},
            "serving": {**serving, "risk_band_rule": "per version: high = top 20 %, medium = next 20 % of "
                                                      "validation-term scores (S1 rule)",
                        "band_check_vs_registry": RT["band_check"],
                        "math_threads": {k: os.environ.get(k) for k in MATH_THREAD_VARS}},
            "versions": [{**RT["info"][v], "serving_alias": alias_of.get(v)} for v in sorted(RT["info"])]}


@app.post("/v1/earlyalert/predict", tags=["predictions"], response_model=PredictResponse,
          summary="Risk prediction for one student", responses=ERRORS)
def predict(request: Request, body: StudentFeatures,
            who: Annotated[Principal, Depends(require("POST /v1/earlyalert/predict"))],
            x_model_version: XModelVersion = None, x_request_id: XRequestId = None):
    ctx = _ctx(request)
    version, alias, bucket = _route(ctx["request_id"], x_model_version, who, split=True)
    p0, p_alt = _score(version, [body])
    p = float(p0[0])
    band = _band(version, p)
    factors = _factors(body, p, p_alt[0])
    latency = (time.perf_counter() - ctx["t0"]) * 1000
    ctx["log"].update({"model_version": version, "model_alias": alias, "bucket": bucket,
                       "student_key_hmac": pseudonym(body.student_key), "risk_band": band,
                       "risk_probability": round(p, 3), "latency_ms": round(latency, 3)})
    return {"request_id": ctx["request_id"], "model_name": RT["registry"]["model_name"], "model_version": version,
            "model_alias": alias, "risk_probability": round(p, 4), "risk_band": band, "top_factors": factors,
            "latency_ms": round(latency, 3), "note": NOTE}


@app.post("/v1/earlyalert/predict:batch", tags=["predictions"], response_model=BatchResponse,
          summary=f"Risk predictions for up to {MAX_BATCH} students (always the champion unless pinned)",
          responses=ERRORS)
def predict_batch(request: Request, body: BatchRequest,
                  who: Annotated[Principal, Depends(require("POST /v1/earlyalert/predict:batch"))],
                  x_model_version: XModelVersion = None, x_request_id: XRequestId = None):
    ctx = _ctx(request)
    version, alias, _ = _route(ctx["request_id"], x_model_version, who, split=False)
    p0, p_alt = _score(version, body.rows)
    counts = {"high": 0, "medium": 0, "low": 0}
    results = []
    for i, row in enumerate(body.rows):
        p = float(p0[i])
        band = _band(version, p)
        counts[band] += 1
        results.append({"student_key": row.student_key, "risk_probability": round(p, 4), "risk_band": band,
                        "top_factors": _factors(row, p, p_alt[i])})
    latency = (time.perf_counter() - ctx["t0"]) * 1000
    ctx["log"].update({"model_version": version, "model_alias": alias, "n_rows": len(results),
                       "band_counts": counts, "latency_ms": round(latency, 3)})
    return {"request_id": ctx["request_id"], "model_name": RT["registry"]["model_name"], "model_version": version,
            "model_alias": alias, "n_rows": len(results), "band_counts": counts, "results": results,
            "latency_ms": round(latency, 3), "note": NOTE}


def _alias_change(request: Request, who: Principal, action: str, new: Aliases, t0: float) -> dict:
    """Caller holds STATE.lock. Applies the new aliases, records history, persists, logs."""
    old = STATE.current
    STATE.current = new
    event = {"ts": _now(), "action": action, "champion": new.champion, "challenger": new.challenger,
             "previous_champion": old.champion, "by": who.name, "request_id": _ctx(request)["request_id"]}
    STATE.history.append(event)
    STATE.persist()
    applied_ms = (time.perf_counter() - t0) * 1000
    LOG.write({"ts": _now(), "level": "INFO", "event": "alias_change", "action": action,
               "champion_from": old.champion, "champion_to": new.champion, "challenger_from": old.challenger,
               "challenger_to": new.challenger, "by": who.name, "request_id": event["request_id"]})
    _ctx(request)["log"].update({"action": action, "champion_from": old.champion, "champion_to": new.champion})
    return {"request_id": event["request_id"], "action": action,
            "champion": {"from": old.champion, "to": new.champion},
            "challenger": {"from": old.challenger, "to": new.challenger},
            "rollback_target": STATE.stack[-2] if len(STATE.stack) > 1 else None,
            "applied_in_ms": round(applied_ms, 3),
            "effective": "next request (no restart, no redeploy: every registered version stays loaded)",
            "history": list(STATE.history)}


@app.post("/admin/promote", tags=["admin"], summary="Point the serving champion alias at another version",
          responses={**ERRORS, 409: {"model": ErrorBody, "description": "nothing to promote"}})
async def promote(request: Request, who: Annotated[Principal, Depends(require("POST /admin/promote"))],
                  body: PromoteRequest | None = None):
    t0 = time.perf_counter()
    with STATE.lock:
        cur = STATE.current
        target = (body.version if body and body.version else None) or cur.challenger
        if target is None:
            raise ApiError(409, "conflict", "No serving challenger to promote; pass {\"version\": \"...\"}.")
        if target not in RT["models"]:
            raise ApiError(422, "validation_error", f"version must be one of {sorted(RT['models'])}.",
                           errors=[{"field": "version", "problem": "unknown model version", "type": "unknown_version",
                                    "allowed": ", ".join(sorted(RT["models"]))}])
        if target == cur.champion:
            raise ApiError(409, "conflict", f"{target} is already the serving champion.")
        STATE.stack.append(target)
        # the promoted version takes 100 % of traffic; the old champion stays loaded as the rollback target
        return _alias_change(request, who, "promote", Aliases(target, None), t0)


@app.post("/admin/rollback", tags=["admin"], summary="Move the serving champion alias back to the previous version",
          responses={**ERRORS, 409: {"model": ErrorBody, "description": "no previous version to roll back to"}})
async def rollback(request: Request, who: Annotated[Principal, Depends(require("POST /admin/rollback"))]):
    t0 = time.perf_counter()
    with STATE.lock:
        if len(STATE.stack) < 2:
            raise ApiError(409, "no_previous_version", "Nothing to roll back to: the serving champion alias has no "
                                                       "previous version in this serving session.")
        STATE.stack.pop()
        # rollback restores the previous champion and sends it 100 % of traffic (the challenger slot is cleared)
        return _alias_change(request, who, "rollback", Aliases(STATE.stack[-1], None), t0)
