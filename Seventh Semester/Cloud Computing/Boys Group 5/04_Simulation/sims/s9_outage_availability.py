#!/usr/bin/env python3
"""S9 - Campus WAN outages: availability of each AI service for a cloud-only vs a hybrid edge-cloud design,
and store-and-forward sync at the campus edge.

Engineering question
    When the campus internet link goes down (a few times a month), which AI services can students, advisors and
    library staff still use under a cloud-only design and under our hybrid edge-cloud design, how many chatbot
    questions are answered vs lost, and how much data piles up at the campus edge and how long does it take to
    sync after the link returns?

How the simulation works (all data synthetic; every number is listed in "setup" of the result JSON)
 1. One 120-day semester at 1-minute resolution (172,800 minutes), day 1 = Monday.
 2. TUF Assist demand per minute: a two-peak diurnal profile scaled to 7,200 questions on a weekday
    (0.6 questions x 12,000 students), weekend days x 0.55 (assumptions.json); Poisson counts per minute.
    Exam weeks / results day are a sensitivity only (their dates would be invented).
 3. WAN outages: Poisson count (3 per 30-day month -> mean 12 per semester), start minute uniform over the
    semester, lognormal duration (median 35 min, p95 240 min), overlapping outages merged.
 4. Behaviour during an outage
      TUF Assist     cloud-only: every question fails (task-given; an upper bound, see limitations).
                     hybrid: the edge answers the share f measured in S8 (semantic cache + offline FAQ pack);
                     S8's small wrong-answer share gets a wrong cached answer; the rest get a polite
                     "try later" and a ticket is queued at the edge.
      EarlyAlert     cloud-only: advisor dashboard unavailable. hybrid: the last weekly risk list, cached
                     read-only on the edge, stays available; on-demand re-scoring waits for the WAN.
      LibraryVision  cloud-only: scans queue on the scanners, tagging waits for the WAN.
                     hybrid: the INT8 model on the edge keeps tagging.
      Sync           hybrid: logs, metrics, tag records and tickets queue at the edge and drain after recovery
                     at a stated uplink rate (queue = vectorised Lindley recursion).
 5. The plotted semester is draw #0 of a fixed random stream. 2,000 semesters from the same generator
    (expected demand) give the spread and the chance that a 30-day month breaks the availability targets.

Run:  cd 04_Simulation && python3 sims/s9_outage_availability.py
"""
from __future__ import annotations

import sys
import pathlib

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))
from common import (RESULTS, TABLES, PALETTE, Timer, load_assumptions, machine_info, rng,  # noqa: E402
                    save_result, savefig, style)

import json  # noqa: E402
import math  # noqa: E402
import time  # noqa: E402

import numpy as np  # noqa: E402
import pandas as pd  # noqa: E402
from matplotlib.ticker import FuncFormatter  # noqa: E402

KEY = "s9_outage_availability"
T0 = time.perf_counter()
ASM = load_assumptions()
Z95 = 1.6448536269514722

# ------------------------------------------------------------------------------------------------------------
# Calendar and resolution
# ------------------------------------------------------------------------------------------------------------
DAYS = 120  # one semester (task-given)
MPD = 1440  # minutes per day
T = DAYS * MPD  # 172,800 one-minute steps
MONTH_DAYS = 30  # assumptions.json counts outages per 30-day month
N_MONTHS = DAYS // MONTH_DAYS
WEEKDAY = ["Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun"]
DOW = np.arange(DAYS) % 7  # day index 0 (= "day 1") is a Monday (assumption)

# ------------------------------------------------------------------------------------------------------------
# Numbers read from config/assumptions.json (never typed in here)
# ------------------------------------------------------------------------------------------------------------
A_STUDENTS = ASM["scenario"]["students"]
A_QPS = ASM["chatbot_traffic"]["questions_per_student_per_weekday"]
A_WEEKEND = ASM["chatbot_traffic"]["weekend_factor"]
A_EXAM = ASM["chatbot_traffic"]["exam_week_factor"]
A_RESULTS_DAY = ASM["chatbot_traffic"]["results_day_factor"]
A_DIURNAL = ASM["chatbot_traffic"]["diurnal_profile_note"]
A_OUT_RATE = ASM["network"]["wan_outages_per_month"]
A_OUT_DUR = ASM["network"]["wan_outage_duration_min"]
A_UPLINK = ASM["network"]["uplink_per_device_mbps"]
A_IMAGES = ASM["images"]["images_per_day"]
A_RESIZED_KB = ASM["images"]["edge_resized_kb"]
A_L4_RPM = ASM["llm_serving"]["l4_replica_capacity_rpm"]

STUDENTS = int(A_STUDENTS["value"])
WEEKDAY_QUESTIONS = STUDENTS * float(A_QPS["value"])  # 7,200 questions on a normal weekday
OUT_PER_MONTH = float(A_OUT_RATE["value"])
assert A_OUT_DUR["value"]["dist"] == "lognormal"
OUT_MED = float(A_OUT_DUR["value"]["median"])
OUT_SIGMA = math.log(float(A_OUT_DUR["value"]["p95"]) / OUT_MED) / Z95  # same method as S3
assert A_UPLINK["value"]["dist"] == "lognormal"
DRAIN_MBPS = float(A_UPLINK["value"]["median"])  # stated drain rate: median per-device uplink share
DRAIN_MBPS_LOW = float(A_UPLINK["value"]["p95_low"])  # sensitivity: busy-time 5th percentile
IMAGES_PER_DAY = float(A_IMAGES["value"])
RESIZED_KB = float(A_RESIZED_KB["value"])
L4_RPM = float(A_L4_RPM["value"])

# ------------------------------------------------------------------------------------------------------------
# Extra assumptions used only by S9 (recorded in setup.extra_assumptions)
# ------------------------------------------------------------------------------------------------------------
# Diurnal shape: relative questions per clock hour (1.0 = busiest hour). Two peaks (10:00-16:00, 20:00-23:00) and
# a 01:00-07:00 trough at ~4 % of the peak, as in assumptions.json diurnal_profile_note. Linear between hour centres.
HOURLY_SHAPE = np.array([0.30, 0.06, 0.04, 0.04, 0.04, 0.04, 0.05, 0.12, 0.35, 0.60, 0.90, 1.00,
                         0.95, 0.90, 0.95, 0.90, 0.70, 0.50, 0.45, 0.55, 0.80, 0.90, 0.85, 0.60])
BUSINESS = (9 * 60, 17 * 60)  # EarlyAlert "business hours": Mon-Fri 09:00-17:00
SCANNING = (9 * 60, 17 * 60)  # library scanning stations staffed 09:00-17:00 every day (8-h day as in S3)
BATCH_DOW, BATCH_AT_MIN, BATCH_WINDOW_MIN = 6, 2 * 60, 30  # EarlyAlert weekly batch: Sunday 02:00, < 30 min
LOG_KB_PER_QUESTION = 4.0  # edge-side records per question (gateway log + cache lookup + redacted log or ticket)
PLATFORM_KB_PER_MIN = 150.0  # edge node metrics (~3,000 series / 15 s, ~120 KB/min) + system logs (~30 KB/min)
TAG_KB_PER_SCAN = 1.0  # LibraryVision tag record (labels, confidence, model version, scan id); no image bytes (S3)
FEATURES_PER_STUDENT, BYTES_PER_FEATURE = 40, 8  # weekly pseudonymised EarlyAlert feature file
KB, MB = 1e3, 1e6  # units as in S3: 1 KB = 1,000 B, 1 MB = 10^6 B, 1 Mbps = 10^6 bit/s
ON_CAMPUS_SENS = 0.5  # sensitivity: share of questions sent from campus devices (others reach the cloud directly)
MIDTERM_IDX = list(range(56, 63))  # sensitivity calendar: midterm week = days 57-63
FINAL_IDX = list(range(105, 112))  # final exam week = days 106-112
RESULTS_IDX = 119  # results day = day 120
N_MC = 2000  # simulated semesters for the spread (simulation setting)
N_MC_SENS = 1000  # simulated semesters for the outage-rate x2 sensitivity
PLANNING_F = 0.6  # task-brief fallback if S8 is missing (NOT supported by S8)

FEATURE_FILE_MB = STUDENTS * FEATURES_PER_STUDENT * BYTES_PER_FEATURE / MB
DRAIN_MB_PER_MIN = DRAIN_MBPS * 1e6 / 8 * 60 / MB
DRAIN_MB_PER_MIN_LOW = DRAIN_MBPS_LOW * 1e6 / 8 * 60 / MB

DESIGNS = ("cloud_only", "hybrid")
DESIGN_LABEL = {"cloud_only": "Cloud-only", "hybrid": "Hybrid edge-cloud (our design)"}


# ------------------------------------------------------------------------------------------------------------
# Small helpers
# ------------------------------------------------------------------------------------------------------------
def r(x, nd=2):
    if x is None:
        return None
    x = float(x)
    if not math.isfinite(x):
        return None
    return round(x, nd)


def ri(x):
    """Whole number for counts (None for NaN/inf)."""
    if x is None or not math.isfinite(float(x)):
        return None
    return int(round(float(x)))


def clean(o):
    """Strict-JSON-safe payload: numpy types -> Python, NaN/inf -> None, dict keys -> str."""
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


def clock(minute: float) -> str:
    m = int(round(minute)) % MPD
    return f"{m // 60:02d}:{m % 60:02d}"


def day_label(minute: int) -> str:
    d = int(minute // MPD)
    return f"day {d + 1} ({WEEKDAY[d % 7]})"


def end_label(e: int) -> str:
    """Day + clock of an outage end (exclusive minute index)."""
    return f"{day_label(e - 1)} {clock(e) if e % MPD else '24:00'}"


def q(x, ps=(5, 50, 95), nd=2):
    x = np.asarray(x, float)
    return {f"p{p}": r(np.percentile(x, p), nd) for p in ps} | {"mean": r(x.mean(), nd)}


def lindley(arrivals, capacity):
    """Queue backlog B_t = max(0, B_{t-1} + a_t - c_t) with B_{-1} = 0, vectorised as B = S - min(0, cummin S)."""
    s = np.cumsum(arrivals - capacity)
    return s - np.minimum(np.minimum.accumulate(s), 0.0)


def drain_times(backlog, arrivals, cap, intervals):
    """Minutes from WAN recovery until the edge queue is empty, per outage (fractional minute, uniform flow)."""
    zero = np.flatnonzero(backlog <= 0.0)
    out = []
    for i, (s, e) in enumerate(intervals):
        if e >= T:  # outage runs to the semester end: drain after the end, at the mean net rate
            out.append(float(backlog[T - 1] / (cap - arrivals.mean())))
            continue
        j = np.searchsorted(zero, e)
        if j == len(zero):
            out.append(float("nan"))
            continue
        k = int(zero[j])
        nxt = intervals[i + 1][0] if i + 1 < len(intervals) else T
        if k > nxt:  # queue not empty before the next outage started -> carried over
            out.append(float("nan"))
            continue
        prev = backlog[k - 1] if k >= 1 else 0.0
        out.append(float((k - e) + prev / (cap - arrivals[k])))
    return np.array(out, float)


def draw_outages(g, n_sem, per_month):
    """Per semester: Poisson count, uniform start minute, lognormal duration (whole minutes, >= 1), merged."""
    lam = per_month * DAYS / MONTH_DAYS
    sems = []
    for _ in range(n_sem):
        n = int(g.poisson(lam))
        starts = g.integers(0, T, size=n)
        durs = np.maximum(1, np.rint(OUT_MED * np.exp(OUT_SIGMA * g.standard_normal(n)))).astype(np.int64)
        order = np.argsort(starts, kind="stable")
        merged = []
        for s0, d0 in zip(starts[order], durs[order]):
            s0, e0 = int(s0), int(min(T, s0 + d0))
            if merged and s0 <= merged[-1][1]:  # overlapping or back-to-back outages become one
                merged[-1][1] = max(merged[-1][1], e0)
            else:
                merged.append([s0, e0])
        sems.append({"n_drawn": n, "durations_drawn": durs, "intervals": merged})
    return sems


def mask_of(intervals):
    m = np.zeros(T, bool)
    for s, e in intervals:
        m[s:e] = True
    return m


def up_after(intervals, t):
    """First minute >= t at which the WAN is up."""
    for s, e in intervals:
        if s <= t < e:
            return e
    return t


# ------------------------------------------------------------------------------------------------------------
# 1. Demand, business hours, scans, sync arrivals (expected values per minute)
# ------------------------------------------------------------------------------------------------------------
_xm = (np.arange(MPD) + 0.5) / 60.0
_hc = np.arange(24) + 0.5
_shape = np.interp(_xm, np.concatenate([[_hc[0] - 1], _hc, [_hc[-1] + 1]]),
                   np.concatenate([[HOURLY_SHAPE[-1]], HOURLY_SHAPE, [HOURLY_SHAPE[0]]]))
DAY_FRAC = _shape / _shape.sum()  # share of a day's questions in each minute
DAY_FACTOR = np.where(DOW >= 5, float(A_WEEKEND["value"]), 1.0)
DAY_FACTOR_EXAM = DAY_FACTOR.copy()
DAY_FACTOR_EXAM[MIDTERM_IDX + FINAL_IDX] = float(A_EXAM["value"])
DAY_FACTOR_EXAM[RESULTS_IDX] = float(A_RESULTS_DAY["value"])
LAM_Q = (DAY_FACTOR[:, None] * WEEKDAY_QUESTIONS * DAY_FRAC[None, :]).ravel()
LAM_Q_EXAM = (DAY_FACTOR_EXAM[:, None] * WEEKDAY_QUESTIONS * DAY_FRAC[None, :]).ravel()

MOD = np.tile(np.arange(MPD), DAYS)
DOW_MIN = np.repeat(DOW, MPD)
BH = (DOW_MIN < 5) & (MOD >= BUSINESS[0]) & (MOD < BUSINESS[1])
BH_F = BH.astype(float)
SCAN_ON = (MOD >= SCANNING[0]) & (MOD < SCANNING[1])
LAM_S = np.where(SCAN_ON, IMAGES_PER_DAY / (SCANNING[1] - SCANNING[0]), 0.0)
SUNDAY_IDX = np.flatnonzero(DOW == BATCH_DOW)
BATCH_UPLOAD_MIN = SUNDAY_IDX * MPD + BATCH_AT_MIN


def sync_arrivals_mb(questions, scans, archive_copy=False):
    """Hybrid edge -> cloud sync volume per minute (MB): logs, platform telemetry, tag records, weekly features."""
    per_scan_kb = TAG_KB_PER_SCAN + (RESIZED_KB if archive_copy else 0.0)
    a = (questions * LOG_KB_PER_QUESTION * KB + PLATFORM_KB_PER_MIN * KB + scans * per_scan_kb * KB) / MB
    a = np.asarray(a, float).copy()
    a[BATCH_UPLOAD_MIN] += FEATURE_FILE_MB
    return a


def cloud_only_queue_mb(scans):
    """Cloud-only: what piles up on campus during an outage = resized scans waiting on the scanners (S3 path D)."""
    a = np.asarray(scans * RESIZED_KB * KB / MB, float).copy()
    a[BATCH_UPLOAD_MIN] += FEATURE_FILE_MB  # the weekly feature file also waits for the WAN
    return a


A_SYNC_EXP = sync_arrivals_mb(LAM_Q, LAM_S)
A_SYNC_EXP_ARCH = sync_arrivals_mb(LAM_Q, LAM_S, archive_copy=True)
A_CLOUD_EXP = cloud_only_queue_mb(LAM_S)


# ------------------------------------------------------------------------------------------------------------
# 2. S8 dependency: share of questions the edge can still answer during an outage
# ------------------------------------------------------------------------------------------------------------
def read_json_retry(path, tries=6, wait_s=0.5):
    """Other simulations may be rewriting their result file while S9 runs: retry a partial read."""
    last = None
    for _ in range(tries):
        try:
            return json.loads(path.read_text())
        except FileNotFoundError:
            raise
        except Exception as exc:  # partial file (JSONDecodeError) while another script writes it
            last = exc
            time.sleep(wait_s)
    raise last


def read_s8():
    info = {"source": None, "note": None, "variants": []}
    p = RESULTS / "s8_semantic_cache.json"
    try:
        s8 = read_json_retry(p)
        f = float(s8["results"]["outage_answerable_fraction"])
        info["source"] = ("results/s8_semantic_cache.json -> results.outage_answerable_fraction (plain LRU cache "
                          "+ 40-intent offline FAQ pack, computed on synthetic questions)")
        w, per_window = 0.0, None
        try:
            plain = s8["results"]["outage"]["plain"]
            cpp = plain["cache_plus_pack"]
            if abs(float(cpp["answered_correct"]) - f) < 1e-9:
                w = float(cpp["answered_wrong"])
            else:
                info["note"] = "S8 wrong-answer share did not match the answerable fraction; wrong share set to 0"
            per_window = plain.get("per_window_answerable_p10_p50_p90")
        except Exception:
            info["note"] = "S8 wrong-answer share not found; set to 0"
        info["per_window_answerable_p10_p50_p90"] = per_window
        # Other S8 variants (read, not typed) for the sensitivity table
        try:
            g_ = s8["results"]["outage"]["guarded"]
            info["variants"].append({"name": "S8 guard rule (questions with digits/dates bypass the cache, "
                                             f"tau {g_.get('threshold')})",
                                     "f": float(g_["cache_plus_pack"]["answered_correct"]),
                                     "w": float(g_["cache_plus_pack"]["answered_wrong"])})
        except Exception:
            pass
        try:
            thr = float(s8["chart_data"]["outage_coverage"]["secondary_cache_plus_pack_tuned_pack_threshold"][
                "pack_threshold"])
            for row in s8["results"]["outage"]["plain_cache_with_pack_threshold_sweep"]:
                if abs(float(row["pack_threshold"]) - thr) < 1e-9:
                    info["variants"].append({"name": f"S8 offline FAQ pack matched at its own threshold {thr:.2f}",
                                             "f": float(row["answered_correct"]),
                                             "w": float(row["answered_wrong"])})
        except Exception:
            pass
        return f, w, info, True
    except Exception as exc:  # pragma: no cover - only when S8 has not been run
        info["source"] = "fallback planning value (task brief)"
        info["note"] = f"S8 result missing or unreadable ({type(exc).__name__}); f = {PLANNING_F} is a planning " \
                       "value NOT supported by a simulation"
        return PLANNING_F, 0.0, info, False


F_EDGE, W_EDGE, S8_INFO, S8_OK = read_s8()


def read_s3():
    """Cross-check values from S3: its WAN availability and the measured edge INT8 inference time."""
    out = {"wan_availability_pct": None, "edge_int8_ms": None}
    try:
        s3 = read_json_retry(RESULTS / "s3_edge_vs_cloud.json")
        out["wan_availability_pct"] = float(s3["results"]["wan_outage"]["wan_availability_pct"])
        out["edge_int8_ms"] = float(s3["results"]["point_estimates_ms"]["B_inference_median_4t"])
    except Exception:
        pass
    return out


# ------------------------------------------------------------------------------------------------------------
# 3. Evaluation of one semester with EXPECTED demand (Monte Carlo + sensitivity)
# ------------------------------------------------------------------------------------------------------------
def eval_expected(intervals, lam_q=LAM_Q, f=F_EDGE, p_on=1.0, sync_sets=None):
    """Expected-value metrics for one set of outage intervals. sync_sets: {name: (arrivals, drain capacity)}."""
    of = mask_of(intervals).astype(float)
    out_min = float(of.sum())
    lost_min = lam_q * of  # expected questions per minute that hit an outage
    lost_day = lost_min.reshape(DAYS, MPD).sum(1)
    lost_month = lost_day.reshape(N_MONTHS, MONTH_DAYS).sum(1)
    q_month = lam_q.reshape(N_MONTHS, -1).sum(1)
    q_tot = float(lam_q.sum())
    q_out = float(lost_day.sum())
    bh_out_month = (BH_F * of).reshape(N_MONTHS, -1).sum(1)
    bh_month = BH_F.reshape(N_MONTHS, -1).sum(1)
    scans_out = float(LAM_S @ of)
    res = {
        "outages": len(intervals), "outage_min": out_min, "wan_avail": 100 * (1 - out_min / T),
        "q_total": q_tot, "q_out": q_out,
        "chat_cloud": 100 * (1 - p_on * q_out / q_tot),
        "chat_hybrid": 100 * (1 - p_on * (1 - f) * q_out / q_tot),
        "chat_cloud_failed": p_on * q_out, "chat_hybrid_unanswered": p_on * (1 - f) * q_out,
        "chat_cloud_month": 100 * (1 - p_on * lost_month / q_month),
        "chat_hybrid_month": 100 * (1 - p_on * (1 - f) * lost_month / q_month),
        "ea_cloud": 100 * (1 - bh_out_month.sum() / bh_month.sum()),
        "ea_cloud_month": 100 * (1 - bh_out_month / bh_month),
        "lv_cloud": 100 * (1 - scans_out / LAM_S.sum()), "scans_delayed": scans_out,
        "worst_day_failed": p_on * float(lost_day.max()), "worst_day_idx": int(np.argmax(lost_day)),
        "worst_day_hybrid_unanswered": p_on * (1 - f) * float(lost_day.max()),
        "batches_delayed": int(sum(1 for t in BATCH_UPLOAD_MIN if of[t] or of[min(T - 1, t + BATCH_WINDOW_MIN)])),
    }
    for name, (arr, cap) in (sync_sets or {}).items():
        b = lindley(arr, cap * (1.0 - of))
        dr = drain_times(b, arr, cap, intervals) if intervals else np.array([0.0])
        res[f"{name}_max_backlog_mb"] = float(b.max())
        res[f"{name}_max_drain_min"] = float(np.nanmax(dr)) if np.isfinite(dr).any() else 0.0
    return res


# ------------------------------------------------------------------------------------------------------------
# 4. Main
# ------------------------------------------------------------------------------------------------------------
def main():
    timings = {}
    plt = style()

    # ---- outages: draw #0 = the plotted semester, draws #0..N_MC-1 = Monte Carlo (same generator) ----------
    with Timer() as tm:
        sems = draw_outages(rng("s9_outages"), N_MC, OUT_PER_MONTH)
        sems_x2 = draw_outages(rng("s9_outages_rate_x2"), N_MC_SENS, 2 * OUT_PER_MONTH)
    timings["draw_outages"] = tm.s
    iv0 = sems[0]["intervals"]
    if not iv0:
        raise SystemExit("draw #0 has no outage - nothing to plot (not expected with mean 12)")
    O = mask_of(iv0)

    # ---- plotted semester: sampled demand, scans and the per-question outcome during outages ---------------
    with Timer() as tm:
        Q = rng("s9_demand").poisson(LAM_Q)
        S = rng("s9_scans").poisson(LAM_S)
        idx_out = np.flatnonzero(O)
        split = rng("s9_split").multinomial(Q[idx_out], [F_EDGE, W_EDGE, 1.0 - F_EDGE - W_EDGE])
        edge_ok = np.zeros(T, np.int64)
        edge_wrong = np.zeros(T, np.int64)
        deferred = np.zeros(T, np.int64)
        edge_ok[idx_out], edge_wrong[idx_out], deferred[idx_out] = split[:, 0], split[:, 1], split[:, 2]
        failed_cloud = np.where(O, Q, 0)
        assert int(edge_ok.sum() + edge_wrong.sum() + deferred.sum()) == int(failed_cloud.sum())

        # time until the WAN is back, for every outage minute (scan / ticket waits)
        ttr = np.zeros(T)
        for s, e in iv0:
            ttr[s:e] = e - np.arange(s, e) - 0.5  # arrivals mid-minute on average

        # sync queues
        a_h = sync_arrivals_mb(Q, S)
        b_h = lindley(a_h, DRAIN_MB_PER_MIN * (~O))
        dr_h = drain_times(b_h, a_h, DRAIN_MB_PER_MIN, iv0)
        b_h_low = lindley(a_h, DRAIN_MB_PER_MIN_LOW * (~O))
        dr_h_low = drain_times(b_h_low, a_h, DRAIN_MB_PER_MIN_LOW, iv0)
        a_h_arch = sync_arrivals_mb(Q, S, archive_copy=True)
        b_h_arch = lindley(a_h_arch, DRAIN_MB_PER_MIN * (~O))
        dr_h_arch = drain_times(b_h_arch, a_h_arch, DRAIN_MB_PER_MIN, iv0)
        a_c = cloud_only_queue_mb(S)
        b_c = lindley(a_c, DRAIN_MB_PER_MIN * (~O))
        dr_c = drain_times(b_c, a_c, DRAIN_MB_PER_MIN, iv0)
        assert (b_h >= 0).all() and (b_c >= 0).all()
        # outside outages the edge queue may be non-empty only during the short drains right after recovery
        drain_allow = sum(int(math.ceil(d)) + 1 for d in np.nan_to_num(dr_h, nan=MPD))
        up_nonempty = int(((b_h > 0) & ~O).sum())
        assert up_nonempty <= drain_allow, (up_nonempty, drain_allow)
    timings["plotted_semester"] = tm.s

    # ---- headline numbers for the plotted semester ---------------------------------------------------------
    q_total = int(Q.sum())
    q_out = int(failed_cloud.sum())
    n_ok, n_wrong, n_def = int(edge_ok.sum()), int(edge_wrong.sum()), int(deferred.sum())
    chat = {
        "questions_total": q_total, "questions_during_outages": q_out,
        "cloud_only": {"answered": q_total - q_out, "failed": q_out,
                       "answered_pct": 100 * (q_total - q_out) / q_total,
                       "responded_pct": 100 * (q_total - q_out) / q_total},
        "hybrid": {"answered": q_total - q_out + n_ok, "answered_at_edge_during_outages": n_ok,
                   "wrong_cached_answers_during_outages": n_wrong,
                   "try_later_with_ticket": n_def,
                   "answered_pct": 100 * (q_total - q_out + n_ok) / q_total,
                   "responded_pct": 100.0,
                   "edge_share_of_outage_questions_pct": 100 * n_ok / max(q_out, 1)},
    }
    bh_total = int(BH.sum())
    bh_out = int((BH & O).sum())
    s_total = int(S.sum())
    s_out = int(S[O].sum())

    # EarlyAlert weekly batch and cached-list age
    batches = []
    list_ready = [-MPD + BATCH_AT_MIN + BATCH_WINDOW_MIN]  # list from the Sunday before day 1
    for tu in BATCH_UPLOAD_MIN:
        tu2 = up_after(iv0, int(tu))
        td2 = up_after(iv0, tu2 + BATCH_WINDOW_MIN)
        on_time = int(tu) + BATCH_WINDOW_MIN
        batches.append({"sunday": day_label(int(tu)), "delay_min": td2 - on_time})
        list_ready.append(td2)
    list_ready = np.array(list_ready)
    bh_out_idx = np.flatnonzero(BH & O)
    ages_days = (bh_out_idx - list_ready[np.searchsorted(list_ready, bh_out_idx, side="right") - 1]) / MPD \
        if bh_out_idx.size else np.array([])

    # per-outage table
    rows = []
    for i, (s, e) in enumerate(iv0):
        sl = slice(s, e)
        rows.append({
            "outage": i + 1, "start_day": s // MPD + 1, "weekday": WEEKDAY[(s // MPD) % 7],
            "start": clock(s), "end": clock(e), "duration_min": e - s,
            "questions_affected": int(Q[sl].sum()), "hybrid_answered_at_edge": int(edge_ok[sl].sum()),
            "hybrid_wrong_cached": int(edge_wrong[sl].sum()), "hybrid_try_later_ticket": int(deferred[sl].sum()),
            "cloud_only_failed": int(Q[sl].sum()),
            "advisor_business_minutes_lost_cloud_only": int(BH[sl].sum()),
            "scans_delayed_cloud_only": int(S[sl].sum()),
            "hybrid_edge_backlog_mb_at_recovery": r(b_h[e - 1], 3),
            "hybrid_drain_s_at_18mbps": r(dr_h[i] * 60, 1),
            "hybrid_drain_s_at_4mbps": r(dr_h_low[i] * 60, 1),
            "cloud_only_scanner_queue_mb_at_recovery": r(b_c[e - 1], 3),
        })
    out_df = pd.DataFrame(rows)
    out_df.to_csv(TABLES / "s9_outages.csv", index=False)

    # zoom rule (fixed before looking): the outage that hit the most chatbot questions (ties -> earliest)
    z = int(out_df["questions_affected"].values.argmax())
    zs, ze = iv0[z]

    # worst day (most questions lost in the cloud-only design; ties -> earliest)
    lost_day = failed_cloud.reshape(DAYS, MPD).sum(1)
    wd = int(np.argmax(lost_day))
    wsl = slice(wd * MPD, (wd + 1) * MPD)
    q_day = int(Q[wsl].sum())
    worst_day = {
        "day": wd + 1, "weekday": WEEKDAY[wd % 7], "day_type": "weekend" if wd % 7 >= 5 else "weekday",
        "outage_minutes": int(O[wsl].sum()), "questions_that_day": q_day,
        "cloud_only_failed": int(lost_day[wd]), "cloud_only_failed_pct_of_day": 100 * lost_day[wd] / q_day,
        "hybrid_answered_at_edge": int(edge_ok[wsl].sum()), "hybrid_wrong_cached": int(edge_wrong[wsl].sum()),
        "hybrid_try_later_ticket": int(deferred[wsl].sum()),
        "hybrid_unanswered_pct_of_day": 100 * (deferred[wsl].sum() + edge_wrong[wsl].sum()) / q_day,
        "advisor_business_minutes_lost_cloud_only": int((BH & O)[wsl].sum()),
        "scans_delayed_cloud_only": int(S[wsl][O[wsl]].sum()),
    }

    # monthly availability vs targets (chatbot 99.5 % monthly, EarlyAlert 99 % business hours; SPEC)
    monthly = []
    for m in range(N_MONTHS):
        sl = slice(m * MONTH_DAYS * MPD, (m + 1) * MONTH_DAYS * MPD)
        qm, qo, ok = Q[sl].sum(), failed_cloud[sl].sum(), edge_ok[sl].sum()
        bm, bo = BH[sl].sum(), (BH & O)[sl].sum()
        monthly.append({"month": m + 1, "outage_min": int(O[sl].sum()),
                        "chat_cloud_only_answered_pct": 100 * (1 - qo / qm),
                        "chat_hybrid_answered_pct": 100 * (1 - (qo - ok) / qm),
                        "earlyalert_cloud_only_pct": 100 * (1 - bo / bm), "earlyalert_hybrid_pct": 100.0})

    # waits
    def wait_stats(counts):
        w = np.repeat(ttr[idx_out], counts[idx_out])
        return {"n": int(w.size), "median_min": r(np.median(w), 1) if w.size else None,
                "p95_min": r(np.percentile(w, 95), 1) if w.size else None,
                "max_min": r(w.max(), 1) if w.size else None}

    scan_wait = wait_stats(S)
    ticket_wait = wait_stats(deferred)

    # ---- Monte Carlo over N_MC semesters (expected demand) -------------------------------------------------
    with Timer() as tm:
        sync_sets = {"h18": (A_SYNC_EXP, DRAIN_MB_PER_MIN), "h4": (A_SYNC_EXP, DRAIN_MB_PER_MIN_LOW),
                     "harch": (A_SYNC_EXP_ARCH, DRAIN_MB_PER_MIN), "c18": (A_CLOUD_EXP, DRAIN_MB_PER_MIN)}
        mc = [eval_expected(sm["intervals"], sync_sets=sync_sets) for sm in sems]
    timings["monte_carlo"] = tm.s
    with Timer() as tm:
        mc_x2 = [eval_expected(sm["intervals"], sync_sets={"h18": (A_SYNC_EXP, DRAIN_MB_PER_MIN)})
                 for sm in sems_x2]
    timings["monte_carlo_rate_x2"] = tm.s

    def col(rows_, k):
        return np.array([x[k] for x in rows_], float)

    mc_out_min = col(mc, "outage_min")
    pct_draw0 = 100 * (np.mean(mc_out_min < mc_out_min[0]) + 0.5 * np.mean(mc_out_min == mc_out_min[0]))
    month_cloud = np.concatenate([x["chat_cloud_month"] for x in mc])
    month_hyb = np.concatenate([x["chat_hybrid_month"] for x in mc])
    month_ea = np.concatenate([x["ea_cloud_month"] for x in mc])
    all_drawn = np.concatenate([sm["durations_drawn"] for sm in sems])
    n_drawn = np.array([sm["n_drawn"] for sm in sems])
    s3_info = read_s3()
    s3_wan = s3_info["wan_availability_pct"]

    mc_summary = {
        "semesters": N_MC, "demand": "expected values per minute (no Poisson noise)",
        "outages_per_semester_drawn": q(n_drawn, nd=2), "outages_per_semester_after_merge": q(col(mc, "outages")),
        "outage_duration_drawn_min": {"median": r(np.median(all_drawn), 1),
                                      "p95": r(np.percentile(all_drawn, 95), 1), "mean": r(all_drawn.mean(), 1)},
        "outage_minutes_per_semester": q(mc_out_min, nd=1),
        "wan_availability_pct": q(col(mc, "wan_avail"), nd=3),
        "chatbot_answered_pct": {"cloud_only": q(col(mc, "chat_cloud"), nd=3),
                                 "hybrid": q(col(mc, "chat_hybrid"), nd=3)},
        "chatbot_questions_failed_cloud_only": q(col(mc, "chat_cloud_failed"), nd=0),
        "chatbot_questions_unanswered_hybrid": q(col(mc, "chat_hybrid_unanswered"), nd=0),
        "earlyalert_business_hours_pct": {"cloud_only": q(col(mc, "ea_cloud"), nd=3), "hybrid": 100.0},
        "libraryvision_on_time_pct": {"cloud_only": q(col(mc, "lv_cloud"), nd=3), "hybrid": 100.0},
        "months_below_chatbot_target_pct": {"target": 99.5,
                                            "cloud_only": r(100 * np.mean(month_cloud < 99.5), 1),
                                            "hybrid_answered": r(100 * np.mean(month_hyb < 99.5), 1),
                                            "hybrid_responded": 0.0},
        "months_below_earlyalert_target_pct": {"target": 99.0,
                                               "cloud_only": r(100 * np.mean(month_ea < 99.0), 1),
                                               "hybrid": 0.0},
        "worst_day_questions_failed_cloud_only": q(col(mc, "worst_day_failed"), nd=0),
        "worst_day_questions_unanswered_hybrid": q(col(mc, "worst_day_hybrid_unanswered"), nd=0),
        "semesters_with_a_delayed_weekly_batch_pct": r(100 * np.mean(col(mc, "batches_delayed") > 0), 1),
        "hybrid_max_backlog_mb": q(col(mc, "h18_max_backlog_mb"), ps=(50, 95, 100), nd=2),
        "hybrid_max_drain_s_at_drain_rate": q(60 * col(mc, "h18_max_drain_min"), ps=(50, 95, 100), nd=1),
        "hybrid_max_drain_s_at_low_rate": q(60 * col(mc, "h4_max_drain_min"), ps=(50, 95, 100), nd=1),
        "cloud_only_scanner_queue_max_mb": q(col(mc, "c18_max_backlog_mb"), ps=(50, 95, 100), nd=2),
        "draw0_percentile_of_outage_minutes": r(pct_draw0, 1),
        "s3_cross_check_wan_availability_pct": s3_wan,
    }

    # ---- sensitivity (expected values on the plotted semester's outages unless stated) ---------------------
    base_sync = {"h18": (A_SYNC_EXP, DRAIN_MB_PER_MIN)}
    sens_rows = []

    def add_row(name, res, f_used, note, backlog_key="h18"):
        sens_rows.append({
            "scenario": name, "edge_answer_share_f": r(f_used, 4),
            "chat_cloud_only_answered_pct": r(res["chat_cloud"], 3), "chat_hybrid_answered_pct": r(res["chat_hybrid"], 3),
            "questions_failed_cloud_only": ri(res["chat_cloud_failed"]),
            "questions_unanswered_hybrid": ri(res["chat_hybrid_unanswered"]),
            "worst_day_failed_cloud_only": ri(res["worst_day_failed"]),
            "hybrid_max_backlog_mb": r(res.get(f"{backlog_key}_max_backlog_mb"), 2),
            "hybrid_max_drain_s": r(60 * res[f"{backlog_key}_max_drain_min"], 1)
            if res.get(f"{backlog_key}_max_drain_min") is not None else None,
            "note": note})

    base_res = eval_expected(iv0, sync_sets=base_sync)
    add_row("Base (expected values, plotted semester's outages)", base_res, F_EDGE,
            "f from S8 (plain cache + FAQ pack); every outage question affected")
    for v in S8_INFO["variants"]:
        add_row(v["name"], eval_expected(iv0, f=v["f"], sync_sets=base_sync), v["f"], "read from S8 results")
    add_row("Planning value f = 0.60", eval_expected(iv0, f=PLANNING_F, sync_sets=base_sync), PLANNING_F,
            "task-brief fallback, NOT supported by S8" + (
                f" (S8 variants give {min([F_EDGE] + [v['f'] for v in S8_INFO['variants']]):.2f}-"
                f"{max([F_EDGE] + [v['f'] for v in S8_INFO['variants']]):.2f})" if S8_OK else ""))
    add_row(f"Only {int(ON_CAMPUS_SENS * 100)} % of questions from campus devices",
            eval_expected(iv0, p_on=ON_CAMPUS_SENS, sync_sets=base_sync), F_EDGE,
            "off-campus users on mobile data reach the cloud directly in both designs")
    exam_res = eval_expected(iv0, lam_q=LAM_Q_EXAM, sync_sets=base_sync)
    add_row("Exam calendar (midterm + final weeks x2.5, results day x4)", exam_res, F_EDGE,
            f"weeks at days {MIDTERM_IDX[0] + 1}-{MIDTERM_IDX[-1] + 1} and {FINAL_IDX[0] + 1}-{FINAL_IDX[-1] + 1}, "
            f"results day {RESULTS_IDX + 1} (invented placement)")
    med_keys = ("chat_cloud", "chat_hybrid", "chat_cloud_failed", "chat_hybrid_unanswered", "worst_day_failed",
                "h18_max_backlog_mb", "h18_max_drain_min")
    base_med = {k: float(np.median(col(mc, k))) for k in med_keys}
    add_row(f"Base rate ({OUT_PER_MONTH:g} per month), median semester", base_med, F_EDGE,
            f"median of {N_MC:,} simulated semesters (stream s9_outages) - the like-for-like baseline for the "
            "x2 row")
    x2 = {k: float(np.median(col(mc_x2, k))) for k in med_keys}
    add_row(f"Outage rate x2 ({2 * OUT_PER_MONTH:g} per month)", x2, F_EDGE,
            f"median of {N_MC_SENS:,} simulated semesters (stream s9_outages_rate_x2)")
    low_res = eval_expected(iv0, sync_sets={"h4": (A_SYNC_EXP, DRAIN_MB_PER_MIN_LOW)})
    add_row(f"Drain at {DRAIN_MBPS_LOW:g} Mbps (busy-time 5th percentile uplink)", low_res, F_EDGE,
            "only the sync drain changes", backlog_key="h4")
    arch_res = eval_expected(iv0, sync_sets={"harch": (A_SYNC_EXP_ARCH, DRAIN_MB_PER_MIN)})
    add_row(f"Sync also archives the {RESIZED_KB:g} KB resized copy of each scan", arch_res, F_EDGE,
            "only the sync volume changes", backlog_key="harch")
    sens_df = pd.DataFrame(sens_rows)
    sens_df.to_csv(TABLES / "s9_sensitivity.csv", index=False)

    # ---- availability table ---------------------------------------------------------------------------------
    unserved_q = {d: [] for d in DESIGNS}  # MC p5/p95 of the unserved share for the whiskers
    mc_unserved = {
        "TUF Assist": {"cloud_only": 100 - col(mc, "chat_cloud"), "hybrid": 100 - col(mc, "chat_hybrid")},
        "EarlyAlert dashboard": {"cloud_only": 100 - col(mc, "ea_cloud"), "hybrid": np.zeros(N_MC)},
        "LibraryVision tagging": {"cloud_only": 100 - col(mc, "lv_cloud"), "hybrid": np.zeros(N_MC)},
    }
    avail = {
        "TUF Assist": {"metric": "questions answered correctly when asked (request-weighted)",
                       "cloud_only": chat["cloud_only"]["answered_pct"], "hybrid": chat["hybrid"]["answered_pct"],
                       "unserved_count": {"cloud_only": q_out, "hybrid": n_def + n_wrong},
                       "unit": "questions", "target_pct": 99.5, "target_basis": "monthly (SPEC)"},
        "EarlyAlert dashboard": {"metric": "business-hour minutes the advisor risk list opens (Mon-Fri 09-17)",
                                 "cloud_only": 100 * (1 - bh_out / bh_total), "hybrid": 100.0,
                                 "unserved_count": {"cloud_only": bh_out, "hybrid": 0},
                                 "unit": "business-hour minutes", "target_pct": 99.0,
                                 "target_basis": "business hours (SPEC)"},
        "LibraryVision tagging": {"metric": "scans tagged without waiting for the WAN (scan-weighted)",
                                  "cloud_only": 100 * (1 - s_out / s_total), "hybrid": 100.0,
                                  "unserved_count": {"cloud_only": s_out, "hybrid": 0},
                                  "unit": "scans", "target_pct": None, "target_basis": "no target stated"},
    }
    months_below = {
        "TUF Assist": {"cloud_only": sum(m["chat_cloud_only_answered_pct"] < 99.5 for m in monthly),
                       "hybrid": sum(m["chat_hybrid_answered_pct"] < 99.5 for m in monthly)},
        "EarlyAlert dashboard": {"cloud_only": sum(m["earlyalert_cloud_only_pct"] < 99.0 for m in monthly),
                                 "hybrid": 0},
    }
    mc_months_below = {
        "TUF Assist": {"cloud_only": mc_summary["months_below_chatbot_target_pct"]["cloud_only"],
                       "hybrid": mc_summary["months_below_chatbot_target_pct"]["hybrid_answered"]},
        "EarlyAlert dashboard": {"cloud_only": mc_summary["months_below_earlyalert_target_pct"]["cloud_only"],
                                 "hybrid": 0.0},
    }
    tab = []
    for svc, a in avail.items():
        for d in DESIGNS:
            u = mc_unserved[svc][d]
            tab.append({"service": svc, "metric": a["metric"], "design": DESIGN_LABEL[d],
                        "availability_pct": r(a[d], 3), "unserved_pct": r(100 - a[d], 3),
                        "unserved_count": int(a["unserved_count"][d]), "unserved_unit": a["unit"],
                        "mc_p5_availability_pct": r(100 - np.percentile(u, 95), 3),
                        "mc_median_availability_pct": r(100 - np.percentile(u, 50), 3),
                        "mc_p95_availability_pct": r(100 - np.percentile(u, 5), 3),
                        "target_pct": a["target_pct"], "target_basis": a["target_basis"],
                        "months_below_target_this_semester": months_below.get(svc, {}).get(d),
                        "mc_months_below_target_pct": mc_months_below.get(svc, {}).get(d),
                        "note": ("hybrid 100 % = unaffected by WAN outages (edge-server failures not modelled)"
                                 if d == "hybrid" and a[d] >= 100 else "")})
            unserved_q[d].append([r(np.percentile(u, 5), 3), r(np.percentile(u, 95), 3)])
    tab.append({"service": "TUF Assist (any reply)", "metric": "questions that got any reply, incl. 'try later'",
                "design": DESIGN_LABEL["cloud_only"], "availability_pct": r(chat["cloud_only"]["responded_pct"], 3),
                "unserved_pct": r(100 - chat["cloud_only"]["responded_pct"], 3), "unserved_count": q_out,
                "unserved_unit": "questions", "note": "connection error during outages"})
    tab.append({"service": "TUF Assist (any reply)", "metric": "questions that got any reply, incl. 'try later'",
                "design": DESIGN_LABEL["hybrid"], "availability_pct": 100.0, "unserved_pct": 0.0,
                "unserved_count": 0, "unserved_unit": "questions",
                "note": f"{n_def:,} got 'try later' + ticket; {n_wrong:,} got a wrong cached answer"})
    tab.append({"service": "Telemetry / log sync", "metric": "events lost (all queued at the edge, then synced)",
                "design": DESIGN_LABEL["cloud_only"], "availability_pct": None, "unserved_pct": None,
                "unserved_count": None, "unserved_unit": "events",
                "note": "n/a: no campus-side processing to log; campus requests simply fail"})
    tab.append({"service": "Telemetry / log sync", "metric": "events lost (all queued at the edge, then synced)",
                "design": DESIGN_LABEL["hybrid"], "availability_pct": 100.0, "unserved_pct": 0.0,
                "unserved_count": 0, "unserved_unit": "events",
                "note": f"delayed, not lost: max backlog {b_h.max():.1f} MB, drained in "
                        f"{np.nanmax(dr_h) * 60:.0f} s at {DRAIN_MBPS:g} Mbps"})
    avail_df = pd.DataFrame(tab)
    for c_ in ("unserved_count", "months_below_target_this_semester"):
        avail_df[c_] = avail_df[c_].astype("Int64")
    avail_df.to_csv(TABLES / "s9_availability.csv", index=False)

    # ---- figures -------------------------------------------------------------------------------------------
    with Timer() as tm:
        fig_timeline, zoom_data = plot_timeline(plt, iv0, out_df, z, Q, edge_ok, edge_wrong, deferred, O)
        savefig(fig_timeline, "s9_outage_timeline")
        plt.close(fig_timeline)
        fig_av = plot_availability(plt, avail, unserved_q)
        savefig(fig_av, "s9_availability")
        plt.close(fig_av)
    timings["figures"] = tm.s

    # ---- payload -------------------------------------------------------------------------------------------
    durs0 = np.array([e - s for s, e in iv0])
    outage_summary = {
        "draws_before_merge": sems[0]["n_drawn"], "count": len(iv0), "total_minutes": int(durs0.sum()),
        "total_hours": r(durs0.sum() / 60, 2), "mean_min": r(durs0.mean(), 1), "median_min": r(np.median(durs0), 1),
        "longest_min": int(durs0.max()), "shortest_min": int(durs0.min()),
        "wan_availability_pct": r(100 * (1 - durs0.sum() / T), 3),
        "outage_minutes_in_business_hours": bh_out, "outage_minutes_in_scanning_hours": int((SCAN_ON & O).sum()),
        "percentile_of_outage_minutes_among_mc_semesters": r(pct_draw0, 1),
    }
    max_bh = float(b_h.max())
    max_dr = float(np.nanmax(dr_h))
    longest_i = int(np.argmax(durs0))
    sync = {
        "drain_rate_mbps": DRAIN_MBPS, "drain_capacity_mb_per_min": r(DRAIN_MB_PER_MIN, 2),
        "arrival_mb_per_min_expected": {
            "mean": r(A_SYNC_EXP.mean(), 4),
            "weekday_peak_minute": r(A_SYNC_EXP[:MPD].max(), 4),  # day 1 is a Monday: no feature file
            "night_minimum": r(A_SYNC_EXP.min(), 4),
            "components_mb_per_min_at_weekday_peak": {
                "chat_logs": r(LAM_Q[:MPD].max() * LOG_KB_PER_QUESTION * KB / MB, 4),
                "platform_telemetry": r(PLATFORM_KB_PER_MIN * KB / MB, 4),
                "libraryvision_tag_records": r(IMAGES_PER_DAY / (SCANNING[1] - SCANNING[0]) * TAG_KB_PER_SCAN
                                               * KB / MB, 4)},
            "weekly_feature_file_mb": r(FEATURE_FILE_MB, 2),
            "per_day_mb_weekday": r(A_SYNC_EXP[:MPD].sum(), 1)},
        "hybrid_max_backlog_mb": r(max_bh, 2),
        "hybrid_max_backlog_outage": int(np.argmax([b_h[e - 1] for s, e in iv0]) + 1),
        "hybrid_max_drain_s": r(max_dr * 60, 1), "hybrid_max_drain_min": r(max_dr, 3),
        "hybrid_drain_s_per_outage": {"median": r(np.nanmedian(dr_h) * 60, 1), "max": r(max_dr * 60, 1)},
        "longest_outage_backlog_mb": r(b_h[iv0[longest_i][1] - 1], 2),
        "at_low_drain_rate": {"drain_rate_mbps": DRAIN_MBPS_LOW, "max_backlog_mb": r(b_h_low.max(), 2),
                              "max_drain_s": r(np.nanmax(dr_h_low) * 60, 1)},
        "with_archive_copy_of_scans": {"extra_kb_per_scan": RESIZED_KB, "max_backlog_mb": r(b_h_arch.max(), 2),
                                       "max_drain_s": r(np.nanmax(dr_h_arch) * 60, 1)},
        "events_lost": 0,
        "tickets_queued": n_def,
        "ticket_wait_until_wan_back_min": ticket_wait,
        "ticket_replay_after_recovery": {
            "worst_outage_tickets": int(out_df["hybrid_try_later_ticket"].max()),
            "l4_replica_minutes_at_capacity": r(out_df["hybrid_try_later_ticket"].max() / L4_RPM, 1),
            "semester_tickets_l4_replica_minutes": r(n_def / L4_RPM, 1),
            "basis": f"one L4 replica answers ~{L4_RPM:g} requests/min (assumptions.json, illustrative)"},
        "cloud_only_scanner_queue": {"max_mb": r(b_c.max(), 2), "max_drain_s": r(np.nanmax(dr_c) * 60, 1),
                                     "per_scan_kb": RESIZED_KB},
    }
    ea = {
        "business_hour_minutes": bh_total, "cloud_only_minutes_lost": bh_out,
        "cloud_only_availability_pct": 100 * (1 - bh_out / bh_total),
        "hybrid_read_only_list_availability_pct": 100.0,
        "on_demand_rescoring_availability_pct_both_designs": 100 * (1 - bh_out / bh_total),
        "hybrid_cached_list_age_days_during_outages": {
            "median": r(np.median(ages_days), 2) if ages_days.size else None,
            "max": r(ages_days.max(), 2) if ages_days.size else None},
        "weekly_batches": len(batches),
        "weekly_batches_delayed": sum(1 for b in batches if b["delay_min"] > 0),
        "delays_min": [b for b in batches if b["delay_min"] > 0],
    }
    lv = {
        "scans_total": s_total, "scans_during_outages": s_out,
        "cloud_only_on_time_pct": 100 * (1 - s_out / s_total), "hybrid_on_time_pct": 100.0,
        "cloud_only_tagging_delay_min": scan_wait,
        "edge_headroom_note": (f"S3 measured INT8 MobileNetV3-small at {s3_info['edge_int8_ms']:.2f} ms per image on "
                               "a 4-thread laptop proxy of the edge server (measured on a MacBook Air M2 laptop); "
                               f"{IMAGES_PER_DAY / (SCANNING[1] - SCANNING[0]):.2f} scans/min is far below that "
                               "capacity") if s3_info["edge_int8_ms"] else "S3 result not available",
    }
    zoom_info = {"rule": "the outage that hit the most chatbot questions in the plotted semester (ties -> earliest)",
                 "outage": z + 1, "start": f"{day_label(zs)} {clock(zs)}", "end": end_label(ze),
                 "duration_min": ze - zs, **{k: rows[z][k] for k in ("questions_affected", "hybrid_answered_at_edge",
                                                                     "hybrid_wrong_cached",
                                                                     "hybrid_try_later_ticket")},
                 "hybrid_edge_backlog_mb_at_recovery": rows[z]["hybrid_edge_backlog_mb_at_recovery"],
                 "hybrid_drain_s": rows[z]["hybrid_drain_s_at_18mbps"]}

    results = {
        "semester": {"days": DAYS, "minutes": T, "starts_on": "Monday",
                     "questions_total": q_total, "questions_expected": r(LAM_Q.sum(), 0),
                     "questions_per_weekday_expected": r(LAM_Q[:MPD].sum(), 1),
                     "questions_per_weekend_day_expected": r(LAM_Q[5 * MPD:6 * MPD].sum(), 1),
                     "peak_questions_per_min_weekday": r(LAM_Q[:MPD].max(), 2),
                     "trough_to_peak_ratio": r(LAM_Q[:MPD].min() / LAM_Q[:MPD].max(), 3),
                     "scans_total": s_total, "business_hour_minutes": bh_total},
        "outages": outage_summary,
        "outage_list": rows,
        "chatbot": chat,
        "earlyalert": ea,
        "libraryvision": lv,
        "sync": sync,
        "availability": {svc: {"metric": a["metric"], "cloud_only_pct": r(a["cloud_only"], 3),
                               "hybrid_pct": r(a["hybrid"], 3), "unserved": {d: int(a["unserved_count"][d])
                                                                             for d in DESIGNS},
                               "unit": a["unit"], "target_pct": a["target_pct"]} for svc, a in avail.items()},
        "worst_day": worst_day,
        "zoomed_outage": zoom_info,
        "monthly": monthly,
        "monte_carlo": mc_summary,
        "sensitivity": sens_rows,
        "validation": {
            "weekday_expected_questions": r(LAM_Q[:MPD].sum(), 6),
            "weekday_target": WEEKDAY_QUESTIONS,
            "outcome_conservation_ok": True,
            "mc_mean_outages_per_semester_drawn": r(n_drawn.mean(), 3),
            "expected_outages_per_semester": OUT_PER_MONTH * DAYS / MONTH_DAYS,
            "drawn_duration_median_vs_assumption": [r(np.median(all_drawn), 1), OUT_MED],
            "drawn_duration_p95_vs_assumption": [r(np.percentile(all_drawn, 95), 1), A_OUT_DUR["value"]["p95"]],
            "mc_mean_wan_availability_pct": r(col(mc, "wan_avail").mean(), 3),
            "s3_wan_availability_pct": s3_wan,
            "edge_queue_empty_at_semester_end": bool(b_h[-1] == 0.0),
        },
    }

    # ---- chart data (native rebuild in PowerPoint / HTML) ---------------------------------------------------
    svc_names = list(avail.keys())
    chart_data = {
        "s9_availability": {
            "type": "grouped bar", "categories": svc_names,
            "category_metric": [avail[s]["metric"] for s in svc_names],
            "series": [DESIGN_LABEL[d] for d in DESIGNS],
            "colors": {DESIGN_LABEL["cloud_only"]: PALETTE["slate"], DESIGN_LABEL["hybrid"]: PALETTE["red"]},
            "plotted_value": "unserved_pct (bars start at zero); availability_pct printed on each bar",
            "unserved_pct": {DESIGN_LABEL[d]: [r(100 - avail[s][d], 3) for s in svc_names] for d in DESIGNS},
            "availability_pct": {DESIGN_LABEL[d]: [r(avail[s][d], 3) for s in svc_names] for d in DESIGNS},
            "whisker_unserved_pct_p5_p95": {DESIGN_LABEL[d]: unserved_q[d] for d in DESIGNS},
            "whisker_meaning": f"5th-95th percentile over {N_MC:,} simulated semesters",
            "target_unserved_allowance_pct": [r(100 - avail[s]["target_pct"], 2) if avail[s]["target_pct"] else None
                                              for s in svc_names],
            "caveat": "Only campus WAN outages are modelled; hybrid 100 % = unaffected by WAN outages. "
                      "Cloud-only 'all questions fail' is an upper bound.",
        },
        "s9_outage_timeline": {
            "strip": {"x_unit": "days since semester start (0-120; day 1 = 0 to 1)", "y_unit": "outage length (min)",
                      "outage_start_days_since_start": [r(s / MPD, 3) for s, e in iv0],
                      "outage_start_day_number": [int(s // MPD + 1) for s, e in iv0],
                      "outage_duration_min": [int(e - s) for s, e in iv0],
                      "outage_questions_affected": [int(x) for x in out_df["questions_affected"]],
                      "zoomed_outage_index": z,
                      "daily_questions": [int(x) for x in Q.reshape(DAYS, MPD).sum(1)],
                      "daily_outage_minutes": [int(x) for x in O.reshape(DAYS, MPD).sum(1)]},
            "zoom": zoom_data,
        },
        "monthly_answered_pct": {"months": [m["month"] for m in monthly],
                                 "Cloud-only": [r(m["chat_cloud_only_answered_pct"], 3) for m in monthly],
                                 "Hybrid": [r(m["chat_hybrid_answered_pct"], 3) for m in monthly],
                                 "target": 99.5},
        "chatbot_semester_split": {"categories": ["answered (WAN up)", "answered at edge", "wrong cached answer",
                                                  "try later + ticket", "failed"],
                                   "Cloud-only": [q_total - q_out, 0, 0, 0, q_out],
                                   "Hybrid": [q_total - q_out, n_ok, n_wrong, n_def, 0]},
        "sensitivity": {"scenarios": [x["scenario"] for x in sens_rows],
                        "chat_cloud_only_answered_pct": [x["chat_cloud_only_answered_pct"] for x in sens_rows],
                        "chat_hybrid_answered_pct": [x["chat_hybrid_answered_pct"] for x in sens_rows]},
    }

    # ---- findings, limitations, labels -----------------------------------------------------------------------
    m_cloud = mc_summary["months_below_chatbot_target_pct"]["cloud_only"]
    m_hyb = mc_summary["months_below_chatbot_target_pct"]["hybrid_answered"]
    key_findings = [
        (f"One simulated semester had {len(iv0)} WAN outages totalling {int(durs0.sum()):,} min (longest "
         f"{int(durs0.max())} min; WAN up {100 * (1 - durs0.sum() / T):.2f} %), a "
         f"{'worse' if pct_draw0 > 50 else 'better'}-than-median draw at the {pct_draw0:.0f}th percentile of "
         f"{N_MC:,} simulated semesters (median {np.median(mc_out_min):,.0f} min)."),
        (f"TUF Assist: cloud-only lost all {q_out:,} questions asked during outages; the hybrid edge answered "
         f"{n_ok:,} of them ({100 * n_ok / max(q_out, 1):.0f} %, S8 f = {F_EDGE:.2f}), {n_wrong:,} got a wrong cached "
         f"answer and {n_def:,} a 'try later' + ticket, so {chat['cloud_only']['answered_pct']:.2f} % vs "
         f"{chat['hybrid']['answered_pct']:.2f} % of questions were answered (median semester "
         f"{mc_summary['chatbot_answered_pct']['cloud_only']['p50']:.2f} % vs "
         f"{mc_summary['chatbot_answered_pct']['hybrid']['p50']:.2f} %)."),
        (f"EarlyAlert advisors lost {bh_out:,} business-hour minutes in cloud-only "
         f"({100 * (1 - bh_out / bh_total):.2f} %) and none in hybrid, which shows the cached weekly risk list"
         + (f" (up to {ages_days.max():.1f} days old)" if ages_days.size else "")
         + f"; LibraryVision delayed {s_out:,} scans in cloud-only"
         + (f" (median wait {scan_wait['median_min']:.0f} min)" if scan_wait["n"] else "")
         + " and none at the edge."),
        (f"Worst day ({WEEKDAY[wd % 7]}, day {wd + 1}, {worst_day['outage_minutes']} outage minutes): cloud-only "
         f"failed {worst_day['cloud_only_failed']:,} questions ({worst_day['cloud_only_failed_pct_of_day']:.0f} % "
         f"of the day); hybrid answered {worst_day['hybrid_answered_at_edge']:,} at the edge and deferred "
         f"{worst_day['hybrid_try_later_ticket']:,}."),
        (f"The edge sync queue peaked at {max_bh:.1f} MB (~{sync['arrival_mb_per_min_expected']['mean']:.2f} "
         f"MB/min of logs, metrics and tag records) and drained in {max_dr * 60:.0f} s at {DRAIN_MBPS:g} Mbps "
         f"({np.nanmax(dr_h_low) * 60:.0f} s at {DRAIN_MBPS_LOW:g} Mbps), with no data lost."),
        (f"Over {N_MC:,} semesters, {m_cloud:.0f} % of 30-day months miss the 99.5 % chatbot target in cloud-only "
         f"and {m_hyb:.0f} % in hybrid counting correct answers only (0 % if the degraded reply counts); "
         f"EarlyAlert misses 99 % in {mc_summary['months_below_earlyalert_target_pct']['cloud_only']:.0f} % of "
         f"cloud-only months."),
    ]
    limitations = [
        "Only campus WAN outages are modelled: the hybrid '100 %' means 'unaffected by WAN outages'; failures of "
        "the edge server itself (power, disk, upgrades), cloud-region incidents and partial link degradation are "
        "not simulated, and clients must be able to bypass the edge to the cloud or it becomes a new single point "
        "of failure.",
        f"'Every question fails' in cloud-only is the task-given rule and an upper bound: students off campus on "
        f"mobile data could still reach a cloud endpoint (the {ON_CAMPUS_SENS * 100:.0f} % on-campus sensitivity "
        f"shrinks both designs' losses by the same factor). The hybrid number is conservative because S8's edge "
        f"share counts only cache and FAQ-pack matches, not the small fallback LLM.",
        "Outages are Poisson with uniform start times and lognormal lengths from assumptions.json, not measured "
        "campus data; real outages may cluster (fibre cuts in working hours, maintenance at night). The plotted "
        "semester is one random draw; the Monte Carlo gives the spread.",
        f"Demand, scans and sync volumes are synthetic estimates ({LOG_KB_PER_QUESTION:g} KB of edge records per "
        f"question, {PLATFORM_KB_PER_MIN:g} KB/min of platform telemetry, {TAG_KB_PER_SCAN:g} KB tag record per "
        f"scan); exam weeks and the results day appear only as a sensitivity because their dates would be invented.",
        "Degraded mode assumes the edge can validate existing sign-ins offline (cached SSO keys) and that queued "
        "tickets are replayed to the cloud after recovery; new logins during an outage and helpdesk workload are "
        "not modelled.",
    ]
    labels = {
        "measured_on_laptop": ["script runtime (S9 itself has no timing benchmark)",
                               "context only, read from S3: edge INT8 inference time per image, measured on a "
                               "MacBook Air M2 laptop (local) - quoted in results.libraryvision.edge_headroom_note"],
        "computed_in_s8_on_synthetic_data": [f"edge answer share f = {F_EDGE:.4f} and wrong-answer share "
                                             f"{W_EDGE:.4f} during outages" + ("" if S8_OK else " (FALLBACK)")],
        "modelled_assumption": ["outage count, timing and duration", "chatbot demand per minute",
                                "scan arrivals", "business hours", "sync volumes and drain rate",
                                "availability, failed / deferred questions, backlog and drain times (all derived "
                                "from the above)"],
        "illustrative": [f"L4 replica capacity {L4_RPM:g} requests/min, used only for the ticket replay estimate"],
        "prices": "none used in S9",
        "statement": "Modelled results from synthetic data and stated assumptions - not measurements of a real "
                     "campus network or cloud deployment.",
    }
    assumptions_used = {
        "scenario.students": A_STUDENTS,
        "chatbot_traffic.questions_per_student_per_weekday": A_QPS,
        "chatbot_traffic.weekend_factor": A_WEEKEND,
        "chatbot_traffic.diurnal_profile_note": A_DIURNAL,
        "chatbot_traffic.exam_week_factor (sensitivity only)": A_EXAM,
        "chatbot_traffic.results_day_factor (sensitivity only)": A_RESULTS_DAY,
        "network.wan_outages_per_month": A_OUT_RATE,
        "network.wan_outage_duration_min": A_OUT_DUR,
        "network.uplink_per_device_mbps (drain rate: median; sensitivity: p95_low)": A_UPLINK,
        "images.images_per_day": A_IMAGES,
        "images.edge_resized_kb (cloud-only scan queue; archive sensitivity)": A_RESIZED_KB,
        "llm_serving.l4_replica_capacity_rpm (ticket replay estimate)": A_L4_RPM,
    }
    extra = [
        {"name": "semester_calendar", "value": f"{DAYS} days at 1-minute resolution, day 1 = Monday, months = "
                                               f"{N_MONTHS} x {MONTH_DAYS} days", "status": "assumption"},
        {"name": "diurnal_shape_hourly", "value": [float(x) for x in HOURLY_SHAPE],
         "status": "assumption", "note": "relative questions per clock hour (00-23), linear between hour centres; "
                                         f"scaled so a weekday = {WEEKDAY_QUESTIONS:,.0f} questions"},
        {"name": "demand_noise", "value": "Poisson count per minute (plotted semester); expected values in the "
                                          "Monte Carlo and sensitivity", "status": "assumption"},
        {"name": "outage_timing", "value": "start minute uniform over the semester; duration rounded to whole "
                                           "minutes (>= 1); overlapping or back-to-back outages merged",
         "status": "assumption"},
        {"name": "outage_scope", "value": "an outage cuts every campus device off the cloud (both upstream links "
                                          "down); in the base case every chatbot question is affected",
         "status": "assumption (task-given behaviour)"},
        {"name": "business_hours", "value": "Mon-Fri 09:00-17:00 (EarlyAlert 99 % business-hours target)",
         "status": "assumption"},
        {"name": "scanning_hours", "value": f"{IMAGES_PER_DAY:,.0f} scans per day, every day, Poisson over "
                                            "09:00-17:00 (8-h day as in S3; S3's outage count spread scans over "
                                            "24 h, so scan counts differ)",
         "status": "assumption"},
        {"name": "earlyalert_batch", "value": "weekly feature upload + batch Sunday 02:00, 30-min window; list "
                                              "download to the edge at 02:30; delayed while the WAN is down",
         "status": "assumption (SPEC timing)"},
        {"name": "edge_records_per_question_kb", "value": LOG_KB_PER_QUESTION, "status": "assumption",
         "note": "gateway access log + cache lookup + PII-redacted interaction log or ticket (JSON)"},
        {"name": "platform_telemetry_kb_per_min", "value": PLATFORM_KB_PER_MIN, "status": "assumption",
         "note": "~3,000 metric series every 15 s at ~10 B/sample compressed (~120 KB/min) + system logs"},
        {"name": "tag_record_kb_per_scan", "value": TAG_KB_PER_SCAN, "status": "assumption",
         "note": "S3: the edge path sends no image bytes over the WAN; archiving the resized copy is a sensitivity"},
        {"name": "weekly_feature_file_mb", "value": r(FEATURE_FILE_MB, 2), "status": "assumption",
         "note": f"{STUDENTS:,} students x {FEATURES_PER_STUDENT} features x {BYTES_PER_FEATURE} B"},
        {"name": "drain_rate", "value": f"{DRAIN_MBPS:g} Mbps = {DRAIN_MB_PER_MIN:.0f} MB/min (median per-device "
                                        f"uplink share, as S3's drain rate); 0 while the WAN is down",
         "status": "assumption"},
        {"name": "cloud_only_libraryvision_path", "value": f"scanner resizes and uploads the {RESIZED_KB:g} KB copy "
                                                           "to a cloud GPU (S3 path D); during outages scans wait "
                                                           "on the scanner",
         "status": "assumption"},
        {"name": "hybrid_wrong_answers", "value": r(W_EDGE, 5), "status": "computed in S8",
         "note": "counted as NOT answered"},
        {"name": "ticket_handling", "value": "deferred questions are queued at the edge and replayed to the cloud "
                                             "RAG after recovery (low-confidence ones go to the helpdesk)",
         "status": "assumption (design choice)"},
        {"name": "sensitivity_settings", "value": {"on_campus_share": ON_CAMPUS_SENS,
                                                   "exam_calendar": {"midterm_days": [MIDTERM_IDX[0] + 1,
                                                                                      MIDTERM_IDX[-1] + 1],
                                                                     "final_days": [FINAL_IDX[0] + 1,
                                                                                    FINAL_IDX[-1] + 1],
                                                                     "results_day": RESULTS_IDX + 1},
                                                   "outage_rate_x2_semesters": N_MC_SENS,
                                                   "planning_f": PLANNING_F},
         "status": "assumption"},
        {"name": "monte_carlo_semesters", "value": N_MC, "status": "simulation setting"},
    ]
    setup = {
        "designs": {
            "cloud_only": "every AI service runs in the cloud region; campus devices call it over the campus WAN",
            "hybrid": "our design: campus edge server (semantic cache + offline FAQ pack, cached EarlyAlert risk "
                      "list, LibraryVision INT8 model, store-and-forward queue) in front of the same cloud services"},
        "metric_definitions": {
            "TUF Assist": "answered share = questions that got a correct answer when asked / all questions "
                          "(request-weighted); wrong cached answers and 'try later' count as NOT answered; "
                          "'responded' (any reply incl. try-later) reported separately",
            "EarlyAlert dashboard": "share of business-hour minutes (Mon-Fri 09:00-17:00) in which advisors can "
                                    "open the risk list; hybrid's cached read-only list counts as available; "
                                    "on-demand re-scoring reported separately",
            "LibraryVision tagging": "share of scans tagged without waiting for the WAN (scan-weighted)",
            "Telemetry / log sync": "events lost, backlog at the edge, drain time after recovery",
            "targets": "TUF Assist 99.5 % monthly; EarlyAlert 99 % business hours (SPEC)",
            "fixed_before_results": True},
        "assumptions_used": assumptions_used,
        "from_s8": {"edge_answer_share_f": F_EDGE, "wrong_answer_share": W_EDGE, "source": S8_INFO["source"],
                    "status": "computed in S8 on synthetic questions" if S8_OK else "fallback (not supported)",
                    "note": S8_INFO["note"], "per_window_p10_p50_p90": S8_INFO.get("per_window_answerable_p10_p50_p90"),
                    "variants_used_in_sensitivity": S8_INFO["variants"]},
        "derived": {"outage_duration_lognormal_sigma": r(OUT_SIGMA, 4),
                    "sigma_method": "ln(p95/median)/1.645 (as S3)",
                    "expected_outages_per_semester": OUT_PER_MONTH * DAYS / MONTH_DAYS,
                    "drain_capacity_mb_per_min": r(DRAIN_MB_PER_MIN, 2),
                    "drain_capacity_mb_per_min_low": r(DRAIN_MB_PER_MIN_LOW, 2)},
        "extra_assumptions": extra,
        "simulation": {"resolution_min": 1, "steps": T, "plotted_semester": "draw #0 of rng stream s9_outages",
                       "rng_streams": ["s9_outages", "s9_outages_rate_x2", "s9_demand", "s9_scans", "s9_split"],
                       "queue_model": "Lindley recursion B_t = max(0, B_t-1 + a_t - c_t), c_t = 0 during outages; "
                                      "drain time with a fractional last minute"},
        "machine": machine_info(),
    }

    runtime = time.perf_counter() - T0
    results["runtime_s"] = r(runtime, 1)
    payload = {
        "title": "S9 - Campus WAN outages: service availability, cloud-only vs hybrid edge-cloud",
        "question": "When the campus internet link goes down, which AI services still work under a cloud-only "
                    "design and under our hybrid edge-cloud design, how many chatbot questions are answered vs "
                    "lost, and how big is the store-and-forward backlog and how long does it take to sync?",
        "setup": setup,
        "results": results,
        "chart_data": chart_data,
        "figures": ["s9_outage_timeline", "s9_availability"],
        "tables": ["s9_availability", "s9_outages", "s9_sensitivity"],
        "key_findings": key_findings,
        "limitations": limitations,
        "labels": labels,
        "runtime_s": r(runtime, 1),
        "timings_s": {k: r(v, 2) for k, v in timings.items()},
    }
    save_result(KEY, clean(payload))
    print(f"[{KEY}] done in {runtime:.1f} s")
    for f_ in key_findings:
        print(" -", f_)


# ------------------------------------------------------------------------------------------------------------
# 5. Figures
# ------------------------------------------------------------------------------------------------------------
def plot_timeline(plt, iv0, out_df, z, Q, edge_ok, edge_wrong, deferred, O):
    fig = plt.figure(figsize=(7.5, 4.3))
    gs = fig.add_gridspec(2, 1, height_ratios=[1.0, 1.45], hspace=0.62)
    ax1 = fig.add_subplot(gs[0])
    ax2 = fig.add_subplot(gs[1])

    # (a) semester strip: one stem per outage at its start, height = length
    starts = np.array([s / MPD for s, e in iv0])
    durs = np.array([e - s for s, e in iv0], float)
    colors = [PALETTE["ink"] if i == z else PALETTE["slate"] for i in range(len(iv0))]
    ax1.vlines(starts, 0, durs, colors=colors, lw=1.6)
    ax1.scatter(starts, durs, s=16, c=colors, zorder=3)
    ax1.set_xlim(0, DAYS)
    ax1.set_ylim(0, durs.max() * 1.32)
    ax1.set_xticks([0, 20, 40, 60, 80, 100, 120])
    ax1.set_xlabel("Days since semester start", fontsize=8.5, labelpad=1)
    ax1.set_ylabel("Outage length\n(min)", fontsize=8.5)
    ax1.tick_params(labelsize=8)
    ax1.grid(axis="x", visible=False)
    ax1.set_title("Campus WAN outages in one simulated semester", loc="left", fontsize=11)
    lab = {z: f"zoomed below ({int(durs[z])} min)"}
    li = int(np.argmax(durs))
    if li != z:
        lab[li] = f"longest: {int(durs[li])} min"
    for i, txt in lab.items():
        ha = "left" if starts[i] < DAYS * 0.8 else "right"
        dx = 1.2 if ha == "left" else -1.2
        ax1.annotate(txt, (starts[i], durs[i]), xytext=(starts[i] + dx, durs[i] + durs.max() * 0.08),
                     fontsize=7.5, color=PALETTE["ink"], ha=ha)
    total = int(durs.sum())
    ax1.text(0.005, 0.97, f"{len(iv0)} outages · {total:,} min in total · WAN up {100 * (1 - total / T):.2f} %",
             transform=ax1.transAxes, ha="left", va="top", fontsize=8, color=PALETTE["slate"])

    # (b) zoom on one outage
    zs, ze = iv0[z]
    dur = ze - zs
    pad = max(30, int(round(0.15 * dur)))
    w0, w1 = max(0, zs - pad), min(T, ze + pad)
    span = w1 - w0
    binm = 1 if span <= 150 else (5 if span <= 750 else 10)
    edges = np.arange(w0, w1 + 1, binm)
    if edges[-1] < w1:
        edges = np.append(edges, w1)

    def binned(arr):
        sums = np.add.reduceat(arr[w0:w1].astype(float), edges[:-1] - w0)
        return sums / np.diff(edges)  # per minute

    tq, tok, twr, tdf = binned(Q), binned(edge_ok), binned(edge_wrong), binned(deferred)
    x = edges[:-1]
    wid = np.diff(edges) * 0.92
    ax2.axvspan(zs, ze, color=PALETTE["panel"], zorder=0, lw=0)
    ax2.bar(x, tok, width=wid, align="edge", color=PALETTE["edge"], label="answered at the edge", zorder=2)
    ax2.bar(x, twr, width=wid, bottom=tok, align="edge", color=PALETTE["ink"], label="wrong cached answer", zorder=2)
    ax2.bar(x, tdf, width=wid, bottom=tok + twr, align="edge", color=PALETTE["grey1"],
            label="'try later' + ticket", zorder=2)
    ax2.step(np.append(x, edges[-1]), np.append(tq, tq[-1]), where="post", color=PALETTE["ink"], lw=1.1,
             label="all questions (all fail in cloud-only)", zorder=3)
    ax2.set_xlim(w0, w1)
    ax2.set_ylim(0, max(tq.max(), 0.5) * 1.55)
    # clock ticks
    step = 15 if span <= 180 else (30 if span <= 360 else (60 if span <= 900 else 120))
    first = int(math.ceil(w0 / step) * step)
    ticks = np.arange(first, w1 + 1, step)
    ax2.set_xticks(ticks)
    ax2.set_xticklabels([clock(t) for t in ticks], fontsize=8)
    ax2.tick_params(axis="y", labelsize=8)
    ax2.set_ylabel("Questions per minute" + (f"\n({binm}-min bins)" if binm > 1 else ""), fontsize=8.5)
    ax2.grid(axis="x", visible=False)
    r_ = out_df.iloc[z]
    qa = int(r_["questions_affected"])
    end_day = (ze - 1) // MPD
    end_txt = clock(ze) if end_day == zs // MPD else f"day {end_day + 1} {clock(ze)}"
    ax2.set_title(f"Zoom: outage {z + 1}, {day_label(zs)} {clock(zs)} to {end_txt} ({dur} min)", loc="left",
                  fontsize=9.5)
    ax2.text(0.01, 0.97,
             f"Cloud-only: all {qa:,} questions fail\n"
             f"Hybrid: {int(r_['hybrid_answered_at_edge']):,} answered at the edge, "
             f"{int(r_['hybrid_try_later_ticket']):,} 'try later' + ticket, "
             f"{int(r_['hybrid_wrong_cached']):,} wrong",
             transform=ax2.transAxes, ha="left", va="top", fontsize=7.8, color=PALETTE["ink"])
    hdl, lbl = ax2.get_legend_handles_labels()
    order = [lbl.index("all questions (all fail in cloud-only)")] + [i for i, t in enumerate(lbl)
                                                                   if t != "all questions (all fail in cloud-only)"]
    ax2.legend([hdl[i] for i in order], [lbl[i] for i in order], loc="upper center", bbox_to_anchor=(0.5, -0.17),
               ncol=4, fontsize=7.2, handlelength=1.3, columnspacing=1.1, frameon=False)
    fig.text(0.0, -0.075, f"Simulated: synthetic demand; outages drawn from assumptions.json (Poisson "
                          f"{OUT_PER_MONTH:g} per month, lognormal {OUT_MED:g} min median / "
                          f"{float(A_OUT_DUR['value']['p95']):g} min p95). Edge answer share from S8. "
                          f"Shaded = WAN down.", fontsize=7, color=PALETTE["slate"], ha="left")

    zoom_data = {
        "outage_index": z, "bin_min": int(binm),
        "time_labels": [clock(t) for t in x][:200],
        "minute_index": [int(t) for t in x][:200],
        "all_questions_per_min": [r(v, 3) for v in tq][:200],
        "answered_at_edge_per_min": [r(v, 3) for v in tok][:200],
        "wrong_cached_per_min": [r(v, 3) for v in twr][:200],
        "try_later_ticket_per_min": [r(v, 3) for v in tdf][:200],
        "outage_start": f"{day_label(zs)} {clock(zs)}", "outage_end": end_label(ze), "day": day_label(zs),
        "colors": {"answered_at_edge": PALETTE["edge"], "wrong_cached": PALETTE["ink"],
                   "try_later_ticket": PALETTE["grey1"], "all_questions_line": PALETTE["ink"],
                   "outage_shading": PALETTE["panel"]},
    }
    return fig, zoom_data


def plot_availability(plt, avail, unserved_q):
    from matplotlib.lines import Line2D
    from matplotlib.patches import Patch
    fig, ax = plt.subplots(figsize=(7.5, 4.5))
    fig.subplots_adjust(left=0.12, right=0.98, top=0.85, bottom=0.37)
    svcs = list(avail.keys())
    xlab = {"TUF Assist": "TUF Assist\nquestions answered",
            "EarlyAlert dashboard": "EarlyAlert dashboard\nbusiness-hour minutes",
            "LibraryVision tagging": "LibraryVision\nscans tagged on time"}
    basis = {"TUF Assist": "monthly", "EarlyAlert dashboard": "business hours"}
    x = np.arange(len(svcs))
    wdt = 0.34
    col = {"cloud_only": PALETTE["slate"], "hybrid": PALETTE["red"]}
    off = {"cloud_only": -wdt / 2 - 0.01, "hybrid": wdt / 2 + 0.01}
    targets = [avail[s]["target_pct"] for s in svcs]
    top = max([0.0] + [100 - tg for tg in targets if tg is not None])
    for d in DESIGNS:
        vals = np.array([100 - avail[s][d] for s in svcs])
        ax.bar(x + off[d], vals, width=wdt, color=col[d], zorder=2)
        lo_hi = np.array(unserved_q[d], float)
        for i in range(len(svcs)):
            lo, hi = lo_hi[i]
            if hi > 0:
                ax.vlines(x[i] + off[d], lo, hi, color=PALETTE["ink"], lw=0.9, zorder=3)
                ax.hlines([lo, hi], x[i] + off[d] - 0.04, x[i] + off[d] + 0.04, color=PALETTE["ink"], lw=0.9,
                          zorder=3)
            top = max(top, hi, vals[i])
    ymax = top * 1.22
    for d in DESIGNS:
        lo_hi = np.array(unserved_q[d], float)
        for i, s in enumerate(svcs):
            v = 100 - avail[s][d]
            a = avail[s][d]
            ytxt = max(v, lo_hi[i][1]) + ymax * 0.02
            ax.text(x[i] + off[d], ytxt, "100 %" if a >= 100 else f"{a:.2f} %", ha="center", va="bottom",
                    fontsize=8.2, color=PALETTE["ink"], fontweight="bold" if d == "hybrid" else "normal")
    for i, tg in enumerate(targets):
        if tg is not None:
            ax.hlines(100 - tg, x[i] - 0.42, x[i] + 0.42, color=PALETTE["ink"], lw=1.6, zorder=4)
    ax.set_xticks(x)
    ax.set_xticklabels([xlab[s] + (f"\n(target {tg:g} % {basis[s]})" if tg is not None else "\n(no target stated)")
                        for s, tg in zip(svcs, targets)], fontsize=8.3)
    ax.set_xlim(-0.6, len(svcs) - 0.4)
    ax.set_ylim(0, ymax)
    ax.set_ylabel("Demand not served during\nWAN outages (% of semester)", fontsize=9)
    ax.tick_params(axis="y", labelsize=8)
    ax.yaxis.set_major_formatter(FuncFormatter(lambda v, _: f"{v:.1f} %"))
    ax.grid(axis="x", visible=False)
    ax.set_title("Unserved demand per service: cloud-only vs hybrid", loc="left", pad=20)
    ax.text(0.0, 1.025, "Bars: share of demand not served in one simulated semester · labels: availability",
            transform=ax.transAxes, fontsize=8, color=PALETTE["slate"], ha="left", va="bottom")
    handles = [Patch(color=col["cloud_only"], label=DESIGN_LABEL["cloud_only"]),
               Patch(color=col["hybrid"], label=DESIGN_LABEL["hybrid"]),
               Line2D([], [], color=PALETTE["ink"], lw=1.6, label="allowance = 100 % - availability target"),
               ax.errorbar([np.nan], [np.nan], yerr=[[np.nan], [np.nan]], fmt="none", ecolor=PALETTE["ink"],
                           elinewidth=0.9, capsize=3, label=f"5th-95th percentile, {N_MC:,} simulated semesters")]
    ax.legend(handles=handles, loc="upper center", bbox_to_anchor=(0.45, -0.25), ncol=2, fontsize=7.6,
              handlelength=1.5, columnspacing=2.0, frameon=False)
    fig.text(0.01, 0.01,
             "Simulated (synthetic). Only campus WAN outages are modelled: hybrid 100 % = unaffected by WAN outages "
             "(edge-server failures not modelled).\nCloud-only 'all questions fail' is an upper bound (off-campus "
             "users could still reach the cloud). Hybrid chatbot counts only S8's cache + FAQ-pack\nanswers "
             "(no fallback LLM), so it is conservative. Targets are monthly / business-hour, bars are per semester.",
             fontsize=6.8, color=PALETTE["slate"], ha="left", va="bottom")
    return fig


if __name__ == "__main__":
    main()
