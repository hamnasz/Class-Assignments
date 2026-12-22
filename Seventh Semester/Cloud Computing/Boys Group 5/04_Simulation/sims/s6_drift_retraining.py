"""S6 - EarlyAlert drift monitoring and retraining policies over future terms T5-T12.

Engineering question: after EarlyAlert is deployed, which monitoring signals reveal that the incoming data (data
drift) or the feature-to-risk relation (concept drift) has changed, and which retraining policy - never, every term,
or only when monitoring triggers - keeps ranking quality (ROC-AUC) close to the best for the fewest retrains?

Run from 04_Simulation:  python3 sims/s6_drift_retraining.py
Depends on S1 (artifacts/earlyalert/registry.json, the registered artifact, data/earlyalert_T1-T4.csv). If those are
missing it runs sims/s1_earlyalert_mlops.py first. S1 files are only read, never written.

Design (all choices are listed in setup.extra_assumptions):
* Model: the registry's champion; if the champion alias is empty, the challenger (S1's documented fallback model).
  Policy (a) serves the saved artifact itself. Retrains rebuild the same model family + hyperparameters.
* World: T5..T12, 3,000 new synthetic students per term from earlyalert_data.generate_cohort (fixed streams).
  T5 continues S1's T4 drift state; T6 new LMS release (video minutes, login counting); T7 attendance tracking
  change; T9 grading-policy change (concept drift). The schedule was fixed before the policy results were seen.
* Clock: features exist at week 6 of a term; labels arrive at term end. Every decision is made at the end of term t,
  a retrain uses the latest two labelled terms (t-1, t) and the new model first serves term t+1.
* Monitoring: PSI per feature (10 quantile bins of the reference; ties merge bins), KS test (chi-square for program),
  prediction-score PSI, ROC-AUC at term end. PSI bands < 0.10 / 0.10-0.25 / > 0.25 are industry conventions.
* Policy (c) compares each term with the training window of the model in service (the reference resets after every
  retrain) and with that model's own validation baseline (S1 model: registry T3 AUC; retrained model: 5-fold
  out-of-fold AUC on its window). The heatmap shows PSI against the original training data T1-T2.
* Many independent synthetic futures (fixed stream names) separate policy effects from sampling noise.
"""
from __future__ import annotations

import hashlib
import json
import os
import pathlib
import subprocess
import sys
import time

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))
from common import (ARTIFACTS, DATA, PALETTE, RESULTS, ROOT, SEED, TABLES, load_assumptions,  # noqa: E402
                    machine_info, rng, save_result, savefig, style)
import earlyalert_data as ead  # noqa: E402
from earlyalert_data import generate_cohort  # noqa: E402

import joblib  # noqa: E402
import numpy as np  # noqa: E402
import pandas as pd  # noqa: E402
from scipy.stats import chi2_contingency, ks_2samp  # noqa: E402
from sklearn.compose import ColumnTransformer  # noqa: E402
from sklearn.ensemble import HistGradientBoostingClassifier, RandomForestClassifier  # noqa: E402
from sklearn.inspection import permutation_importance  # noqa: E402
from sklearn.isotonic import IsotonicRegression  # noqa: E402
from sklearn.linear_model import LogisticRegression  # noqa: E402
from sklearn.metrics import roc_auc_score  # noqa: E402
from sklearn.model_selection import StratifiedKFold  # noqa: E402
from sklearn.pipeline import Pipeline  # noqa: E402
from sklearn.preprocessing import FunctionTransformer, OneHotEncoder, StandardScaler  # noqa: E402

# =====================================================================================================
# Configuration. Items marked ASSUMPTION are scenario/design choices; all are copied to setup.extra_assumptions.
# =====================================================================================================
KEY = "s6_drift_retraining"
SCRIPT = pathlib.Path(__file__).resolve()
SIMS = SCRIPT.parent
S1_SCRIPT = SIMS / "s1_earlyalert_mlops.py"
GEN_FILE = SIMS / "earlyalert_data.py"
REGISTRY = ARTIFACTS / "earlyalert" / "registry.json"
S1_RESULT = RESULTS / "s1_earlyalert.json"
S1_DATA = DATA / "earlyalert_T1-T4.csv"

FUTURE_TERMS = list(range(5, 13))  # task spec: T5..T12
N_PER_TERM = 3000  # task spec
STREAM = "s6_future"  # future k uses stream f"{STREAM}_f{k:02d}" (generate_cohort adds "|term<t>")
MAIN_FUTURE = 0  # the future whose trigger log, PSI heatmap and bootstrap CIs are reported in detail

# ASSUMPTION: drift schedule for T5-T12 (fixed before any policy result was looked at). T5 = S1's T4 state.
LMS_RELEASE_TERM = 6
LMS_VIDEO_STEP = 1.25  # x recorded video minutes at the LMS release (background/auto-play now counted)
VIDEO_CREEP_PER_TERM = 0.10  # + video scale units per term after the release (more recorded content)
LOGIN_SCALE = {6: 1.30, 7: 1.45, 8: 1.55}  # mobile-app sessions counted as logins; adoption ramps up ...
LOGIN_SCALE_AFTER = 1.60  # ... and saturates from T9
ATTENDANCE_TRACKING_TERM = 7
ATTENDANCE_TRACKING_SHIFT = -0.05  # QR/biometric check-in: late arrivals recorded absent (per-session probability)
CONCEPT_TERM = 9
CONCEPT_SHIFT = 1.0  # generator maximum: quiz + late-work weights x2, attendance-bar + engagement weights x0.5
S1_T4_FALLBACK = {"video_minutes_scale": 1.6, "attendance_shift": -0.05}  # used only if S1's JSON lacks it

# Monitoring (PSI bands are industry conventions, not statistical tests)
PSI_BINS = 10  # task spec: 10 quantile bins of the reference
PSI_EPS = 1e-4  # ASSUMPTION: floor for empty-bin proportions (common convention)
BAND_MODERATE, BAND_SIGNIFICANT = 0.10, 0.25  # conventional PSI bands
# Policy (c) triggers (task spec)
TRIG_KEY_PSI = 0.25  # any key feature PSI > 0.25
TRIG_FEATURE_PSI, TRIG_N_FEATURES = 0.10, 2  # or >= 2 features with PSI > 0.10
TRIG_AUC_DROP = 0.03  # or ROC-AUC more than 0.03 below the model's validation baseline
KEY_FEATURE_MIN_IMPORTANCE = 0.005  # ASSUMPTION: "key" = permutation importance (ROC-AUC drop) >= 0.005
RETRAIN_WINDOW = 2  # task spec: latest 2 labelled terms
CV_FOLDS = 5  # ASSUMPTION: out-of-fold AUC = validation baseline + score reference of a retrained model
CAPACITY = 0.20  # same as S1: advisors contact the top 20 % per term
N_BOOT = 1000  # Poisson bootstrap replicates (future 0), paired across policies
# ASSUMPTION: futures per model family (fixed, so results never depend on machine speed)
N_FUTURES_BY_FAMILY = {"logreg": 20, "hgb": 8, "rf": 4}
# ASSUMPTION: recommendation rule, declared before results: among policies whose mean AUC over T5-T12 (mean of all
# futures) is within REC_TOL_MEAN of the best and that are never more than REC_TOL_TERM below the best policy in any
# term, recommend the one with the fewest retrains (ties: higher mean AUC).
REC_TOL_MEAN = 0.005
REC_TOL_TERM = 0.015
S1_AUC_GATE = 0.80  # S1 gate, drawn for reference

POLICIES = ["a", "b", "c"]  # the three task-spec policies (figures, tables, recommendation)
# Drift-triggered variants: "c" is the task-spec policy; the others are diagnostic sensitivity runs (JSON only) that
# ask whether a tighter label-based (AUC) trigger would have caught the T9 concept change.
C_VARIANTS = {
    "c": {"psi_rules": True, "auc_drop": TRIG_AUC_DROP, "label": "(c) spec: PSI rules or AUC drop > 0.03"},
    "c_auc0.02": {"psi_rules": True, "auc_drop": 0.02, "label": "PSI rules or AUC drop > 0.02"},
    "c_auc0.01": {"psi_rules": True, "auc_drop": 0.01, "label": "PSI rules or AUC drop > 0.01"},
    "auc_only0.01": {"psi_rules": False, "auc_drop": 0.01, "label": "AUC drop > 0.01 only (no PSI rules)"},
}
SIM_POLICIES = ["a", "b"] + list(C_VARIANTS)
REC_TOL_SENSITIVITY = [0.001, 0.002, 0.003, 0.004, 0.005, 0.0075, 0.01]
DRIFT_KEY_FEATURE = {"video_minutes_scale": "video_minutes_per_week", "logins_scale": "logins_per_week",
                     "attendance_shift": "attendance_rate", "quiz_shift": "quiz_avg"}
PLABEL = {"a": "(a) Never retrain", "b": "(b) Scheduled: every term", "c": "(c) Drift-triggered"}
PDESC = {"a": "keep the S1 model for all terms",
         "b": "retrain at the end of every term on the latest 2 terms",
         "c": "retrain at term end on the latest 2 terms only if a trigger fired"}
PRETTY = {"logins_per_week": "LMS logins / week", "active_minutes_per_week": "LMS active minutes / week",
          "submission_rate": "Submission rate", "late_ratio": "Late-submission ratio", "quiz_avg": "Quiz average",
          "forum_posts": "Forum posts", "attendance_rate": "Attendance rate",
          "video_minutes_per_week": "Video minutes / week", "prior_cgpa": "Prior CGPA", "credit_load": "Credit load",
          "program": "Program mix", "__score__": "Risk score (model output)"}
SHORT = {"video_minutes_per_week": "video minutes", "attendance_rate": "attendance", "logins_per_week": "LMS logins",
         "quiz_avg": "quiz average"}
HEAT_ORDER = ["logins_per_week", "active_minutes_per_week", "video_minutes_per_week", "forum_posts",
              "submission_rate", "late_ratio", "quiz_avg", "attendance_rate", "prior_cgpa", "credit_load", "program"]
INJECTED = {"video_minutes_per_week": "S1 T2-T4 trend, T6 LMS release, +0.1/term",
            "logins_per_week": "T6 LMS release (login counting), adoption ramp",
            "attendance_rate": "S1 T3-T4 decline, T7 tracking change"}
EVENTS = [
    {"term": 6, "short": "LMS release", "kind": "covariate (measurement)",
     "detail": "new LMS release: recorded video minutes x1.25 then +0.1 per term; mobile-app sessions counted as "
               "logins (x1.30 at T6 rising to x1.60 by T9)"},
    {"term": 7, "short": "Attendance tracking", "kind": "covariate (recorded value; the 75 % rule uses it)",
     "detail": "QR/biometric check-in marks late arrivals absent: per-session recorded attendance -0.05"},
    {"term": 9, "short": "Grading policy (concept)", "kind": "concept",
     "detail": "grading-policy change: quiz and late-work weights on risk x2, attendance-bar and engagement "
               "weights x0.5; feature distributions unchanged by this event"},
]


# =====================================================================================================
# Small helpers
# =====================================================================================================
def sha256_full(path: pathlib.Path) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def r4(x):
    return None if x is None else float(round(float(x), 4))


def seed_int(stream: str) -> int:
    return int(rng(stream).integers(0, 2**31 - 1))


def band_of(psi: float) -> str:
    return "significant" if psi > BAND_SIGNIFICANT else "moderate" if psi >= BAND_MODERATE else "stable"


def rel(p: pathlib.Path) -> str:
    return str(pathlib.Path(p).resolve().relative_to(ROOT))


# ---- model family (mirrors S1's pipelines; rebuilt from the registry entry) ------------------------
def family_of(spec: dict) -> str:
    alg = spec["algorithm"]
    if alg.startswith("LogisticRegression"):
        return "logreg"
    if alg.startswith("RandomForest"):
        return "rf"
    if alg.startswith("HistGradientBoosting"):
        return "hgb"
    raise ValueError(f"unknown model family in registry: {alg}")


def uses_robust_inputs(spec: dict) -> bool:
    return spec.get("mitigation") == "robust_features" or spec["params"].get("mitigation") == "robust_features"


def calibrates(spec: dict) -> bool:
    return "isotonic" in str(spec["params"].get("calibration") or "")


def make_pipe(clf, *, scale: bool, robust: bool) -> Pipeline:
    """Same structure as S1: column selection -> scaler/passthrough + one-hot program -> classifier."""
    inputs = ead.ROBUST_FEATURES if robust else ead.FEATURES
    numeric = [c for c in inputs if c in ead.NUMERIC_FEATURES]
    select = FunctionTransformer(ead.select_connectivity_robust_inputs if robust else ead.select_model_inputs)
    prep = ColumnTransformer([
        ("num", StandardScaler() if scale else "passthrough", numeric),
        ("cat", OneHotEncoder(handle_unknown="ignore", sparse_output=False), ead.CATEGORICAL_FEATURES),
    ])
    return Pipeline([("select", select), ("prep", prep), ("clf", clf)])


def build_estimator(spec: dict) -> Pipeline:
    fam, p, robust = family_of(spec), spec["params"], uses_robust_inputs(spec)
    if fam == "logreg":
        return make_pipe(LogisticRegression(C=float(p.get("C", 1.0)), max_iter=int(p.get("max_iter", 2000))),
                         scale=True, robust=robust)
    if fam == "rf":
        return make_pipe(RandomForestClassifier(n_estimators=int(p["n_estimators"]),
                                                max_features=p.get("max_features", "sqrt"),
                                                min_samples_leaf=int(p.get("min_samples_leaf", 1)),
                                                random_state=int(p["random_state"]), n_jobs=-1),
                         scale=False, robust=robust)
    return make_pipe(HistGradientBoostingClassifier(learning_rate=float(p["learning_rate"]),
                                                    max_leaf_nodes=int(p["max_leaf_nodes"]),
                                                    min_samples_leaf=int(p["min_samples_leaf"]),
                                                    l2_regularization=float(p.get("l2_regularization", 0.0)),
                                                    max_iter=int(p["max_iter"]), early_stopping=False,
                                                    random_state=int(p["random_state"])),
                     scale=False, robust=robust)


class IsotonicOnOOF:
    """Base model refit on the whole window + isotonic map fitted on its out-of-fold scores (no later labelled term
    exists at retrain time, so the S1 recipe 'calibrate on the next term' cannot be copied)."""

    def __init__(self, base, iso):
        self.base, self.iso = base, iso

    def predict_proba(self, X):
        p = self.iso.predict(self.base.predict_proba(X)[:, 1])
        return np.column_stack([1 - p, p])


def unwrap_base(model):
    """Raw base pipeline of an S1 artifact (CalibratedClassifierCV(FrozenEstimator(pipe)) -> pipe)."""
    m = model
    if hasattr(m, "calibrated_classifiers_"):
        m = m.calibrated_classifiers_[0].estimator
    if hasattr(m, "estimator") and not isinstance(m, Pipeline):
        m = m.estimator
    return m


# ---- monitoring statistics --------------------------------------------------------------------------
def make_reference(df: pd.DataFrame, scores: np.ndarray, keep_values: bool = False) -> dict:
    """Quantile bin edges (10 bins; tied edges merged) + reference proportions for every feature and the score."""
    ref = {}
    cols = {f: df[f].to_numpy(float) for f in ead.NUMERIC_FEATURES}
    cols["__score__"] = np.asarray(scores, float)
    for f, x in cols.items():
        edges = np.unique(np.quantile(x, np.linspace(0, 1, PSI_BINS + 1)[1:-1]))
        k = len(edges) + 1
        p = np.bincount(np.searchsorted(edges, x, side="left"), minlength=k) / len(x)
        ref[f] = {"kind": "numeric", "edges": edges, "p": p, "bins_used": int((p > 0).sum()),
                  "mean": float(x.mean()), **({"values": x} if keep_values else {})}
    for f in ead.CATEGORICAL_FEATURES:
        cats = list(ead.PROGRAMS)
        counts = df[f].astype(str).value_counts().reindex(cats, fill_value=0).to_numpy(float)
        ref[f] = {"kind": "categorical", "cats": cats, "p": counts / counts.sum(), "counts": counts,
                  "bins_used": int((counts > 0).sum())}
    return ref


def psi_detail(entry: dict, x) -> dict:
    """PSI = sum (q - p) ln(q / p) over the reference bins; proportions floored at PSI_EPS."""
    if entry["kind"] == "numeric":
        x = np.asarray(x, float)
        q = np.bincount(np.searchsorted(entry["edges"], x, side="left"), minlength=len(entry["p"])) / len(x)
    else:
        q = pd.Series(np.asarray(x).astype(str)).value_counts().reindex(entry["cats"], fill_value=0).to_numpy(float)
        q = q / q.sum()
    p = entry["p"]
    pf, qf = np.maximum(p, PSI_EPS), np.maximum(q, PSI_EPS)
    terms = (qf - pf) * np.log(qf / pf)
    clipped = int((((p == 0) & (q > 0)) | ((q == 0) & (p > 0))).sum())
    return {"psi": float(terms.sum()), "p": p, "q": q, "contrib": terms, "floor_clipped_bins": clipped}


def psi_value(entry: dict, x) -> float:
    return psi_detail(entry, x)["psi"]


def drift_test(entry: dict, x) -> dict:
    """Two-sample KS test (numeric) or chi-square test of the category mix (program). Needs keep_values=True."""
    if entry["kind"] == "numeric":
        r = ks_2samp(entry["values"], np.asarray(x, float))
        return {"test": "KS", "stat": float(r.statistic), "p_value": float(r.pvalue)}
    q = pd.Series(np.asarray(x).astype(str)).value_counts().reindex(entry["cats"], fill_value=0).to_numpy(float)
    chi2, pv, _, _ = chi2_contingency(np.vstack([entry["counts"], q]))
    return {"test": "chi-square", "stat": float(chi2), "p_value": float(pv)}


# ---- performance metrics ----------------------------------------------------------------------------
def ece(y: np.ndarray, p: np.ndarray, bins: int = 10) -> float:
    idx = np.clip((p * bins).astype(int), 0, bins - 1)
    tot = 0.0
    for b in range(bins):
        m = idx == b
        if m.any():
            tot += m.sum() * abs(y[m].mean() - p[m].mean())
    return tot / len(y)


def tp_at_capacity(y: np.ndarray, s: np.ndarray, tiebreak: np.ndarray) -> int:
    """At-risk students inside the advisors' top-20 % list (ties: fixed-seed random)."""
    k = int(round(CAPACITY * len(s)))
    order = np.lexsort((tiebreak, s))[::-1]
    flags = np.zeros(len(s), dtype=bool)
    flags[order[:k]] = True
    return int((flags & (y == 1)).sum())


def auc_boot(y: np.ndarray, s: np.ndarray, W: np.ndarray) -> np.ndarray:
    """Weighted ROC-AUC for every row of W (Poisson bootstrap weights); ties count 1/2 (as roc_auc_score)."""
    order = np.argsort(s, kind="mergesort")
    ss, ys, Ws = s[order], y[order], W[:, order]
    starts = np.flatnonzero(np.r_[True, ss[1:] != ss[:-1]])
    pos = np.add.reduceat(Ws * (ys == 1), starts, axis=1)
    neg = np.add.reduceat(Ws * (ys == 0), starts, axis=1)
    below = np.cumsum(neg, axis=1) - neg
    return (pos * (below + 0.5 * neg)).sum(axis=1) / (pos.sum(axis=1) * neg.sum(axis=1))


def term_metrics(y, s, tiebreak, high_cut) -> dict:
    tp = tp_at_capacity(y, s, tiebreak)
    return {"auc": float(roc_auc_score(y, s)), "recall_at_top20": float(tp / max((y == 1).sum(), 1)),
            "tp_at_top20": tp, "ece": float(ece(y, s)), "mean_predicted": float(s.mean()),
            "observed_rate": float(y.mean()),
            "share_ge_s1_high_cutoff": (float((s >= high_cut).mean()) if high_cut is not None else None)}


# ---- retraining job (what a scheduled or triggered pipeline run does) ----------------------------------
def retrain_job(spec: dict, window_df: pd.DataFrame, window: tuple, future: int) -> dict:
    """Fit the registry recipe on the window, estimate its validation baseline (5-fold out-of-fold AUC), and build
    the new monitoring reference. CPU time (process, all threads) and wall time are measured on the laptop."""
    cpu0, wall0 = time.process_time(), time.perf_counter()
    X, y = window_df[ead.FEATURES], window_df[ead.LABEL].to_numpy()
    skf = StratifiedKFold(n_splits=CV_FOLDS, shuffle=True,
                          random_state=seed_int(f"s6_cv|f{future:02d}|T{window[0]}-T{window[1]}"))
    oof = np.empty(len(y))
    for tr_idx, te_idx in skf.split(X, y):
        m = build_estimator(spec).fit(X.iloc[tr_idx], y[tr_idx])
        oof[te_idx] = m.predict_proba(X.iloc[te_idx])[:, 1]
    final = build_estimator(spec).fit(X, y)
    if calibrates(spec):
        iso = IsotonicRegression(out_of_bounds="clip", y_min=0.0, y_max=1.0).fit(oof, y)
        model, ref_scores = IsotonicOnOOF(final, iso), iso.predict(oof)
    else:
        model, ref_scores = final, oof
    baseline = float(roc_auc_score(y, oof))
    reference = make_reference(window_df, ref_scores)
    cpu, wall = time.process_time() - cpu0, time.perf_counter() - wall0
    return {"id": f"r(T{window[0]}-T{window[1]})", "trained_on": f"T{window[0]}+T{window[1]}", "model": model,
            "reference": reference, "baseline_auc": baseline, "baseline_kind": f"{CV_FOLDS}-fold out-of-fold AUC",
            "cpu_s": cpu, "wall_s": wall, "window": window}


# =====================================================================================================
# One synthetic future: monitoring + the three policies
# =====================================================================================================
def run_future(k: int, spec: dict, champ: dict, s1_terms: dict, schedule: dict, ref0: dict, high_cut,
               detail: bool = False) -> dict:
    stream = f"{STREAM}_f{k:02d}"
    t_gen = time.perf_counter()
    data = dict(s1_terms)  # T4 (last S1 term) is shared by all futures: it is S1's real synthetic term
    for t in FUTURE_TERMS:
        data[t] = generate_cohort(t, N_PER_TERM, stream, schedule[t])
    gen_s = time.perf_counter() - t_gen

    state = {p: champ for p in SIM_POLICIES}
    jobs, score_cache = {}, {}
    per_term = {p: [] for p in SIM_POLICIES}
    psi_ref0, tests_ref0, psi_bins, mon_cpu = {}, {}, {}, []
    trig = {p: [] for p in C_VARIANTS}
    for t in FUTURE_TERMS:
        df = data[t]
        y = df[ead.LABEL].to_numpy()
        tb = rng(f"s6_tiebreak|f{k:02d}|T{t}").random(len(df))
        # -- monitoring against the original training data (what policy (a) sees; heatmap) --
        s_a = champ["model"].predict_proba(df)[:, 1]
        score_cache[(champ["id"], t)] = s_a
        psi_ref0[t] = {f: psi_value(ref0[f], df[f]) for f in ead.FEATURES}
        psi_ref0[t]["__score__"] = psi_value(ref0["__score__"], s_a)
        if detail:
            tests_ref0[t] = {f: drift_test(ref0[f], df[f]) for f in ead.FEATURES}
            tests_ref0[t]["__score__"] = drift_test(ref0["__score__"], s_a)
            psi_bins[t] = {f: psi_detail(ref0[f], df[f]) for f in ("attendance_rate", "video_minutes_per_week",
                                                                    "logins_per_week")}
        # -- each policy's model in service this term, scored at term end --
        for p in SIM_POLICIES:
            st = state[p]
            ck = (st["id"], t)
            if ck not in score_cache:
                score_cache[ck] = st["model"].predict_proba(df)[:, 1]
            s = score_cache[ck]
            per_term[p].append({"term": t, "model": st["id"], "trained_on": st["trained_on"],
                                **term_metrics(y, s, tb, high_cut)})
        last = t == FUTURE_TERMS[-1]
        # -- drift-triggered policies: monitoring against THEIR model's reference + its own validation baseline --
        for p, cfg in C_VARIANTS.items():
            st = state[p]
            cpu0 = time.process_time()
            psi_c = {f: psi_value(st["reference"][f], df[f]) for f in ead.FEATURES}
            if p == "c":
                mon_cpu.append(time.process_time() - cpu0)
            auc_c = per_term[p][-1]["auc"]
            key_hits = [f for f in champ["key_features"] if psi_c[f] > TRIG_KEY_PSI]
            moderate = [f for f in ead.FEATURES if psi_c[f] > TRIG_FEATURE_PSI]
            drop = st["baseline_auc"] - auc_c
            rules = {"key_feature_psi_gt_0.25": bool(key_hits) and cfg["psi_rules"],
                     "two_or_more_features_psi_gt_0.10": len(moderate) >= TRIG_N_FEATURES and cfg["psi_rules"],
                     "auc_drop_gt_threshold": drop > cfg["auc_drop"]}
            fired = any(rules.values())
            trig[p].append({"term": t, "model_in_service": st["id"], "reference": st["trained_on"],
                            "baseline_auc": st["baseline_auc"], "auc": auc_c, "auc_drop": drop,
                            "auc_drop_threshold": cfg["auc_drop"], "max_feature_psi": max(psi_c.values()),
                            "max_feature": max(psi_c, key=psi_c.get), "features_psi_gt_0.10": moderate,
                            "key_features_psi_gt_0.25": key_hits, "psi_vs_own_reference": psi_c, "rules": rules,
                            "fired": fired, "retrained": bool(fired and not last),
                            "note": ("horizon ends after T12; no retrain simulated" if (fired and last) else "")})
        # -- decisions at the end of term t: retrain on (t-1, t); the new model serves t+1 --
        if not last:
            window = (t - 1, t)
            if window not in jobs:  # identical windows give identical jobs, so policies share them
                jobs[window] = retrain_job(spec, pd.concat([data[t - 1], data[t]], ignore_index=True), window, k)
            job = jobs[window]
            state["b"] = job
            per_term["b"][-1]["retrain_after"] = True
            for p in C_VARIANTS:
                fired = trig[p][-1]["fired"]
                if fired:
                    state[p] = job
                per_term[p][-1]["retrain_after"] = bool(fired)
        for p in SIM_POLICIES:
            per_term[p][-1].setdefault("retrain_after", False)
            if per_term[p][-1]["retrain_after"]:
                j = jobs[(t - 1, t)]
                per_term[p][-1].update({"retrain_cpu_s": j["cpu_s"], "retrain_wall_s": j["wall_s"]})
    out = {"future": k, "stream": stream, "generation_s": gen_s, "per_term": per_term, "psi_ref0": psi_ref0,
           "trigger_log": trig["c"], "trig": trig, "monitoring_cpu_s_per_term": float(np.mean(mon_cpu)),
           "jobs": {f"T{w[0]}-T{w[1]}": {"cpu_s": j["cpu_s"], "wall_s": j["wall_s"], "baseline_auc": j["baseline_auc"]}
                    for w, j in jobs.items()}}
    if detail:
        out.update({"tests_ref0": tests_ref0, "psi_bins": psi_bins, "data": data, "score_cache": score_cache,
                    "data_summary": {t: {"base_rate": float(data[t][ead.LABEL].mean()),
                                         "attendance_below_75pct": float((data[t].attendance_rate < 0.75).mean()),
                                         "video_minutes_mean": float(data[t].video_minutes_per_week.mean()),
                                         "logins_mean": float(data[t].logins_per_week.mean()),
                                         "attendance_mean": float(data[t].attendance_rate.mean()),
                                         "quiz_mean": float(data[t].quiz_avg.mean())} for t in [4] + FUTURE_TERMS}})
    return out


# =====================================================================================================
# Main
# =====================================================================================================
def main():
    t_all = time.perf_counter()
    load_start = [round(x, 2) for x in os.getloadavg()]
    A = load_assumptions()

    # ---------------------------------------------------------------- 1. S1 inputs (read-only)
    if not (REGISTRY.exists() and S1_DATA.exists()):
        print("[s1] outputs missing -> running sims/s1_earlyalert_mlops.py first")
        subprocess.run([sys.executable, str(S1_SCRIPT)], cwd=str(ROOT), check=True)
    reg = json.loads(REGISTRY.read_text())
    aliases = reg.get("aliases", {})
    if aliases.get("champion"):
        alias, ver = "champion", aliases["champion"]
    elif aliases.get("challenger"):
        alias, ver = "challenger", aliases["challenger"]
    else:
        raise SystemExit("S1 registry has neither a champion nor a challenger alias; run S1 first")
    spec = reg["versions"][ver]
    art_path = ROOT / spec["artifact"]["path"]
    if not art_path.exists():
        print("[s1] artifact missing -> running S1 first")
        subprocess.run([sys.executable, str(S1_SCRIPT)], cwd=str(ROOT), check=True)
        reg = json.loads(REGISTRY.read_text())
        spec = reg["versions"][ver]
    fam = family_of(spec)
    n_futures = N_FUTURES_BY_FAMILY[fam]
    checks = {"data_sha256_matches_registry": sha256_full(S1_DATA) == reg["data_version"]["sha256"],
              "artifact_sha256_matches_registry": sha256_full(art_path) == spec["artifact"]["sha256"],
              "generator_sha256_matches_registry": sha256_full(GEN_FILE) == reg["code_version"]["data_generator_sha256"]}
    print(f"[s1] registry alias used: {alias} = {ver} ({spec['algorithm']}); checks {checks}")
    champ_model = joblib.load(art_path)
    df_s1 = pd.read_csv(S1_DATA)
    train_terms = reg["data_version"]["split"]["train"]["terms"]
    s1_term_names = sorted(df_s1.term.unique(), key=lambda s: int(s[1:]))
    last_s1 = int(s1_term_names[-1][1:])
    assert last_s1 + 1 == FUTURE_TERMS[0], f"S1 ends at T{last_s1}; S6 expects T4"
    val_key = next(kk for kk in spec if kk.startswith("metrics_validation"))
    val_term = val_key.split("_")[-1]
    baseline0 = float(spec[val_key]["roc_auc"])
    ref_df = df_s1[df_s1.term.isin(train_terms)].reset_index(drop=True)
    val_df = df_s1[df_s1.term == val_term].reset_index(drop=True)
    s1_terms = {last_s1: df_s1[df_s1.term == f"T{last_s1}"].reset_index(drop=True)}
    rb = reg.get("serving_contract", {}).get("risk_bands", {})
    high_cut = float(rb["high_if_probability_at_least"]) if rb.get("model") == ver else None

    # S1's T4 drift state -> T5 starting point
    s1_res = json.loads(S1_RESULT.read_text()) if S1_RESULT.exists() else {}
    try:
        t4_state = dict(s1_res["setup"]["extra_assumptions"]["drift_schedule"]["value"][f"T{last_s1}"] or {})
        t4_source = "results/s1_earlyalert.json setup.extra_assumptions.drift_schedule"
    except (KeyError, TypeError):
        t4_state, t4_source = dict(S1_T4_FALLBACK), "fallback constant in s6 script (S1 JSON lacked the schedule)"
    v4 = float(t4_state.get("video_minutes_scale", 1.0))
    a4 = float(t4_state.get("attendance_shift", 0.0))
    schedule = {}
    for t in FUTURE_TERMS:
        d = dict(t4_state)
        if t >= LMS_RELEASE_TERM:
            d["video_minutes_scale"] = round(v4 * LMS_VIDEO_STEP + VIDEO_CREEP_PER_TERM * (t - LMS_RELEASE_TERM), 4)
            d["logins_scale"] = LOGIN_SCALE.get(t, LOGIN_SCALE_AFTER)
        if t >= ATTENDANCE_TRACKING_TERM:
            d["attendance_shift"] = round(a4 + ATTENDANCE_TRACKING_SHIFT, 4)
        if t >= CONCEPT_TERM:
            d["concept_shift"] = CONCEPT_SHIFT
        schedule[t] = d
    print(f"[world] T{last_s1} state {t4_state} ({t4_source}); schedule T5..T12 built")

    # ---------------------------------------------------------------- 2. reproduce the registry recipe
    Xref, yref = ref_df[ead.FEATURES], ref_df[ead.LABEL].to_numpy()
    refit = build_estimator(spec).fit(Xref, yref)
    p_art_base = unwrap_base(champ_model).predict_proba(val_df[ead.FEATURES])[:, 1]
    p_refit = refit.predict_proba(val_df[ead.FEATURES])[:, 1]
    repro = {"compared": f"raw base model predictions on {val_term}",
             "max_abs_diff": float(np.max(np.abs(p_art_base - p_refit))),
             "note": ("isotonic step of S1 (fitted on T3) is not part of this comparison" if calibrates(spec) else
                      "the refit is the same pipeline, so retrains change only the training data")}
    repro["reproduced"] = repro["max_abs_diff"] < 1e-6
    print(f"[repro] refit on {'+'.join(train_terms)} vs artifact: max |dp| = {repro['max_abs_diff']:.2e}")

    # ---------------------------------------------------------------- 3. key features (declared rule)
    pi_src = s1_res.get("results", {}).get("permutation_importance", {})
    if pi_src.get("model") == ver and pi_src.get("features"):
        imp = {d["feature"]: float(d["mean"]) for d in pi_src["features"]}
        imp_source = f"S1 permutation importance of {ver} (ROC-AUC drop, {pi_src.get('n_repeats')} repeats, T4)"
    else:
        pi = permutation_importance(champ_model, val_df[ead.FEATURES], val_df[ead.LABEL].to_numpy(),
                                    scoring="roc_auc", n_repeats=10, random_state=seed_int("s6_perm_importance"))
        imp = dict(zip(ead.FEATURES, map(float, pi.importances_mean)))
        imp_source = f"computed by S6 on {val_term} (ROC-AUC drop, 10 repeats)"
    key_features = [f for f in sorted(imp, key=imp.get, reverse=True) if imp[f] >= KEY_FEATURE_MIN_IMPORTANCE]
    print(f"[key] {key_features} ({imp_source})")

    # ---------------------------------------------------------------- 4. champion reference + baseline
    # feature reference = the S1 training data; score reference = out-of-fold scores of the same recipe on it
    # (values kept for the KS tests); AUC baseline = the registry's validation ROC-AUC
    skf = StratifiedKFold(n_splits=CV_FOLDS, shuffle=True, random_state=seed_int("s6_cv|champion|ref"))
    oof0 = np.empty(len(yref))
    for tr_idx, te_idx in skf.split(Xref, yref):
        m = build_estimator(spec).fit(Xref.iloc[tr_idx], yref[tr_idx])
        oof0[te_idx] = m.predict_proba(Xref.iloc[te_idx])[:, 1]
    if calibrates(spec):
        oof0 = IsotonicRegression(out_of_bounds="clip", y_min=0.0, y_max=1.0).fit(oof0, yref).predict(oof0)
    ref0 = make_reference(ref_df, oof0, keep_values=True)
    s_in_sample = champ_model.predict_proba(Xref)[:, 1]
    score_ref_check = {"psi_in_sample_vs_oof_scores": r4(psi_value(ref0["__score__"], s_in_sample)),
                       "oof_auc_T1T2": r4(roc_auc_score(yref, oof0))}
    champ = {"id": f"S1 {ver}", "trained_on": "+".join(train_terms), "model": champ_model, "reference": ref0,
             "baseline_auc": baseline0, "baseline_kind": f"registry {val_key}.roc_auc", "key_features": key_features}

    # ---------------------------------------------------------------- 5. simulate the futures
    futures = []
    t_sim = time.perf_counter()
    for k in range(n_futures):
        futures.append(run_future(k, spec, champ, s1_terms, schedule, ref0, high_cut, detail=(k == MAIN_FUTURE)))
        if k == MAIN_FUTURE:
            print(f"[future {k}] done in {time.perf_counter() - t_sim:.1f}s")
    sim_s = time.perf_counter() - t_sim
    main_f = futures[MAIN_FUTURE]
    print(f"[futures] {n_futures} futures simulated in {sim_s:.1f}s")

    # ---------------------------------------------------------------- 6. aggregate
    T = FUTURE_TERMS
    i9 = T.index(CONCEPT_TERM)
    students = int(A["scenario"]["students"]["value"])
    scale_students = students / N_PER_TERM  # per-cohort counts -> whole university (same rates assumed)

    def arr(p, key):
        return np.array([[r[key] for r in f["per_term"][p]] for f in futures], dtype=float)  # (futures, terms)

    auc = {p: arr(p, "auc") for p in SIM_POLICIES}
    rec = {p: arr(p, "recall_at_top20") for p in SIM_POLICIES}
    tp = {p: arr(p, "tp_at_top20") for p in SIM_POLICIES}
    ecev = {p: arr(p, "ece") for p in SIM_POLICIES}
    nret = {p: np.array([sum(r["retrain_after"] for r in f["per_term"][p]) for f in futures]) for p in SIM_POLICIES}
    nret_after_concept = {p: np.array([sum(r["retrain_after"] for r in f["per_term"][p] if r["term"] >= CONCEPT_TERM)
                                       for f in futures]) for p in SIM_POLICIES}
    cpu = {p: np.array([sum(r.get("retrain_cpu_s", 0.0) for r in f["per_term"][p]) for f in futures])
           for p in SIM_POLICIES}
    mean_auc = {p: auc[p].mean(axis=1) for p in SIM_POLICIES}  # per future
    ens = {p: {"auc_mean_by_term": auc[p].mean(axis=0), "auc_p10_by_term": np.percentile(auc[p], 10, axis=0),
               "auc_p90_by_term": np.percentile(auc[p], 90, axis=0),
               "recall_mean_by_term": rec[p].mean(axis=0), "ece_mean_by_term": ecev[p].mean(axis=0),
               "mean_auc": float(mean_auc[p].mean()), "mean_auc_sd_between_futures": float(mean_auc[p].std(ddof=1)),
               "mean_auc_T5_T8": float(auc[p][:, :i9].mean()), "mean_auc_T9_T12": float(auc[p][:, i9:].mean()),
               "mean_recall": float(rec[p].mean()), "mean_ece": float(ecev[p].mean()),
               "worst_term_ece": float(ecev[p].mean(axis=0).max()),
               "retrains_mean": float(nret[p].mean()), "retrains_min": int(nret[p].min()),
               "retrains_max": int(nret[p].max()),
               "retrains_after_concept_change_mean": float(nret_after_concept[p].mean()),
               "retrain_cpu_s_mean": float(cpu[p].mean())} for p in SIM_POLICIES}
    pairs = [("b", "a"), ("c", "a"), ("b", "c")]
    paired = {}
    for p1, p2 in pairs:
        d = auc[p1] - auc[p2]  # same students per future and term -> paired
        dm = d.mean(axis=1)
        dtp = (tp[p1] - tp[p2]) * scale_students
        paired[f"{p1}_minus_{p2}"] = {
            "mean_auc_diff": r4(dm.mean()), "sd_between_futures": r4(dm.std(ddof=1)),
            "share_of_futures_positive": r4((dm > 0).mean()), "by_term_mean": [r4(v) for v in d.mean(axis=0)],
            "T9_T12_mean": r4(d[:, i9:].mean()), "T10_T12_by_term_range": [r4(d.mean(axis=0)[i9 + 1:].min()),
                                                                           r4(d.mean(axis=0)[i9 + 1:].max())],
            "extra_at_risk_students_reached_per_term_university_scale": {
                "T5_T12_mean": r4(dtp.mean()), "T9_T12_mean": r4(dtp[:, i9:].mean()),
                "note": f"top-20 % list, cohort counts x {scale_students:g} (= {students} students / {N_PER_TERM})"}}
    # (c)'s retrain timing across futures (share of futures with a NEW model in service at term t)
    c_new_share = [0.0] + [float(np.mean([f["per_term"]["c"][i - 1]["retrain_after"] for f in futures]))
                           for i in range(1, len(T))]
    rule_names = ("key_feature_psi_gt_0.25", "two_or_more_features_psi_gt_0.10", "auc_drop_gt_threshold")
    reason_counts = {rn: [int(sum(f["trigger_log"][i]["rules"][rn] for f in futures)) for i in range(len(T))]
                     for rn in rule_names}
    fired_counts = [int(sum(f["trigger_log"][i]["fired"] for f in futures)) for i in range(len(T))]
    variants = {}
    for p, cfg in C_VARIANTS.items():
        variants[p] = {"label": cfg["label"], "auc_drop_threshold": cfg["auc_drop"], "psi_rules": cfg["psi_rules"],
                       "mean_auc": r4(ens[p]["mean_auc"]), "mean_auc_T9_T12": r4(ens[p]["mean_auc_T9_T12"]),
                       "retrains_mean": r4(ens[p]["retrains_mean"]),
                       "retrains_after_T9_decision_mean": r4(ens[p]["retrains_after_concept_change_mean"]),
                       "auc_rule_fired_by_term": [int(sum(f["trig"][p][i]["rules"]["auc_drop_gt_threshold"]
                                                          for f in futures)) for i in range(len(T))],
                       "futures_with_a_retrain_decided_from_T9": int(sum(
                           any(r["retrain_after"] for r in f["per_term"][p] if r["term"] >= CONCEPT_TERM)
                           for f in futures)),
                       "retrains_triggered_by_auc_rule_alone": int(sum(
                           1 for f in futures for e in f["trig"][p] if e["retrained"]
                           and e["rules"]["auc_drop_gt_threshold"]
                           and not (e["rules"]["key_feature_psi_gt_0.25"]
                                    or e["rules"]["two_or_more_features_psi_gt_0.10"]))),
                       "minus_a_mean_auc": r4((mean_auc[p] - mean_auc["a"]).mean()),
                       "minus_b_mean_auc": r4((mean_auc[p] - mean_auc["b"]).mean()),
                       "spec_policy": p == "c"}

    # recommendation (declared rule) + how the pick depends on the materiality tolerance
    best = max(POLICIES, key=lambda p: ens[p]["mean_auc"])
    best_by_term = np.max(np.vstack([ens[p]["auc_mean_by_term"] for p in POLICIES]), axis=0)

    def pick(tol_mean, tol_term):
        ok = []
        for p in POLICIES:
            gm = ens[best]["mean_auc"] - ens[p]["mean_auc"]
            gt = float(np.max(best_by_term - ens[p]["auc_mean_by_term"]))
            if gm <= tol_mean + 1e-12 and gt <= tol_term + 1e-12:
                ok.append(p)
        return min(ok, key=lambda p: (ens[p]["retrains_mean"], -ens[p]["mean_auc"]))

    elig = {}
    for p in POLICIES:
        gap_mean = ens[best]["mean_auc"] - ens[p]["mean_auc"]
        gap_term = float(np.max(best_by_term - ens[p]["auc_mean_by_term"]))
        elig[p] = {"gap_to_best_mean_auc": r4(gap_mean), "worst_term_gap_to_best": r4(gap_term),
                   "gap_to_best_after_concept_by_term": [r4(v) for v in (best_by_term - ens[p]["auc_mean_by_term"])[i9:]],
                   "eligible": bool(gap_mean <= REC_TOL_MEAN + 1e-12 and gap_term <= REC_TOL_TERM + 1e-12)}
    recommended = pick(REC_TOL_MEAN, REC_TOL_TERM)
    rec_sensitivity = {f"{tol:g}": pick(tol, REC_TOL_TERM) for tol in REC_TOL_SENSITIVITY}
    print(f"[policies] mean AUC " + ", ".join(f"{p}: {ens[p]['mean_auc']:.4f} ({ens[p]['retrains_mean']:.2f} retrains)"
                                              for p in SIM_POLICIES) + f" -> recommended {recommended}; "
          f"tolerance sensitivity {rec_sensitivity}")

    # ---------------------------------------------------------------- 7. main future: bootstrap CIs (paired)
    data0 = main_f["data"]
    W = {t: rng(f"s6_bootstrap|T{t}").poisson(1.0, size=(N_BOOT, N_PER_TERM)).astype(float) for t in T}
    y0 = {t: data0[t][ead.LABEL].to_numpy() for t in T}
    sanity = auc_boot(y0[T[0]], main_f["score_cache"][(champ["id"], T[0])], np.ones((1, N_PER_TERM)))[0]
    assert abs(sanity - main_f["per_term"]["a"][0]["auc"]) < 1e-9, "weighted-AUC routine disagrees with sklearn"
    boot = {}
    for p in POLICIES:
        mats = []
        for i, t in enumerate(T):
            mid = main_f["per_term"][p][i]["model"]
            mats.append(auc_boot(y0[t], main_f["score_cache"][(mid, t)], W[t]))
        boot[p] = np.vstack(mats)  # (8, B)
    boot_ci = {p: {"by_term": [[r4(np.percentile(boot[p][i], 2.5)), r4(np.percentile(boot[p][i], 97.5))]
                               for i in range(len(T))],
                   "mean_auc_ci95": [r4(np.percentile(boot[p].mean(axis=0), 2.5)),
                                     r4(np.percentile(boot[p].mean(axis=0), 97.5))]} for p in POLICIES}
    boot_diff = {f"{p1}_minus_{p2}": {"mean_auc_diff": r4((boot[p1] - boot[p2]).mean(axis=0).mean()),
                                      "ci95": [r4(np.percentile((boot[p1] - boot[p2]).mean(axis=0), 2.5)),
                                               r4(np.percentile((boot[p1] - boot[p2]).mean(axis=0), 97.5))]}
                 for p1, p2 in pairs}
    term_ci_halfwidth = float(np.mean([(np.percentile(boot["a"][i], 97.5) - np.percentile(boot["a"][i], 2.5)) / 2
                                       for i in range(len(T))]))

    # ---------------------------------------------------------------- 8. drift statistics (PSI vs T1-T2)
    feats_all = HEAT_ORDER + ["__score__"]
    psi0 = {f: [main_f["psi_ref0"][t][f] for t in T] for f in feats_all}
    psi_all = {f: np.array([[fu["psi_ref0"][t][f] for t in T] for fu in futures]) for f in feats_all}
    undrifted = [f for f in HEAT_ORDER if f not in INJECTED]
    noise_floor = float(max(max(psi0[f]) for f in undrifted))
    noise_floor_all = float(max(psi_all[f].max() for f in undrifted))
    tests0 = main_f["tests_ref0"]
    ks_small_shift = [(f, t) for f in HEAT_ORDER for i, t in enumerate(T)
                      if tests0[t][f]["p_value"] < 0.01 and psi0[f][i] < BAND_MODERATE]
    ks_flags = [(f, t) for f in HEAT_ORDER for t in T if tests0[t][f]["p_value"] < 0.01]
    ks_score_flags = [f"T{t}" for t in T if tests0[t]["__score__"]["p_value"] < 0.01]
    i8 = T.index(CONCEPT_TERM - 1)
    # features whose drift setting also changes from T8 to T9 (ongoing creep), as opposed to the concept event
    creep_t9 = sorted({DRIFT_KEY_FEATURE[kk] for kk in DRIFT_KEY_FEATURE
                       if schedule[CONCEPT_TERM].get(kk) != schedule[CONCEPT_TERM - 1].get(kk)})
    static_t9 = [f for f in HEAT_ORDER if f not in creep_t9]
    t9_check = {
        "psi_change_T8_to_T9_vs_T1T2": {(f if f != "__score__" else "risk_score"): r4(psi0[f][i9] - psi0[f][i8])
                                        for f in feats_all},
        "features_with_ongoing_creep_at_T9": creep_t9,
        "max_abs_psi_change_other_features": r4(max(abs(psi0[f][i9] - psi0[f][i8]) for f in static_t9)),
        "max_abs_psi_change_other_features_all_futures": r4(max(
            float(np.abs(psi_all[f][:, i9] - psi_all[f][:, i8]).mean()) for f in static_t9)),
        "score_psi_T8_T9": [r4(psi0["__score__"][i8]), r4(psi0["__score__"][i9])],
        "never_retrain_auc_T8_T9_mean_of_futures": [r4(ens["a"]["auc_mean_by_term"][i8]),
                                                    r4(ens["a"]["auc_mean_by_term"][i9])],
        "never_retrain_auc_drop_T9_vs_T8_mean_of_futures": r4(float((auc["a"][:, i8] - auc["a"][:, i9]).mean())),
        "note": "T8 and T9 are different student cohorts, so this drop also contains cohort-sampling noise",
        "c_auc_rule_fired_at_T9_in_futures": f"{reason_counts['auc_drop_gt_threshold'][i9]}/{n_futures}",
        "c_any_rule_fired_T9_T12_in_futures": [f"{fired_counts[i]}/{n_futures}" for i in range(i9, len(T))],
    }
    att_i = int(np.argmax(psi0["attendance_rate"]))
    att_t = T[att_i]
    pb = main_f["psi_bins"][att_t]["attendance_rate"]
    att_bins = {"term": f"T{att_t}", "psi": r4(pb["psi"]), "edges": [r4(e) for e in ref0["attendance_rate"]["edges"]],
                "reference_share": [r4(v) for v in pb["p"]], "term_share": [r4(v) for v in pb["q"]],
                "contribution": [r4(v) for v in pb["contrib"]], "floor_clipped_bins": pb["floor_clipped_bins"],
                "bins_used": ref0["attendance_rate"]["bins_used"]}

    # ---------------------------------------------------------------- 9. cost proxy
    ovh_min = float(A["training"]["startup_overhead_min"]["value"]["cpu_16vcpu"])
    price_h = float(A["prices"]["gpu_hour"]["cpu_16vcpu"]["value"])
    cost = {}
    for p in POLICIES:
        rows_p = main_f["per_term"][p]
        n_p = int(sum(r["retrain_after"] for r in rows_p))
        cpu_p = float(sum(r.get("retrain_cpu_s", 0.0) for r in rows_p))
        wall_p = float(sum(r.get("retrain_wall_s", 0.0) for r in rows_p))
        cost[p] = {"retrains_future0": n_p, "retrain_cpu_s_future0": r4(cpu_p),
                   "retrain_cpu_min_future0": float(round(cpu_p / 60, 6)), "retrain_wall_s_future0": r4(wall_p),
                   "illustrative_cloud_cost_usd_future0": r4(n_p * (ovh_min / 60) * price_h + wall_p / 3600 * price_h),
                   "retrains_mean_all_futures": r4(ens[p]["retrains_mean"])}
    job_cpu = [j["cpu_s"] for fu in futures for j in fu["jobs"].values()]
    job_wall = [j["wall_s"] for fu in futures for j in fu["jobs"].values()]

    # ---------------------------------------------------------------- 10. tables
    TABLES.mkdir(parents=True, exist_ok=True)
    psi_rows = []
    for f in feats_all:
        for i, t in enumerate(T):
            te = tests0[t][f]
            entry = ref0[f]
            cur = (main_f["score_cache"][(champ["id"], t)] if f == "__score__" else data0[t][f])
            psi_rows.append({
                "term": f"T{t}", "feature": f if f != "__score__" else "risk_score", "feature_label": PRETTY[f],
                "key_feature": f in key_features, "injected_drift": INJECTED.get(f, "none" if f != "__score__"
                                                                             else "derived (model output)"),
                "reference": f"{'+'.join(train_terms)} (training data of S1 {ver})" if f != "__score__" else
                f"{CV_FOLDS}-fold out-of-fold scores on {'+'.join(train_terms)}",
                "psi": round(psi0[f][i], 4), "band": band_of(psi0[f][i]), "bins_used": entry["bins_used"],
                "test": te["test"], "test_stat": round(te["stat"], 4), "p_value": float(f"{te['p_value']:.3g}"),
                "p_below_0.01": te["p_value"] < 0.01,
                "ref_mean": (round(entry["mean"], 4) if entry["kind"] == "numeric" else None),
                "term_mean": (round(float(np.mean(cur)), 4) if entry["kind"] == "numeric" else None),
                "psi_mean_all_futures": round(float(psi_all[f][:, i].mean()), 4),
                "psi_min_all_futures": round(float(psi_all[f][:, i].min()), 4),
                "psi_max_all_futures": round(float(psi_all[f][:, i].max()), 4)})
    pd.DataFrame(psi_rows).to_csv(TABLES / "s6_psi.csv", index=False)

    pol_rows = []
    for p in POLICIES:
        for i, t in enumerate(T):
            r = main_f["per_term"][p][i]
            tl = main_f["trigger_log"][i]
            pol_rows.append({
                "policy": p, "policy_label": PLABEL[p], "term": f"T{t}", "model_in_service": r["model"],
                "model_trained_on": r["trained_on"], "auc_future0": round(r["auc"], 4),
                "auc_ci95_lo": boot_ci[p]["by_term"][i][0], "auc_ci95_hi": boot_ci[p]["by_term"][i][1],
                "recall_at_top20": round(r["recall_at_top20"], 4), "ece": round(r["ece"], 4),
                "mean_predicted": round(r["mean_predicted"], 4), "observed_rate": round(r["observed_rate"], 4),
                "share_ge_s1_high_cutoff": (round(r["share_ge_s1_high_cutoff"], 4)
                                            if r["share_ge_s1_high_cutoff"] is not None else None),
                "auc_mean_all_futures": round(float(ens[p]["auc_mean_by_term"][i]), 4),
                "auc_p10_all_futures": round(float(ens[p]["auc_p10_by_term"][i]), 4),
                "auc_p90_all_futures": round(float(ens[p]["auc_p90_by_term"][i]), 4),
                "retrain_after_term": r["retrain_after"],
                "retrain_reason": ("never" if p == "a" else "schedule" if (p == "b" and r["retrain_after"]) else
                                   ("; ".join(k_ for k_, v_ in tl["rules"].items() if v_) if (p == "c" and
                                                                                             r["retrain_after"])
                                    else ("horizon end" if t == T[-1] else "no trigger"))),
                "retrain_cpu_s": round(r.get("retrain_cpu_s", 0.0), 4),
                "retrain_wall_s": round(r.get("retrain_wall_s", 0.0), 4),
                "c_reference": tl["reference"] if p == "c" else None,
                "c_baseline_auc": round(tl["baseline_auc"], 4) if p == "c" else None,
                "c_auc_drop_vs_baseline": round(tl["auc_drop"], 4) if p == "c" else None,
                "c_max_feature_psi_vs_own_reference": round(tl["max_feature_psi"], 4) if p == "c" else None,
                "c_features_psi_gt_0.10": "|".join(tl["features_psi_gt_0.10"]) if p == "c" else None,
                "c_key_features_psi_gt_0.25": "|".join(tl["key_features_psi_gt_0.25"]) if p == "c" else None,
                "c_any_trigger": tl["fired"] if p == "c" else None})
    pd.DataFrame(pol_rows).to_csv(TABLES / "s6_policies.csv", index=False)

    sum_rows = []
    for p in POLICIES:
        sum_rows.append({
            "policy": p, "policy_label": PLABEL[p], "description": PDESC[p],
            "retrains_future0": cost[p]["retrains_future0"], "retrain_cpu_s_future0": cost[p]["retrain_cpu_s_future0"],
            "retrain_cpu_min_future0": cost[p]["retrain_cpu_min_future0"],
            "retrains_mean_all_futures": round(ens[p]["retrains_mean"], 2),
            "retrains_min_all_futures": ens[p]["retrains_min"], "retrains_max_all_futures": ens[p]["retrains_max"],
            "mean_auc_future0": round(float(np.mean([r["auc"] for r in main_f["per_term"][p]])), 4),
            "mean_auc_future0_ci95_lo": boot_ci[p]["mean_auc_ci95"][0],
            "mean_auc_future0_ci95_hi": boot_ci[p]["mean_auc_ci95"][1],
            "mean_auc_all_futures": round(ens[p]["mean_auc"], 4),
            "mean_auc_sd_between_futures": round(ens[p]["mean_auc_sd_between_futures"], 4),
            "mean_auc_T5_T8_all_futures": round(ens[p]["mean_auc_T5_T8"], 4),
            "mean_auc_T9_T12_all_futures": round(ens[p]["mean_auc_T9_T12"], 4),
            "mean_recall_at_top20_all_futures": round(ens[p]["mean_recall"], 4),
            "mean_ece_all_futures": round(ens[p]["mean_ece"], 4),
            "mean_auc_diff_vs_a_paired": (0.0 if p == "a" else paired[f"{p}_minus_a"]["mean_auc_diff"]),
            "extra_at_risk_reached_per_term_vs_a_T9_T12_university_scale": (
                0.0 if p == "a" else paired[f"{p}_minus_a"]["extra_at_risk_students_reached_per_term_university_scale"]
                ["T9_T12_mean"]),
            "gap_to_best_mean_auc": elig[p]["gap_to_best_mean_auc"],
            "worst_term_gap_to_best": elig[p]["worst_term_gap_to_best"], "eligible": elig[p]["eligible"],
            "recommended": p == recommended,
            "illustrative_cloud_cost_usd_future0": cost[p]["illustrative_cloud_cost_usd_future0"]})
    pd.DataFrame(sum_rows).to_csv(TABLES / "s6_policy_summary.csv", index=False)
    tables = ["s6_psi", "s6_policies", "s6_policy_summary"]

    # ---------------------------------------------------------------- 11. figures
    plt = style()
    import matplotlib.colors as mcolors
    neutral = iter([PALETTE["ink"], PALETTE["slate"]])
    colors = {p: (PALETTE["red"] if p == recommended else next(neutral)) for p in POLICIES}
    styles = {"a": (0, (4, 2)), "b": "-", "c": "-"}
    x = np.arange(len(T))
    figures = []
    chart_data = {}

    # Figure 1: ROC-AUC per term per policy (mean of all futures)
    fig, ax = plt.subplots(figsize=(7.5, 4.0))
    i9x = T.index(CONCEPT_TERM) - 0.5
    ax.axvspan(i9x, len(T) - 0.5, color=PALETTE["panel"], zorder=0, lw=0)
    allv = np.concatenate([ens[p]["auc_mean_by_term"] for p in POLICIES])
    trig_line = baseline0 - TRIG_AUC_DROP
    y_lo = min(trig_line, float(allv.min())) - 0.012
    y_hi = max(baseline0, float(allv.max())) + 0.030
    ax.axhline(baseline0, color=PALETTE["grey1"], lw=0.9, ls="--", zorder=1)
    ax.text(1.56, baseline0 + 0.0010, f"S1 validation baseline {baseline0:.3f}", ha="left", va="bottom",
            fontsize=7.6, color=PALETTE["slate"])
    ax.axhline(trig_line, color=PALETTE["warn"], lw=1.0, ls=":", zorder=1)
    ax.text(len(T) - 0.45, trig_line + 0.0010, f"(c) AUC trigger for the S1 model: {trig_line:.3f}", ha="right",
            va="bottom", fontsize=7.6, color=PALETTE["warn"])
    for p in POLICIES:
        v = ens[p]["auc_mean_by_term"]
        lab = (f"{PLABEL[p]}: mean {ens[p]['mean_auc']:.3f}, "
               f"{ens[p]['retrains_mean']:.1f} retrains"
               + (f"  (rule's pick at {REC_TOL_MEAN:g} tolerance)" if p == recommended else ""))
        ax.plot(x, v, color=colors[p], lw=2.6 if p == recommended else 1.7, ls=styles[p], marker="o",
                ms=4.6 if p == recommended else 3.8, label=lab, zorder=4 if p == recommended else 3)
    # direct labels at the last term
    end_vals = {p: float(ens[p]["auc_mean_by_term"][-1]) for p in POLICIES}
    placed = []
    for p in sorted(POLICIES, key=lambda p: end_vals[p]):
        yv = end_vals[p]
        if placed and yv - placed[-1] < 0.0042:
            yv = placed[-1] + 0.0042
        placed.append(yv)
        ax.text(len(T) - 1 + 0.12, yv, f"{end_vals[p]:.3f}", color=colors[p], fontsize=8.2, va="center",
                fontweight="bold" if p == recommended else "normal")
    ytxt = y_hi - 0.0015
    for j, ev in enumerate(EVENTS):
        xv = T.index(ev["term"]) - 0.5
        ax.axvline(xv, color=PALETTE["slate"], lw=0.9, ls=":", zorder=1)
        ax.text(xv + 0.06, ytxt - (0.0058 if j == 1 else 0.0), f"T{ev['term']} {ev['short']}", fontsize=7.8,
                color=PALETTE["red_dark"] if ev["kind"] == "concept" else PALETTE["ink"], va="top", ha="left")
    # share of futures in which (c) put a newly retrained model in service that term
    ax.text(-0.42, y_lo + 0.0068, "(c) share of futures using a newly retrained model:", fontsize=7.2,
            color=colors["c"], va="bottom")
    for i in range(1, len(T)):
        ax.text(i, y_lo + 0.0022, f"{c_new_share[i] * 100:.0f}%", fontsize=7.2, color=colors["c"], ha="center",
                va="bottom")
    ax.set_xlim(-0.5, len(T) - 0.5 + 0.45)
    ax.set_ylim(y_lo, y_hi)
    ax.set_xticks(x, [f"T{t}" for t in T])
    ax.set_ylabel("ROC-AUC at term end")
    ax.set_title("Retraining policies: ROC-AUC per term", loc="left", pad=16)
    ax.text(0.0, 1.012, (f"Mean of {n_futures} synthetic futures. Decided at term end; a retrained model serves the "
                         f"next term. T5 already carries S1's T3-T4 drift."), transform=ax.transAxes, fontsize=7.8,
            color=PALETTE["slate"], va="bottom", ha="left")
    ax.legend(loc="upper left", bbox_to_anchor=(0.0, 0.80), fontsize=7.9, handlelength=2.6, frameon=True,
              facecolor="white", edgecolor="none", framealpha=0.92)
    savefig(fig, "s6_auc_policies")
    plt.close(fig)
    figures.append("s6_auc_policies")
    chart_data["s6_auc_policies"] = {
        "type": "line", "x_categories": [f"T{t}" for t in T], "y_label": "ROC-AUC at term end",
        "note": (f"mean of {n_futures} independent synthetic futures; decision at term end, a retrained model serves "
                 "the next term; T9-T12 shaded = after the grading-policy (concept) change"),
        "series": [{"name": PLABEL[p], "policy": p, "values": [r4(v) for v in ens[p]["auc_mean_by_term"]],
                    "p10": [r4(v) for v in ens[p]["auc_p10_by_term"]], "p90": [r4(v) for v in ens[p]["auc_p90_by_term"]],
                    "future0_values": [r4(r["auc"]) for r in main_f["per_term"][p]],
                    "mean_auc": r4(ens[p]["mean_auc"]), "retrains_mean": r4(ens[p]["retrains_mean"]),
                    "color": colors[p], "dash": p == "a", "highlight": p == recommended} for p in POLICIES],
        "reference_lines": [{"name": "S1 validation baseline", "value": r4(baseline0), "color": PALETTE["grey1"]},
                            {"name": "(c) AUC trigger for the S1 model", "value": r4(trig_line),
                             "color": PALETTE["warn"]}],
        "events": [{"term": f"T{ev['term']}", "label": ev["short"], "kind": ev["kind"]} for ev in EVENTS],
        "shaded_from": f"T{CONCEPT_TERM}", "c_new_model_share_by_term": [r4(v) for v in c_new_share],
        "highlight_note": (f"red = pick of the declared rule at {REC_TOL_MEAN:g} mean-AUC tolerance; picks by "
                           f"tolerance: {rec_sensitivity}"),
        "y_range": [r4(y_lo), r4(y_hi)]}

    # Figure 2: PSI heatmap (features x terms) vs T1-T2, future 0
    M = np.array([psi0[f] for f in feats_all])
    cap = float(min(2.0, max(0.5, np.ceil(M.max() * 2) / 2)))
    nodes_x = [0.0, BAND_MODERATE, BAND_SIGNIFICANT, cap]
    nodes_y = [0.0, 1 / 3, 2 / 3, 1.0]

    def fwd(v):
        return np.interp(v, nodes_x, nodes_y)

    def inv(v):
        return np.interp(v, nodes_y, nodes_x)

    def tint(hexc, a):
        c = np.array(mcolors.to_rgb(hexc))
        return tuple(1 - a * (1 - c))

    cmap = mcolors.LinearSegmentedColormap.from_list("psi_bands", [
        (0.0, "#FFFFFF"), (1 / 3 - 1e-4, tint(PALETTE["line"], 0.9)),
        (1 / 3, tint(PALETTE["warn"], 0.30)), (2 / 3 - 1e-4, tint(PALETTE["warn"], 0.85)),
        (2 / 3, tint(PALETTE["red"], 0.55)), (1.0, PALETTE["red_dark"])])
    norm = mcolors.FuncNorm((fwd, inv), vmin=0.0, vmax=cap)
    fig, ax = plt.subplots(figsize=(7.5, 4.4))
    im = ax.imshow(M, aspect="auto", cmap=cmap, norm=norm, interpolation="nearest")
    for i in range(M.shape[0]):
        for j in range(M.shape[1]):
            v = M[i, j]
            ax.text(j, i, f"{v:.2f}", ha="center", va="center", fontsize=7.3,
                    color="white" if fwd(v) > 0.8 else PALETTE["ink"])
    ylabels = [PRETTY[f] + ("  (key)" if f in key_features else "") for f in feats_all]
    ax.set_yticks(range(len(feats_all)), ylabels, fontsize=8.2)
    for lab, f in zip(ax.get_yticklabels(), feats_all):
        if f in key_features:
            lab.set_fontweight("bold")
            lab.set_color(PALETTE["ink"])
    ax.set_xticks(range(len(T)), [f"T{t}" for t in T])
    ax.tick_params(axis="both", length=0)
    ax.grid(False)
    for s in ax.spines.values():
        s.set_visible(False)
    ax.axhline(len(feats_all) - 1.5, color="white", lw=3.5)
    ax.set_xticks(np.arange(-0.5, len(T), 1), minor=True)
    ax.set_yticks(np.arange(-0.5, len(feats_all), 1), minor=True)
    ax.grid(which="minor", color="white", lw=1.2)
    ax.tick_params(which="minor", length=0)
    for ev in EVENTS:
        j = T.index(ev["term"])
        ax.text(j, -0.62, ev["short"].replace(" (concept)", "\n(concept)").replace(" tracking", "\ntracking")
                .replace("LMS release", "LMS\nrelease"), ha="center", va="bottom", fontsize=6.9,
                color=PALETTE["red_dark"] if ev["kind"] == "concept" else PALETTE["ink"])
    cb = fig.colorbar(im, ax=ax, fraction=0.035, pad=0.02, ticks=[0, BAND_MODERATE, BAND_SIGNIFICANT, 0.5, 1.0]
                      + ([cap] if cap > 1.0 else []))
    cb.ax.tick_params(labelsize=7.5, length=2)
    cb.outline.set_visible(False)
    for lo, hi, name in ((0, BAND_MODERATE, "stable"), (BAND_MODERATE, BAND_SIGNIFICANT, "moderate"),
                         (BAND_SIGNIFICANT, cap, "significant")):
        cb.ax.text(3.6, inv((fwd(lo) + fwd(hi)) / 2), name, rotation=90, va="center", ha="center", fontsize=7.3,
                   color=PALETTE["slate"], transform=cb.ax.get_yaxis_transform())
    ax.set_title(f"Feature drift: PSI vs the training data {'+'.join(train_terms).replace('+', '-')}",
                 loc="left", pad=26)
    fig.text(0.01, 0.005, ("PSI bands < 0.10 stable, 0.10-0.25 moderate, > 0.25 significant are industry conventions, "
                           "not statistical tests.  Bold = key feature.  Future 0 of "
                           f"{n_futures}; risk score vs out-of-fold scores."),
             fontsize=6.9, color=PALETTE["slate"], ha="left", va="bottom")
    savefig(fig, "s6_psi_heatmap")
    plt.close(fig)
    figures.append("s6_psi_heatmap")
    chart_data["s6_psi_heatmap"] = {
        "type": "heatmap", "rows": [PRETTY[f] for f in feats_all],
        "row_keys": [f if f != "__score__" else "risk_score" for f in feats_all],
        "key_feature_rows": [PRETTY[f] for f in key_features], "columns": [f"T{t}" for t in T],
        "values": [[r4(v) for v in row] for row in M],
        "bands": [{"name": "stable", "lt": BAND_MODERATE}, {"name": "moderate", "from": BAND_MODERATE,
                                                            "to": BAND_SIGNIFICANT},
                  {"name": "significant", "gt": BAND_SIGNIFICANT}],
        "band_note": "conventional PSI bands (industry rule of thumb, not a statistical test)",
        "colour_stops": [{"psi": 0.0, "color": "#FFFFFF"}, {"psi": BAND_MODERATE, "color": mcolors.to_hex(
            tint(PALETTE["warn"], 0.30))}, {"psi": BAND_SIGNIFICANT, "color": mcolors.to_hex(tint(PALETTE["red"], 0.55))},
                         {"psi": cap, "color": PALETTE["red_dark"]}],
        "column_events": [{"term": f"T{ev['term']}", "label": ev["short"]} for ev in EVENTS],
        "reference": f"{'+'.join(train_terms)} (training data of S1 {ver}); risk score vs {CV_FOLDS}-fold "
                     f"out-of-fold scores", "future": MAIN_FUTURE}

    # ---------------------------------------------------------------- 12. findings
    T_ = lambda t: f"T{t}"  # noqa: E731
    sig_first = {f: next((T_(t) for i, t in enumerate(T) if psi0[f][i] > BAND_SIGNIFICANT), None) for f in HEAT_ORDER}
    trig0 = main_f["trigger_log"]
    c_ret_terms = [T_(e["term"]) for e in trig0 if e["retrained"]]
    c_reasons = {T_(e["term"]): [k_ for k_, v_ in e["rules"].items() if v_] for e in trig0 if e["fired"]}
    pa, pb_, pc = ens["a"], ens["b"], ens["c"]
    d_ba, d_ca, d_bc = paired["b_minus_a"], paired["c_minus_a"], paired["b_minus_c"]
    max_psi_feat = max(HEAT_ORDER, key=lambda f: max(psi0[f]))
    a_below_trigger = int((auc["a"] < trig_line).sum())
    post_gap = elig["a"]["gap_to_best_after_concept_by_term"]
    v01 = variants["c_auc0.01"]
    stud_ba = d_ba["extra_at_risk_students_reached_per_term_university_scale"]
    flips = [f"{PLABEL[p]} at {max(tol for tol in REC_TOL_SENSITIVITY if rec_sensitivity[f'{tol:g}'] == p):g}"
             for p in POLICIES if p != recommended and any(rec_sensitivity[f"{tol:g}"] == p
                                                           for tol in REC_TOL_SENSITIVITY)]
    a_gap_terms = [T_(t) for t, g in zip(T[i9:], post_gap) if g > REC_TOL_MEAN]
    a_period = (pa["mean_auc_T5_T8"], pa["mean_auc_T9_T12"])
    b_period = (pb_["mean_auc_T5_T8"], pb_["mean_auc_T9_T12"])
    c_ret_terms_all = sorted({e["term"] for f in futures for e in f["trig"]["c"] if e["retrained"]})
    v01_pre = sum(v01["auc_rule_fired_by_term"][:i9])
    v01_post = sum(v01["auc_rule_fired_by_term"][i9:])
    drifted = [f for f in HEAT_ORDER if f in INJECTED]
    key_findings = [
        (f"Inputs drift a lot: against the training data ({'+'.join(train_terms)}) PSI is already "
         f"{psi0['attendance_rate'][0]:.2f} for attendance at T5 (S1's own T3-T4 drift) and reaches "
         + ", ".join(f"{max(psi0[f]):.2f} for {SHORT.get(f, f)}" for f in sorted(drifted, key=lambda f: -max(psi0[f])))
         + f" (conventional 'significant' > 0.25), while the {len(undrifted)} undrifted features stay <= "
         f"{noise_floor_all:.3f} in all {n_futures} futures."),
        (f"Performance barely moves: the never-retrained S1 {ver} keeps ROC-AUC between "
         f"{pa['auc_mean_by_term'].min():.3f} and {pa['auc_mean_by_term'].max():.3f} per term (mean of {n_futures} "
         f"futures; one term's 95 % CI is +/-{term_ci_halfwidth:.3f}) and ECE <= {pa['worst_term_ece']:.3f} (gate "
         f"0.05)"
         + (f", always far above its {trig_line:.3f} AUC trigger" if a_below_trigger == 0 else
            f", below its {trig_line:.3f} AUC trigger in {a_below_trigger} future-terms")
         + f". The T9 grading-policy change is invisible to input monitoring (T8->T9 PSI change <= "
         f"{t9_check['max_abs_psi_change_other_features']:.3f} outside the ongoing video/login creep, score PSI "
         f"{t9_check['score_psi_T8_T9'][0]:.3f} -> {t9_check['score_psi_T8_T9'][1]:.3f}); the frozen model's mean "
         f"AUC goes from {a_period[0]:.3f} (T5-T8) to {a_period[1]:.3f} (T9-T12) while scheduled retraining goes from "
         f"{b_period[0]:.3f} to {b_period[1]:.3f}"
         + (", so the change mostly raises what a retrained model can reach rather than degrading the old one."
            if (b_period[1] - b_period[0]) > (a_period[0] - a_period[1]) else ".")),
        (f"Mean ROC-AUC over T5-T12: (a) never {pa['mean_auc']:.3f}, (b) every term {pb_['mean_auc']:.3f} "
         f"({pb_['retrains_mean']:.0f} retrains), (c) drift-triggered {pc['mean_auc']:.3f} ({pc['retrains_mean']:.1f} "
         f"retrains); (b) beat (a) in {d_ba['share_of_futures_positive'] * 100:.0f} % of futures by "
         f"{d_ba['mean_auc_diff']:+.4f} (T9-T12 {d_ba['T9_T12_mean']:+.4f}), about {stud_ba['T9_T12_mean']:.0f} more "
         f"at-risk students per term in the advisors' top-20 % list after the concept change at the {students:,}-"
         f"student scale."),
        (f"Policy (c) retrained {pc['retrains_mean']:.1f} times on average (after "
         f"{', '.join(T_(t) for t in c_ret_terms_all) if c_ret_terms_all else 'no term'} across futures)"
         + (", always with a feature-PSI trigger" if variants["c"]["retrains_triggered_by_auc_rule_alone"] == 0 else
            f" ({variants['c']['retrains_triggered_by_auc_rule_alone']} retrains from the AUC rule alone)")
         + f", and after T9 in {variants['c']['futures_with_a_retrain_decided_from_T9']} of {n_futures} futures: "
         f"because the old model's AUC hardly falls, its drop-vs-own-baseline rule (> 0.03) fired in "
         f"{sum(reason_counts['auc_drop_gt_threshold'])} of {n_futures * len(T)} future-terms. A diagnostic 0.01 "
         f"AUC rule fired {v01_pre} times in the {n_futures * i9} future-terms before the change and {v01_post} "
         f"times in the {n_futures * (len(T) - i9)} after it"
         + (", i.e. mostly false alarms" if v01_pre >= v01_post else "")
         + f"; an AUC-only 0.01 rule matched (c)'s mean AUC ({variants['auc_only0.01']['mean_auc']:.3f} vs "
         f"{pc['mean_auc']:.3f}) with {variants['auc_only0.01']['retrains_mean']:.2f} instead of "
         f"{pc['retrains_mean']:.1f} retrains."),
        (f"Retraining compute is negligible: one retrain job (5-fold validation + final fit + new reference) took "
         f"{np.median(job_cpu):.2f} CPU-s (median, measured on the laptop), so (b)'s {cost['b']['retrains_future0']} "
         f"retrains used {cost['b']['retrain_cpu_s_future0']:.2f} CPU-s ({cost['b']['retrain_cpu_min_future0']:.4f} "
         f"CPU-min); even with a {ovh_min:g}-min cloud start-up per job at ${price_h}/h (illustrative) that is "
         f"${cost['b']['illustrative_cloud_cost_usd_future0']:.2f}, so the real cost of a retrain is the S1 gate "
         f"checks, fairness re-audit and human sign-off."),
        (f"Our rule, declared before the policy comparison was run (fewest retrains within {REC_TOL_MEAN:g} mean AUC "
         f"of the best and never more than {REC_TOL_TERM:g} below it in a term), picks {PLABEL[recommended]}"
         + (" (no retraining, monitoring stays on)" if recommended == "a" else "")
         + (f", but only on the 8-term average: (b) beats (a) in {d_ba['share_of_futures_positive'] * 100:.0f} % "
            f"of futures, (a) trails the best by more than {REC_TOL_MEAN:g} in {', '.join(a_gap_terms)}, and the pick "
            f"becomes {' and '.join(flips)} tolerance." if (recommended == "a" and a_gap_terms) else
            (f"; with a tighter tolerance the pick becomes {' and '.join(flips)}." if flips else "."))),
    ]
    limitations = [
        (f"The S1 registry had no champion at run time (no version passed the fairness gates), so S6 monitors the "
         f"{alias} {ver}; the method is family-agnostic, but the numbers belong to this model and this synthetic world."
         if alias == "challenger" else
         f"S6 monitors the registry champion {ver}; the numbers belong to this model and this synthetic world."),
        (f"Drift sizes, the T9 concept change (concept_shift = {CONCEPT_SHIFT:g}, the generator's maximum) and the "
         "2-term window are design assumptions on synthetic students; a real grading or LMS change could hurt the "
         "model more or less than here."),
        (f"PSI bands (0.10 / 0.25) and the trigger thresholds are conventions, not statistical tests; quantile bins "
         f"merge on discrete features (attendance uses {ref0['attendance_rate']['bins_used']} of {PSI_BINS} bins), "
         f"which changes PSI's scale; KS p-values only say that a shift exists (here all {len(ks_flags)} feature-terms "
         f"with p < 0.01 also had PSI >= 0.10)."),
        ("Retrained models go into service without the S1 calibration/fairness gates, a fairness re-audit or human "
         "sign-off, so that the policies can be compared; in production each retrain must pass them first."),
        ("CPU times are measured on a MacBook Air M2 with other simulations possibly running; the dollar figure uses an "
         "illustrative price and an assumed start-up overhead from config/assumptions.json, not a cloud measurement."),
    ]

    # ---------------------------------------------------------------- 13. payload
    runtime = time.perf_counter() - t_all
    load_end = [round(x, 2) for x in os.getloadavg()]
    trig_log_json = [{**{k_: v_ for k_, v_ in e.items() if k_ != "psi_vs_own_reference"},
                      "baseline_auc": r4(e["baseline_auc"]), "auc": r4(e["auc"]), "auc_drop": r4(e["auc_drop"]),
                      "max_feature_psi": r4(e["max_feature_psi"]),
                      "psi_vs_own_reference": {f: r4(v) for f, v in e["psi_vs_own_reference"].items()}}
                     for e in trig0]
    payload = {
        "title": "S6 - EarlyAlert drift monitoring and retraining policies (T5-T12)",
        "question": ("After deployment, which monitoring signals (feature PSI, KS tests, score PSI, term-end ROC-AUC) "
                     "reveal data drift and concept drift for EarlyAlert, and which retraining policy - never, every "
                     "term on the latest two terms, or drift-triggered - keeps ROC-AUC near the best with the fewest "
                     "retrains?"),
        "setup": {
            "monitored_model": {"registry_alias_used": alias, "version": ver, "algorithm": spec["algorithm"],
                                "params": spec["params"], "family": fam, "artifact": spec["artifact"]["path"],
                                "registry_aliases_at_run_time": aliases,
                                "why": ("champion alias empty -> challenger, the model S1's model card describes"
                                        if alias == "challenger" else "registry champion")},
            "s1_inputs": {"registry": rel(REGISTRY), "data": rel(S1_DATA), "s1_result": rel(S1_RESULT),
                          "integrity_checks": checks, "training_reference_terms": train_terms,
                          "validation_baseline": {"term": val_term, "roc_auc": baseline0,
                                                  "source": f"registry versions.{ver}.{val_key}"}},
            "data": {"generator": rel(GEN_FILE), "function": "generate_cohort", "status": "synthetic",
                     "future_terms": [T_(t) for t in T], "n_per_term": N_PER_TERM,
                     "streams": f"{STREAM}_f00 .. {STREAM}_f{n_futures - 1:02d} (generate_cohort adds |term<t>)",
                     "t4_from": "S1 data file (shared by every future)", "n_futures": n_futures},
            "prices_used": {"cpu_16vcpu_hour": {**A["prices"]["gpu_hour"]["cpu_16vcpu"],
                                                "path": "prices.gpu_hour.cpu_16vcpu"},
                            "note": "read from config/assumptions.json at run time"},
            "from_assumptions_json": {"startup_overhead_min_cpu_16vcpu": {
                "value": ovh_min, "status": A["training"]["startup_overhead_min"]["status"],
                "note": A["training"]["startup_overhead_min"].get("note", ""),
                "path": "training.startup_overhead_min.cpu_16vcpu"}},
            "machine": {**machine_info(), "load_average_1_5_15_at_start": load_start,
                        "load_average_1_5_15_at_end": load_end,
                        "note": "other simulations may run concurrently on the same laptop; CPU times are indicative"},
            "extra_assumptions": {
                "drift_schedule": {"value": {T_(t): schedule[t] for t in T}, "status": "assumption",
                                   "t5_start_state": {"value": t4_state, "source": t4_source},
                                   "events": EVENTS,
                                   "note": ("fixed before any S6 result was computed (a prototype then ran it "
                                            "unchanged); not tuned to a target outcome")},
                "decision_clock": {"value": ("features at week 6, labels at term end; decisions at the end of term t; "
                                             "retrain on (t-1, t); new model first serves t+1; T5 is served by the S1 "
                                             "model under every policy"), "status": "assumption"},
                "psi": {"value": {"bins": f"{PSI_BINS} quantile bins of the reference (edges merged when tied)",
                                  "empty_bin_floor": PSI_EPS, "assignment": "right-closed bins",
                                  "categorical": "program categories are the bins"},
                        "status": "assumption (common practice)"},
                "psi_bands": {"value": {"stable": "< 0.10", "moderate": "0.10-0.25", "significant": "> 0.25"},
                              "status": "industry convention (rule of thumb, not a statistical test)"},
                "tests": {"value": "two-sample KS for numeric features and the risk score; chi-square for program",
                          "status": "assumption"},
                "score_reference": {"value": f"{CV_FOLDS}-fold out-of-fold scores of the same recipe on the "
                                             "training window (avoids in-sample optimism)", "status": "assumption"},
                "policy_c_triggers": {"value": {"key_feature_psi_gt": TRIG_KEY_PSI,
                                                "n_features_psi_gt_0.10": TRIG_N_FEATURES,
                                                "auc_drop_vs_validation_baseline_gt": TRIG_AUC_DROP},
                                      "status": "task spec"},
                "policy_c_reference_reset": {"value": ("after a retrain, PSI is measured against the new model's "
                                                       "2-term training window and the AUC baseline becomes its "
                                                       f"{CV_FOLDS}-fold out-of-fold AUC"),
                                             "status": "assumption (otherwise (c) would equal (b) under lasting drift)"},
                "key_features": {"value": key_features, "rule": f"permutation importance >= "
                                                                f"{KEY_FEATURE_MIN_IMPORTANCE} ROC-AUC",
                                 "importance": {f: r4(v) for f, v in imp.items()}, "source": imp_source,
                                 "status": ("assumption (declared before the policy comparison was run; S1's "
                                            "importance list had been seen)")},
                "retrain_recipe": {"value": (f"registry family + hyperparameters refit on the latest "
                                             f"{RETRAIN_WINDOW} labelled terms; "
                                             + ("isotonic calibration on out-of-fold scores" if calibrates(spec)
                                                else "no calibration step (as in S1)")
                                             + "; deployed without S1 gates (comparison only)"),
                                   "status": "task spec + assumption"},
                "advisor_capacity_share": {"value": CAPACITY, "status": "assumption (same as S1)"},
                "n_futures": {"value": n_futures, "by_family": N_FUTURES_BY_FAMILY, "status": "assumption"},
                "bootstrap": {"value": f"Poisson bootstrap, {N_BOOT} replicates per term, paired across policies "
                                       "(future 0)", "status": "assumption"},
                "recommendation_rule": {"value": (f"among policies with mean AUC (all futures) within {REC_TOL_MEAN} "
                                                  f"of the best and never more than {REC_TOL_TERM} below the best "
                                                  "policy in any term, pick the fewest mean retrains (ties: higher "
                                                  "mean AUC)"),
                                        "status": ("assumption (declared before the policy comparison was run; a "
                                                   "prototype of the frozen model's T5-T12 AUC had been seen, not "
                                                   "policies (b) or (c))")},
                "cloud_cost_model": {"value": ("retrains x (start-up overhead + measured wall time) x cpu_16vcpu "
                                               "hourly price"), "status": "illustrative"},
                "diagnostic_trigger_variants": {"value": {p: c["label"] for p, c in C_VARIANTS.items()},
                                                "status": "assumption (sensitivity runs; not part of the task's "
                                                          "three policies, figures or recommendation)"},
                "university_scale": {"value": f"cohort counts x {scale_students:g} ({students} students, "
                                              "config scenario.students) assuming the same rates",
                                     "status": A["scenario"]["students"]["status"]},
                "recommendation_tolerance_sensitivity": {"value": REC_TOL_SENSITIVITY,
                                                         "status": "reporting only (the declared rule uses "
                                                                   f"{REC_TOL_MEAN})"},
            },
        },
        "results": {
            "reproducibility_check": repro,
            "score_reference_check": score_ref_check,
            "data_summary_future0": {T_(t): {k_: r4(v_) for k_, v_ in d_.items()}
                                     for t, d_ in main_f["data_summary"].items()},
            "psi_vs_training_reference_future0": {(f if f != "__score__" else "risk_score"):
                                                  {T_(t): r4(psi0[f][i]) for i, t in enumerate(T)} for f in feats_all},
            "psi_vs_training_reference_mean_all_futures": {(f if f != "__score__" else "risk_score"):
                                                           {T_(t): r4(psi_all[f][:, i].mean()) for i, t in
                                                            enumerate(T)} for f in feats_all},
            "tests_future0": {(f if f != "__score__" else "risk_score"):
                              {T_(t): {"test": tests0[t][f]["test"], "stat": r4(tests0[t][f]["stat"]),
                                       "p_value": float(f"{tests0[t][f]['p_value']:.3g}")} for t in T}
                              for f in feats_all},
            "first_term_significant_psi": sig_first,
            "largest_psi_feature": max_psi_feat,
            "noise_floor_psi_undrifted_features": {"future0_max": r4(noise_floor), "all_futures_max": r4(noise_floor_all),
                                                   "features": undrifted},
            "ks_vs_psi": {"feature_terms_with_p_below_0.01": len(ks_flags),
                          "of_which_psi_below_0.10": len(ks_small_shift),
                          "examples": [f"{f} {T_(t)}" for f, t in ks_small_shift[:6]],
                          "risk_score_terms_with_ks_p_below_0.01": ks_score_flags,
                          "note": "p-values are 0.0 when below floating-point range (underflow)"},
            "attendance_psi_bins": att_bins,
            "t9_concept_drift_check": t9_check,
            "policies": {p: {"label": PLABEL[p], "description": PDESC[p],
                             "future0_per_term": [{k_: (r4(v_) if isinstance(v_, float) else v_) for k_, v_ in r.items()}
                                                  for r in main_f["per_term"][p]],
                             "future0_auc_ci95_by_term": boot_ci[p]["by_term"],
                             "future0_mean_auc": r4(np.mean([r["auc"] for r in main_f["per_term"][p]])),
                             "future0_mean_auc_ci95": boot_ci[p]["mean_auc_ci95"],
                             "all_futures": {k_: ([r4(x_) for x_ in v_] if isinstance(v_, np.ndarray) else
                                                  (r4(v_) if isinstance(v_, float) else v_))
                                             for k_, v_ in ens[p].items()},
                             "cost": cost[p], "recommendation_check": elig[p]} for p in POLICIES},
            "paired_differences_all_futures": paired,
            "paired_differences_future0_bootstrap": boot_diff,
            "term_auc_ci95_halfwidth_future0": r4(term_ci_halfwidth),
            "policy_c_trigger_log_future0": trig_log_json,
            "policy_c_all_futures": {"fired_count_by_term": fired_counts, "rule_counts_by_term": reason_counts,
                                     "new_model_share_by_term": [r4(v) for v in c_new_share],
                                     "retrains_decided_from_T9_mean": r4(pc["retrains_after_concept_change_mean"]),
                                     "n_futures": n_futures},
            "trigger_variants_diagnostic": variants,
            "recommendation_tolerance_sensitivity": {"pick_by_mean_auc_tolerance": rec_sensitivity,
                                                     "per_term_tolerance": REC_TOL_TERM},
            "retrain_job": {"cpu_s_median": r4(np.median(job_cpu)), "cpu_s_p90": r4(np.percentile(job_cpu, 90)),
                            "wall_s_median": r4(np.median(job_wall)), "jobs_measured": len(job_cpu),
                            "contents": f"{CV_FOLDS}-fold out-of-fold validation + final fit + new PSI reference",
                            "attribution": ("a job for a given (future, window) runs once; its measured CPU time is "
                                            "counted for every policy that deploys that model"),
                            "monitoring_cpu_s_per_term_future0": r4(main_f["monitoring_cpu_s_per_term"])},
            "recommended_policy": {"policy": recommended, "label": PLABEL[recommended],
                                   "best_mean_auc_policy": best, "checks": elig},
            "runtime_s": r4(runtime), "simulation_s": r4(sim_s),
        },
        "chart_data": chart_data,
        "figures": figures,
        "tables": tables,
        "key_findings": key_findings,
        "limitations": limitations,
        "labels": {
            "measured_on_laptop": ("retrain_cpu_s / retrain_wall_s / retrain_job.* / monitoring_cpu_s_per_term - "
                                   "measured on a MacBook Air M2 laptop (local; process CPU time incl. all threads), "
                                   "with other simulations possibly running; not a cloud measurement"),
            "computed_on_synthetic_data": ("PSI, KS / chi-square p-values, ROC-AUC, recall@top20, ECE, bootstrap CIs, "
                                           "retrain counts - computed on synthetic students (no real data)"),
            "modelled": ("drift schedule and concept change (assumption); illustrative cloud cost = assumed start-up "
                         "overhead + laptop wall time at an illustrative price; no network delays or cloud GPU speeds"),
            "prices": (f"prices.gpu_hour.cpu_16vcpu = ${price_h}/h, status "
                       f"'{A['prices']['gpu_hour']['cpu_16vcpu']['status']}' (config/assumptions.json, read at run time)"),
            "conventions": "PSI bands 0.10 / 0.25 are industry conventions, not statistical tests",
        },
    }
    out = save_result(KEY, payload)
    print(f"[done] {out} in {runtime:.1f}s; recommended {recommended}")
    for s in key_findings:
        print(" -", s)


if __name__ == "__main__":
    main()
