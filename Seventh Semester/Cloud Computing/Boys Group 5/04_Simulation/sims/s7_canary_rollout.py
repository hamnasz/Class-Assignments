#!/usr/bin/env python3
"""S7 - Safe deployment of a new EarlyAlert model version:
canary with automatic rollback vs blue-green vs big-bang.

Engineering question
    When a new model version goes live on the EarlyAlert online endpoint, how many requests does a FAULTY
    version reach before it is pulled back (and how many of them fail), and what does the safety cost a
    HEALTHY release (time to reach 100 %, chance of a false rollback)?

How the simulation works (everything is synthetic; every number is listed in setup of the result JSON)
 1. Traffic: one weekday, requests per minute from a smooth diurnal curve between 300 and 1,500 req/h (range
    given for this simulation: EarlyAlert online calls + chatbot API mix), Poisson arrivals. Release at 10:00.
 2. Model versions: a small synthetic EarlyAlert cohort and gradient-boosted-tree models give realistic
    risk-score distributions. v1 = champion. v2 healthy = retrained on a fresh synthetic cohort. v2 faulty =
    the same v2 model, but the new serving code builds the feature vector in alphabetical column order
    (feature-order mismatch). PSI values come out of these scores; they are not typed in. The faulty version's
    2.5 % error rate and +120 ms latency are the task-given fault inputs.
 3. Latency seen at the campus API gateway = campus-to-cloud RTT (config/assumptions.json) + server time
    (assumption below).
 4. Canary analyser: every minute (1-minute metric lag) it checks ALL requests v2 has served so far against the
    three guardrails. Each guardrail is a one-sided test at 99.9 % confidence, fixed before looking at outcomes,
    so a few unlucky requests cannot trigger a rollback:
      - error rate <= 1 %   -> binomial test of errors vs 1 %
      - p95 latency <= 300 ms <=> share of requests slower than 300 ms <= 5 % -> binomial test vs 5 %
      - PSI <= 0.1          -> PSI minus its small-sample bias > 0.1 AND PSI above the 99.9 % noise level
                               of a same-distribution sample of that size (Monte Carlo)
 5. Strategies, compared on the SAME simulated requests (common random numbers), 2,000 simulated days:
      canary 5 -> 25 -> 50 -> 100 % (30 min each, rollback within 1 min),
      blue-green (100 % at once, same analyser every minute, switch back within 1 min),
      big-bang (100 % at once, one check after one 30-min window, rollback = redeploy of v1).

Run:  cd 04_Simulation && python3 sims/s7_canary_rollout.py
"""
from __future__ import annotations

import sys
import pathlib

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))
from common import (FIGURES, TABLES, PALETTE, Timer, load_assumptions, machine_info, rng,  # noqa: E402
                    save_result, savefig, style)

import math  # noqa: E402
import time  # noqa: E402

import numpy as np  # noqa: E402
import pandas as pd  # noqa: E402
from scipy import stats  # noqa: E402
from sklearn.ensemble import HistGradientBoostingClassifier  # noqa: E402
from sklearn.metrics import roc_auc_score  # noqa: E402

KEY = "s7_canary_rollout"
T0 = time.perf_counter()
ASM = load_assumptions()

# ------------------------------------------------------------------------------------------------------------
# Task-given rollout plan, guardrails and fault (scenario B)
# ------------------------------------------------------------------------------------------------------------
STAGES = np.array([0.05, 0.25, 0.50, 1.00])  # canary share of traffic on v2
WINDOW_MIN = 30  # observation window per step; the 100 % window doubles as the bake (v1 kept warm)
ERR_LIMIT = 0.01  # error rate <= 1 %
P95_LIMIT_MS = 300.0  # p95 latency <= 300 ms
SLOW_LIMIT = 0.05  # p95 <= 300 ms  <=>  at most 5 % of requests slower than 300 ms
PSI_LIMIT = 0.10  # PSI of v2 scores vs champion <= 0.1
CANARY_ROLLBACK_MIN = 1  # rollback to champion within 1 minute
FAULT_ERR = 0.025  # faulty v2: 2.5 % of requests fail
FAULT_SHIFT_MS = 120.0  # faulty v2: +120 ms on every request

# ------------------------------------------------------------------------------------------------------------
# Extra assumptions used only by S7 (recorded in setup.extra_assumptions; status = assumption)
# ------------------------------------------------------------------------------------------------------------
TRAFFIC_MIN_H, TRAFFIC_MAX_H = 300.0, 1500.0  # req/h, task-given range for the EarlyAlert online + chatbot API mix
# Diurnal shape: (centre hour, width in hours, relative height); late-morning peak, afternoon shoulder, evening
# chatbot peak (SPEC: peaks 10:00-16:00 and 20:00-23:00). Rescaled so the day runs from exactly 300 to 1,500 req/h.
BUMPS = ((11.0, 2.0, 1.00), (14.75, 1.7, 0.80), (21.0, 1.4, 0.55))
RELEASE_START_MIN = 10 * 60  # release starts 10:00 on a weekday (engineers on duty, traffic near the peak)
HORIZON_MIN = 150  # simulate 10:00-12:30 (a canary needs 120 min incl. the 100 % bake window)
METRIC_LAG_MIN = 1  # gateway logs reach the analyser after 1 minute
ALPHA = 0.001  # per-check one-sided false-alarm level (~120 checks per rollout -> strict per check)
ALPHAS_SENS = (0.05, 0.01, 0.001)
BASE_ERR = 0.002  # error rate of a healthy version (timeouts / transient 5xx)
SERVER_MEDIAN_MS, SERVER_P95_MS = 40.0, 100.0  # cloud server time: feature lookup + model + framework (lognormal)
BLUEGREEN_SWITCHBACK_MIN = 1  # blue (v1) is kept warm, so switching back is a router change
BIGBANG_REDEPLOY_MIN = 10  # big-bang replaced v1 in place, so rollback = redeploy v1 to the endpoint
MIN_REPLICAS = 2  # CPU replicas per deployed version (high availability)
GREEN_WARMUP_MIN = 10  # blue-green: green fleet deployed and warmed before the switch
N_COHORT = 12000  # synthetic student-weeks per training / test cohort
PSI_BINS = 10  # deciles of the champion's score distribution
PSI_SMOOTH = 0.5  # pseudo-count per bin when computing PSI from a small sample
R_MAIN = 2000  # simulated days per strategy and scenario
R_SENS = 1000  # simulated days per sensitivity run
TRAFFIC_MULTS = (0.2, 0.5, 2.0)  # traffic sensitivity (0.2x ~ EarlyAlert-only volume)

N_STUDENTS = int(ASM["scenario"]["students"]["value"])
RTT = ASM["network"]["rtt_campus_to_cloud_ms"]
PRICE_CPU = ASM["prices"]["cpu_serving_hour"]
Z95 = 1.6448536269514722


def clock(minute_of_day: float) -> str:
    m = int(round(minute_of_day))
    return f"{(m // 60) % 24:02d}:{m % 60:02d}"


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


# ------------------------------------------------------------------------------------------------------------
# 1. Traffic: smooth diurnal curve, requests per minute
# ------------------------------------------------------------------------------------------------------------
MIN_GRID_H = (np.arange(1440) + 0.5) / 60.0


def _shape(h):
    h = np.asarray(h, float)
    s = np.zeros_like(h)
    for c, w, a in BUMPS:
        d = np.abs((h - c + 12.0) % 24.0 - 12.0)  # circular distance in hours
        s += a * np.exp(-0.5 * (d / w) ** 2)
    return s


_S = _shape(MIN_GRID_H)
_SMIN, _SMAX = float(_S.min()), float(_S.max())


def traffic_per_hour(h):
    return TRAFFIC_MIN_H + (TRAFFIC_MAX_H - TRAFFIC_MIN_H) * (_shape(h) - _SMIN) / (_SMAX - _SMIN)


RATE_H_DAY = traffic_per_hour(MIN_GRID_H)  # req/h at each minute of the day
LAM_DAY = RATE_H_DAY / 60.0  # expected requests in each minute
LAM_WIN = LAM_DAY[RELEASE_START_MIN:RELEASE_START_MIN + HORIZON_MIN]

# ------------------------------------------------------------------------------------------------------------
# 2. Synthetic EarlyAlert cohort and model versions (used only to get realistic score distributions)
# ------------------------------------------------------------------------------------------------------------
FEATURES = ["logins", "active_minutes", "submissions_on_time", "late_ratio", "quiz_avg", "forum_posts",
            "attendance_pct", "video_minutes", "prior_cgpa", "credit_load"]  # training order
ALPHA_ORDER = sorted(FEATURES)  # what the faulty serving code sends
ALPHA_IDX = [FEATURES.index(f) for f in ALPHA_ORDER]


def make_cohort(n: int, g: np.random.Generator):
    """Weekly LMS engagement aggregates + prior CGPA + credit load -> term failure / withdrawal label."""
    cgpa = np.clip(g.normal(2.95, 0.50, n), 1.2, 4.0)
    credit = g.choice([12.0, 15.0, 18.0, 21.0], p=[0.12, 0.48, 0.32, 0.08], size=n)
    z = (cgpa - 2.95) / 0.50
    eng = 0.55 * z + math.sqrt(1 - 0.55 ** 2) * g.normal(0, 1, n)  # latent engagement, correlated with CGPA
    logins = g.poisson(np.exp(1.65 + 0.35 * eng)).astype(float)
    active = g.lognormal(np.log(170) + 0.45 * eng, 0.45)
    subs = g.binomial(4, 1 / (1 + np.exp(-(1.3 + 1.1 * eng)))).astype(float)
    late = np.clip(g.beta(2, 9, n) * np.exp(-0.5 * eng), 0, 1)
    quiz = np.clip(62 + 9 * eng + 6 * z + g.normal(0, 9, n), 0, 100)
    forum = g.poisson(np.exp(0.2 + 0.5 * eng)).astype(float)
    attend = np.clip(82 + 7 * eng + g.normal(0, 7, n), 10, 100)
    video = g.lognormal(np.log(80) + 0.35 * eng, 0.6)
    X = np.column_stack([logins, active, subs, late, quiz, forum, attend, video, cgpa, credit])
    logit = (-2.3 - 1.0 * z - 0.45 * eng - 0.025 * (quiz - 62) - 0.03 * (attend - 82) + 1.2 * late
             + 0.10 * (credit - 15) / 3 - 0.15 * (subs - 3) + g.normal(0, 0.7, n))
    y = g.random(n) < 1 / (1 + np.exp(-logit))
    return X, y


def train_gbt(X, y):
    m = HistGradientBoostingClassifier(max_iter=200, learning_rate=0.06, max_leaf_nodes=15, min_samples_leaf=40,
                                       l2_regularization=1.0, early_stopping=False, random_state=0)
    return m.fit(X, y)


# ------------------------------------------------------------------------------------------------------------
# 3. PSI helpers
# ------------------------------------------------------------------------------------------------------------
def psi_counts(counts, ref):
    """PSI of a (small) sample given bin counts, with a pseudo-count so empty bins stay finite."""
    c = np.asarray(counts, float)
    a = (c + PSI_SMOOTH) / (c.sum(-1, keepdims=True) + PSI_SMOOTH * c.shape[-1])
    return ((a - ref) * np.log(a / ref)).sum(-1)


def psi_population(p, ref, eps=1e-4):
    p = np.maximum(np.asarray(p, float), eps)
    return float(((p - ref) * np.log(p / ref)).sum())


# ------------------------------------------------------------------------------------------------------------
# 4. Latency model (gateway-measured): campus->cloud RTT + server time
# ------------------------------------------------------------------------------------------------------------
MU_RTT = math.log(RTT["value"]["median"])
SIG_RTT = math.log(RTT["value"]["p95"] / RTT["value"]["median"]) / Z95
MU_SRV = math.log(SERVER_MEDIAN_MS)
SIG_SRV = math.log(SERVER_P95_MS / SERVER_MEDIAN_MS) / Z95


def sample_latency(g, n):
    return g.lognormal(MU_RTT, SIG_RTT, n) + g.lognormal(MU_SRV, SIG_SRV, n)


# ------------------------------------------------------------------------------------------------------------
# 5. Simulated requests (common random numbers: every strategy sees the same requests)
# ------------------------------------------------------------------------------------------------------------
def make_blocks(lam, R, tag):
    """One block per minute: requests of all R simulated days with route/error uniforms, base latency, student."""
    blocks = []
    for m, lm in enumerate(lam):
        g = rng(f"s7_requests_{tag}_m{m:03d}")
        N = g.poisson(lm, R)
        T = int(N.sum())
        blocks.append(dict(
            rep=np.repeat(np.arange(R, dtype=np.int32), N),
            u_route=g.random(T, dtype=np.float32),
            u_err=g.random(T, dtype=np.float32),
            lat=sample_latency(g, T).astype(np.float32),
            stu=g.integers(0, N_STUDENTS, T, dtype=np.int32)))
    return blocks


# ------------------------------------------------------------------------------------------------------------
# 6. Guardrail analyser and strategy state machines (vectorised over simulated days)
# ------------------------------------------------------------------------------------------------------------
class Analyser:
    def __init__(self, ref_frac, null_n, null_mean, null_q):
        self.ref, self.null_n, self.null_mean, self.null_q = ref_frac, null_n, null_mean, null_q

    def check(self, n, k_err, n_ok, k_slow, bins, alpha, use_psi=True):
        p_err = stats.binom.sf(k_err - 1, n, ERR_LIMIT)  # P(X >= k | n, 1 %)
        b_err = (n > 0) & (p_err < alpha)
        p_lat = stats.binom.sf(k_slow - 1, n_ok, SLOW_LIMIT)  # P(X >= k | n, 5 %)
        b_lat = (n_ok > 0) & (p_lat < alpha)
        psi = psi_counts(bins, self.ref)
        adj = psi - np.interp(n_ok, self.null_n, self.null_mean)  # bias-corrected PSI
        if use_psi:
            q = np.interp(n_ok, self.null_n, self.null_q[alpha])
            b_psi = (n_ok > 0) & (adj > PSI_LIMIT) & (psi > q)
        else:
            b_psi = np.zeros_like(b_err)
        return b_err, b_lat, b_psi, psi, adj


def simulate(strategy, version, blocks, R, analyser, alpha=ALPHA, rollback_min=1, use_psi=True, record=False):
    """strategy in {canary, blue_green, big_bang}. status: 0 rolling out, 1 rollback running, 2 rolled back,
    3 completed (v2 is the new champion). Requests in minute m are routed with the state at the start of m;
    the analyser runs at the end of m and sees data up to minute m - METRIC_LAG_MIN."""
    H = len(blocks)
    status = np.zeros(R, np.int8)
    stage = np.zeros(R, np.int64)
    rb_end = np.full(R, -1, np.int64)
    det_min = np.full(R, -1, np.int64)
    det_stage = np.full(R, -1, np.int64)
    det_n = np.zeros(R, np.int64)
    det_psi = np.full(R, np.nan)
    why = np.zeros((R, 3), bool)  # error, latency, psi
    vis = dict(n=np.zeros(R, np.int64), err=np.zeros(R, np.int64), ok=np.zeros(R, np.int64),
               slow=np.zeros(R, np.int64), bins=np.zeros((R, PSI_BINS), np.int64))
    queue = []
    served = np.zeros(R, np.int64)
    failed = np.zeros(R, np.int64)
    slow_tot = np.zeros(R, np.int64)
    exposure_min = np.zeros(R, np.int64)
    bin_of, p_err, shift = version["bin_of"], version["p_err"], version["shift_ms"]
    rec = {k: [] for k in ("share", "n", "err", "slow", "vis_n", "vis_err", "psi", "psi_adj", "status")}
    lat0 = []
    for m in range(H):
        b = blocks[m]
        share = STAGES[stage] if strategy == "canary" else np.ones(R)
        share = np.where(status == 2, 0.0, np.where(status == 3, 1.0, share))
        to_new = b["u_route"] < share[b["rep"]]
        rep = b["rep"][to_new]
        err = b["u_err"][to_new] < p_err
        ok = ~err
        lat = b["lat"][to_new] + shift
        slw = ok & (lat > P95_LIMIT_MS)
        bn = bin_of[b["stu"][to_new]]
        n_m = np.bincount(rep, minlength=R)
        e_m = np.bincount(rep[err], minlength=R)
        s_m = np.bincount(rep[slw], minlength=R)
        h_m = np.bincount(rep[ok] * PSI_BINS + bn[ok], minlength=R * PSI_BINS).reshape(R, PSI_BINS)
        served += n_m
        failed += e_m
        slow_tot += s_m
        exposure_min += share > 0
        queue.append((n_m, e_m, n_m - e_m, s_m, h_m))
        if len(queue) > METRIC_LAG_MIN:  # data become visible to the analyser after the lag
            qn, qe, qo, qs, qh = queue.pop(0)
            vis["n"] += qn
            vis["err"] += qe
            vis["ok"] += qo
            vis["slow"] += qs
            vis["bins"] += qh
        if record:
            rec["share"].append(float(share[0]))
            rec["n"].append(int(n_m[0]))
            rec["err"].append(int(e_m[0]))
            rec["slow"].append(int(s_m[0]))
            lat0.append(lat[(rep == 0) & ok])
        # --- analyser at the end of minute m
        check = (status == 0) & (m == WINDOW_MIN - 1) if strategy == "big_bang" else (status == 0)
        if check.any() or record:
            be, bl, bp, psi_v, psi_a = analyser.check(vis["n"], vis["err"], vis["ok"], vis["slow"], vis["bins"],
                                                      alpha, use_psi)
            hit = check & (be | bl | bp)
            if hit.any():
                status[hit] = 1
                det_min[hit] = m
                rb_end[hit] = m + rollback_min  # v2 keeps its share until the rollback has finished
                det_stage[hit] = stage[hit]
                det_n[hit] = vis["n"][hit]
                det_psi[hit] = psi_v[hit]
                why[hit] = np.column_stack([be, bl, bp])[hit]
            if record:
                rec["vis_n"].append(int(vis["n"][0]))
                rec["vis_err"].append(int(vis["err"][0]))
                rec["psi"].append(float(psi_v[0]))
                rec["psi_adj"].append(float(psi_a[0]))
        status[(status == 1) & (rb_end <= m)] = 2
        # --- promotions / completion
        if strategy == "canary":
            end = (status == 0) & (m == (stage + 1) * WINDOW_MIN - 1)
            last = stage == len(STAGES) - 1
            status[end & last] = 3
            stage[end & ~last] += 1
        else:
            status[(status == 0) & (m == WINDOW_MIN - 1)] = 3
        if record:
            rec["status"].append(int(status[0]))
    out = dict(status=status, det_min=det_min, rb_end=rb_end, det_stage=det_stage, det_n=det_n, det_psi=det_psi,
               why=why, served=served, failed=failed, slow=slow_tot, exposure_min=exposure_min)
    if record:
        out["rec"] = rec
        out["lat0"] = lat0
    return out


def pct_rank(dist, x):
    dist = np.asarray(dist, float)
    return 100.0 * ((dist < x).mean() + 0.5 * (dist == x).mean())


def summarise(res, scenario, strategy):
    det = res["det_min"] >= 0
    s = {"simulated_days": int(len(det))}
    if scenario == "A":
        s["false_rollback_pct"] = r(100 * det.mean(), 2)
        s["completed_pct"] = r(100 * (res["status"] == 3).mean(), 2)
        if det.any():
            w = res["why"][det]
            s["false_rollback_min_median"] = r(np.median(res["det_min"][det] + 1), 1)
            s["false_rollback_requests_seen_median"] = r(np.median(res["det_n"][det]), 1)
            s["false_rollback_tripped_pct"] = {"error_rate": r(100 * w[:, 0].mean(), 1),
                                               "p95_latency": r(100 * w[:, 1].mean(), 1),
                                               "psi": r(100 * w[:, 2].mean(), 1)}
        return s
    s["detected_pct"] = r(100 * det.mean(), 2)
    s["undetected_pct"] = r(100 * (~det).mean(), 2)
    if det.any():
        dt = res["det_min"][det] + 1  # minutes after release start when the rollback decision was taken
        s["detect_min_median"] = r(np.median(dt), 1)
        s["detect_min_p10"] = r(np.percentile(dt, 10), 1)
        s["detect_min_p90"] = r(np.percentile(dt, 90), 1)
        s["requests_seen_at_decision_median"] = r(np.median(res["det_n"][det]), 1)
        w = res["why"][det]
        s["tripped_pct"] = {"error_rate": r(100 * w[:, 0].mean(), 1), "p95_latency": r(100 * w[:, 1].mean(), 1),
                            "psi": r(100 * w[:, 2].mean(), 1)}
        if strategy == "canary":
            st = res["det_stage"][det]
            s["caught_at_step_pct"] = {f"{int(STAGES[k] * 100)}%": r(100 * (st == k).mean(), 1)
                                       for k in range(len(STAGES))}
    for name in ("served", "failed", "slow"):
        v = res[name].astype(float)
        s[f"{name}_mean"] = r(v.mean(), 2)
        s[f"{name}_p10"] = r(np.percentile(v, 10), 1)
        s[f"{name}_median"] = r(np.median(v), 1)
        s[f"{name}_p90"] = r(np.percentile(v, 90), 1)
    s["exposure_min_median"] = r(np.median(res["exposure_min"]), 1)
    return s


# ------------------------------------------------------------------------------------------------------------
# main
# ------------------------------------------------------------------------------------------------------------
def main():
    timings = {}
    # ---------------- traffic
    day_total = float(LAM_DAY.sum())
    exp_stage = [float(LAM_WIN[WINDOW_MIN * k:WINDOW_MIN * (k + 1)].sum() * STAGES[k]) for k in range(len(STAGES))]
    rate_at_start = float(RATE_H_DAY[RELEASE_START_MIN])

    # ---------------- model versions and score distributions
    with Timer() as t:
        Xv1, yv1 = make_cohort(N_COHORT, rng("s7_cohort_v1_train"))
        Xv2, yv2 = make_cohort(N_COHORT, rng("s7_cohort_v2_train"))
        Xte, yte = make_cohort(N_COHORT, rng("s7_cohort_test"))
        Xpop, _ = make_cohort(N_STUDENTS, rng("s7_population"))
        champ = train_gbt(Xv1, yv1)
        chal = train_gbt(Xv2, yv2)
        auc = {"v1_champion": roc_auc_score(yte, champ.predict_proba(Xte)[:, 1]),
               "v2_healthy": roc_auc_score(yte, chal.predict_proba(Xte)[:, 1]),
               "v2_faulty_feature_order": roc_auc_score(yte, chal.predict_proba(Xte[:, ALPHA_IDX])[:, 1])}
        s_champ = champ.predict_proba(Xpop)[:, 1]
        s_heal = chal.predict_proba(Xpop)[:, 1]
        s_faul = chal.predict_proba(Xpop[:, ALPHA_IDX])[:, 1]
    timings["models_s"] = t.s

    # measured on the laptop, reported only (kept out of the simulated latency so results stay deterministic)
    rows = Xpop[:200]
    champ.predict_proba(rows[:1])
    lat_inf = []
    for i in range(len(rows)):
        t1 = time.perf_counter()
        champ.predict_proba(rows[i:i + 1])
        lat_inf.append((time.perf_counter() - t1) * 1000)
    lat_inf = np.array(lat_inf)

    edges = np.quantile(s_champ, np.linspace(0, 1, PSI_BINS + 1)[1:-1])

    def bin_of(scores):
        return np.searchsorted(edges, scores, side="right").astype(np.int64)

    ref_frac = np.bincount(bin_of(s_champ), minlength=PSI_BINS) / len(s_champ)
    p_heal = np.bincount(bin_of(s_heal), minlength=PSI_BINS) / len(s_heal)
    p_faul = np.bincount(bin_of(s_faul), minlength=PSI_BINS) / len(s_faul)
    psi_pop = {"v2_healthy": psi_population(p_heal, ref_frac), "v2_faulty": psi_population(p_faul, ref_frac)}

    # PSI sampling-noise level for each sample size (H0: same distribution as the champion)
    with Timer() as t:
        null_n = np.unique(np.concatenate([np.arange(1, 101),
                                           np.round(np.geomspace(100, 20000, 70)).astype(int)]))
        g = rng("s7_psi_null")
        null_mean, null_q = [], {a: [] for a in ALPHAS_SENS}
        for n in null_n:
            v = psi_counts(g.multinomial(int(n), ref_frac, size=40000), ref_frac)
            null_mean.append(v.mean())
            for a in ALPHAS_SENS:
                null_q[a].append(np.quantile(v, 1 - a, method="higher"))
        null_mean = np.array(null_mean)
        null_q = {a: np.array(q) for a, q in null_q.items()}
    timings["psi_noise_s"] = t.s
    analyser = Analyser(ref_frac, null_n.astype(float), null_mean, null_q)

    # latency reference values (true distribution, large sample)
    gl = rng("s7_latency_reference")
    lat_ref = sample_latency(gl, 2_000_000)
    lat_stats = {
        "healthy_p50_ms": np.percentile(lat_ref, 50), "healthy_p95_ms": np.percentile(lat_ref, 95),
        "healthy_share_over_300ms_pct": 100 * (lat_ref > P95_LIMIT_MS).mean(),
        "faulty_p50_ms": np.percentile(lat_ref + FAULT_SHIFT_MS, 50),
        "faulty_p95_ms": np.percentile(lat_ref + FAULT_SHIFT_MS, 95),
        "faulty_share_over_300ms_pct": 100 * (lat_ref + FAULT_SHIFT_MS > P95_LIMIT_MS).mean()}
    del lat_ref

    versions = {"A": dict(name="v2 healthy (retrained)", p_err=BASE_ERR, shift_ms=0.0, bin_of=bin_of(s_heal)),
                "B": dict(name="v2 faulty (feature-order mismatch)", p_err=FAULT_ERR, shift_ms=FAULT_SHIFT_MS,
                          bin_of=bin_of(s_faul))}

    strats = {
        "canary": dict(label="Canary + auto-rollback", short="Canary +\nauto-rollback", strategy="canary",
                       rollback=CANARY_ROLLBACK_MIN, use_psi=True, role="recommended",
                       plan="5 -> 25 -> 50 -> 100 %, 30 min per step (last step = bake with v1 warm)",
                       analyser="every minute, all v2 requests so far, 3 guardrails"),
        "canary_no_psi": dict(label="Canary without PSI guardrail", short="Canary,\nno PSI", strategy="canary",
                              rollback=CANARY_ROLLBACK_MIN, use_psi=False, role="sensitivity",
                              plan="as canary", analyser="every minute, error-rate and p95 guardrails only"),
        "blue_green": dict(label="Blue-green", short="Blue-green", strategy="blue_green",
                           rollback=BLUEGREEN_SWITCHBACK_MIN, use_psi=True, role="alternative",
                           plan="green warmed, then 100 % at once; blue kept warm for 30 min",
                           analyser="every minute, all v2 requests so far, 3 guardrails"),
        "big_bang": dict(label="Big-bang", short="Big-bang\n(10-min\nredeploy)", strategy="big_bang",
                         rollback=BIGBANG_REDEPLOY_MIN, use_psi=True, role="alternative",
                         plan="100 % at once, v1 replaced in place",
                         analyser="one check after the first 30-min window, 3 guardrails"),
        "big_bang_1min": dict(label="Big-bang with 1-min rollback", short="Big-bang\n(1-min\nrollback)",
                              strategy="big_bang", rollback=1, use_psi=True, role="sensitivity",
                              plan="as big-bang", analyser="as big-bang"),
    }

    # ---------------- main Monte Carlo (same requests for every strategy)
    with Timer() as t:
        blocks = make_blocks(LAM_WIN, R_MAIN, "x1.0")
    timings["requests_s"] = t.s
    res = {}
    with Timer() as t:
        for sk, sp in strats.items():
            for sc in ("A", "B"):
                res[(sk, sc)] = simulate(sp["strategy"], versions[sc], blocks, R_MAIN, analyser, ALPHA,
                                         sp["rollback"], sp["use_psi"], record=True)
    timings["monte_carlo_s"] = t.s

    summary = {sk: {sc: summarise(res[(sk, sc)], sc, strats[sk]["strategy"]) for sc in ("A", "B")}
               for sk in strats}

    # ---------------- sensitivity 1: per-check confidence level (canary with and without PSI)
    sens_rows = []
    with Timer() as t:
        for a in ALPHAS_SENS:
            for sk in ("canary", "canary_no_psi"):
                sp = strats[sk]
                if a == ALPHA:
                    ra, rb = res[(sk, "A")], res[(sk, "B")]
                else:
                    ra = simulate("canary", versions["A"], blocks, R_MAIN, analyser, a, sp["rollback"], sp["use_psi"])
                    rb = simulate("canary", versions["B"], blocks, R_MAIN, analyser, a, sp["rollback"], sp["use_psi"])
                sa, sb = summarise(ra, "A", "canary"), summarise(rb, "B", "canary")
                sens_rows.append(dict(factor="per-check false-alarm level (alpha)", value=a, strategy=sp["label"],
                                      A_false_rollback_pct=sa["false_rollback_pct"],
                                      B_detected_pct=sb["detected_pct"],
                                      B_detect_min_median=sb.get("detect_min_median"),
                                      B_served_by_faulty_mean=sb["served_mean"],
                                      B_served_by_faulty_p90=sb["served_p90"], B_failed_mean=sb["failed_mean"]))
    del blocks
    timings["sens_alpha_s"] = t.s

    # ---------------- sensitivity 2: traffic level (0.2x ~ EarlyAlert-only volume)
    with Timer() as t:
        for mult in TRAFFIC_MULTS:
            bl = make_blocks(LAM_WIN * mult, R_SENS, f"x{mult}")
            for sk in ("canary", "blue_green", "big_bang"):
                sp = strats[sk]
                rb = simulate(sp["strategy"], versions["B"], bl, R_SENS, analyser, ALPHA, sp["rollback"],
                              sp["use_psi"])
                sb = summarise(rb, "B", sp["strategy"])
                fa = None
                if sk == "canary":
                    ra = simulate("canary", versions["A"], bl, R_SENS, analyser, ALPHA, sp["rollback"], sp["use_psi"])
                    fa = summarise(ra, "A", "canary")["false_rollback_pct"]
                sens_rows.append(dict(factor="traffic multiplier (x the 300-1,500 req/h curve)", value=mult,
                                      strategy=sp["label"], A_false_rollback_pct=fa,
                                      B_detected_pct=sb["detected_pct"],
                                      B_detect_min_median=sb.get("detect_min_median"),
                                      B_served_by_faulty_mean=sb["served_mean"],
                                      B_served_by_faulty_p90=sb["served_p90"], B_failed_mean=sb["failed_mean"]))
            del bl
        for sk in ("canary", "blue_green", "big_bang"):  # add the 1.0x reference rows
            sb = summary[sk]["B"]
            sens_rows.append(dict(factor="traffic multiplier (x the 300-1,500 req/h curve)", value=1.0,
                                  strategy=strats[sk]["label"],
                                  A_false_rollback_pct=summary[sk]["A"]["false_rollback_pct"] if sk == "canary" else None,
                                  B_detected_pct=sb["detected_pct"], B_detect_min_median=sb.get("detect_min_median"),
                                  B_served_by_faulty_mean=sb["served_mean"], B_served_by_faulty_p90=sb["served_p90"],
                                  B_failed_mean=sb["failed_mean"]))
    timings["sens_traffic_s"] = t.s

    # ---------------- plotted day (rule fixed in code: simulated day #0) and where it sits
    def headline(sk, sc):
        x = res[(sk, sc)]
        d = {"served": int(x["served"][0]), "failed": int(x["failed"][0]), "slow": int(x["slow"][0])}
        if x["det_min"][0] >= 0:
            w = x["why"][0]
            d.update(rolled_back=True, decision_min_after_start=int(x["det_min"][0] + 1),
                     decision_clock=clock(RELEASE_START_MIN + x["det_min"][0] + 1),
                     rollback_done_clock=clock(RELEASE_START_MIN + x["rb_end"][0] + 1),
                     requests_seen_at_decision=int(x["det_n"][0]), psi_at_decision=r(x["det_psi"][0], 3),
                     tripped=[nm for nm, f in zip(("error rate", "p95 latency", "PSI"), w) if f])
        else:
            d.update(rolled_back=False)
        if sc == "B":
            d["served_percentile_in_2000_days"] = r(pct_rank(x["served"], x["served"][0]), 1)
        return d

    day0 = {sk: {sc: headline(sk, sc) for sc in ("A", "B")} for sk in strats}

    recA, recB = res[("canary", "A")]["rec"], res[("canary", "B")]["rec"]
    latA = res[("canary", "A")]["lat0"]
    stage_p95 = {}
    for k in range(len(STAGES)):
        v = np.concatenate(latA[WINDOW_MIN * k:WINDOW_MIN * (k + 1)])
        stage_p95[f"{int(STAGES[k] * 100)}%"] = {"requests_ok": int(len(v)),
                                                 "observed_p95_ms": r(np.percentile(v, 95), 1) if len(v) else None}

    # ---------------- cost of running two versions side by side (healthy release, illustrative price)
    overlap_min = {"canary": WINDOW_MIN * len(STAGES), "canary_no_psi": WINDOW_MIN * len(STAGES),
                   "blue_green": GREEN_WARMUP_MIN + WINDOW_MIN, "big_bang": 0, "big_bang_1min": 0}
    overlap_cost = {k: MIN_REPLICAS * v / 60 * PRICE_CPU["value"] for k, v in overlap_min.items()}
    to_100 = {"canary": WINDOW_MIN * (len(STAGES) - 1), "canary_no_psi": WINDOW_MIN * (len(STAGES) - 1),
              "blue_green": 0, "big_bang": 0, "big_bang_1min": 0}
    retired = {"canary": WINDOW_MIN * len(STAGES), "canary_no_psi": WINDOW_MIN * len(STAGES),
               "blue_green": WINDOW_MIN, "big_bang": 0, "big_bang_1min": 0}

    # ---------------- table: strategies
    rows = []
    for sk, sp in strats.items():
        a, b = summary[sk]["A"], summary[sk]["B"]
        tp = b.get("tripped_pct", {})
        cs = b.get("caught_at_step_pct")
        rows.append({
            "strategy": sp["label"], "role": sp["role"], "traffic_plan": sp["plan"], "analyser": sp["analyser"],
            "rollback_min": sp["rollback"],
            "A_minutes_to_100pct": to_100[sk], "A_v1_retired_after_min": retired[sk],
            "A_false_rollback_pct": a["false_rollback_pct"],
            "A_extra_overlap_cost_usd_illustrative": round(overlap_cost[sk], 3),
            "B_detected_pct": b["detected_pct"], "B_never_caught_by_1230_pct": b["undetected_pct"],
            "B_detect_min_median": b.get("detect_min_median"),
            "B_detect_min_p90": b.get("detect_min_p90"), "B_exposure_min_median": b["exposure_min_median"],
            "B_served_by_faulty_mean": b["served_mean"], "B_served_by_faulty_p10": b["served_p10"],
            "B_served_by_faulty_median": b["served_median"], "B_served_by_faulty_p90": b["served_p90"],
            "B_failed_mean": b["failed_mean"], "B_failed_p10": b["failed_p10"], "B_failed_p90": b["failed_p90"],
            "B_slow_over_300ms_mean": b["slow_mean"],
            "B_tripped_psi_pct": tp.get("psi"), "B_tripped_error_rate_pct": tp.get("error_rate"),
            "B_tripped_p95_latency_pct": tp.get("p95_latency"),
            "B_caught_at_step": "; ".join(f"{k}: {v}%" for k, v in cs.items() if v) if cs else "",
            "day0_B_served_by_faulty": day0[sk]["B"]["served"], "day0_B_failed": day0[sk]["B"]["failed"],
            "day0_B_decision_min": day0[sk]["B"].get("decision_min_after_start"),
        })
    df = pd.DataFrame(rows)
    df.to_csv(TABLES / "s7_strategies.csv", index=False)
    dsens = pd.DataFrame(sens_rows)
    dsens.to_csv(TABLES / "s7_sensitivity.csv", index=False)

    # ---------------- figures
    plt = style()
    from matplotlib.ticker import FuncFormatter
    fmt_clock = FuncFormatter(lambda x, _: clock(x))

    # (a) traffic curve
    fig, ax = plt.subplots(figsize=(7.5, 3.6))
    xm = np.arange(1440) + 0.5
    ax.fill_between(xm, RATE_H_DAY, color=PALETTE["cloud"], alpha=0.10, lw=0)
    ax.plot(xm, RATE_H_DAY, color=PALETTE["cloud"], lw=2.0)
    r0, r1 = RELEASE_START_MIN, RELEASE_START_MIN + WINDOW_MIN * len(STAGES)
    ax.axvspan(r0, r1, color=PALETTE["red"], alpha=0.10, lw=0)
    for k in range(1, len(STAGES)):
        ax.axvline(r0 + WINDOW_MIN * k, color=PALETTE["red"], lw=0.6, alpha=0.5)
    ax.text(r0 - 8, TRAFFIC_MAX_H * 1.06, f"canary rollout {clock(r0)}-{clock(r1)}\n(5 -> 25 -> 50 -> 100 %)",
            ha="right", va="bottom", fontsize=8.5, color=PALETTE["red_dark"], fontweight="bold")
    ipk = int(np.argmax(RATE_H_DAY))
    ax.annotate(f"peak {TRAFFIC_MAX_H:,.0f} req/h ({clock(ipk)})", xy=(ipk, TRAFFIC_MAX_H), xytext=(ipk + 170, 1480),
                fontsize=8.5, color=PALETTE["ink"], arrowprops=dict(arrowstyle="-", color=PALETTE["slate"], lw=0.8))
    ax.text(30, TRAFFIC_MIN_H + 60, f"night floor {TRAFFIC_MIN_H:,.0f} req/h", fontsize=8.5, color=PALETTE["slate"])
    ax.text(1430, 1050, f"about {day_total:,.0f} requests/day\n(EarlyAlert online + chatbot API mix, modelled)",
            ha="right", fontsize=8.5, color=PALETTE["slate"])
    ax.set_xlim(0, 1440)
    ax.set_ylim(0, TRAFFIC_MAX_H * 1.18)
    ax.set_xticks(np.arange(0, 1441, 180))
    ax.xaxis.set_major_formatter(fmt_clock)
    ax.set_ylabel("Requests per hour")
    ax.set_title("Modelled weekday traffic on the online endpoint")
    savefig(fig, "s7_traffic")
    plt.close(fig)

    # (b) rollout timeline for the plotted day (simulated day #0), canary A vs B
    pre = 10
    H = HORIZON_MIN
    xe = np.arange(RELEASE_START_MIN - pre, RELEASE_START_MIN + H + 1)

    def step_y(share):
        y = np.concatenate([np.zeros(pre), np.asarray(share) * 100])
        return np.append(y, y[-1])

    hb = day0["canary"]["B"]
    fig, (ax1, ax2) = plt.subplots(2, 1, figsize=(7.5, 4.6), sharex=True,
                                   gridspec_kw={"height_ratios": [1.3, 1.0], "hspace": 0.12})
    ax1.step(xe, step_y(recA["share"]), where="post", color=PALETTE["ink"], lw=2.0,
             label="A: healthy v2, rollout completes")
    ax1.step(xe, step_y(recB["share"]), where="post", color=PALETTE["red"], lw=2.4,
             label="B: faulty v2, automatic rollback")
    for k in range(len(STAGES)):
        lab = f"{int(STAGES[k] * 100)}%" + (" (v1 kept warm)" if k == len(STAGES) - 1 else "")
        ax1.text(RELEASE_START_MIN + WINDOW_MIN * k + WINDOW_MIN / 2, STAGES[k] * 100 + 4, lab, ha="center",
                 va="bottom", fontsize=8, color=PALETTE["ink"])
    xr = RELEASE_START_MIN + WINDOW_MIN * len(STAGES)
    ax1.axvline(xr, color=PALETTE["slate"], lw=0.8, ls=":")
    ax1.text(xr + 2, 60, "v1 retired\n" + clock(xr), fontsize=7.5, color=PALETTE["slate"], va="center")
    if hb.get("rolled_back"):
        xd = RELEASE_START_MIN + hb["decision_min_after_start"]
        ax1.axvline(xd, color=PALETTE["fail"], lw=1.0, ls="--")
        ax1.plot([xd], [STAGES[0] * 100], marker="X", ms=9, color=PALETTE["fail"], zorder=5)
        trip = " + ".join(hb["tripped"])
        ax1.annotate(f"Auto-rollback {hb['decision_clock']}: {trip} guardrail tripped after "
                     f"{hb['requests_seen_at_decision']} v2 requests\n{hb['served']} requests reached faulty v2, "
                     f"{hb['failed']} failed; all traffic back on v1",
                     xy=(xd, STAGES[0] * 100), xytext=(xd + 4, 66), fontsize=8, color=PALETTE["fail"],
                     va="bottom", arrowprops=dict(arrowstyle="-", color=PALETTE["fail"], lw=0.8, relpos=(0.0, 0.0)))
    ax1.set_ylim(0, 118)
    ax1.set_yticks([0, 25, 50, 75, 100])
    ax1.set_ylabel("Traffic on v2 (%)")
    ax1.legend(loc="upper left", fontsize=8, handlelength=1.6)
    ax1.set_title("Canary rollout of EarlyAlert v2: healthy vs faulty release")

    def cum_rate(n, e):
        cn, ce = np.cumsum(n), np.cumsum(e)
        with np.errstate(invalid="ignore", divide="ignore"):
            rate = np.where(cn > 0, ce / np.maximum(cn, 1), np.nan)
        return cn, ce, rate

    def wilson(k, n, z=1.959964):
        with np.errstate(invalid="ignore", divide="ignore"):
            p = k / n
            den = 1 + z * z / n
            c = (p + z * z / (2 * n)) / den
            h = z * np.sqrt(p * (1 - p) / n + z * z / (4 * n * n)) / den
        return c - h, c + h

    xm = RELEASE_START_MIN + np.arange(H) + 1  # value at the end of each minute
    cnA, ceA, rA = cum_rate(recA["n"], recA["err"])
    loA, hiA = wilson(ceA, cnA)
    cnB, ceB, rB = cum_rate(recB["n"], recB["err"])
    endB = (RELEASE_START_MIN + int(res[("canary", "B")]["rb_end"][0]) + 1) if hb.get("rolled_back") else xm[-1]
    mB = xm <= endB
    ax2.plot(xm, hiA * 100, color=PALETTE["slate"], lw=1.0, ls=":", label="A: upper 95 % bound")
    ax2.plot(xm, rA * 100, color=PALETTE["ink"], lw=1.6, label="A: observed error rate of v2")
    ax2.plot(xm[mB], rB[mB] * 100, color=PALETTE["red"], lw=2.2, label="B: observed error rate of v2")
    ax2.plot([xm[mB][-1]], [rB[mB][-1] * 100], "o", ms=5, color=PALETTE["red"], zorder=5, clip_on=False)
    ax2.axhline(ERR_LIMIT * 100, color=PALETTE["fail"], lw=1.1, ls="--")
    ax2.text(xe[-1] - 1, ERR_LIMIT * 100 + 0.12, "guardrail 1 %", ha="right", va="bottom", fontsize=8,
             color=PALETTE["fail"])
    below = np.nonzero(hiA < ERR_LIMIT)[0]
    if len(below):
        xb0 = xm[below[0]]
        ax2.annotate(f"A: upper bound below 1 % from {clock(xb0)}\n(after {int(cnA[below[0]]):,} v2 requests)",
                     xy=(xb0, ERR_LIMIT * 100), xytext=(xb0 + 5, 1.3), fontsize=7.8, va="bottom",
                     color=PALETTE["ink"], arrowprops=dict(arrowstyle="-", color=PALETTE["slate"], lw=0.8,
                                                           relpos=(0.0, 0.0)))
    if hb.get("rolled_back"):
        ax2.annotate(f"B: {int(ceB[mB][-1])} error(s) in {int(cnB[mB][-1])} requests",
                     xy=(endB, min(rB[mB][-1] * 100, 3.9)), xytext=(endB + 6, 3.0), fontsize=8,
                     color=PALETTE["red_dark"], arrowprops=dict(arrowstyle="-", color=PALETTE["red"], lw=0.8))
    ax2.set_ylim(0, 4)
    ax2.set_ylabel("v2 error rate (%)\ncumulative")
    ax2.set_xlim(xe[0], xe[-1])
    ax2.set_xticks(np.arange(RELEASE_START_MIN, RELEASE_START_MIN + H + 1, 30))
    ax2.xaxis.set_major_formatter(fmt_clock)
    ax2.set_xlabel("Time of day (plotted day = simulated day #0)")
    ax2.legend(loc="upper right", fontsize=7.5, ncol=1, bbox_to_anchor=(1.0, 0.86))
    savefig(fig, "s7_rollout")
    plt.close(fig)

    # (c) blast radius bars (scenario B, mean of simulated days, whiskers p10-p90)
    order = ["canary", "blue_green", "big_bang_1min", "big_bang"]
    colors = [PALETTE["red"], PALETTE["slate"], PALETTE["grey2"], PALETTE["ink"]]
    cats = [strats[k]["short"] for k in order]
    fig, axs = plt.subplots(1, 2, figsize=(7.5, 3.9))
    for ax, (metric, ttl, fmt) in zip(axs, (("served", "Requests served by faulty v2", "{:,.0f}"),
                                            ("failed", "Failed requests (HTTP errors)", "{:,.1f}"))):
        mean = np.array([summary[k]["B"][f"{metric}_mean"] for k in order])
        p10 = np.array([summary[k]["B"][f"{metric}_p10"] for k in order])
        p90 = np.array([summary[k]["B"][f"{metric}_p90"] for k in order])
        xb = np.arange(len(order))
        ax.bar(xb, mean, color=colors, width=0.62, zorder=3)
        ax.errorbar(xb, mean, yerr=[np.clip(mean - p10, 0, None), np.clip(p90 - mean, 0, None)], fmt="none",
                    ecolor=PALETTE["slate"], elinewidth=1.0, capsize=3, zorder=4)
        top = float(max(p90.max(), mean.max()))
        for xi, mv, hv in zip(xb, mean, p90):
            ax.text(xi, max(mv, hv) + top * 0.03, fmt.format(mv), ha="center", va="bottom", fontsize=9,
                    fontweight="bold", color=PALETTE["ink"])
        ax.set_xticks(xb)
        ax.set_xticklabels(cats, fontsize=8)
        ax.set_ylim(0, top * 1.18)
        ax.set_title(ttl, fontsize=10.5)
        ax.grid(axis="x", visible=False)
    fig.suptitle(f"Blast radius of a faulty release (mean of {R_MAIN:,} simulated days; whiskers p10-p90)",
                 fontsize=11.5, fontweight="bold", y=1.0)
    fig.text(0.5, -0.07, "Every request served by faulty v2 also got a wrong risk score (mis-ordered features).\n"
                         "Big-bang rolls back by redeploying v1 (10 min); the light bar assumes a 1-min rollback.",
             ha="center", fontsize=7.8, color=PALETTE["slate"], linespacing=1.4)
    fig.tight_layout()
    savefig(fig, "s7_blast_radius")
    plt.close(fig)

    # ---------------- chart data (compact, <= 200 points per series)
    tday = np.arange(0, 1440, 15)
    chart_data = {
        "s7_traffic": {"x_time": [clock(x) for x in tday], "requests_per_hour": [r(v, 1) for v in RATE_H_DAY[tday]],
                       "rollout_window": [clock(r0), clock(r1)],
                       "stage_boundaries": [clock(RELEASE_START_MIN + WINDOW_MIN * k) for k in range(len(STAGES) + 1)],
                       "requests_per_day": r(day_total, 0)},
        "s7_rollout": {
            "x_minute_ending": [clock(x) for x in xe[1:]],
            "x_note": "share = traffic on v2 during the minute ending at x; error rates = cumulative at x",
            "series": {
                "share_v2_A_pct": [r(v, 1) for v in step_y(recA["share"])[:-1]],
                "share_v2_B_pct": [r(v, 1) for v in step_y(recB["share"])[:-1]],
                "cum_error_rate_A_pct": [None] * pre + [r(v * 100, 3) for v in rA],
                "cum_error_rate_A_upper95_pct": [None] * pre + [r(v * 100, 3) for v in hiA],
                "cum_error_rate_B_pct": [None] * pre + [r(v * 100, 3) if ok else None for v, ok in zip(rB, mB)]},
            "guardrail_error_rate_pct": ERR_LIMIT * 100,
            "stage_labels": {clock(RELEASE_START_MIN + WINDOW_MIN * k): f"{int(STAGES[k] * 100)}%"
                             for k in range(len(STAGES))},
            "rollback_marker": {k: hb.get(k) for k in ("decision_clock", "rollback_done_clock", "tripped",
                                                        "requests_seen_at_decision", "psi_at_decision", "served",
                                                        "failed")},
            "v1_retired": clock(xr)},
        "s7_blast_radius": {
            "categories": [strats[k]["label"] for k in order], "highlight": strats["canary"]["label"],
            "served_by_faulty": {"mean": [summary[k]["B"]["served_mean"] for k in order],
                                 "p10": [summary[k]["B"]["served_p10"] for k in order],
                                 "p90": [summary[k]["B"]["served_p90"] for k in order]},
            "failed_requests": {"mean": [summary[k]["B"]["failed_mean"] for k in order],
                                "p10": [summary[k]["B"]["failed_p10"] for k in order],
                                "p90": [summary[k]["B"]["failed_p90"] for k in order]},
            "colors": dict(zip([strats[k]["label"] for k in order], colors))},
    }

    # ---------------- key findings (built from the numbers)
    sc_a, sc_b = summary["canary"]["A"], summary["canary"]["B"]
    bg_b, bb_b, bb1_b = summary["blue_green"]["B"], summary["big_bang"]["B"], summary["big_bang_1min"]["B"]
    np_b = summary["canary_no_psi"]["B"]
    fa_alpha = {row["value"]: row["A_false_rollback_pct"] for row in sens_rows
                if row["factor"].startswith("per-check") and row["strategy"] == strats["canary"]["label"]}
    low = {row["strategy"]: row for row in sens_rows if row["factor"].startswith("traffic") and row["value"] == 0.2}
    low_c, low_bg = low[strats["canary"]["label"]], low[strats["blue_green"]["label"]]
    steps_hit = [k for k, v in sc_b["caught_at_step_pct"].items() if v]
    where = f"always at the {steps_hit[0]} step" if len(steps_hit) == 1 else "at the " + ", ".join(steps_hit) + " steps"
    fr = sc_a.get("false_rollback_tripped_pct")
    fr_txt = ""
    if fr:
        main_g = max(fr, key=fr.get)
        fr_txt = (f" ({fr[main_g]:.0f} % of them by the {main_g.replace('_', ' ').replace('psi', 'PSI')} check, "
                  f"median {sc_a['false_rollback_requests_seen_median']:.0f} requests seen)")
    key_findings = [
        f"Healthy v2 (A): the canary reached 100 % after {to_100['canary']} min and retired v1 after "
        f"{retired['canary']} min; it was wrongly rolled back on {sc_a['false_rollback_pct']} % of {R_MAIN:,} "
        f"simulated days{fr_txt} with 99.9 % confidence per check, versus {fa_alpha[0.05]} % if every per-minute "
        f"check used the usual 95 % level.",
        f"Faulty v2 (B): the canary rolled back automatically on {sc_b['detected_pct']:.0f} % of days, a median "
        f"{sc_b['detect_min_median']:.0f} min after the start and {where} (only about {exp_stage[0]:.0f} requests "
        f"per 30 min at {rate_at_start:,.0f} req/h); on average {sc_b['served_mean']:.1f} requests reached the faulty "
        f"version and {sc_b['failed_mean']:.2f} failed.",
        f"For the same faulty release, blue-green exposed {bg_b['served_mean']:.0f} requests "
        f"({bg_b['failed_mean']:.1f} failed) and big-bang {bb_b['served_mean']:.0f} ({bb_b['failed_mean']:.1f} failed; "
        f"{bb1_b['served_mean']:.0f} even with a 1-min rollback): about {bg_b['served_mean'] / sc_b['served_mean']:.0f}x "
        f"and {bb_b['served_mean'] / sc_b['served_mean']:.0f}x the canary's blast radius.",
        f"The PSI guardrail did the catching (faulty-score PSI {psi_pop['v2_faulty']:.1f} vs the 0.1 limit; ranking AUC "
        f"{auc['v2_faulty_feature_order']:.2f} vs {auc['v2_healthy']:.2f}): +120 ms lifts p95 from "
        f"{lat_stats['healthy_p95_ms']:.0f} to {lat_stats['faulty_p95_ms']:.0f} ms, barely over the 300 ms limit, "
        f"and proving 2.5 % > 1 % errors took "
        f"a median {np_b['requests_seen_at_decision_median']:.0f} requests, so without PSI the canary let at least "
        f"{np_b['served_mean']:.0f} requests through on average and passed all four steps undetected on "
        f"{np_b['undetected_pct']} % of days.",
        f"Traffic level matters: at 0.2x traffic ({0.2 * TRAFFIC_MIN_H:.0f}-{0.2 * TRAFFIC_MAX_H:.0f} req/h, closer to "
        f"EarlyAlert-only volume) the canary still exposed only "
        f"{low_c['B_served_by_faulty_mean']:.0f} requests but needed a median {low_c['B_detect_min_median']:.0f} min "
        f"to decide, while blue-green's exposure fell to {low_bg['B_served_by_faulty_mean']:.0f}.",
        f"Running v1 and v2 side by side costs about USD {overlap_cost['canary']:.2f} per canary release and "
        f"USD {overlap_cost['blue_green']:.2f} per blue-green release ({MIN_REPLICAS} CPU replicas at "
        f"USD {PRICE_CPU['value']}/h, {PRICE_CPU['status']} price): safety costs time, not money.",
    ]

    limitations = [
        "All traffic, students, scores, errors and latencies are synthetic; the 300-1,500 req/h curve is the "
        "range given for an EarlyAlert online + chatbot API mix. EarlyAlert alone would be much thinner (the 0.2x "
        "traffic sensitivity shows the canary then needs far longer to decide).",
        "Latency, network delay, the 1-minute metric lag and the rollback times (1 min canary/blue-green, 10 min "
        "big-bang redeploy) are modelled assumptions, not cloud measurements. The per-minute PSI check assumes a "
        "custom canary analyser reading the gateway's prediction logs; managed drift monitoring usually runs on a "
        "slower schedule.",
        "The fault is constant and load-independent. The analyser pools all v2 requests since the start, which "
        "helps at low traffic but would dilute a regression that only appears at higher load; real faults can "
        "also be intermittent.",
        "A golden-set prediction test in CI (fixed inputs, compare v2 with v1 scores) would probably catch this exact "
        "feature-order bug before any traffic; the scenario assumes it slipped through, as in-request parsing bugs "
        "often do.",
        "Blue-green is assumed to have the same automatic per-minute guardrails as the canary; with manual "
        "dashboards it would behave more like big-bang.",
    ]

    labels = {
        "measured_on_laptop": {
            "what": "single-request EarlyAlert GBT inference time (predict_proba, 1 row)",
            "label": "measured on a MacBook Air M2 laptop (local); reported for context only, NOT used in the "
                     "simulated latency"},
        "computed_from_synthetic_data": ["AUC of v1/v2/faulty v2", "risk-score distributions", "PSI values",
                                         "PSI sampling-noise levels"],
        "modelled": ["traffic per minute", "gateway latency (RTT + server time)", "error rates",
                     "detection times", "requests served by faulty v2", "failed requests", "false-rollback rates"],
        "illustrative_prices": {"cpu_serving_hour": {"value": PRICE_CPU["value"], "status": PRICE_CPU["status"],
                                                     "used_for": "extra overlap cost per release"}},
        "statement": "Modelled results (assumption-driven), not measurements of a real cloud deployment.",
    }

    setup = {
        "workload": "EarlyAlert online scoring endpoint (Vertex AI Endpoint, autoscaled CPU) behind the campus API "
                    "gateway; v1 = champion, v2 = new version",
        "from_assumptions_json": {
            "students": {"value": N_STUDENTS, "status": ASM["scenario"]["students"]["status"]},
            "rtt_campus_to_cloud_ms": {"value": RTT["value"], "status": RTT["status"]},
            "cpu_serving_hour_usd": {"value": PRICE_CPU["value"], "status": PRICE_CPU["status"]},
        },
        "task_given": {
            "rollout_steps_pct": [int(s * 100) for s in STAGES], "observation_window_min": WINDOW_MIN,
            "guardrails": {"error_rate_max": ERR_LIMIT, "p95_latency_max_ms": P95_LIMIT_MS, "psi_max": PSI_LIMIT},
            "canary_rollback_within_min": CANARY_ROLLBACK_MIN,
            "fault_B": {"error_rate": FAULT_ERR, "extra_latency_ms": FAULT_SHIFT_MS,
                        "cause": "feature-order mismatch (serving code sends the features in alphabetical order)"},
            "traffic_range_req_per_hour": [TRAFFIC_MIN_H, TRAFFIC_MAX_H],
            "status": "assumption (given for this simulation)"},
        "extra_assumptions": {
            "traffic_shape": {"value": "sum of three bumps (11:00, 14:45, 21:00), rescaled to 300-1,500 req/h; "
                                       "Poisson arrivals per minute", "status": "assumption"},
            "release_start": {"value": clock(RELEASE_START_MIN), "status": "assumption"},
            "metric_lag_min": {"value": METRIC_LAG_MIN, "status": "assumption"},
            "analyser": {"value": "runs every minute on all v2 requests since the start (big-bang: one check at "
                                  "30 min); one-sided tests per guardrail", "status": "assumption (design choice)"},
            "per_check_false_alarm_level": {"value": ALPHA, "status": "assumption (fixed before results; "
                                                                      "sensitivity 0.05/0.01/0.001 reported)"},
            "psi_rule": {"value": f"{PSI_BINS} bins = champion deciles; pseudo-count {PSI_SMOOTH}; breach if "
                                  "PSI minus its expected small-sample value > 0.1 AND PSI above the 99.9 % "
                                  "same-distribution noise level for that sample size (40,000 Monte Carlo draws "
                                  "per size)", "status": "assumption (design choice)"},
            "baseline_error_rate": {"value": BASE_ERR, "status": "assumption"},
            "server_time_ms": {"value": {"dist": "lognormal", "median": SERVER_MEDIAN_MS, "p95": SERVER_P95_MS},
                               "status": "assumption"},
            "gateway_latency": {"value": "campus->cloud RTT + server time (one RTT, persistent connection)",
                                "status": "assumption"},
            "blue_green_switchback_min": {"value": BLUEGREEN_SWITCHBACK_MIN, "status": "assumption"},
            "big_bang_rollback_redeploy_min": {"value": BIGBANG_REDEPLOY_MIN,
                                               "status": "assumption (1-min variant also reported)"},
            "replicas_per_version": {"value": MIN_REPLICAS, "status": "assumption"},
            "green_warmup_min": {"value": GREEN_WARMUP_MIN, "status": "assumption"},
            "synthetic_cohorts": {"value": f"{N_COHORT:,} student-weeks per training/test cohort; scored population "
                                           f"= {N_STUDENTS:,} students; requests pick a student uniformly",
                                  "status": "assumption"},
            "model": {"value": "HistGradientBoostingClassifier (200 trees, 15 leaves); no calibration step",
                      "status": "assumption"},
            "simulated_days": {"value": {"main": R_MAIN, "sensitivity": R_SENS}, "status": "simulation setting"},
        },
    }

    results = {
        "traffic": {"requests_per_day": r(day_total, 0), "min_req_per_h": r(RATE_H_DAY.min(), 1),
                    "max_req_per_h": r(RATE_H_DAY.max(), 1), "peak_time": clock(int(np.argmax(RATE_H_DAY))),
                    "req_per_h_at_release_start": r(rate_at_start, 1),
                    "expected_v2_requests_per_canary_step": {f"{int(STAGES[k] * 100)}%": r(exp_stage[k], 1)
                                                             for k in range(len(STAGES))}},
        "model_versions": {
            "auc_on_synthetic_test_cohort": {k: r(v, 4) for k, v in auc.items()},
            "mean_score": {"v1": r(s_champ.mean(), 4), "v2_healthy": r(s_heal.mean(), 4),
                           "v2_faulty": r(s_faul.mean(), 4)},
            "psi_vs_champion_all_students": {k: r(v, 4) for k, v in psi_pop.items()},
            "score_decile_shares": {"v2_healthy": [r(v, 4) for v in p_heal], "v2_faulty": [r(v, 4) for v in p_faul]},
            "positive_rate_train": r(yv1.mean(), 4)},
        "latency_model": {k: r(v, 2) for k, v in lat_stats.items()},
        "psi_noise_level": {str(n): {"expected_psi": r(np.interp(n, null_n, null_mean), 4),
                                     "q99_9": r(np.interp(n, null_n, null_q[ALPHA]), 4)}
                            for n in (5, 10, 20, 50, 100, 200, 500, 1000)},
        "strategies": {sk: {"label": strats[sk]["label"], "role": strats[sk]["role"],
                            "rollback_min": strats[sk]["rollback"], "minutes_to_100pct": to_100[sk],
                            "v1_retired_after_min": retired[sk],
                            "extra_overlap_cost_usd": r(overlap_cost[sk], 3),
                            "scenario_A_healthy": summary[sk]["A"], "scenario_B_faulty": summary[sk]["B"]}
                       for sk in strats},
        "notes": [
            "Detection time = minutes from the 10:00 release start to the rollback decision; the rollback then takes "
            "1 min (canary, blue-green) or 10 min (big-bang redeploy) during which v2 keeps its traffic share.",
            "Requests served by v2 are counted until 12:30. On days where a faulty v2 passed every step undetected "
            "(only the canary without PSI) it would keep serving after 12:30, so those means are lower bounds.",
            "Plotted day = simulated day #0 for every strategy (rule fixed in code); its percentile among the "
            "2,000 days is given in plotted_day_0."],
        "plotted_day_0": day0,
        "plotted_day_0_canary_A_observed_p95_by_step": stage_p95,
        "sensitivity": sens_rows,
        "measured_inference_ms_laptop": {"median": r(np.median(lat_inf), 3), "p95": r(np.percentile(lat_inf, 95), 3),
                                         "calls": int(len(lat_inf)),
                                         "label": "measured on a MacBook Air M2 laptop (local); context only"},
    }

    runtime = time.perf_counter() - T0
    payload = {
        "title": "Safe deployment: canary with automatic rollback vs blue-green vs big-bang (EarlyAlert online)",
        "question": "If a new EarlyAlert model version is faulty, how many requests does it reach (and how many fail) "
                    "before it is pulled back under canary, blue-green and big-bang, and what does the safety cost a "
                    "healthy release?",
        "setup": setup,
        "results": results,
        "chart_data": chart_data,
        "figures": ["s7_rollout", "s7_blast_radius", "s7_traffic"],
        "tables": ["s7_strategies", "s7_sensitivity"],
        "key_findings": key_findings,
        "limitations": limitations,
        "labels": labels,
        "machine": machine_info(),
        "runtime_s": round(runtime, 1),
        "timings_s": {k: round(v, 2) for k, v in timings.items()},
    }
    save_result(KEY, clean(payload))
    print(f"[{KEY}] done in {runtime:.1f} s")
    for f in key_findings:
        print(" -", f)


if __name__ == "__main__":
    main()
