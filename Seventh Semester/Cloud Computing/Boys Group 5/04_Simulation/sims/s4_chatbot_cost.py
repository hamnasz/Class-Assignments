#!/usr/bin/env python3
"""S4 - TUF Assist serving: traffic, autoscaling policies, latency/SLO and monthly cost,
plus the complete monthly cost worksheet and the optimisation waterfall for the whole platform.

Engineering question
    Which serving policy keeps the TUF Assist chatbot within its latency SLO (p95 time-to-first-token <= 1.5 s)
    at the lowest monthly cost, at what question volume would self-hosting on L4 GPUs become cheaper than a managed
    LLM API, and what does the whole Cloud-for-AI platform cost per month once every cost measure is applied
    (target < USD 2,500 / month)?

How the simulation works (synthetic data only; every number is listed in setup of the result JSON)
 1. Traffic: 30 days x 1,440 minutes, non-homogeneous Poisson arrivals built from config/assumptions.json
    chatbot_traffic (12,000 students x 0.6 questions per weekday, weekends 0.55x, exam week days 22-28 2.5x,
    results day 29 4x) with two daily peaks and a night trough. Each question carries prompt and output tokens
    (lognormal, means from the file) and a uniform draw that decides a semantic-cache hit (S8 hit rate).
    One master realisation at 12x volume is thinned to every volume, so every policy, volume and waterfall step
    sees the same questions (common random numbers).
 2. Serving model: each L4 replica serves up to 38 requests/min within the SLO (llm_serving). Above that a fluid
    FIFO backlog forms (minute-level arrivals; bursts inside a minute are absorbed by the ~16 concurrent streams).
    TTFT at the campus gateway = LAN + WAN round trip + server TTFT + queueing delay. Server TTFT is lognormal with
    a median that rises with replica utilisation: 0.45 s at 50 % load (ttft_s_warm) and a p95 of exactly 1.5 s at
    the rated 38 req/min (that is how the capacity is defined). Cold starts take 150 s and are billed.
    P1 always-on 3 replicas | P2 autoscale min 1 / max 6, target 60 % (desired = ceil(arrivals per minute /
    (0.6 x 38))), new replicas ready after the cold start, scale-down to the largest desired value of the last 10 min |
    P3 = P2 + scale-to-zero 01:00-07:00 with the campus edge fallback model at night (first request after 07:00
    triggers a cold start) | P4 managed LLM API (per-token prices, illustrative TTFT).
 3. Crossover 0.2x-5x volume (+ probe to 12x) for P1 (always-on, sized for the peak), P3 (max raised as needed)
    and P4 (with and without the cache); break-even where P3 = P4, both behind the same cache.
 4. EarlyAlert serving month, full platform worksheet, one training cycle (S5 hours x assumptions.json prices)
    and the optimisation waterfall (each step = worksheet recomputed with one more measure switched on).

Run:  cd 04_Simulation && python3 sims/s4_chatbot_cost.py
"""
from __future__ import annotations

import sys
import pathlib

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))
from common import (CONFIG, FIGURES, PALETTE, RESULTS, TABLES, file_sha256, load_assumptions,  # noqa: E402
                    machine_info, rng, save_result, savefig, style)

import json  # noqa: E402
import math  # noqa: E402
import time  # noqa: E402
from collections import deque  # noqa: E402

import numpy as np  # noqa: E402
import pandas as pd  # noqa: E402

KEY = "s4_chatbot_cost"
T0 = time.perf_counter()
ASM = load_assumptions()
Z95 = 1.6448536269514722  # standard-normal 95th percentile


# ------------------------------------------------------------------------------------------------------------
# 0. Inputs from config/assumptions.json (read at run time; prices are never hard-coded)
# ------------------------------------------------------------------------------------------------------------
def node(*path):
    d = ASM
    for p in path:
        d = d[p]
    return d


def val(*path):
    return node(*path)["value"]


def used(*path):
    """Compact copy of one assumptions.json entry (value, unit, status, source/note) for setup."""
    n = node(*path)
    out = {"value": n["value"], "status": n.get("status")}
    for k in ("unit", "source", "note"):
        if k in n:
            out[k] = n[k]
    return out


STUDENTS = val("scenario", "students")
BUDGET = float(val("scenario", "monthly_budget_target"))
Q_PER_STUDENT = val("chatbot_traffic", "questions_per_student_per_weekday")
WEEKEND_F = val("chatbot_traffic", "weekend_factor")
EXAM_F = val("chatbot_traffic", "exam_week_factor")
RESULTS_F = val("chatbot_traffic", "results_day_factor")
PROMPT_MEAN = float(val("chatbot_traffic", "prompt_tokens_mean"))
OUTPUT_MEAN = float(val("chatbot_traffic", "output_tokens_mean"))
CAP_RPM = float(val("llm_serving", "l4_replica_capacity_rpm"))
TOK_S_STREAM = float(val("llm_serving", "l4_tokens_per_s_per_stream"))
TTFT_WARM = float(val("llm_serving", "ttft_s_warm"))
COLD_S = float(val("llm_serving", "cold_start_s"))
EDGE_TOK_S = float(val("llm_serving", "edge_fallback_tokens_per_s"))
RTT_WAN = val("network", "rtt_campus_to_cloud_ms")
RTT_LAN = val("network", "rtt_lan_edge_ms")

P_L4 = float(val("prices", "gpu_hour", "l4"))
P_CPU = float(val("prices", "cpu_serving_hour"))
P_EDGE = float(val("prices", "edge_server_monthly_amortised"))
P_IN = float(val("prices", "llm_api_per_1m_input"))
P_OUT = float(val("prices", "llm_api_per_1m_output"))
P_STD = float(val("prices", "storage_standard_gb_month"))
P_NL = float(val("prices", "storage_nearline_gb_month"))
P_CL = float(val("prices", "storage_coldline_gb_month"))
P_EGR = float(val("prices", "egress_per_gb"))
P_LOG = float(val("prices", "logging_per_gb"))
SPOT_DISC = float(val("prices", "spot_discount"))
P_L4_SPOT = P_L4 * (1.0 - SPOT_DISC)  # same Spot basis as S5 (on-demand x (1 - spot_discount))

# Month layout = chatbot_traffic.month_layout ("30 days; days 1-21 normal semester, days 22-28 exam week,
# day 29 results day, day 30 normal"); SLO numbers = llm_serving.slo text and the SPEC.
N_DAYS, MPD = 30, 1440
N_MIN = N_DAYS * MPD
EXAM_DAYS = set(range(22, 29))
RESULTS_DAY = 29
SLO_TTFT_S = 1.5        # p95 time-to-first-token <= 1.5 s
SLO_TOK_S = 10.0        # >= 10 output tokens/s per user
CACHED_TARGET_S = 0.3   # SPEC: cached answer <= 0.3 s

# ------------------------------------------------------------------------------------------------------------
# Extra assumptions used only by S4 (all recorded in setup.extra_assumptions with a status label)
# ------------------------------------------------------------------------------------------------------------
DAY1_DOW = 0  # day 1 is a Monday -> weekends = days 6-7, 13-14, 20-21, 27-28; results day 29 = Monday
DOW_NAMES = ["Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun"]
# Diurnal shape: relative question rate at each clock hour (linear in between, then a 61-min circular moving
# average). Follows chatbot_traffic.diurnal_profile_note: peaks 10:00-16:00 and 20:00-23:00, trough 01:00-07:00.
DIURNAL_ANCHORS = {0: 0.38, 1: 0.12, 2: 0.05, 3: 0.04, 4: 0.04, 5: 0.04, 6: 0.05, 7: 0.10, 8: 0.32, 9: 0.65,
                   10: 0.92, 11: 1.00, 12: 0.96, 13: 0.90, 14: 0.97, 15: 1.00, 16: 0.86, 17: 0.64, 18: 0.52,
                   19: 0.60, 20: 0.78, 21: 0.88, 22: 0.86, 23: 0.68}
SMOOTH_MIN = 61
RESULTS_RELEASE_MIN = 14 * 60   # results are published at 14:00
RESULTS_SURGE_SHARE = 0.50      # half of the results-day questions arrive in a surge after publication ...
RESULTS_SURGE_TAU_MIN = 180.0   # ... that decays exponentially with a 3-hour time constant
PROMPT_SIGMA = 0.25             # lognormal sigma of prompt tokens (system prompt + 4 passages + question)
OUTPUT_SIGMA = 0.60             # lognormal sigma of output tokens (answers vary more)
VMAX = 12.0                     # master realisation volume; every volume is an independent thinning of it
PLOT_PROBE_MAX = 8.0            # crossover chart shows probe runs up to 8x (all probes up to 12x are in the table)

SERVER_TTFT_SIGMA = 0.45        # spread of server TTFT (lognormal sigma), illustrative
MODERATE_LOAD = 0.50            # 'moderate load' of ttft_s_warm read as 50 % of the rated capacity
TARGET_UTIL, MIN_REP, MAX_REP, DOWN_WINDOW_MIN = 0.60, 1, 6, 10   # P2 parameters (task-given)
P1_REPLICAS = 3                                                   # P1 (task-given)
NIGHT_WINDOW = (60, 420)        # P3 scale-to-zero 01:00-07:00 (task-given), minutes of the day
GRID_S = 6.0                    # fluid-queue time grid (s)
EDGE_TTFT_MEDIAN, EDGE_TTFT_P95 = 0.5, 1.0    # 1-3B fallback model on the campus edge L4, illustrative
EDGE_STREAMS = 4                # concurrent fallback streams on the shared edge L4, assumption
API_TTFT_MEDIAN, API_TTFT_P95 = 0.6, 1.0      # managed API TTFT incl. network, illustrative (task: p95 ~1.0 s)
CACHE_OVERHEAD_S = 0.030        # gateway + PII redaction + answer packaging for a cached answer at the edge
WARMUP_MARGIN_S = 60.0          # P3 variant: warm-up starts cold_start + 60 s before 07:00 / the results release
RESULTS_PRESCALE_HOLD_MIN = 90  # P3 variant: keep the pre-scaled replicas until 90 min after the release

# EarlyAlert serving month
EA_ALWAYS_ON_REPLICAS = 2               # option (i), task-given
EA_BUSINESS_HOURS = (8, 18)             # Mon-Fri 08:00-18:00, assumption
EA_DEPLOY_LEAD_MIN = 15                 # scheduled deploy before opening (model load + health check), assumption
EA_BATCH_BILLED_MIN = 15                # per weekly batch-prediction job on 1 node (provisioning dominates)
EA_BATCH_DOW = 6                        # Sunday 02:00 (SPEC)
EA_ONLINE_PRED_PER_DAY = 150 * 25       # 150 advisors x 25 profile views per working day, assumption

# Platform worksheet (quantities are assumptions; prices come from assumptions.json unless stated)
VEC_NODES = 1                           # one small always-on CPU node hosts the ~50k-passage vector index
LAKE_TOTAL_GIB = 2e12 / 2 ** 30         # task example "2 TB raw" in the data lake = 1,862.6 GiB
LAKE_NEW_GIB_MONTH = 100.0              # new data per month (new scans, LMS exports, logs, checkpoints)
BQ_GIB = 25.0                           # BigQuery feature tables + chat analytics; priced at the GCS Standard rate
LOG_FREE_GIB = 50.0                     # Cloud Logging free allotment per project per month (not re-checked)
LOG_NAIVE_KIB_PER_Q = 40.0              # DEBUG: full prompt + 4 passages + answer + guardrail trace per question
LOG_NAIVE_STACK_GIB_DAY = 3.0           # vLLM / gateway / GKE at DEBUG level
LOG_NAIVE_OTHER_GIB = 5.0               # EarlyAlert endpoint + batch + pipelines at DEBUG
LOG_OPT_KIB_PER_Q = 1.5                 # INFO: pseudonymised request metadata for every question
LOG_OPT_SAMPLE, LOG_OPT_SAMPLE_KIB = 0.05, 10.0   # 5 % sampled, PII-redacted payloads
LOG_OPT_STACK_GIB_DAY = 0.3
LOG_OPT_OTHER_GIB = 1.0
EGRESS_KIB_PER_CLOUD_ANSWER = 4.0       # streamed answer + citations from the cloud to the campus gateway
EGRESS_SYNC_GIB = 12.0                  # model / container sync to the edge registry mirror per month
EGRESS_OTHER_GIB = 2.0                  # dashboards, admin APIs
MONITORING_USD = 10.0                   # allowance: Managed Prometheus samples, alerting, Model Monitoring jobs

# One training cycle (per term)
LV_RUNS_PER_CYCLE = 6                   # LibraryVision: 4-trial sweep + final fit + 1 spare re-run
EA_RUNS_PER_CYCLE = 3                   # EarlyAlert candidate versions per cycle (like v1-v3 in S1)
PIPE_RUNS_PER_CYCLE = 2                 # one pipeline run per model
PIPE_FEE_USD = 0.03                     # per pipeline run (Vertex AI Pipelines run fee), not re-checked
PIPE_STEPS, PIPE_STEP_MIN = 6, 5        # CPU steps per run: validate, transform, evaluate, fairness, register, check
MONTHS_PER_TERM = 6                     # two terms a year -> one training cycle every 6 months
S5_FALLBACK_LV_GPU_H = 10.0             # task fallback if S5 is missing: 10 L4 GPU-hours per term
S5_FALLBACK_EA_MIN = 3.0                # fallback EarlyAlert CPU job: 3 min billed (startup overhead)

# ------------------------------------------------------------------------------------------------------------
# Derived model constants
# ------------------------------------------------------------------------------------------------------------
SPM = int(round(60 / GRID_S))           # grid steps per minute
N_STEPS = N_MIN * SPM
SRV_SIG = SERVER_TTFT_SIGMA
SRV_M1 = SLO_TTFT_S / math.exp(Z95 * SRV_SIG)            # median server TTFT at rho = 1 (p95 = SLO)
SRV_K = (SRV_M1 - TTFT_WARM) / (1.0 - MODERATE_LOAD)      # rise of the median per unit utilisation
SRV_M0 = TTFT_WARM - SRV_K * MODERATE_LOAD                # median at idle
assert SRV_M0 > 0 and SRV_K > 0
EDGE_SIG = math.log(EDGE_TTFT_P95 / EDGE_TTFT_MEDIAN) / Z95
EDGE_CAP_RPM = EDGE_STREAMS * 60.0 / (EDGE_TTFT_MEDIAN + OUTPUT_MEAN / EDGE_TOK_S)
API_SIG = math.log(API_TTFT_P95 / API_TTFT_MEDIAN) / Z95
WAN_MED, WAN_SIG = RTT_WAN["median"] / 1000, math.log(RTT_WAN["p95"] / RTT_WAN["median"]) / Z95
LAN_MED, LAN_SIG = RTT_LAN["median"] / 1000, math.log(RTT_LAN["p95"] / RTT_LAN["median"]) / Z95


# ------------------------------------------------------------------------------------------------------------
# Small helpers
# ------------------------------------------------------------------------------------------------------------
def r(x, nd=2):
    """Round for the JSON (None for NaN/inf)."""
    if x is None:
        return None
    x = float(x)
    if not math.isfinite(x):
        return None
    return round(x, nd)


def clean(o):
    """Make the payload strict-JSON safe (numpy types, NaN -> None, dict keys -> str)."""
    if isinstance(o, dict):
        return {str(k): clean(v) for k, v in o.items()}
    if isinstance(o, (list, tuple)):
        return [clean(v) for v in o]
    if isinstance(o, np.ndarray):
        return clean(o.tolist())
    if isinstance(o, (bool, np.bool_)):
        return bool(o)
    if isinstance(o, np.integer):
        return int(o)
    if isinstance(o, (float, np.floating)):
        f = float(o)
        return f if math.isfinite(f) else None
    return o


def usd(x, nd=0):
    return f"${x:,.{nd}f}"


def mt(s):
    """Escape dollar signs for matplotlib text (two '$' would switch on mathtext)."""
    return s.replace("$", r"\$")


def read_json(name):
    try:
        return json.loads((RESULTS / f"{name}.json").read_text())
    except Exception:
        return None


def dig(d, *keys):
    for k in keys:
        if isinstance(d, dict) and k in d:
            d = d[k]
        else:
            return None
    return d


STATUS_RANK = {"verified": 3, "illustrative": 2, "modelled": 1, "assumption": 1, "computed": 1}


def weaker(*statuses):
    """Overall status of a worksheet row = the weaker of its quantity and price statuses."""
    return min(statuses, key=lambda s: STATUS_RANK.get(s.split()[0], 0))


# ------------------------------------------------------------------------------------------------------------
# 1. Dependencies: S8 (cache hit rate, outage coverage, lookup time) and S5 (training hours)
# ------------------------------------------------------------------------------------------------------------
S8 = read_json("s8_semantic_cache")
_hr = dig(S8, "results", "recommended_hit_rate")
if isinstance(_hr, (int, float)) and 0.0 <= _hr < 1.0:
    HIT = float(_hr)
    HIT_SRC = f"results/s8_semantic_cache.json -> results.recommended_hit_rate (S8 run {dig(S8, '_meta', 'generated')})"
    HIT_STATUS = "computed on synthetic data (S8)"
else:
    HIT = float(val("chatbot_traffic", "semantic_cache_hit_rate"))
    HIT_SRC = "assumptions.json chatbot_traffic.semantic_cache_hit_rate (S8 result missing)"
    HIT_STATUS = node("chatbot_traffic", "semantic_cache_hit_rate").get("status", "assumption")
_of = dig(S8, "results", "outage_answerable_fraction")
OUTAGE_FRAC = float(_of) if isinstance(_of, (int, float)) and 0.0 <= _of <= 1.0 else None
# At night P3 has no cloud LLM, so the edge cache cannot learn new answers: it is in the same state as during a WAN
# outage (frozen cache + offline FAQ pack). S8's outage-answerable fraction is therefore used as the night coverage.
NIGHT_HIT = OUTAGE_FRAC if OUTAGE_FRAC is not None else HIT
NIGHT_HIT_SRC = ("results/s8_semantic_cache.json -> results.outage_answerable_fraction (frozen cache + FAQ pack)"
                 if OUTAGE_FRAC is not None else "same as daytime hit rate (S8 outage fraction missing)")
_lk = dig(S8, "results", "latency", "recommended_size", "median_ms")
LOOKUP_S = float(_lk) / 1000 if isinstance(_lk, (int, float)) else 0.002
LOOKUP_SRC = ("S8 median cache lookup, measured on a MacBook Air M2 laptop (local)" if isinstance(_lk, (int, float))
              else "assumption 2 ms (S8 missing)")

S5 = read_json("s5_training_hardware")
_lv_spot_h = dig(S5, "results", "libraryvision", "options", "l4", "spot", "mean_hours")
_lv_od_h = dig(S5, "results", "libraryvision", "options", "l4", "on_demand", "hours")
_ea_min = None
for _o in (dig(S5, "results", "earlyalert_training", "options") or []):
    if isinstance(_o, dict) and _o.get("option") == "cpu_n2_standard_2":
        _ea_min = _o.get("billed_min")
if isinstance(_lv_spot_h, (int, float)) and isinstance(_lv_od_h, (int, float)):
    LV_SPOT_H_RUN, LV_OD_H_RUN = float(_lv_spot_h), float(_lv_od_h)
    LV_RUNS = LV_RUNS_PER_CYCLE
    LV_SRC = (f"results/s5_training_hardware.json (run {dig(S5, '_meta', 'generated')}): L4 Spot mean hours per run "
              f"incl. interruptions = {LV_SPOT_H_RUN:.3f} h, on-demand = {LV_OD_H_RUN:.3f} h; prices from assumptions.json")
else:
    LV_RUNS = 1
    LV_SPOT_H_RUN = LV_OD_H_RUN = S5_FALLBACK_LV_GPU_H
    LV_SRC = "task fallback: 10 L4 GPU-hours per term (S5 result missing)"
EA_MIN_RUN = float(_ea_min) if isinstance(_ea_min, (int, float)) else S5_FALLBACK_EA_MIN
EA_SRC = ("results/s5_training_hardware.json -> earlyalert_training option cpu_n2_standard_2 billed minutes"
          if isinstance(_ea_min, (int, float)) else "fallback: 3 billed minutes per CPU job (S5 missing)")


# ------------------------------------------------------------------------------------------------------------
# 2. Traffic model: expected questions per minute for the 30-day month at 1x volume
# ------------------------------------------------------------------------------------------------------------
def diurnal_shape():
    hrs = np.array(sorted(DIURNAL_ANCHORS), float)
    vals = np.array([DIURNAL_ANCHORS[h] for h in sorted(DIURNAL_ANCHORS)], float)
    xs, ys = np.append(hrs, 24.0), np.append(vals, vals[0])
    raw = np.interp((np.arange(MPD) + 0.5) / 60.0, xs, ys)
    pad = SMOOTH_MIN // 2
    ext = np.concatenate([raw[-pad:], raw, raw[:pad]])
    sm = np.convolve(ext, np.ones(SMOOTH_MIN) / SMOOTH_MIN, mode="valid")
    return sm / sm.sum()


def surge_shape():
    m = np.arange(MPD) + 0.5
    s = np.where(m >= RESULTS_RELEASE_MIN, np.exp(-(m - RESULTS_RELEASE_MIN) / RESULTS_SURGE_TAU_MIN), 0.0)
    return s / s.sum()


SHAPE, SURGE = diurnal_shape(), surge_shape()
DAYS = []
LAM = np.zeros(N_MIN)  # expected questions per minute at 1x
for _d in range(1, N_DAYS + 1):
    _dow = (DAY1_DOW + _d - 1) % 7
    _we = _dow >= 5
    _base = STUDENTS * Q_PER_STUDENT * (WEEKEND_F if _we else 1.0)
    _kind, _f = "normal", 1.0
    if _d in EXAM_DAYS:
        _kind, _f = "exam week", EXAM_F
    if _d == RESULTS_DAY:
        _kind, _f = "results day", RESULTS_F
    _shape = SHAPE if _d != RESULTS_DAY else (1 - RESULTS_SURGE_SHARE) * SHAPE + RESULTS_SURGE_SHARE * SURGE
    LAM[(_d - 1) * MPD:_d * MPD] = _base * _f * _shape
    DAYS.append({"day": _d, "dow": DOW_NAMES[_dow], "kind": _kind, "weekend": _we,
                 "expected_questions": _base * _f})
MONTH_EXPECTED = float(LAM.sum())
PEAK_LAM = float(LAM.max())
PEAK_MIN = int(LAM.argmax())


# ------------------------------------------------------------------------------------------------------------
# 3. Master realisation (VMAX x volume) with per-question attributes; every volume = thinning u < v / VMAX
# ------------------------------------------------------------------------------------------------------------
def build_master():
    counts = rng("s4_arrivals").poisson(VMAX * LAM)
    m = int(counts.sum())
    minute = np.repeat(np.arange(N_MIN, dtype=np.int32), counts)
    t = minute * 60.0 + rng("s4_offsets").uniform(0.0, 60.0, m)
    o = np.argsort(t, kind="stable")
    t, minute = t[o], minute[o]
    mu_p = math.log(PROMPT_MEAN) - PROMPT_SIGMA ** 2 / 2   # parameterised so the MEAN is 1800
    mu_o = math.log(OUTPUT_MEAN) - OUTPUT_SIGMA ** 2 / 2   # ... and 180
    gt = rng("s4_tokens")
    prompt = np.maximum(1, np.rint(np.exp(mu_p + PROMPT_SIGMA * gt.standard_normal(m)))).astype(np.int32)
    output = np.maximum(1, np.rint(np.exp(mu_o + OUTPUT_SIGMA * gt.standard_normal(m)))).astype(np.int32)
    gz = rng("s4_ttft")
    z_srv = gz.standard_normal(m).astype(np.float32)
    z_edge = gz.standard_normal(m).astype(np.float32)
    z_api = gz.standard_normal(m).astype(np.float32)
    gn = rng("s4_network")
    wan = (WAN_MED * np.exp(WAN_SIG * gn.standard_normal(m))).astype(np.float32)
    lan = (LAN_MED * np.exp(LAN_SIG * gn.standard_normal(m))).astype(np.float32)
    return {"t": t, "minute": minute, "u": rng("s4_thinning").uniform(0.0, 1.0, m),
            "c": rng("s4_cache").uniform(0.0, 1.0, m), "prompt": prompt, "output": output,
            "z_srv": z_srv, "z_edge": z_edge, "z_api": z_api, "wan": wan, "lan": lan}


MASTER = build_master()


def subset(v):
    keep = MASTER["u"] < v / VMAX
    return {k: a[keep] for k, a in MASTER.items() if k != "u"}


# ------------------------------------------------------------------------------------------------------------
# 4. Serving model: replica controller (per minute) + fluid FIFO queue (6-s grid) + TTFT
# ------------------------------------------------------------------------------------------------------------
def run_pool(A, first_off, cfg):
    """Minute-by-minute replica controller for one self-hosted policy.
    A: cloud-bound questions per minute; first_off: offset (s) of the first one in each minute (inf if none)."""
    cap, cold, target = cfg.get("cap_rpm", CAP_RPM), cfg.get("cold_s", COLD_S), cfg.get("target", TARGET_UTIL)
    rmin, rmax, lazy, night = cfg["min"], cfg["max"], cfg.get("lazy", False), cfg.get("night")
    if rmin == rmax and night is None:  # fixed always-on pool (P1): no controller needed
        iv = np.array([[0.0, 0.0, 60.0 * N_MIN]] * rmin)
        return {"iv": iv, "n_prov": np.full(N_MIN, rmin, np.int16), "starts": 0, "lazy_starts": 0,
                "sched_starts": 0, "cap": cap}
    warm = sorted(cfg.get("warmups", []))  # (t_on_s, t_off_s, n_min)
    sched_floor = np.zeros(N_MIN, np.int16)  # scheduled minimum at the END of each minute
    for t_on, t_off, nmin in warm:
        a0 = max(0, int(math.ceil(t_on / 60.0)) - 1)
        a1 = min(N_MIN, int(math.ceil(t_off / 60.0)) - 1)
        if a1 > a0:
            sched_floor[a0:a1] = np.maximum(sched_floor[a0:a1], nmin)
    per_rep = target * cap
    reps = [[0.0, 0.0] for _ in range(cfg["init"])]  # [provisioned_at_s, ready_at_s]
    done = []
    hist = deque(maxlen=DOWN_WINDOW_MIN)
    B = 0.0
    n_prov = np.zeros(N_MIN, np.int16)
    starts = lazy_starts = sched_starts = 0
    wi = 0
    pending_release = False
    for t in range(N_MIN):
        s0 = 60.0 * t
        s1 = s0 + 60.0
        while wi < len(warm) and warm[wi][0] < s1:  # scheduled warm-ups that start inside this minute
            t_on, _, nmin = warm[wi]
            while len(reps) < nmin:
                reps.append([t_on, t_on + cold])
                starts += 1
                sched_starts += 1
            wi += 1
        a = A[t]
        mod = t % MPD
        in_night = night is not None and night[0] <= mod < night[1]
        if lazy and not in_night and not reps and a > 0:  # first question after the night -> cold start
            p = s0 + first_off[t]
            reps.append([p, p + cold])
            starts += 1
            lazy_starts += 1
        ready_s = 0.0
        for rp in reps:
            rd = rp[1]
            if rd < s1:
                ready_s += s1 - (rd if rd > s0 else s0)
        n_prov[t] = len(reps)
        B += a - cap * ready_s / 60.0
        if B < 0.0:
            B = 0.0
        # ---- controller decision at the end of the minute ----
        nxt = (t + 1) % MPD
        if night is not None:
            if nxt == night[0]:
                pending_release = True
            if pending_release and B <= 1e-9:
                for rp in reps:
                    done.append((rp[0], rp[1], s1))
                reps = []
                pending_release = False
                hist.clear()
            if night[0] <= nxt < night[1]:
                continue  # scale-to-zero window: questions go to the edge, no autoscaling
        # HPA-style utilisation rule: desired = ceil(arrival rate / (target x capacity per replica)). The backlog is
        # not added (that double-counts work during cold-start lags and overshoots); the 40 % headroom drains it.
        desired = math.ceil(a / per_rep - 1e-9) if a > 0 else 0
        floor = rmin if (reps or not lazy) else 0
        if sched_floor[t] > floor:
            floor = int(sched_floor[t])
        desired = min(max(desired, floor), rmax)
        hist.append(desired)
        n = len(reps)
        if desired > n:
            for _ in range(desired - n):
                reps.append([s1, s1 + cold])
                starts += 1
        else:
            keep_n = max(max(hist), floor)
            if keep_n < n:
                reps.sort(key=lambda q: q[1])  # newest / not-yet-ready replicas are removed first
                for rp in reps[keep_n:]:
                    done.append((rp[0], rp[1], s1))
                reps = reps[:keep_n]
    for rp in reps:
        done.append((rp[0], rp[1], 60.0 * N_MIN))
    iv = np.array(done) if done else np.zeros((0, 3))
    return {"iv": iv, "n_prov": n_prov, "starts": starts, "lazy_starts": lazy_starts,
            "sched_starts": sched_starts, "cap": cap}


def capacity_grid(iv, cap):
    """Ready capacity (questions per grid step) from replica intervals (provisioned, ready, end)."""
    diff = np.zeros(N_STEPS + 1)
    if len(iv):
        rs = np.clip(np.ceil(iv[:, 1] / GRID_S - 1e-9).astype(np.int64), 0, N_STEPS)
        re = np.clip(np.floor(iv[:, 2] / GRID_S + 1e-9).astype(np.int64), 0, N_STEPS)
        ok = re > rs
        np.add.at(diff, rs[ok], 1.0)
        np.add.at(diff, re[ok], -1.0)
    return np.cumsum(diff)[:N_STEPS] * cap / 60.0 * GRID_S


def fluid_fifo(A_min, cap_steps, t_req):
    """Fluid FIFO queue. Arrivals of each minute are spread evenly over the minute (bursts inside a minute are
    absorbed by the concurrent streams); capacity per grid step may change (replicas ready / removed).
    Returns (queueing delay per question in s, backlog at the end of each grid step)."""
    a = np.repeat(np.asarray(A_min, float) / SPM, SPM)
    S = np.cumsum(a - cap_steps)
    W = S - np.minimum(np.minimum.accumulate(S), 0.0)  # Lindley recursion, vectorised
    d = np.zeros(t_req.size)
    if t_req.size == 0:
        return d, W
    W0 = np.concatenate(([0.0], W[:-1]))
    j = np.minimum((t_req // GRID_S).astype(np.int64), N_STEPS - 1)
    frac = (t_req - j * GRID_S) / GRID_S
    Q = np.maximum(0.0, W0[j] + (a[j] - cap_steps[j]) * frac)  # work ahead of the question when it arrives
    need = Q > 1e-9
    if need.any():
        CK = np.concatenate(([0.0], np.cumsum(cap_steps)))
        jj = j[need]
        target = CK[jj] + cap_steps[jj] * frac[need] + Q[need]  # served-count at which the question is admitted
        k = np.clip(np.searchsorted(CK, target, side="left") - 1, 0, N_STEPS - 1)
        ck = cap_steps[k]
        t_adm = np.where(ck > 0, k * GRID_S + (target - CK[k]) / np.where(ck > 0, ck, 1.0) * GRID_S,
                         N_STEPS * GRID_S)
        d[need] = np.maximum(0.0, t_adm - t_req[need])
    return d, W


def minute_rho(A_min, cap_steps, W):
    capm = cap_steps.reshape(N_MIN, SPM).sum(1)
    w_start = np.concatenate(([0.0], W[SPM - 1::SPM][:-1]))
    dem = np.asarray(A_min, float) + w_start
    return np.where(capm > 0, np.minimum(1.0, dem / np.where(capm > 0, capm, 1.0)), 1.0)


def hourly_p95(t, x, min_n=20):
    """Nearest-rank p95 per clock hour (hours with >= min_n questions). t must be sorted."""
    if x.size == 0:
        return np.zeros(0, int), np.zeros(0)
    edges = np.searchsorted(t, np.arange(0, N_DAYS * 24 + 1) * 3600.0)
    hrs, vals = [], []
    for h in range(N_DAYS * 24):
        a, b = edges[h], edges[h + 1]
        if b - a >= min_n:
            seg = np.sort(x[a:b])
            vals.append(seg[int(math.ceil(0.95 * (b - a))) - 1])
            hrs.append(h)
    return np.array(hrs, int), np.array(vals)


def slo_block(t, ttft, mask, hourly=True):
    x = ttft[mask]
    if x.size == 0:
        return None
    out = {"n": int(x.size), "share_within_slo": float(np.mean(x <= SLO_TTFT_S)),
           "p50_s": float(np.percentile(x, 50)), "p95_s": float(np.percentile(x, 95)),
           "p99_s": float(np.percentile(x, 99)), "max_s": float(x.max()), "n_over_10s": int((x > 10.0).sum())}
    if hourly:
        hrs, p95 = hourly_p95(t[mask], x)
        out.update({"hours_evaluated": int(hrs.size),
                    "worst_hour_p95_s": float(p95.max()) if p95.size else None,
                    "worst_hour": (f"day {hrs[p95.argmax()] // 24 + 1} {hrs[p95.argmax()] % 24:02d}:00"
                                   if p95.size else None),
                    "hours_p95_over_slo": int((p95 > SLO_TTFT_S).sum())})
    return out


def eval_selfhosted(S, cfg, detailed=True):
    t, mi = S["t"], S["minute"]
    n = t.size
    cache = cfg["cache"]
    night = cfg.get("night")
    night_q = np.zeros(n, bool)
    if night is not None:
        mod = mi % MPD
        night_q = (mod >= night[0]) & (mod < night[1])
    if cache:
        hit = S["c"] < np.where(night_q, NIGHT_HIT, cfg.get("hit", HIT))
    else:
        hit = np.zeros(n, bool)
    edge = ~hit & night_q          # P3 at night: campus edge fallback model
    cloud = ~hit & ~night_q        # cloud L4 pool
    A = np.bincount(mi[cloud], minlength=N_MIN).astype(float)
    first = np.full(N_MIN, np.inf)
    if cloud.any():
        uq, ix = np.unique(mi[cloud], return_index=True)
        first[uq] = t[cloud][ix] - uq * 60.0
    pool = run_pool(A, first, cfg)
    cap_steps = capacity_grid(pool["iv"], pool["cap"])
    d_cloud, W = fluid_fifo(A, cap_steps, t[cloud])
    rho = minute_rho(A, cap_steps, W)
    lookup = LOOKUP_S if cache else 0.0
    ttft = np.empty(n)
    lan = S["lan"].astype(float)
    ttft[hit] = lan[hit] + LOOKUP_S + CACHE_OVERHEAD_S
    srv = (SRV_M0 + SRV_K * rho[mi[cloud]]) * np.exp(SRV_SIG * S["z_srv"][cloud].astype(float))
    ttft[cloud] = lan[cloud] + S["wan"][cloud] + lookup + srv + d_cloud
    if edge.any():
        Ae = np.bincount(mi[edge], minlength=N_MIN).astype(float)
        d_edge, _ = fluid_fifo(Ae, np.full(N_STEPS, EDGE_CAP_RPM / SPM), t[edge])
        ttft[edge] = (lan[edge] + lookup + EDGE_TTFT_MEDIAN * np.exp(EDGE_SIG * S["z_edge"][edge].astype(float))
                      + d_edge)
    iv = pool["iv"]
    gpu_h = float(np.sum(iv[:, 2] - iv[:, 0]) / 3600.0) if len(iv) else 0.0
    res = {
        "n_questions": int(n), "gpu_hours": gpu_h, "gpu_cost_usd": gpu_h * P_L4, "token_cost_usd": 0.0,
        "serving_cost_usd": gpu_h * P_L4, "cold_starts": int(pool["starts"]),
        "cold_starts_first_morning_question": int(pool["lazy_starts"]),
        "cold_starts_scheduled_warmup": int(pool["sched_starts"]),
        "peak_replicas": int(pool["n_prov"].max()),
        "replica_hours_by_count": {int(k): float(c / 60.0) for k, c in
                                   zip(*np.unique(pool["n_prov"], return_counts=True))},
        "share_cache": float(hit.mean()), "share_edge_fallback": float(edge.mean()),
        "share_cloud_gpu": float(cloud.mean()), "cloud_answers": int(cloud.sum()),
        "all": slo_block(t, ttft, np.ones(n, bool), hourly=detailed),
        "generated": slo_block(t, ttft, ~hit, hourly=detailed),
        "gpu": slo_block(t, ttft, cloud, hourly=True),
        "edge_fallback": slo_block(t, ttft, edge, hourly=False),
        "cache_hits": slo_block(t, ttft, hit, hourly=False),
        "mean_utilisation_when_up": float(np.sum(A) / max(1e-9, cap_steps.sum())),
    }
    if detailed:
        res["_series"] = {"cloud_pm": A, "edge_pm": np.bincount(mi[hit | edge], minlength=N_MIN).astype(float),
                          "n_prov": pool["n_prov"]}
    return res


def eval_api(S, cache):
    n = S["t"].size
    hit = (S["c"] < HIT) if cache else np.zeros(n, bool)
    miss = ~hit
    tin = int(S["prompt"][miss].sum(dtype=np.int64))
    tout = int(S["output"][miss].sum(dtype=np.int64))
    cost = tin / 1e6 * P_IN + tout / 1e6 * P_OUT
    lan = S["lan"].astype(float)
    ttft = np.where(hit, lan + LOOKUP_S + CACHE_OVERHEAD_S,
                    lan + (LOOKUP_S if cache else 0.0) + API_TTFT_MEDIAN * np.exp(API_SIG * S["z_api"].astype(float)))
    return {"n_questions": int(n), "gpu_hours": 0.0, "gpu_cost_usd": 0.0, "token_cost_usd": cost,
            "serving_cost_usd": cost, "input_tokens": tin, "output_tokens": tout, "api_calls": int(miss.sum()),
            "cold_starts": 0, "peak_replicas": 0, "share_cache": float(hit.mean()), "share_edge_fallback": 0.0,
            "share_cloud_gpu": 0.0, "cloud_answers": int(miss.sum()),
            "all": slo_block(S["t"], ttft, np.ones(n, bool), hourly=False),
            "generated": slo_block(S["t"], ttft, miss, hourly=False), "gpu": None, "edge_fallback": None}


# Policy definitions
P1_CFG = {"init": P1_REPLICAS, "min": P1_REPLICAS, "max": P1_REPLICAS, "cache": False}
P2_CFG = {"init": 1, "min": MIN_REP, "max": MAX_REP, "cache": True}
P3_CFG = {"init": 1, "min": MIN_REP, "max": MAX_REP, "cache": True, "night": NIGHT_WINDOW, "lazy": True}


def warmup_schedule(n_results):
    """P3 variant: replica ready before 07:00 every day and n_results replicas before the results release."""
    lead = COLD_S + WARMUP_MARGIN_S
    w = []
    for d in range(N_DAYS):
        t07 = d * 86400 + NIGHT_WINDOW[1] * 60.0
        w.append((t07 - lead, t07 + 60.0, 1))
    tr = (RESULTS_DAY - 1) * 86400 + RESULTS_RELEASE_MIN * 60.0
    w.append((tr - lead, tr + RESULTS_PRESCALE_HOLD_MIN * 60.0, n_results))
    return w


# ------------------------------------------------------------------------------------------------------------
# 5. Platform worksheet, EarlyAlert serving and training cycle (deterministic arithmetic)
# ------------------------------------------------------------------------------------------------------------
def earlyalert_options():
    weekdays = [d for d in DAYS if d["dow"] not in ("Sat", "Sun")]
    sundays = [d for d in DAYS if d["dow"] == DOW_NAMES[EA_BATCH_DOW]]
    h_i = EA_ALWAYS_ON_REPLICAS * N_DAYS * 24.0
    day_h = EA_BUSINESS_HOURS[1] - EA_BUSINESS_HOURS[0] + EA_DEPLOY_LEAD_MIN / 60.0
    h_online = len(weekdays) * day_h
    h_batch = len(sundays) * EA_BATCH_BILLED_MIN / 60.0
    return {
        "always_on": {"label": "(i) always-on CPU endpoint, 2 replicas 24/7", "node_hours": h_i,
                      "cost_usd": h_i * P_CPU},
        "batch": {"label": "(ii) weekly batch prediction + 1 replica in business hours", "node_hours": h_online + h_batch,
                  "online_node_hours": h_online, "batch_node_hours": h_batch, "batch_runs": len(sundays),
                  "business_days": len(weekdays), "cost_usd": (h_online + h_batch) * P_CPU},
        "online_predictions_per_business_day": EA_ONLINE_PRED_PER_DAY,
    }


EA = earlyalert_options()


def training_cycle():
    lv_spot_h = LV_RUNS * LV_SPOT_H_RUN
    lv_od_h = LV_RUNS * LV_OD_H_RUN
    ea_h = EA_RUNS_PER_CYCLE * EA_MIN_RUN / 60.0
    pipe_h = PIPE_RUNS_PER_CYCLE * PIPE_STEPS * PIPE_STEP_MIN / 60.0
    rows = [
        {"item": "LibraryVision fine-tune (1x L4)",
         "basis": (f"{LV_RUNS} runs x {LV_SPOT_H_RUN:.3f} h Spot (S5 mean incl. interruptions, 10-min checkpoints); "
                   f"naive: {LV_RUNS} x {LV_OD_H_RUN:.3f} h on-demand") if LV_RUNS > 1 else LV_SRC,
         "quantity": lv_spot_h, "unit": "GPU-h", "unit_price_usd": P_L4_SPOT,
         "price_unit": f"USD/h L4 Spot = {P_L4:.4f} x (1 - {SPOT_DISC:.2f})",
         "selected_usd": lv_spot_h * P_L4_SPOT, "naive_on_demand_usd": lv_od_h * P_L4,
         "status": (f"modelled (S5) x Spot price {node('prices', 'spot_discount').get('status')} (discount); "
                    f"on-demand price {node('prices', 'gpu_hour', 'l4').get('status')}")},
        {"item": "EarlyAlert retrain (CPU job, 2 vCPU)",
         "basis": f"{EA_RUNS_PER_CYCLE} candidate fits x {EA_MIN_RUN:.2f} billed min (S5: provisioning dominates)",
         "quantity": ea_h, "unit": "node-h", "unit_price_usd": P_CPU, "price_unit": "USD/h cpu_serving_hour",
         "selected_usd": ea_h * P_CPU, "naive_on_demand_usd": ea_h * P_CPU,
         "status": (f"modelled (S5 timing measured on laptop) x "
                    f"{node('prices', 'cpu_serving_hour').get('status')} price")},
        {"item": "Pipeline run fees (Vertex AI Pipelines)",
         "basis": f"{PIPE_RUNS_PER_CYCLE} pipeline runs (one per model)", "quantity": PIPE_RUNS_PER_CYCLE,
         "unit": "runs", "unit_price_usd": PIPE_FEE_USD, "price_unit": "USD per run (illustrative)",
         "selected_usd": PIPE_RUNS_PER_CYCLE * PIPE_FEE_USD, "naive_on_demand_usd": PIPE_RUNS_PER_CYCLE * PIPE_FEE_USD,
         "status": "assumption x illustrative price"},
        {"item": "Pipeline CPU steps (validate, transform, evaluate, fairness, register, check)",
         "basis": f"{PIPE_RUNS_PER_CYCLE} runs x {PIPE_STEPS} steps x {PIPE_STEP_MIN} min on 2 vCPU",
         "quantity": pipe_h, "unit": "node-h", "unit_price_usd": P_CPU, "price_unit": "USD/h cpu_serving_hour",
         "selected_usd": pipe_h * P_CPU, "naive_on_demand_usd": pipe_h * P_CPU,
         "status": f"assumption x {node('prices', 'cpu_serving_hour').get('status')} price"},
    ]
    tot_sel = sum(x["selected_usd"] for x in rows)
    tot_naive = sum(x["naive_on_demand_usd"] for x in rows)
    return {"rows": rows, "cycle_selected_usd": tot_sel, "cycle_naive_usd": tot_naive,
            "per_month_selected_usd": tot_sel / MONTHS_PER_TERM, "per_month_naive_usd": tot_naive / MONTHS_PER_TERM,
            "lv_gpu_hours_spot": lv_spot_h, "lv_gpu_hours_on_demand": lv_od_h}


TRAIN = training_cycle()


def pstat(*path):
    """Status label of a price as written in assumptions.json (the file may be replaced later)."""
    return node("prices", *path).get("status", "assumption")


def storage_rows(mode):
    if mode == "standard":
        return [("Data lake storage - all in Standard (no lifecycle)", "2 TB raw kept in Standard forever",
                 LAKE_TOTAL_GIB, "GiB-month", P_STD, pstat("storage_standard_gb_month"))]
    std = min(LAKE_NEW_GIB_MONTH, LAKE_TOTAL_GIB)
    nl = min(2 * LAKE_NEW_GIB_MONTH, LAKE_TOTAL_GIB - std)
    cl = LAKE_TOTAL_GIB - std - nl
    return [("Data lake storage - Standard (age 0-30 days)", f"{LAKE_NEW_GIB_MONTH:.0f} GiB new data per month",
             std, "GiB-month", P_STD, pstat("storage_standard_gb_month")),
            ("Data lake storage - Nearline (age 30-90 days)", "lifecycle rule moves objects after 30 days",
             nl, "GiB-month", P_NL, pstat("storage_nearline_gb_month")),
            ("Data lake storage - Coldline (age > 90 days)", "lifecycle rule moves objects after 90 days",
             cl, "GiB-month", P_CL, pstat("storage_coldline_gb_month"))]


def logging_gib(mode, n_questions):
    if mode == "debug":
        return (n_questions * LOG_NAIVE_KIB_PER_Q / 2 ** 20 + LOG_NAIVE_STACK_GIB_DAY * N_DAYS + LOG_NAIVE_OTHER_GIB)
    return (n_questions * (LOG_OPT_KIB_PER_Q + LOG_OPT_SAMPLE * LOG_OPT_SAMPLE_KIB) / 2 ** 20
            + LOG_OPT_STACK_GIB_DAY * N_DAYS + LOG_OPT_OTHER_GIB)


POLICY_LABEL = {"P1": "P1 always-on 3x L4, no cache", "P2n": "P2 autoscale 1-6, no cache",
                "P2": "P2 autoscale 1-6 + cache", "P3n": "P3 autoscale + night zero, no cache",
                "P3": "P3 autoscale + night zero + cache"}


def worksheet(cfg, POL, n_questions):
    """Monthly platform worksheet for one configuration. Rows: component, assumption, quantity, unit price, USD."""
    pol = POL[cfg["chat"]]
    rows = []

    def add(component, assumption, qty, qty_unit, price, price_unit, qty_status, price_status, monthly=None):
        m = qty * price if monthly is None else monthly
        rows.append({"component": component, "assumption": assumption, "quantity": qty, "quantity_unit": qty_unit,
                     "unit_price_usd": price, "price_unit": price_unit, "monthly_usd": m,
                     "quantity_status": qty_status, "price_status": price_status,
                     "status": weaker(qty_status, price_status)})

    add(f"Chatbot LLM serving - {POLICY_LABEL[cfg['chat']]}",
        "simulated month: replicas x hours incl. cold starts (billed from provisioning)",
        pol["gpu_hours"], "L4 GPU-h", P_L4, "USD/h g2-standard-4 (us-central1 list)", "modelled",
        node("prices", "gpu_hour", "l4")["status"])
    ea = EA[cfg["ea"]]
    add(f"EarlyAlert serving - {ea['label']}",
        ("2 x 24 h x 30 days" if cfg["ea"] == "always_on" else
         f"{EA['batch']['business_days']} business days x {EA_BUSINESS_HOURS[1] - EA_BUSINESS_HOURS[0]} h "
         f"+ {EA_DEPLOY_LEAD_MIN} min deploy lead; {EA['batch']['batch_runs']} weekly batch jobs x "
         f"{EA_BATCH_BILLED_MIN} min"),
        ea["node_hours"], "CPU node-h", P_CPU, "USD/h n2-standard-2 class", "assumption",
        node("prices", "cpu_serving_hour")["status"])
    add("Vector index / search", f"{VEC_NODES} small always-on CPU node (~50k passages, < 1 GB index)",
        VEC_NODES * N_DAYS * 24.0, "CPU node-h", P_CPU, "USD/h n2-standard-2 class", "assumption",
        node("prices", "cpu_serving_hour")["status"])
    for comp, assumption, qty, unit, price, pst in storage_rows(cfg["storage"]):
        add(comp, assumption, qty, unit, price, "USD/GiB-month (us-central1 list)", "assumption", pst)
    add("BigQuery feature + analytics storage", f"{BQ_GIB:.0f} GiB; queries within the free monthly allowance",
        BQ_GIB, "GiB-month", P_STD, "USD/GiB-month (GCS Standard rate used as proxy)", "assumption", "illustrative")
    lg = logging_gib(cfg["logging"], n_questions)
    billable = max(0.0, lg - LOG_FREE_GIB)
    add("Cloud Logging ingestion" + (" - full DEBUG logging" if cfg["logging"] == "debug" else
                                     " - INFO + 5 % sampled redacted payloads"),
        f"{lg:.1f} GiB/month ingested, first {LOG_FREE_GIB:.0f} GiB free -> {billable:.1f} GiB billable",
        billable, "GiB", P_LOG, "USD/GiB after the free allotment", "assumption",
        node("prices", "logging_per_gb")["status"])
    eg = pol["cloud_answers"] * EGRESS_KIB_PER_CLOUD_ANSWER / 2 ** 20 + EGRESS_SYNC_GIB + EGRESS_OTHER_GIB
    add("Internet egress (cloud -> campus)",
        f"{pol['cloud_answers']:,} cloud answers x {EGRESS_KIB_PER_CLOUD_ANSWER:.0f} KiB + "
        f"{EGRESS_SYNC_GIB:.0f} GiB edge sync + {EGRESS_OTHER_GIB:.0f} GiB other", eg, "GiB", P_EGR,
        "USD/GiB (0-10 TiB tier)", "modelled", node("prices", "egress_per_gb")["status"])
    add("Monitoring (Cloud Monitoring + Model Monitoring)", "allowance: Prometheus samples, alerting, drift jobs",
        1.0, "allowance", MONITORING_USD, "USD/month", "assumption", "illustrative")
    tc = TRAIN
    per_month = tc["per_month_selected_usd"] if cfg["training"] == "spot" else tc["per_month_naive_usd"]
    add("Training (amortised): LibraryVision fine-tune + EarlyAlert retrain + pipelines" +
        (" - L4 Spot + checkpoints" if cfg["training"] == "spot" else " - on-demand"),
        f"one training cycle per term, amortised over {MONTHS_PER_TERM} months (see s4_training_cycle)",
        1.0 / MONTHS_PER_TERM, "cycles/month",
        tc["cycle_selected_usd"] if cfg["training"] == "spot" else tc["cycle_naive_usd"], "USD per cycle",
        "modelled", (weaker(pstat("gpu_hour", "l4"), pstat("spot_discount")) if cfg["training"] == "spot"
                     else pstat("gpu_hour", "l4")), monthly=per_month)
    add("Campus edge server (amortised, on-prem)", "server + 1x L4 over 36 months incl. power (not cloud spend)",
        1.0, "server-month", P_EDGE, "USD/month", "assumption", node("prices", "edge_server_monthly_amortised")["status"])
    total = sum(x["monthly_usd"] for x in rows)
    edge = rows[-1]["monthly_usd"]
    return {"rows": rows, "total_usd": total, "cloud_only_usd": total - edge, "logging_gib": lg, "egress_gib": eg}


# ------------------------------------------------------------------------------------------------------------
# 6. Main
# ------------------------------------------------------------------------------------------------------------
def main():
    plt = style()
    from matplotlib.ticker import FuncFormatter

    t_sim0 = time.perf_counter()
    base = subset(1.0)
    NQ = int(base["t"].size)

    # ---------------- policies at today's volume ----------------
    POL = {}
    POL["P1"] = eval_selfhosted(base, P1_CFG)
    POL["P2n"] = eval_selfhosted(base, dict(P2_CFG, cache=False))
    POL["P2"] = eval_selfhosted(base, P2_CFG)
    POL["P3n"] = eval_selfhosted(base, dict(P3_CFG, cache=False))
    POL["P3"] = eval_selfhosted(base, P3_CFG)
    n_pre = int(math.ceil(PEAK_LAM * (1 - HIT) / (TARGET_UTIL * CAP_RPM) - 1e-9))
    POL["P3w"] = eval_selfhosted(base, dict(P3_CFG, warmups=warmup_schedule(n_pre)))
    POL["P4"] = eval_api(base, True)
    POL["P4n"] = eval_api(base, False)
    t_pol = time.perf_counter() - t_sim0

    # ---------------- sensitivity of the selected policy (one at a time) ----------------
    sens = []
    for name, cfg_over, val_txt in [
        ("target utilisation", {"target": 0.5}, "50 %"), ("target utilisation", {"target": 0.8}, "80 %"),
        ("cold start", {"cold_s": 60.0}, "60 s"), ("cold start", {"cold_s": 300.0}, "300 s"),
        ("L4 capacity", {"cap_rpm": CAP_RPM * 0.75}, f"{CAP_RPM * 0.75:.1f} req/min (-25 %)"),
        ("L4 capacity", {"cap_rpm": CAP_RPM * 1.25}, f"{CAP_RPM * 1.25:.1f} req/min (+25 %)"),
        ("cache hit rate", {"hit": 0.15}, "15 %"), ("cache hit rate", {"hit": 0.45}, "45 %"),
    ]:
        res = eval_selfhosted(base, dict(P3_CFG, **cfg_over), detailed=False)
        sens.append({"parameter": name, "value": val_txt, "gpu_hours": res["gpu_hours"],
                     "monthly_gpu_usd": res["gpu_cost_usd"], "gpu_share_within_slo": res["gpu"]["share_within_slo"],
                     "gpu_p95_s": res["gpu"]["p95_s"], "worst_hour_p95_s": res["gpu"]["worst_hour_p95_s"],
                     "hours_p95_over_slo": res["gpu"]["hours_p95_over_slo"], "cold_starts": res["cold_starts"],
                     "peak_replicas": res["peak_replicas"]})
    p3b = POL["P3"]
    sens.insert(0, {"parameter": "base case", "value": "60 %, 150 s, 38 req/min, S8 hit rate",
                    "gpu_hours": p3b["gpu_hours"], "monthly_gpu_usd": p3b["gpu_cost_usd"],
                    "gpu_share_within_slo": p3b["gpu"]["share_within_slo"], "gpu_p95_s": p3b["gpu"]["p95_s"],
                    "worst_hour_p95_s": p3b["gpu"]["worst_hour_p95_s"],
                    "hours_p95_over_slo": p3b["gpu"]["hours_p95_over_slo"], "cold_starts": p3b["cold_starts"],
                    "peak_replicas": p3b["peak_replicas"]})

    # ---------------- crossover 0.2x - 5x (+ probe) ----------------
    t_x0 = time.perf_counter()
    vols = [round(0.2 * i, 1) for i in range(1, 26)]
    probe = [6.0, 8.0, 10.0, 12.0]
    p3_unc = dict(P3_CFG, max=10 ** 6)
    xrows = []
    cache3 = {}

    def p3_at(v):
        if v not in cache3:
            cache3[v] = eval_selfhosted(subset(v), p3_unc, detailed=False)
        return cache3[v]

    def p4_at(v, cache=True):
        return eval_api(subset(v), cache)

    for v in vols + probe:
        S = subset(v)
        n1 = max(1, int(math.ceil(v * PEAK_LAM / CAP_RPM - 1e-9)))
        p1 = eval_selfhosted(S, dict(P1_CFG, init=n1, min=n1, max=n1), detailed=False)
        p3 = p3_at(v)
        p4c, p4n = eval_api(S, True), eval_api(S, False)
        xrows.append({"volume_x": v, "questions_per_month": int(S["t"].size), "in_main_range": v <= 5.0,
                      "p1_replicas": n1, "p1_usd": p1["serving_cost_usd"], "p1_gpu_share_within_slo":
                      p1["gpu"]["share_within_slo"], "p1_gpu_p95_s": p1["gpu"]["p95_s"],
                      "p3_usd": p3["serving_cost_usd"], "p3_gpu_hours": p3["gpu_hours"],
                      "p3_peak_replicas": p3["peak_replicas"], "p3_gpu_share_within_slo": p3["gpu"]["share_within_slo"],
                      "p3_gpu_p95_s": p3["gpu"]["p95_s"], "p4_cache_usd": p4c["serving_cost_usd"],
                      "p4_no_cache_usd": p4n["serving_cost_usd"]})
    X = pd.DataFrame(xrows)

    def break_even(col4, cache4):
        """First volume where P3 becomes cheaper than P4 (both behind the cache unless stated); refined by
        regula falsi with extra P3 simulations. Returns (v*, where) or (None, reason)."""
        xs, d = X["volume_x"].to_numpy(), (X["p3_usd"] - X[col4]).to_numpy()
        if d[0] <= 0:
            return xs[0], "P3 already cheaper at the lowest volume"
        for i in range(len(xs) - 1):
            if d[i] > 0 >= d[i + 1]:
                lo, hi, dlo, dhi = xs[i], xs[i + 1], d[i], d[i + 1]
                for _ in range(3):
                    vm = round(lo + (hi - lo) * dlo / (dlo - dhi), 3)
                    if not (lo < vm < hi):
                        break
                    dm = p3_at(vm)["serving_cost_usd"] - p4_at(vm, cache4)["serving_cost_usd"]
                    if dm > 0:
                        lo, dlo = vm, dm
                    else:
                        hi, dhi = vm, dm
                vstar = lo + (hi - lo) * dlo / (dlo - dhi)
                return float(vstar), ("within 0.2x-5x" if vstar <= 5.0 else "beyond 5x (probe runs)")
        return None, f"no crossing up to {xs[-1]:.0f}x"

    be_cache, be_cache_where = break_even("p4_cache_usd", True)
    be_nocache, be_nocache_where = break_even("p4_no_cache_usd", False)
    xm = X[X["in_main_range"]]
    lin = np.polyfit(xm[xm["volume_x"] >= 3.0]["volume_x"], xm[xm["volume_x"] >= 3.0]["p3_usd"], 1)
    p4_slope = float(np.polyfit(xm["volume_x"], xm["p4_cache_usd"], 1)[0])
    be_trend = float(lin[1] / (p4_slope - lin[0])) if p4_slope > lin[0] else None  # 3x-5x linear-trend estimate
    band = X[(X["volume_x"] >= 5.0) & (X["volume_x"] <= 8.0)]
    gap_band = float((abs(band["p3_usd"] - band["p4_cache_usd"]) / band["p4_cache_usd"]).max())
    t_cross = time.perf_counter() - t_x0

    # ---------------- worksheet + waterfall ----------------
    naive = {"chat": "P1", "ea": "always_on", "storage": "standard", "logging": "debug", "training": "on_demand"}
    steps = [("Autoscaling (1-6 replicas, 60 % target)", {"chat": "P2n"},
              "P1 -> P2 without cache: replicas follow arrivals; 1-replica floor; cold starts billed"),
             ("Night scale-to-zero + edge fallback", {"chat": "P3n"},
              "P2 -> P3 without cache: 0 cloud replicas 01:00-07:00; night questions answered by the edge "
              "fallback model (lower answer quality); egress slightly lower"),
             ("Semantic cache at the edge (S8)", {"chat": "P3"},
              f"P3 without -> with the S8 cache ({HIT:.1%} by day, {NIGHT_HIT:.1%} at night): small GPU saving "
              "because the 1-replica floor dominates; fewer cloud answers -> less egress"),
             ("EarlyAlert weekly batch + business-hours replica", {"ea": "batch"},
              "(i) 2 CPU replicas 24/7 -> (ii) weekly batch prediction + 1 replica Mon-Fri 08:00-18:00"),
             ("Storage lifecycle (Standard -> Nearline -> Coldline)", {"storage": "lifecycle"},
              "2 TB all in Standard -> Standard 0-30 d, Nearline 30-90 d, Coldline > 90 d; retrieval and "
              "early-deletion fees ignored"),
             ("Log sampling + INFO level (90-day retention)", {"logging": "sampled"},
              "DEBUG full payloads -> INFO metadata + 5 % sampled redacted payloads; falls under the free "
              "allotment; retention cost not priced"),
             ("Spot + checkpointing for training", {"training": "spot"},
              "L4 on-demand -> L4 Spot with 10-min checkpoints (S5 hours); training is a tiny share of the bill"),
             ("Budgets & alerts (guard, no direct saving)", {},
              "no direct saving: budget alerts and anomaly alerts catch runaway spend (e.g. a replica that never "
              "scales down)")]
    cfg = dict(naive)
    ws_naive = worksheet(cfg, POL, NQ)
    wf = [{"step": 0, "measure": "Naive baseline", "saving_usd": 0.0, "total_after_usd": ws_naive["total_usd"],
           "cloud_only_after_usd": ws_naive["cloud_only_usd"],
           "note": "always-on 3x L4 + no cache, 2 always-on EarlyAlert replicas, all data in Standard, full DEBUG "
                   "logging, on-demand training"}]
    prev = ws_naive["total_usd"]
    for i, (name, change, note) in enumerate(steps, 1):
        cfg = dict(cfg, **change)
        tot = worksheet(cfg, POL, NQ)
        wf.append({"step": i, "measure": name, "saving_usd": prev - tot["total_usd"],
                   "total_after_usd": tot["total_usd"], "cloud_only_after_usd": tot["cloud_only_usd"], "note": note})
        prev = tot["total_usd"]
    selected_cfg = cfg
    ws_sel = worksheet(selected_cfg, POL, NQ)
    sav = sum(w["saving_usd"] for w in wf[1:])
    assert abs(ws_naive["total_usd"] - sav - ws_sel["total_usd"]) < 1e-6, "waterfall does not reconcile"
    assert abs(wf[-1]["total_after_usd"] - ws_sel["total_usd"]) < 1e-9
    assert abs(ws_sel["rows"][0]["monthly_usd"] - POL["P3"]["gpu_cost_usd"]) < 1e-9, "GPU row != P3 policy cost"
    assert abs(sum(x["monthly_usd"] for x in ws_sel["rows"]) - ws_sel["total_usd"]) < 1e-9

    # ---------------- tables ----------------
    pol_rows = []
    pol_desc = {
        "P1": ("P1 always-on 3x L4 (no cache)", "3 replicas 24/7, sized for the peak"),
        "P2n": ("P2 autoscale (no cache)", "1-6 replicas, 60 % target, 10-min scale-down"),
        "P2": ("P2 autoscale + cache", "1-6 replicas, 60 % target, 10-min scale-down"),
        "P3n": ("P3 autoscale + night zero (no cache)", "as P2, 0 replicas 01:00-07:00, edge fallback at night"),
        "P3": ("P3 autoscale + night zero + cache (selected)", "as P2, 0 replicas 01:00-07:00, edge fallback at night"),
        "P3w": ("P3 + scheduled warm-ups (variant)", f"as P3 + 1 replica ready before 07:00 and {n_pre} before the "
                                                     f"results release"),
        "P4": ("P4 managed LLM API + cache", "per-token prices, no replicas, illustrative TTFT"),
        "P4n": ("P4 managed LLM API (no cache)", "per-token prices, no replicas, illustrative TTFT"),
    }
    for k in ["P1", "P2n", "P2", "P3n", "P3", "P3w", "P4", "P4n"]:
        p = POL[k]
        g = p.get("gpu") or {}
        pol_rows.append({
            "policy_id": k, "policy": pol_desc[k][0], "rule": pol_desc[k][1],
            "cache": k in ("P2", "P3", "P3w", "P4"), "questions": p["n_questions"],
            "gpu_hours_month": r(p["gpu_hours"], 1), "gpu_cost_usd": r(p["gpu_cost_usd"], 2),
            "token_cost_usd": r(p["token_cost_usd"], 2), "serving_cost_usd": r(p["serving_cost_usd"], 2),
            "all_share_within_1p5s": r(p["all"]["share_within_slo"], 5), "all_p95_s": r(p["all"]["p95_s"], 3),
            "generated_share_within_1p5s": r(p["generated"]["share_within_slo"], 5),
            "generated_p95_s": r(p["generated"]["p95_s"], 3),
            "gpu_share_within_1p5s": r(g.get("share_within_slo"), 5), "gpu_p95_s": r(g.get("p95_s"), 3),
            "gpu_worst_hour_p95_s": r(g.get("worst_hour_p95_s"), 2), "gpu_hours_p95_over_slo": g.get("hours_p95_over_slo"),
            "gpu_max_ttft_s": r(g.get("max_s"), 1), "questions_over_10s": (g.get("n_over_10s") if g else 0),
            "cold_starts": p["cold_starts"], "peak_replicas": p["peak_replicas"],
            "share_answered_by_cache": r(p["share_cache"], 4), "share_edge_fallback_model": r(p["share_edge_fallback"], 4),
            "selected": k == "P3"})
    df_pol = pd.DataFrame(pol_rows)
    df_pol.to_csv(TABLES / "s4_policies.csv", index=False)

    ws_rows = [dict(x) for x in ws_sel["rows"]]
    for x in ws_rows:
        x["quantity"] = r(x["quantity"], 3)
        x["unit_price_usd"] = r(x["unit_price_usd"], 4)
        x["monthly_usd"] = r(x["monthly_usd"], 2)
    ws_rows.append({"component": "TOTAL incl. campus edge (amortised)", "monthly_usd": r(ws_sel["total_usd"], 2),
                    "status": "modelled"})
    ws_rows.append({"component": "of which cloud spend (excl. campus edge)", "monthly_usd": r(ws_sel["cloud_only_usd"], 2),
                    "status": "modelled"})
    ws_rows.append({"component": "Budget target (cloud AI spend)", "monthly_usd": BUDGET,
                    "status": node("scenario", "monthly_budget_target")["status"]})
    df_ws = pd.DataFrame(ws_rows, columns=["component", "assumption", "quantity", "quantity_unit", "unit_price_usd",
                                           "price_unit", "monthly_usd", "quantity_status", "price_status", "status"])
    df_ws.to_csv(TABLES / "s4_monthly_worksheet.csv", index=False)

    tc_rows = [dict(x) for x in TRAIN["rows"]]
    tc_rows.append({"item": "TOTAL per training cycle", "selected_usd": TRAIN["cycle_selected_usd"],
                    "naive_on_demand_usd": TRAIN["cycle_naive_usd"], "status": "modelled"})
    tc_rows.append({"item": f"Amortised per month (cycle / {MONTHS_PER_TERM})",
                    "selected_usd": TRAIN["per_month_selected_usd"], "naive_on_demand_usd": TRAIN["per_month_naive_usd"],
                    "status": "modelled"})
    df_tc = pd.DataFrame(tc_rows, columns=["item", "basis", "quantity", "unit", "unit_price_usd", "price_unit",
                                           "selected_usd", "naive_on_demand_usd", "status"])
    for c in ("quantity", "unit_price_usd", "selected_usd", "naive_on_demand_usd"):
        df_tc[c] = df_tc[c].map(lambda z: r(z, 4) if z is not None and not pd.isna(z) else None)
    df_tc.to_csv(TABLES / "s4_training_cycle.csv", index=False)

    df_wf = pd.DataFrame([{**w, "saving_usd": r(w["saving_usd"], 2), "total_after_usd": r(w["total_after_usd"], 2),
                           "cloud_only_after_usd": r(w["cloud_only_after_usd"], 2)} for w in wf])
    df_wf["share_of_total_saving"] = (df_wf["saving_usd"] / max(1e-9, sav)).round(4)
    df_wf = df_wf[["step", "measure", "saving_usd", "share_of_total_saving", "total_after_usd",
                   "cloud_only_after_usd", "note"]]
    df_wf.to_csv(TABLES / "s4_waterfall.csv", index=False)

    df_x = X.copy()
    for c in df_x.columns:
        if df_x[c].dtype.kind == "f" and c != "volume_x":
            df_x[c] = df_x[c].round(4 if "share" in c else 2)
    df_x.to_csv(TABLES / "s4_crossover.csv", index=False)
    df_sens = pd.DataFrame(sens)
    df_sens.to_csv(TABLES / "s4_sensitivity.csv", index=False)

    # ---------------- figures ----------------
    foot_kw = dict(ha="left", fontsize=7.6, color=PALETTE["slate"])

    # (1) week timeline: days 23-29 (exam week Tue-Sun + results day Mon)
    d0, d1 = 23, 29
    m0, m1 = (d0 - 1) * MPD, d1 * MPD
    s1, s3 = POL["P1"]["_series"], POL["P3"]["_series"]
    total_pm = s3["cloud_pm"] + s3["edge_pm"]
    k10 = 10
    xh = (np.arange((m1 - m0) // k10) * k10 + k10 / 2) / 60.0
    cloud10 = s3["cloud_pm"][m0:m1].reshape(-1, k10).mean(1)
    edge10 = s3["edge_pm"][m0:m1].reshape(-1, k10).mean(1)
    p3r10 = s3["n_prov"][m0:m1].reshape(-1, k10).max(1)
    p1r10 = s1["n_prov"][m0:m1].reshape(-1, k10).max(1)
    fig, (ax1, ax2) = plt.subplots(2, 1, figsize=(7.5, 4.3), sharex=True,
                                   gridspec_kw={"height_ratios": [1.3, 1.0], "hspace": 0.12})
    ax1.stackplot(xh, cloud10, edge10, colors=[PALETTE["cloud"], PALETTE["edge"]], alpha=0.85, lw=0,
                  labels=["sent to cloud L4 pool", "answered at campus edge (cache; fallback model 01-07)"])
    ax1.set_ylabel("Questions / min")
    ax1.legend(loc="upper left", fontsize=7.6, ncol=1, handlelength=1.2)
    ymax1 = float((cloud10 + edge10).max())
    ax1.set_ylim(0, ymax1 * 1.32)
    ipk = int(np.argmax(cloud10 + edge10))
    ax1.annotate(f"results released 14:00:\n{cloud10[ipk] + edge10[ipk]:.0f} questions/min (10-min mean)",
                 xy=(xh[ipk], cloud10[ipk] + edge10[ipk]), xytext=(xh[ipk] - 47, ymax1 * 0.80), fontsize=7.8,
                 color=PALETTE["ink"], ha="left", va="center",
                 arrowprops=dict(arrowstyle="-", color=PALETTE["slate"], lw=0.8))
    ax2.step(xh, p1r10, where="mid", color=PALETTE["ink"], lw=1.6)
    ax2.step(xh, p3r10, where="mid", color=PALETTE["red"], lw=1.6)
    ax2.text(1.0, P1_REPLICAS + 0.25, f"P1 always-on: {P1_REPLICAS} replicas", fontsize=8, color=PALETTE["ink"])
    ax2.text(1.0, max(p3r10) + 0.55, "P3 autoscale + night zero (max of each 10 min)", fontsize=8,
             color=PALETTE["red_dark"], fontweight="bold")
    ax2.set_ylim(0, max(max(p3r10), P1_REPLICAS) + 1.6)
    ax2.set_ylabel("L4 replicas")
    ax2.set_yticks(range(0, int(max(max(p3r10), P1_REPLICAS)) + 2))
    for ax in (ax1, ax2):
        for dd in range(1, d1 - d0 + 1):
            ax.axvline(24 * dd, color=PALETTE["line"], lw=0.8, zorder=0)
        ax.axvspan(24 * (RESULTS_DAY - d0), 24 * (d1 - d0 + 1), color=PALETTE["red"], alpha=0.05, lw=0)
    ax2.set_xlim(0, 24 * (d1 - d0 + 1))
    ax2.set_xticks([24 * i + 12 for i in range(d1 - d0 + 1)])
    ax2.set_xticklabels([f"{DAYS[d - 1]['dow']} {d}" + ("\nresults day" if d == RESULTS_DAY else "\nexam week")
                         for d in range(d0, d1 + 1)], fontsize=8)
    ax2.tick_params(axis="x", length=0)
    ax1.set_title("Exam week and results day: P3 replicas follow demand, P1 stays at 3")
    fig.text(0.01, -0.035, "Modelled (synthetic traffic, 10-min means / maxima); not a cloud measurement. Edge share = "
                           f"semantic-cache hits ({HIT:.1%} by day, S8) plus the night fallback model.", **foot_kw)
    savefig(fig, "s4_week_timeline")
    plt.close(fig)

    # (2) policy costs
    order = ["P1", "P2n", "P2", "P3", "P4"]
    cats = ["P1 always-on\n3× L4, no cache", "P2 autoscale\nno cache", "P2 autoscale\n+ cache",
            "P3 + night zero\n+ cache (ours)", "P4 managed API\n+ cache"]
    vals = [POL[k]["serving_cost_usd"] for k in order]
    cols = [PALETTE["ink"], PALETTE["slate"], PALETTE["grey1"], PALETTE["red"], PALETTE["grey2"]]
    fig, ax = plt.subplots(figsize=(7.5, 4.0))
    bars = ax.bar(range(len(order)), vals, color=cols, width=0.62, zorder=3)
    for i, k in enumerate(order):
        p = POL[k]
        gen = p["generated"]
        ax.text(i, vals[i] + max(vals) * 0.015, mt(usd(vals[i])), ha="center", va="bottom", fontsize=10.5,
                fontweight="bold", color=PALETTE["red_dark"] if k == "P3" else PALETTE["ink"])
        ax.text(i, vals[i] + max(vals) * 0.085,
                f"p95 {gen['p95_s']:.2f} s\n{gen['share_within_slo']:.2%} ≤ 1.5 s",
                ha="center", va="bottom", fontsize=7.6, color=PALETTE["slate"], linespacing=1.25)
    ax.set_xticks(range(len(order)))
    ax.set_xticklabels(cats, fontsize=8.6)
    ax.set_ylim(0, max(vals) * 1.28)
    ax.set_ylabel("USD per month (chatbot serving)")
    ax.yaxis.set_major_formatter(FuncFormatter(lambda v, _: mt(f"${v:,.0f}")))
    ax.set_title("Monthly TUF Assist serving cost by policy")
    ax.grid(axis="x", visible=False)
    fig.text(0.01, -0.05, mt(f"Modelled month ({NQ:,} questions). L4 ${P_L4:.4f}/GPU-h and API ${P_IN}/${P_OUT} per "
                             "1M in/out tokens are list prices (us-central1); P4 TTFT is illustrative.\np95 and share "
                             "≤ 1.5 s = time-to-first-token of generated answers (cache hits excluded) at the "
                             "campus gateway."), **foot_kw)
    savefig(fig, "s4_policy_costs")
    plt.close(fig)

    # (3) crossover (log cost axis so P1 does not flatten the P3 / P4 region; probe runs beyond 5x shown dotted)
    xm = X[X["in_main_range"]]
    xp = X[(X["volume_x"] >= 5.0) & (X["volume_x"] <= PLOT_PROBE_MAX)]
    fig, ax = plt.subplots(figsize=(7.5, 4.0))
    series = [("p1_usd", "P1 always-on, sized for peak", PALETTE["ink"], 1.8, "-"),
              ("p4_no_cache_usd", "P4 API, no cache", PALETTE["grey1"], 1.5, "--"),
              ("p4_cache_usd", "P4 API + cache", PALETTE["slate"], 2.0, "-"),
              ("p3_usd", "P3 autoscale + night zero + cache", PALETTE["red"], 2.4, "-")]
    for c, _, col, lw, ls in series:
        ax.plot(xm["volume_x"], xm[c], color=col, lw=lw, ls=ls, drawstyle="steps-mid" if c == "p1_usd" else None)
        ax.plot(xp["volume_x"], xp[c], color=col, lw=1.1, ls=":", marker="o", ms=2.5)
    ax.axvspan(5.0, PLOT_PROBE_MAX + 0.35, color=PALETTE["panel"], lw=0, zorder=0)
    ax.text(5.1, 23, "probe runs\n(beyond task range)", fontsize=7.4, color=PALETTE["slate"], va="bottom")
    xe = PLOT_PROBE_MAX
    lab_pos = []
    for c, t_, col, _, _ in sorted(series, key=lambda s: float(xp[s[0]].iloc[-1])):
        yv = float(xp[c].iloc[-1])
        for q in lab_pos:  # keep labels at least ~30 % apart on the log axis (one text line)
            if yv / q < 1.30:
                yv = q * 1.30
        lab_pos.append(yv)
        ax.text(xe + 0.45, yv, t_, va="center", fontsize=7.8, color=PALETTE["red_dark"] if c == "p3_usd" else col,
                fontweight="bold" if c == "p3_usd" else None)
    ax.set_yscale("log")
    ax.axvline(1.0, color=PALETTE["slate"], lw=0.9, ls=":")
    ax.text(1.06, 13000, f"today: {NQ / 1000:.0f}k\nquestions/month", fontsize=7.6, color=PALETTE["slate"], va="top")
    if be_cache is not None and be_cache <= X["volume_x"].max():
        yb = float(np.interp(be_cache, X["volume_x"], X["p4_cache_usd"]))
        ax.plot([be_cache], [yb], "o", ms=7, mfc="white", mec=PALETTE["red"], mew=1.8, zorder=6)
        where = "" if be_cache <= 5.0 else " (probe)"
        ax.annotate(f"break-even P3 vs P4 + cache:\nabout {be_cache:.0f}×{where} ≈ "
                    f"{be_cache * NQ / 1e6:.1f}M\nquestions/month (shallow)",
                    xy=(be_cache, yb), xytext=(5.12, yb * 0.30), fontsize=7.8, color=PALETTE["red_dark"],
                    va="center", arrowprops=dict(arrowstyle="-", color=PALETTE["red"], lw=0.8))
        if be_cache > 5.0:
            ax.text(2.9, 140, "no break-even within 0.2×–5×:\nthe API stays cheaper", fontsize=8,
                    color=PALETTE["red_dark"], ha="center")
    else:
        ax.text(2.0, 9000, f"no break-even up to {X['volume_x'].max():.0f}x", fontsize=8, color=PALETTE["red_dark"])
    ax.set_xlim(0.0, xe + 0.35)
    ax.set_ylim(20, 20000)
    ax.set_xticks([0.2, 1, 2, 3, 4, 5] + [v for v in probe if v <= PLOT_PROBE_MAX])
    ax.xaxis.set_major_formatter(FuncFormatter(lambda v, _: f"{v:g}×"))
    ax.yaxis.set_major_formatter(FuncFormatter(lambda v, _: mt(f"${v:,.0f}")))
    ax.set_xlabel("Monthly question volume (× today's)")
    ax.set_ylabel("USD per month (log scale)")
    ax.set_title("Self-hosted L4 vs managed API as question volume grows")
    fig.text(0.01, -0.05, "Modelled; each point is a simulated 30-day month (the same questions, thinned). P1 = "
                          "ceil(volume x peak demand / 38 req/min) replicas; P3 max replicas raised as needed.\n"
                          "List prices (us-central1); the API is a different (managed) model class. Break-even compares "
                          "P3 and P4 behind the same edge cache.", **foot_kw)
    savefig(fig, "s4_crossover")
    plt.close(fig)

    # (4) waterfall
    labels_wf = ["Naive\nbaseline", "Auto-\nscaling", "Night\nzero", "Semantic\ncache", "EarlyAlert\nbatch",
                 "Storage\nlifecycle", "Log\nsampling", "Spot\ntraining", "Budgets\n& alerts", "Optimised"]
    fig, ax = plt.subplots(figsize=(7.5, 4.0))
    run = ws_naive["total_usd"]
    ax.bar(0, run, color=PALETTE["ink"], width=0.66, zorder=3)
    ax.text(0, run + 25, mt(usd(run)), ha="center", va="bottom", fontsize=9.5, fontweight="bold")
    for i, w in enumerate(wf[1:], 1):
        s = w["saving_usd"]
        ax.bar(i, -s, bottom=run, color=PALETTE["slate"], width=0.66, zorder=3)
        txt = ("guard" if i == len(wf) - 1 and abs(s) < 1e-9 else
               (f"−{usd(s)}" if s >= 10 else f"−${s:,.2f}"))
        ax.text(i, run + 25, mt(txt), ha="center", va="bottom", fontsize=8.4, color=PALETTE["ink"])
        if i < len(wf) - 1:
            ax.plot([i - 0.33, i + 1.33], [run - s, run - s], color=PALETTE["line"], lw=0.8, zorder=2)
        run -= s
    ax.bar(len(wf), run, color=PALETTE["red"], width=0.66, zorder=3)
    ax.text(len(wf), run + 25, mt(usd(run)), ha="center", va="bottom", fontsize=10, fontweight="bold",
            color=PALETTE["red_dark"])
    ax.axhline(BUDGET, color=PALETTE["warn"], lw=1.3, ls="--", zorder=4)
    ax.text(len(wf) + 0.4, BUDGET + 30, mt(f"budget target {usd(BUDGET)}"), ha="right", va="bottom", fontsize=8,
            color=PALETTE["warn"])
    ax.set_xticks(range(len(wf) + 1))
    ax.set_xticklabels(labels_wf, fontsize=7.8)
    ax.set_ylim(0, max(BUDGET, ws_naive["total_usd"]) * 1.12)
    ax.yaxis.set_major_formatter(FuncFormatter(lambda v, _: mt(f"${v:,.0f}")))
    ax.set_ylabel("USD per month (whole platform)")
    ax.set_title("Monthly platform bill: naive design to optimised design")
    ax.grid(axis="x", visible=False)
    fig.text(0.01, -0.05, mt(f"Modelled month; savings applied in the order shown (order-dependent). Totals include "
                             f"the campus edge server ({usd(P_EDGE)}/month, on-prem);\ncloud-only optimised total "
                             f"{usd(ws_sel['cloud_only_usd'])}. Prices: assumptions.json (verified list prices or "
                             f"illustrative)."), **foot_kw)
    savefig(fig, "s4_waterfall")
    plt.close(fig)

    # ---------------- chart data (compact) ----------------
    hours = np.arange(m0, m1, 60)
    hour_lbl = [f"{DAYS[h // MPD]['dow']} {h // MPD + 1} {(h % MPD) // 60:02d}:00" for h in hours]
    cd_week = {
        "x_hour": hour_lbl,
        "series": {
            "questions_per_min_total": (total_pm[m0:m1].reshape(-1, 60).mean(1)).round(2),
            "questions_per_min_to_cloud_P3": (s3["cloud_pm"][m0:m1].reshape(-1, 60).mean(1)).round(2),
            "questions_per_min_at_edge_P3": (s3["edge_pm"][m0:m1].reshape(-1, 60).mean(1)).round(2),
            "replicas_P1": s1["n_prov"][m0:m1].reshape(-1, 60).max(1),
            "replicas_P3_max": s3["n_prov"][m0:m1].reshape(-1, 60).max(1),
            "replicas_P3_mean": (s3["n_prov"][m0:m1].reshape(-1, 60).mean(1)).round(2)},
        "colors": {"cloud": PALETTE["cloud"], "edge": PALETTE["edge"], "P1": PALETTE["ink"], "P3": PALETTE["red"]},
        "note": "hourly means of questions/min and hourly max/mean of provisioned (billed) replicas, days 23-29",
    }
    cd_cost = {"categories": [c.replace("\n", " ") for c in cats], "policy_ids": order,
               "monthly_usd": [r(v, 2) for v in vals], "highlight": "P3",
               "generated_p95_s": [r(POL[k]["generated"]["p95_s"], 3) for k in order],
               "generated_share_within_1p5s": [r(POL[k]["generated"]["share_within_slo"], 5) for k in order],
               "colors": cols}
    cd_cross = {"volume_x": xm["volume_x"].tolist(), "questions_per_month": xm["questions_per_month"].tolist(),
                "series": {"P1 always-on (sized for peak)": xm["p1_usd"].round(2).tolist(),
                           "P3 autoscale + night zero + cache": xm["p3_usd"].round(2).tolist(),
                           "P4 API + cache": xm["p4_cache_usd"].round(2).tolist(),
                           "P4 API, no cache": xm["p4_no_cache_usd"].round(2).tolist()},
                "highlight": "P3 autoscale + night zero + cache", "today_x": 1.0,
                "break_even_x_vs_api_with_cache": r(be_cache, 2), "break_even_note": be_cache_where,
                "break_even_label": (f"about {be_cache:.0f}x" + (" (probe runs beyond 5x)" if be_cache > 5.0 else "")
                                     if be_cache is not None else "no break-even"),
                "break_even_x_vs_api_without_cache": r(be_nocache, 2), "break_even_note_no_cache": be_nocache_where,
                "probe_points": X[~X["in_main_range"]][["volume_x", "p3_usd", "p4_cache_usd", "p4_no_cache_usd"]]
                .round(2).to_dict(orient="records")}
    cd_wf = {"categories": [lbl.replace("\n", " ").replace("- ", "") for lbl in labels_wf],
             "measures": [w["measure"] for w in wf] + ["Optimised design"],
             "values_usd": [r(ws_naive["total_usd"], 2)] + [r(-w["saving_usd"], 2) for w in wf[1:]] +
                           [r(ws_sel["total_usd"], 2)],
             "running_total_usd": [r(w["total_after_usd"], 2) for w in wf] + [r(ws_sel["total_usd"], 2)],
             "kind": ["total"] + ["saving"] * (len(wf) - 1) + ["total"], "budget_usd": BUDGET,
             "highlight": "Optimised"}

    # ---------------- numbers for findings ----------------
    p1, p2n, p2, p3, p3n, p3w, p4, p4n = (POL[k] for k in ["P1", "P2n", "P2", "P3", "P3n", "P3w", "P4", "P4n"])
    cache_gpu_saving = p3n["gpu_cost_usd"] - p3["gpu_cost_usd"]
    premium = p3["serving_cost_usd"] - p4["serving_cost_usd"]
    trough = float(SHAPE[60:420].mean() / SHAPE.max())
    n_morning_wait = None
    if p3["gpu"]:
        n_morning_wait = p3["gpu"]["n_over_10s"]
    findings = []
    findings.append(
        f"Modelled month of {NQ:,} questions (exam week + results day): P3 (autoscale 1-6 L4 + night scale-to-zero + "
        f"the {HIT:.1%} S8 cache) needs {p3['gpu_hours']:,.0f} L4 GPU-hours ({usd(p3['gpu_cost_usd'])}) vs "
        f"{p1['gpu_hours']:,.0f} h ({usd(p1['gpu_cost_usd'])}) for 3 always-on replicas; "
        f"{p3['generated']['share_within_slo']:.2%} of generated answers start within 1.5 s "
        f"(p95 {p3['generated']['p95_s']:.2f} s vs {p1['generated']['p95_s']:.2f} s for P1).")
    findings.append(
        f"Autoscaling alone saves {usd(p1['gpu_cost_usd'] - p2n['gpu_cost_usd'])}/month and night scale-to-zero another "
        f"{usd(p2n['gpu_cost_usd'] - p3n['gpu_cost_usd'])}; the cache saves only {usd(cache_gpu_saving)} of GPU cost "
        f"because the 1-replica daytime floor dominates, but it answers {p3['share_cache']:.1%} of questions at the edge.")
    if be_cache is not None and be_cache <= 5.0:
        be_txt = (f"self-hosted P3 becomes cheaper only above ~{be_cache:.1f}x today's volume "
                  f"(~{be_cache * NQ / 1000:,.0f}k questions/month)")
    elif be_cache is not None:
        be_txt = (f"P3 never becomes cheaper within 0.2x-5x; probe runs put the break-even at about {be_cache:.0f}x "
                  f"(~{be_cache * NQ / 1e6:.1f}M questions/month"
                  + (f"; the 3x-5x trend gives {be_trend:.1f}x" if be_trend is not None else "")
                  + f"), but the two costs stay within {gap_band:.0%} of each other from 5x to 8x, so the exact "
                    f"crossing is uncertain")
    else:
        be_txt = f"P3 never becomes cheaper within 0.2x-5x (probe runs up to {probe[-1]:.0f}x: no crossing either)"
    findings.append(
        f"The managed API behind the same cache (P4) would cost {usd(p4['serving_cost_usd'])}/month in tokens, "
        f"{usd(premium)} less than P3; {be_txt}. We keep P3 for privacy and model-version control and pay the premium.")
    findings.append(
        f"P3's weak spot is cold starts: {p3['cold_starts']} replica starts per month "
        f"({p3['cold_starts_first_morning_question']} triggered by the first question after 07:00), "
        f"{p3['gpu']['n_over_10s']} questions waited over 10 s (max {p3['gpu']['max_s']:.0f} s) and "
        f"{p3['gpu']['hours_p95_over_slo']} of {p3['gpu']['hours_evaluated']} hours had a GPU p95 above 1.5 s; "
        f"scheduled warm-ups (ready by 07:00, {n_pre} replicas before the 14:00 results release) cut this to "
        f"{p3w['gpu']['hours_p95_over_slo']} hours (max {p3w['gpu']['max_s']:.1f} s) for "
        f"{usd(p3w['gpu_cost_usd'] - p3['gpu_cost_usd'], 2)} more per month.")
    findings.append(
        f"EarlyAlert serving: weekly batch + one business-hours replica costs {usd(EA['batch']['cost_usd'], 2)}/month vs "
        f"{usd(EA['always_on']['cost_usd'], 2)} for 2 always-on replicas.")
    findings.append(
        f"Whole platform: the naive design costs {usd(ws_naive['total_usd'])}/month "
        f"({'already under' if ws_naive['total_usd'] < BUDGET else 'above'} the {usd(BUDGET)} target) and the "
        f"optimised design {usd(ws_sel['total_usd'])} (-{1 - ws_sel['total_usd'] / ws_naive['total_usd']:.0%}; "
        f"{ws_sel['total_usd'] / BUDGET:.0%} of the target incl. the on-prem edge server, cloud-only "
        f"{usd(ws_sel['cloud_only_usd'])} = {ws_sel['cloud_only_usd'] / BUDGET:.0%}); GPU serving is "
        f"{ws_sel['rows'][0]['monthly_usd'] / ws_sel['total_usd']:.0%} of the bill and training only "
        f"{usd(TRAIN['per_month_selected_usd'], 2)}/month.")

    limitations = [
        "All traffic is synthetic: the diurnal shape, the weekday calendar and the results-day surge (half of that day's "
        "questions in a 3-hour exponential decay after a 14:00 release) are our assumptions; real campus traffic is "
        "burstier and the cache hit rate (S8) is held constant across volumes (the P3 night window uses S8's outage "
        "coverage instead). The self-hosting break-even (about 6x) is shallow, so small changes in prices, hit rate "
        "or target utilisation move it.",
        "The serving model is a fluid queue: L4 capacity (38 req/min), warm TTFT, its spread, the 150 s cold start, the "
        "edge fallback and the API TTFT (p95 ~1.0 s) are illustrative assumptions, not measurements; vLLM batching, "
        "prefill/decode interference and API rate limits are not simulated. Streaming speed (18 tok/s per stream) is "
        "assumed to stay above the 10 tok/s SLO.",
        "Prices are list prices from assumptions.json (L4 and API verified; CPU, Spot and edge illustrative or "
        "assumed), mostly for us-central1 while the design region is asia-south1; no committed-use discounts, GKE "
        "management fee, load balancer, Artifact Registry or operations charges; P4 is priced on a different, managed "
        "model class (Gemini Flash-Lite) than our open 8B model.",
        "Worksheet quantities other than GPU-hours (data lake size and growth, logs, egress, BigQuery, monitoring "
        "allowance, training runs per term, business hours) are assumptions; storage retrieval and early-deletion "
        "fees are ignored. WAN outages are not simulated here (see S9); the night fallback model gives lower-quality "
        "answers than the 8B model.",
    ]

    t_all = time.perf_counter() - T0
    payload = {
        "title": "S4 - TUF Assist serving: autoscaling, latency SLO and monthly cost (+ platform cost worksheet)",
        "question": ("Which serving policy keeps TUF Assist's p95 time-to-first-token within 1.5 s at the lowest "
                     "monthly cost, at what question volume would self-hosting on L4 become cheaper than a managed "
                     "LLM API, and what does the whole platform cost per month after optimisation versus the "
                     "USD 2,500 target?"),
        "setup": {
            "assumptions_file": "config/assumptions.json (read at run time)",
            "assumptions_sha256_12": file_sha256(CONFIG / "assumptions.json"),
            "from_assumptions_json": {
                "students": used("scenario", "students"),
                "monthly_budget_target": used("scenario", "monthly_budget_target"),
                **{k: used("chatbot_traffic", k) for k in
                   ["questions_per_student_per_weekday", "weekend_factor", "exam_week_factor", "results_day_factor",
                    "month_layout", "diurnal_profile_note", "prompt_tokens_mean", "output_tokens_mean",
                    "semantic_cache_hit_rate"]},
                **{k: used("llm_serving", k) for k in
                   ["model", "l4_replica_capacity_rpm", "l4_tokens_per_s_per_stream", "ttft_s_warm", "cold_start_s",
                    "edge_fallback_tokens_per_s", "slo"]},
                "rtt_campus_to_cloud_ms": used("network", "rtt_campus_to_cloud_ms"),
                "rtt_lan_edge_ms": used("network", "rtt_lan_edge_ms"),
                "prices": {
                    "gpu_hour_l4": used("prices", "gpu_hour", "l4"),
                    "spot_discount": used("prices", "spot_discount"),
                    "cpu_serving_hour": used("prices", "cpu_serving_hour"),
                    "edge_server_monthly_amortised": used("prices", "edge_server_monthly_amortised"),
                    "llm_api_per_1m_input": used("prices", "llm_api_per_1m_input"),
                    "llm_api_per_1m_output": used("prices", "llm_api_per_1m_output"),
                    "storage_standard_gb_month": used("prices", "storage_standard_gb_month"),
                    "storage_nearline_gb_month": used("prices", "storage_nearline_gb_month"),
                    "storage_coldline_gb_month": used("prices", "storage_coldline_gb_month"),
                    "egress_per_gb": used("prices", "egress_per_gb"),
                    "logging_per_gb": used("prices", "logging_per_gb")},
            },
            "dependencies": {
                "cache_hit_rate": {"value": HIT, "source": HIT_SRC, "status": HIT_STATUS},
                "night_cache_coverage_P3": {"value": NIGHT_HIT, "source": NIGHT_HIT_SRC,
                                            "status": "computed on synthetic data (S8)" if OUTAGE_FRAC is not None
                                            else HIT_STATUS},
                "outage_answerable_fraction": {"value": OUTAGE_FRAC, "source": "results/s8_semantic_cache.json",
                                               "used_for": "P3 night coverage only (frozen cache + FAQ pack); no cost"},
                "cache_lookup_s": {"value": LOOKUP_S, "source": LOOKUP_SRC},
                "libraryvision_training_hours": {"spot_h_per_run": LV_SPOT_H_RUN, "on_demand_h_per_run": LV_OD_H_RUN,
                                                 "runs_per_cycle": LV_RUNS, "source": LV_SRC},
                "earlyalert_training_min_per_run": {"value": EA_MIN_RUN, "source": EA_SRC},
            },
            "derived_model_constants": {
                "server_ttft_median_s": {"idle": r(SRV_M0, 4), "at_50pct_load": TTFT_WARM, "at_rated_load": r(SRV_M1, 4),
                                         "formula": "median = m0 + k x utilisation; lognormal sigma fixed"},
                "server_ttft_sigma": SRV_SIG, "edge_fallback_capacity_rpm": r(EDGE_CAP_RPM, 2),
                "edge_ttft_sigma": r(EDGE_SIG, 4), "api_ttft_sigma": r(API_SIG, 4),
                "wan_rtt_lognormal": {"median_s": WAN_MED, "sigma": r(WAN_SIG, 4)},
                "lan_rtt_lognormal": {"median_s": LAN_MED, "sigma": r(LAN_SIG, 4)},
                "l4_spot_usd_per_h": r(P_L4_SPOT, 5),
                "trough_01_07_share_of_peak": r(trough, 4),
                "expected_questions_month_1x": r(MONTH_EXPECTED, 1),
                "expected_peak_questions_per_min_1x": r(PEAK_LAM, 2),
                "expected_peak_at": f"day {PEAK_MIN // MPD + 1} {(PEAK_MIN % MPD) // 60:02d}:{PEAK_MIN % 60:02d}",
                "p1_sizing_check": (f"ceil({PEAK_LAM:.1f} / {CAP_RPM:.0f}) = "
                                    f"{int(math.ceil(PEAK_LAM / CAP_RPM - 1e-9))} replicas (task: 3)"),
                "results_prescale_replicas_P3w": n_pre,
            },
            "extra_assumptions": {
                "calendar": {"value": "day 1 = Monday; weekends days 6-7, 13-14, 20-21, 27-28; exam factor applies to "
                                      "exam-week weekend days on top of the weekend factor; results day 29 = Monday",
                             "status": "assumption"},
                "diurnal_anchors": {"value": DIURNAL_ANCHORS, "smoothing_min": SMOOTH_MIN,
                                    "note": "relative rate per clock hour, linear in between, circular moving average;"
                                            " same shape every day", "status": "assumption"},
                "results_day_surge": {"value": {"release": "14:00", "surge_share": RESULTS_SURGE_SHARE,
                                                "decay_time_constant_min": RESULTS_SURGE_TAU_MIN},
                                      "status": "assumption"},
                "token_spread": {"value": {"prompt_lognormal_sigma": PROMPT_SIGMA, "output_lognormal_sigma": OUTPUT_SIGMA,
                                           "parameterisation": "mu = ln(mean) - sigma^2/2 (mean preserved)"},
                                 "status": "assumption"},
                "master_realisation": {"value": f"Poisson arrivals at {VMAX:g}x volume, thinned with u < v/{VMAX:g}",
                                       "status": "method"},
                "server_ttft": {"value": {"sigma": SRV_SIG, "moderate_load_utilisation": MODERATE_LOAD},
                                "note": "median 0.45 s at 50 % load, p95 = 1.5 s at the rated 38 req/min",
                                "status": "illustrative"},
                "queue_model": {"value": "fluid FIFO on a 6-s grid; arrivals spread evenly inside each minute; "
                                         "capacity = ready replicas x 38 req/min", "status": "assumption (method)"},
                "slo_measurement_point": {"value": "campus API gateway: LAN + WAN RTT + server TTFT + queueing",
                                          "status": "assumption"},
                "autoscaler": {"value": "every minute desired = ceil(arrivals in the last minute / (0.6 x 38)), "
                                        "clamp 1-6 (backlog not added, to avoid overshoot during cold-start lags); "
                                        "new replicas ready after cold_start_s and billed from provisioning; "
                                        "scale-down to the max desired of the last 10 minutes",
                               "status": "assumption (task-given parameters)"},
                "night_window_P3": {"value": "01:00-07:00: cloud released once the backlog is empty; misses go to the "
                                             "edge fallback; first cloud-bound question after 07:00 starts a replica "
                                             "and waits for it", "status": "assumption (task-given)"},
                "edge_fallback": {"value": {"ttft_median_s": EDGE_TTFT_MEDIAN, "ttft_p95_s": EDGE_TTFT_P95,
                                            "concurrent_streams": EDGE_STREAMS,
                                            "capacity_rpm": r(EDGE_CAP_RPM, 2)}, "status": "illustrative"},
                "api_ttft": {"value": {"median_s": API_TTFT_MEDIAN, "p95_s": API_TTFT_P95, "includes_network": True,
                                       "rate_limits": "not modelled"}, "status": "illustrative"},
                "cached_answer_overhead_s": {"value": CACHE_OVERHEAD_S, "status": "assumption"},
                "p1_sizing_in_crossover": {"value": "always-on replicas = ceil(volume x expected peak demand / 38)",
                                           "status": "assumption"},
                "p3_max_in_crossover": {"value": "max replicas raised as needed (uncapped)", "status": "assumption"},
                "p3_warmup_variant": {"value": {"lead_s": COLD_S + WARMUP_MARGIN_S, "daily_ready_by": "07:00",
                                                "results_prescale_replicas": n_pre,
                                                "results_hold_min": RESULTS_PRESCALE_HOLD_MIN},
                                      "status": "assumption (design variant)"},
                "earlyalert": {"value": {"business_hours": "Mon-Fri 08:00-18:00", "deploy_lead_min": EA_DEPLOY_LEAD_MIN,
                                         "batch_billed_min_per_run": EA_BATCH_BILLED_MIN, "batch_day": "Sunday 02:00",
                                         "online_predictions_per_business_day": EA_ONLINE_PRED_PER_DAY},
                               "status": "assumption"},
                "vector_index": {"value": f"{VEC_NODES} always-on small CPU node priced at cpu_serving_hour",
                                 "status": "assumption"},
                "data_lake": {"value": {"total_gib": r(LAKE_TOTAL_GIB, 1), "new_gib_per_month": LAKE_NEW_GIB_MONTH,
                                        "lifecycle": "Standard 0-30 d -> Nearline 30-90 d -> Coldline > 90 d",
                                        "ignored": "retrieval, early deletion and operation charges"},
                              "status": "assumption"},
                "bigquery": {"value": {"stored_gib": BQ_GIB, "price_proxy": "storage_standard_gb_month",
                                       "queries": "within the free monthly allowance"}, "status": "illustrative"},
                "logging": {"value": {"free_gib_per_month": LOG_FREE_GIB,
                                      "naive": {"kib_per_question": LOG_NAIVE_KIB_PER_Q,
                                                "stack_gib_per_day": LOG_NAIVE_STACK_GIB_DAY,
                                                "other_gib": LOG_NAIVE_OTHER_GIB},
                                      "optimised": {"kib_per_question": LOG_OPT_KIB_PER_Q, "sample": LOG_OPT_SAMPLE,
                                                    "sample_kib": LOG_OPT_SAMPLE_KIB,
                                                    "stack_gib_per_day": LOG_OPT_STACK_GIB_DAY,
                                                    "other_gib": LOG_OPT_OTHER_GIB}},
                            "status": "assumption (free allotment not re-checked on 10 Dec 2026)"},
                "egress": {"value": {"kib_per_cloud_answer": EGRESS_KIB_PER_CLOUD_ANSWER, "sync_gib": EGRESS_SYNC_GIB,
                                     "other_gib": EGRESS_OTHER_GIB}, "status": "assumption"},
                "monitoring_allowance_usd": {"value": MONITORING_USD, "status": "illustrative"},
                "training_cycle": {"value": {"libraryvision_runs": LV_RUNS_PER_CYCLE,
                                             "earlyalert_runs": EA_RUNS_PER_CYCLE,
                                             "pipeline_runs": PIPE_RUNS_PER_CYCLE, "pipeline_fee_usd": PIPE_FEE_USD,
                                             "pipeline_steps": PIPE_STEPS, "step_min": PIPE_STEP_MIN,
                                             "months_per_term": MONTHS_PER_TERM},
                                   "status": "assumption (pipeline fee illustrative)"},
            },
        },
        "results": {
            "traffic": {
                "questions_month": NQ, "expected_questions_month": r(MONTH_EXPECTED, 1),
                "per_day_expected": [{"day": d["day"], "dow": d["dow"], "kind": d["kind"],
                                      "expected": r(d["expected_questions"], 0)} for d in DAYS],
                "realised_mean_prompt_tokens": r(base["prompt"].mean(), 1),
                "realised_mean_output_tokens": r(base["output"].mean(), 1),
                "peak_questions_in_one_minute": int(np.bincount(base["minute"], minlength=N_MIN).max()),
                "expected_peak_per_min": r(PEAK_LAM, 2),
            },
            "policies": {k: {kk: vv for kk, vv in POL[k].items() if not kk.startswith("_")} for k in POL},
            "selected_policy": "P3",
            "selected_reason": ("SPEC: self-hosted autoscaled L4 with night scale-to-zero is selected for privacy and "
                                "model-version control even though the managed API is cheaper at today's volume"),
            "api_premium_usd_per_month": premium,
            "crossover": {"rows": X.to_dict(orient="records"),
                          "break_even_x_vs_api_with_cache": be_cache, "break_even_where": be_cache_where,
                          "break_even_questions_per_month": (be_cache * NQ if be_cache is not None else None),
                          "break_even_x_vs_api_without_cache": be_nocache, "break_even_no_cache_where": be_nocache_where,
                          "p3_linear_trend_3x_5x": {"intercept_usd": float(lin[1]), "slope_usd_per_x": float(lin[0])},
                          "break_even_linear_trend_estimate_x": be_trend,
                          "p3_vs_p4_cache_max_relative_gap_5x_8x": gap_band,
                          "precision_note": ("shallow crossing from one traffic realisation: report as 'about 6x'; "
                                             "small changes in prices, hit rate or target utilisation move it"),
                          "p4_cache_slope_usd_per_x": p4_slope,
                          "p3_max6_enough_up_to_x": float(max([x["volume_x"] for x in xrows
                                                               if x["p3_peak_replicas"] <= MAX_REP] or [0.0]))},
            "sensitivity_P3": sens,
            "sensitivity_note": ("one-at-a-time changes to P3 on the same questions. A longer or shorter cold start "
                                 "changes latency but not GPU-hours: billing starts at provisioning and the "
                                 "controller decides on arrivals, not on readiness. Worst-hour p95 is dominated by "
                                 "the first question after 07:00 in quiet morning hours."),
            "earlyalert_serving": EA,
            "earlyalert_selected": "batch",
            "training_cycle": TRAIN,
            "worksheet_selected": ws_sel,
            "worksheet_naive": ws_naive,
            "waterfall": wf,
            "budget": {"target_usd": BUDGET, "optimised_total_usd": ws_sel["total_usd"],
                       "optimised_cloud_only_usd": ws_sel["cloud_only_usd"], "naive_total_usd": ws_naive["total_usd"],
                       "optimised_share_of_target": ws_sel["total_usd"] / BUDGET,
                       "naive_within_target": ws_naive["total_usd"] < BUDGET,
                       "note": "totals include the campus edge server (on-prem, amortised); the target is for cloud "
                               "AI spend, so the cloud-only figure is the like-for-like comparison"},
            "runtime_s": {"policies": round(t_pol, 1), "crossover": round(t_cross, 1), "total": round(t_all, 1)},
        },
        "chart_data": {"s4_week_timeline": cd_week, "s4_policy_costs": cd_cost, "s4_crossover": cd_cross,
                       "s4_waterfall": cd_wf},
        "figures": ["s4_week_timeline", "s4_policy_costs", "s4_crossover", "s4_waterfall"],
        "tables": ["s4_policies", "s4_monthly_worksheet", "s4_training_cycle", "s4_waterfall", "s4_crossover",
                   "s4_sensitivity"],
        "key_findings": findings,
        "limitations": limitations,
        "labels": {
            "measured_on_laptop": ["script runtime only (S4 runs no benchmark)",
                                   f"cache lookup time inside cached-answer TTFT ({LOOKUP_S * 1000:.2f} ms) comes from S8, "
                                   "measured on a MacBook Air M2 laptop (local)"],
            "computed_on_synthetic_data": ["semantic-cache hit rate and night (outage) coverage from S8",
                                           "LibraryVision Spot hours per run from the S5 Monte Carlo"],
            "modelled": ["question traffic and tokens", "replica counts, GPU-hours, cold starts",
                         "queueing delay and TTFT shares/percentiles", "API token volumes",
                         "crossover and break-even", "worksheet quantities and the waterfall"],
            "modelled_assumption_network_and_gpu": ("network delays (assumptions.json RTTs) and L4 serving speed "
                                                    "(38 req/min, warm TTFT, 150 s cold start) are modelled "
                                                    "(assumption), not cloud measurements"),
            "prices": {"L4 on-demand": node("prices", "gpu_hour", "l4")["status"],
                       "L4 Spot": "illustrative (on-demand x (1 - spot_discount))",
                       "API tokens": node("prices", "llm_api_per_1m_input")["status"],
                       "CPU node-hour": node("prices", "cpu_serving_hour")["status"],
                       "storage (standard / nearline / coldline)": [pstat("storage_standard_gb_month"),
                                                                    pstat("storage_nearline_gb_month"),
                                                                    pstat("storage_coldline_gb_month")],
                       "egress": pstat("egress_per_gb"), "logging": pstat("logging_per_gb"),
                       "edge server": node("prices", "edge_server_monthly_amortised")["status"],
                       "BigQuery proxy, monitoring allowance, pipeline fee": "illustrative"},
            "illustrative": ["P4 API TTFT (p95 ~1.0 s)", "edge fallback TTFT and capacity", "server TTFT spread"],
            "statement": "Modelled results (assumption-driven), not measurements of a real cloud deployment.",
        },
        "machine": machine_info(),
    }
    save_result(KEY, clean(payload))
    print(f"[{KEY}] done in {time.perf_counter() - T0:.1f} s; questions {NQ:,}; "
          f"P3 {usd(p3['serving_cost_usd'])} vs P4 {usd(p4['serving_cost_usd'])}; break-even {be_cache} ({be_cache_where})")


if __name__ == "__main__":
    main()
