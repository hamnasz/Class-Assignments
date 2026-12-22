"""S1 - EarlyAlert MLOps: synthetic data -> tracked runs -> quality gates -> fairness audit -> model registry.

Engineering question: can a small CPU-only early-warning model pass our quality, calibration, fairness and
latency gates on an unseen term, and what does a training-to-registry workflow (experiment tracking,
gates, champion/challenger aliases, model card) look like end to end?

Run from 04_Simulation:  python3 sims/s1_earlyalert_mlops.py
All data is synthetic (sims/earlyalert_data.py). All randomness comes from common.rng(<fixed stream name>).
Timings are measured on the local laptop; nothing here is a cloud measurement.
"""
from __future__ import annotations

import hashlib
import io
import json
import os
import pathlib
import subprocess
import sys
import time

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))
from common import (ARTIFACTS, DATA, PALETTE, ROOT, SEED, TABLES, Timer, load_assumptions,  # noqa: E402
                    machine_info, rng, save_result, savefig, style)
import earlyalert_data as ead  # noqa: E402

import joblib  # noqa: E402
import numpy as np  # noqa: E402
import pandas as pd  # noqa: E402
from sklearn.calibration import CalibratedClassifierCV  # noqa: E402
from sklearn.compose import ColumnTransformer  # noqa: E402
from sklearn.ensemble import HistGradientBoostingClassifier, RandomForestClassifier  # noqa: E402
from sklearn.frozen import FrozenEstimator  # noqa: E402
from sklearn.inspection import permutation_importance  # noqa: E402
from sklearn.linear_model import LogisticRegression  # noqa: E402
from sklearn.metrics import average_precision_score, brier_score_loss, log_loss, roc_auc_score, roc_curve  # noqa: E402
from sklearn.pipeline import Pipeline  # noqa: E402
from sklearn.preprocessing import FunctionTransformer, OneHotEncoder, StandardScaler  # noqa: E402

# =====================================================================================================
# Configuration. Items marked ASSUMPTION are scenario choices; all are copied to setup.extra_assumptions.
# =====================================================================================================
KEY = "s1_earlyalert"
EXPERIMENT = "earlyalert-risk"
MODEL_NAME = "earlyalert-risk"
SCRIPT = pathlib.Path(__file__).resolve()
SIMS = SCRIPT.parent
GEN_FILE = SIMS / "earlyalert_data.py"
ART = ARTIFACTS / "earlyalert"
DATA_FILE = DATA / "earlyalert_T1-T4.csv"
MLRUNS = ARTIFACTS / "mlruns.json"

TERMS = ["T1", "T2", "T3", "T4"]
N_PER_TERM = 3000  # task spec: 4 terms x 3,000 students
DATA_STREAM = "s1_earlyalert_cohort"
# ASSUMPTION: drift schedule. Each term posts more recorded lectures (video x1.1 .. x1.6, a measurement
# shift) and in-person attendance dips slightly in later terms; no concept shift within T1-T4.
TERM_DRIFT = {"T1": None, "T2": {"video_minutes_scale": 1.1},
              "T3": {"video_minutes_scale": 1.3, "attendance_shift": -0.02},
              "T4": {"video_minutes_scale": 1.6, "attendance_shift": -0.05}}
SPLIT = {"train": ["T1", "T2"], "validation": ["T3"], "test": ["T4"]}
CAPACITY = 0.20  # task spec / ASSUMPTION: advisors can contact the 20 % highest-risk students per term
FAIRNESS_ATTRS = ["gender", "first_gen"]  # gated (task spec)
DIAGNOSTIC_ATTRS = ["remote_connectivity"]  # reported only: it is the bias mechanism, not a gated group
LEVELS = {"gender": ["F", "M"], "first_gen": ["1", "0"], "remote_connectivity": ["1", "0"]}
GROUP_NAME = {"gender": {"F": "female", "M": "male"},
              "first_gen": {"1": "first-gen", "0": "continuing-gen"},
              "remote_connectivity": {"1": "weak home internet", "0": "good internet"}}
ATTR_SHORT = {"gender": "gender", "first_gen": "first-gen", "remote_connectivity": "internet*"}
GATES = [  # task spec
    {"gate": "ROC-AUC", "metric": "roc_auc", "op": ">=", "threshold": 0.80, "kind": "performance"},
    {"gate": "Recall@top20", "metric": "recall_at_capacity", "op": ">=", "threshold": 0.60, "kind": "performance"},
    {"gate": "ECE (10 bins)", "metric": "ece", "op": "<=", "threshold": 0.05, "kind": "calibration"},
    {"gate": "Max subgroup recall gap", "metric": "max_recall_gap", "op": "<=", "threshold": 0.05, "kind": "fairness"},
    {"gate": "Max subgroup FPR gap", "metric": "max_fpr_gap", "op": "<=", "threshold": 0.05, "kind": "fairness"},
    {"gate": "Single-row latency p50 (ms)", "metric": "latency_ms_p50", "op": "<=", "threshold": 50.0,
     "kind": "operational"},
]
MITIGATION_AUC_TOLERANCE = 0.01  # task spec: keep mitigation only if validation AUC drops <= 0.01
# ASSUMPTION: v3 search space (small on purpose: 6,000 training rows; n_iter picked per config on T3 log-loss)
HGB_GRID = [{"learning_rate": lr, "max_leaf_nodes": leaves, "min_samples_leaf": msl}
            for lr in (0.03, 0.1) for leaves in (8, 16, 31) for msl in (20, 80)]
HGB_MAX_ITER = 300  # cap for the staged n_iter search; a trial that hits the cap is flagged in the results
HGB_L2 = 1.0
N_LATENCY_CALLS = 1000  # task spec
N_BOOT = 1000  # Poisson-bootstrap replicates for confidence intervals
MODEL_SIZE_BUDGET_MB = 5.0  # SPEC: EarlyAlert model < 5 MB (informational check, not a task gate)
JOBLIB_COMPRESS = 3
VERSIONS = ["v1", "v2", "v3"]
VLABEL = {"v1": "v1 Logistic regression", "v2": "v2 Random forest", "v3": "v3 Gradient boosting + isotonic"}
PRETTY = {"logins_per_week": "LMS logins / week", "active_minutes_per_week": "LMS active minutes / week",
          "submission_rate": "Submission rate", "late_ratio": "Late-submission ratio", "quiz_avg": "Quiz average",
          "forum_posts": "Forum posts", "attendance_rate": "Attendance rate",
          "video_minutes_per_week": "Video minutes / week", "prior_cgpa": "Prior CGPA", "credit_load": "Credit load",
          "program": "Program"}
MITIGATION_LABEL = {"none": "No mitigation", "robust_features": "Drop internet-dependent telemetry",
                    "reweighing": "Reweighing (gender x first-gen x label)"}


# =====================================================================================================
# Small helpers
# =====================================================================================================
def sha256_full(path: pathlib.Path) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def rel(p: pathlib.Path) -> str:
    return str(pathlib.Path(p).resolve().relative_to(ROOT))


def seed_int(stream: str) -> int:
    return int(rng(stream).integers(0, 2**31 - 1))


def now_iso() -> str:
    return time.strftime("%Y-%m-%dT%H:%M:%S%z")


def r4(x):
    return None if x is None else float(round(float(x), 4))


def fmt_s(sec: float) -> str:
    return f"{sec * 1000:.1f} ms" if sec < 1 else f"{sec:.2f} s"


def make_pipe(clf, *, scale: bool, robust: bool) -> Pipeline:
    """Raw-feature DataFrame in -> probability out. Column selection is the first step, so ids, the label and
    evaluation-only attributes are dropped even if a caller passes them."""
    inputs = ead.ROBUST_FEATURES if robust else ead.FEATURES
    numeric = [c for c in inputs if c in ead.NUMERIC_FEATURES]
    select = FunctionTransformer(ead.select_connectivity_robust_inputs if robust else ead.select_model_inputs)
    prep = ColumnTransformer([
        ("num", StandardScaler() if scale else "passthrough", numeric),
        ("cat", OneHotEncoder(handle_unknown="ignore", sparse_output=False), ead.CATEGORICAL_FEATURES),
    ])
    return Pipeline([("select", select), ("prep", prep), ("clf", clf)])


def proba(model, X) -> np.ndarray:
    return model.predict_proba(X)[:, 1]


def flag_top(primary: np.ndarray, secondary: np.ndarray | None, tiebreak: np.ndarray, frac: float = CAPACITY):
    """Flag exactly k = round(frac*n) rows: highest primary score; ties broken by the secondary score (raw,
    pre-calibration score when available), then by a fixed-seed random number."""
    n = len(primary)
    k = int(round(frac * n))
    sec = np.zeros(n) if secondary is None else secondary
    order = np.lexsort((tiebreak, sec, primary))[::-1]
    flags = np.zeros(n, dtype=bool)
    flags[order[:k]] = True
    cut = primary[order[k - 1]]
    plateau = primary == cut
    info = {"k": k, "cut_probability": r4(cut), "rows_tied_at_cut": int(plateau.sum()),
            "tied_rows_flagged": int((plateau & flags).sum()),
            "tie_break": "raw (pre-calibration) score, then fixed-seed random" if secondary is not None
            else "fixed-seed random"}
    return flags, order, info


def ece_table(y: np.ndarray, p: np.ndarray, bins: int = 10):
    idx = np.clip((p * bins).astype(int), 0, bins - 1)
    total, rows = 0.0, []
    for b in range(bins):
        m = idx == b
        if m.any():
            gap = abs(y[m].mean() - p[m].mean())
            total += m.sum() * gap
            rows.append({"bin": b, "lo": b / bins, "hi": (b + 1) / bins, "n": int(m.sum()),
                         "mean_predicted": r4(p[m].mean()), "observed_rate": r4(y[m].mean())})
    return total / len(y), rows


def group_rates(y, flags, g, attr):
    out = {}
    for lvl in LEVELS[attr]:
        m = g == lvl
        pos, neg = (y == 1) & m, (y == 0) & m
        out[lvl] = {"name": GROUP_NAME[attr][lvl], "n": int(m.sum()), "positives": int(pos.sum()),
                    "base_rate": r4(pos.sum() / max(m.sum(), 1)), "flagged_share": r4(flags[m].mean()),
                    "recall": r4((flags & pos).sum() / max(pos.sum(), 1)),
                    "fpr": r4((flags & neg).sum() / max(neg.sum(), 1)),
                    "precision": r4((flags & pos).sum() / max((flags & m).sum(), 1))}
    rec = [out[lv]["recall"] for lv in LEVELS[attr]]
    fpr = [out[lv]["fpr"] for lv in LEVELS[attr]]
    return {"groups": out, "recall_gap": r4(max(rec) - min(rec)), "fpr_gap": r4(max(fpr) - min(fpr)),
            "higher_recall_group": GROUP_NAME[attr][LEVELS[attr][int(np.argmax(rec))]],
            "higher_fpr_group": GROUP_NAME[attr][LEVELS[attr][int(np.argmax(fpr))]]}


def evaluate(y, p, flags, groups: dict) -> dict:
    e, bins = ece_table(y, p)
    tp = int((flags & (y == 1)).sum())
    k = int(flags.sum())
    P = int((y == 1).sum())
    rec, prec = tp / P, tp / k
    m = {"n": int(len(y)), "positives": P, "base_rate": r4(y.mean()), "roc_auc": r4(roc_auc_score(y, p)),
         "pr_auc": r4(average_precision_score(y, p)), "brier": r4(brier_score_loss(y, p)),
         "log_loss": r4(log_loss(y, np.clip(p, 1e-6, 1 - 1e-6))), "ece": r4(e), "flagged": k,
         "true_positives_at_capacity": tp, "recall_at_capacity": r4(rec), "precision_at_capacity": r4(prec),
         "f1_at_capacity": r4(2 * rec * prec / (rec + prec)), "mean_predicted": r4(p.mean())}
    fair = {a: group_rates(y, flags, g, a) for a, g in groups.items()}
    m["max_recall_gap"] = r4(max(fair[a]["recall_gap"] for a in FAIRNESS_ATTRS))
    m["max_fpr_gap"] = r4(max(fair[a]["fpr_gap"] for a in FAIRNESS_ATTRS))
    return {"metrics": m, "fairness": fair, "calibration_bins": bins}


def boot_gap_samples(y, flags, groups: dict, W: np.ndarray) -> dict:
    """Poisson-bootstrap replicates of each subgroup gap (flags held fixed). W has shape (B, n)."""
    out = {}
    for attr, g in groups.items():
        rec, fpr = [], []
        for lvl in LEVELS[attr]:
            m = g == lvl
            tp = W @ (flags & (y == 1) & m).astype(float)
            pos = W @ ((y == 1) & m).astype(float)
            fp = W @ (flags & (y == 0) & m).astype(float)
            neg = W @ ((y == 0) & m).astype(float)
            rec.append(tp / np.maximum(pos, 1e-9))
            fpr.append(fp / np.maximum(neg, 1e-9))
        out[attr] = {"recall_gap": np.abs(rec[0] - rec[1]), "fpr_gap": np.abs(fpr[0] - fpr[1])}
    return out


def ci_summary(samples: np.ndarray, gate: float | None = 0.05) -> dict:
    d = {"ci95": [r4(np.percentile(samples, 2.5)), r4(np.percentile(samples, 97.5))], "sd": r4(samples.std())}
    if gate is not None:
        d["share_of_replicates_within_gate"] = r4((samples <= gate).mean())
    return d


def check_gates(m: dict) -> list:
    rows = []
    for gd in GATES:
        v = m[gd["metric"]]
        ok = v >= gd["threshold"] if gd["op"] == ">=" else v <= gd["threshold"]
        rows.append({**gd, "value": r4(v), "passed": bool(ok)})
    return rows


def latency_ms(model, X: pd.DataFrame, n_calls: int = N_LATENCY_CALLS) -> dict:
    rows = [X.iloc[[i % len(X)]] for i in range(n_calls)]  # one-row request frames, built before timing
    for r in rows[:25]:
        model.predict_proba(r)  # warm-up
    ts = np.empty(n_calls)
    for i, r in enumerate(rows):
        t0 = time.perf_counter()
        model.predict_proba(r)
        ts[i] = (time.perf_counter() - t0) * 1e3
    return {"p50": r4(np.median(ts)), "p95": r4(np.percentile(ts, 95)), "p99": r4(np.percentile(ts, 99)),
            "mean": r4(ts.mean()), "n_calls": n_calls}


def batch_seconds(model, X: pd.DataFrame, repeats: int = 3) -> float:
    model.predict_proba(X.iloc[:200])
    ts = []
    for _ in range(repeats):
        t0 = time.perf_counter()
        model.predict_proba(X)
        ts.append(time.perf_counter() - t0)
    return float(np.median(ts))


def save_artifact(model, version: str) -> dict:
    path = ART / f"{version}.joblib"
    joblib.dump(model, path, compress=JOBLIB_COMPRESS)
    buf = io.BytesIO()
    joblib.dump(model, buf)
    return {"path": rel(path), "size_kb": r4(path.stat().st_size / 1024), "size_kb_uncompressed": r4(buf.tell() / 1024),
            "sha256": sha256_full(path), "joblib_compress": JOBLIB_COMPRESS}


def reweighing_weights(y: np.ndarray, gkey: np.ndarray) -> np.ndarray:
    """Kamiran & Calders (2012) reweighing: w(g, y) = P(g) P(y) / P(g, y). Sensitive attributes are used only
    as training-sample weights, never as model inputs."""
    w = np.empty(len(y))
    for g in np.unique(gkey):
        for lab in (0, 1):
            m = (gkey == g) & (y == lab)
            if m.any():
                w[m] = (gkey == g).mean() * (y == lab).mean() / m.mean()
    return w


def hgb(params: dict, max_iter: int) -> HistGradientBoostingClassifier:
    return HistGradientBoostingClassifier(max_iter=max_iter, early_stopping=False, l2_regularization=HGB_L2,
                                          random_state=seed_int("s1_v3_hgb"), **params)


def fit_hgb_staged(params, Xtr, ytr, Xva, yva, *, robust: bool, weights=None):
    """Fit with HGB_MAX_ITER trees, choose the number of boosting iterations by validation log-loss (T3)."""
    pipe = make_pipe(hgb(params, HGB_MAX_ITER), scale=False, robust=robust)
    kw = {"clf__sample_weight": weights} if weights is not None else {}
    pipe.fit(Xtr, ytr, **kw)
    Xva_t = pipe[:-1].transform(Xva)
    losses, aucs = [], []
    for pr in pipe[-1].staged_predict_proba(Xva_t):
        losses.append(log_loss(yva, np.clip(pr[:, 1], 1e-6, 1 - 1e-6)))
    best_iter = int(np.argmin(losses)) + 1
    p_best = list(pipe[-1].staged_predict_proba(Xva_t))[best_iter - 1][:, 1]
    return best_iter, float(losses[best_iter - 1]), float(roc_auc_score(yva, p_best))


# =====================================================================================================
# Main
# =====================================================================================================
def main():
    t_all = time.perf_counter()
    load_start = [round(x, 2) for x in os.getloadavg()]  # other simulations may run at the same time
    ART.mkdir(parents=True, exist_ok=True)
    A = load_assumptions()
    students = A["scenario"]["students"]
    advisors = A["scenario"]["advisors"]
    code_sha = sha256_full(SCRIPT)
    gen_sha = sha256_full(GEN_FILE)

    # ---------------------------------------------------------------- 1. data + data version
    with Timer() as t_data:
        frames = [ead.generate_cohort(i + 1, N_PER_TERM, DATA_STREAM, TERM_DRIFT[t]) for i, t in enumerate(TERMS)]
        pd.concat(frames, ignore_index=True).to_csv(DATA_FILE, index=False)
        data_sha = sha256_full(DATA_FILE)
        df = pd.read_csv(DATA_FILE)  # train on exactly the versioned file
    assert len(df) == len(TERMS) * N_PER_TERM
    assert not set(ead.EVALUATION_ONLY) & set(ead.FEATURES), "sensitive attribute used as a feature"
    tr = df[df.term.isin(SPLIT["train"])].reset_index(drop=True)
    va = df[df.term.isin(SPLIT["validation"])].reset_index(drop=True)
    te = df[df.term.isin(SPLIT["test"])].reset_index(drop=True)
    key_overlap = (len(set(tr.student_key) & set(va.student_key)) + len(set(tr.student_key) & set(te.student_key))
                   + len(set(va.student_key) & set(te.student_key)))
    assert key_overlap == 0
    Xtr, ytr = tr[ead.FEATURES], tr[ead.LABEL].to_numpy()
    Xva, yva = va[ead.FEATURES], va[ead.LABEL].to_numpy()
    Xte, yte = te[ead.FEATURES], te[ead.LABEL].to_numpy()
    Xall = df[ead.FEATURES]
    groups_va = {a: va[a].astype(str).to_numpy() for a in FAIRNESS_ATTRS + DIAGNOSTIC_ATTRS}
    groups_te = {a: te[a].astype(str).to_numpy() for a in FAIRNESS_ATTRS + DIAGNOSTIC_ATTRS}
    tb_va = rng("s1_tiebreak|T3").random(len(va))
    tb_te = rng("s1_tiebreak|T4").random(len(te))
    W_va = rng("s1_bootstrap|T3").poisson(1.0, size=(N_BOOT, len(va))).astype(float)
    W_te = rng("s1_bootstrap|T4").poisson(1.0, size=(N_BOOT, len(te))).astype(float)
    data_summary = {
        "file": rel(DATA_FILE), "sha256": data_sha, "rows": int(len(df)), "columns": list(df.columns),
        "generation_time_s": r4(t_data.s),
        "base_rate_by_term": {t: r4(df[df.term == t].at_risk.mean()) for t in TERMS},
        "attendance_below_75pct_by_term": {t: r4((df[df.term == t].attendance_rate < 0.75).mean()) for t in TERMS},
        "video_minutes_mean_by_term": {t: r4(df[df.term == t].video_minutes_per_week.mean()) for t in TERMS},
        "test_subgroup_base_rates": {a: {GROUP_NAME[a][lv]: r4(te[te[a].astype(str) == lv].at_risk.mean())
                                         for lv in LEVELS[a]} for a in FAIRNESS_ATTRS + DIAGNOSTIC_ATTRS},
        "test_subgroup_sizes": {a: {GROUP_NAME[a][lv]: int((te[a].astype(str) == lv).sum()) for lv in LEVELS[a]}
                                for a in FAIRNESS_ATTRS + DIAGNOSTIC_ATTRS},
        "split": {k: {"terms": v, "rows": int(df.term.isin(v).sum())} for k, v in SPLIT.items()},
        "leakage_checks": {"student_keys_shared_between_splits": key_overlap,
                           "evaluation_only_attributes_in_features": False,
                           "temporal_order": "train T1-T2 < validation T3 < test T4"},
    }
    print(f"[data] {len(df)} rows, sha256 {data_sha[:12]}..., base rates {data_summary['base_rate_by_term']}")

    runs_meta = {}  # per-version tracking info
    models, scorers = {}, {}

    # ---------------------------------------------------------------- 2. v1 logistic regression
    t0 = time.time()
    v1 = make_pipe(LogisticRegression(C=1.0, max_iter=2000), scale=True, robust=False)
    with Timer() as t:
        v1.fit(Xtr, ytr)
    models["v1"] = v1
    scorers["v1"] = lambda X, m=v1: (proba(m, X), None)
    runs_meta["v1"] = {"algorithm": "LogisticRegression (standardised numeric + one-hot program)",
                       "params": {"C": 1.0, "penalty": "l2 (sklearn default)", "solver": "lbfgs", "max_iter": 2000,
                                  "scaling": "StandardScaler", "class_weight": None, "calibration": None},
                       "mitigation": "none", "train_time_s": r4(t.s), "start": t0}

    # ---------------------------------------------------------------- 3. v2 random forest
    t0 = time.time()
    rf_seed = seed_int("s1_v2_rf")
    v2 = make_pipe(RandomForestClassifier(n_estimators=300, n_jobs=-1, random_state=rf_seed), scale=False,
                   robust=False)
    with Timer() as t:
        v2.fit(Xtr, ytr)
    v2.set_params(clf__n_jobs=1)  # serving setting: what we time and what we save
    models["v2"] = v2
    scorers["v2"] = lambda X, m=v2: (proba(m, X), None)
    runs_meta["v2"] = {"algorithm": "RandomForestClassifier (300 trees, sklearn defaults otherwise)",
                       "params": {"n_estimators": 300, "max_features": "sqrt", "min_samples_leaf": 1,
                                  "n_jobs_train": "all 8 cores (-1)", "n_jobs_serve": 1, "random_state": rf_seed,
                                  "calibration": None},
                       "mitigation": "none", "train_time_s": r4(t.s), "start": t0}

    # ---------------------------------------------------------------- 4. v3 tuning on validation (T3)
    t0_v3 = time.time()
    pc_v3_start = time.perf_counter()
    trials = []
    with Timer() as t_tune:
        for i, params in enumerate(HGB_GRID):
            with Timer() as tt:
                best_iter, val_ll, val_auc = fit_hgb_staged(params, Xtr, ytr, Xva, yva, robust=False)
            trials.append({"trial": i + 1, **params, "l2_regularization": HGB_L2, "best_n_iter": best_iter,
                           "hit_iteration_cap": best_iter == HGB_MAX_ITER,
                           "val_log_loss": r4(val_ll), "val_roc_auc": r4(val_auc), "fit_time_s": r4(tt.s)})
    best_trial = min(trials, key=lambda r: (r["val_log_loss"], -r["val_roc_auc"]))
    tuned = {k: best_trial[k] for k in ("learning_rate", "max_leaf_nodes", "min_samples_leaf")}
    print(f"[v3] tuning {len(trials)} configs in {t_tune.s:.1f}s -> {tuned}, n_iter {best_trial['best_n_iter']}")

    # ---------------------------------------------------------------- 5. v3 bias-mitigation choice on T3
    gkey_tr = (tr.gender.astype(str) + "|" + tr.first_gen.astype(str)).to_numpy()
    cand_cfg = {"none": {"robust": False, "weights": None},
                "robust_features": {"robust": True, "weights": None},
                "reweighing": {"robust": False, "weights": reweighing_weights(ytr, gkey_tr)}}
    cands = {}
    with Timer() as t_mit:
        for name, cfg in cand_cfg.items():
            n_iter, _, _ = fit_hgb_staged(tuned, Xtr, ytr, Xva, yva, robust=cfg["robust"], weights=cfg["weights"])
            pipe = make_pipe(hgb(tuned, n_iter), scale=False, robust=cfg["robust"])
            kw = {"clf__sample_weight": cfg["weights"]} if cfg["weights"] is not None else {}
            with Timer() as tfit:
                pipe.fit(Xtr, ytr, **kw)
            p_raw_va = proba(pipe, Xva)
            fl_va, _, _ = flag_top(p_raw_va, None, tb_va)
            ev = evaluate(yva, p_raw_va, fl_va, groups_va)
            cands[name] = {"pipe": pipe, "n_iter": n_iter, "fit_time_s": tfit.s, "p_raw_va": p_raw_va,
                           "flags_va": fl_va, "val": ev, "kw": kw}

    def fairness_key(m):  # lower is better: first the number of fairness gates failed, then the largest gap
        n_fail = int(m["max_recall_gap"] > 0.05) + int(m["max_fpr_gap"] > 0.05)
        return (n_fail, max(m["max_recall_gap"], m["max_fpr_gap"]))

    base_val = cands["none"]["val"]["metrics"]
    eligible = [c for c in cands if c != "none"
                and cands[c]["val"]["metrics"]["roc_auc"] >= base_val["roc_auc"] - MITIGATION_AUC_TOLERANCE]
    best_c = min(eligible, key=lambda c: fairness_key(cands[c]["val"]["metrics"])) if eligible else None
    keep = best_c is not None and fairness_key(cands[best_c]["val"]["metrics"]) < fairness_key(base_val)
    chosen = best_c if keep else "none"

    # paired bootstrap on T3: deltas vs no mitigation (flags fixed per model)
    bs_none = boot_gap_samples(yva, cands["none"]["flags_va"], groups_va, W_va)
    max_gap_none = np.maximum.reduce([bs_none[a][k] for a in FAIRNESS_ATTRS for k in ("recall_gap", "fpr_gap")])
    auc_none_bs = np.array([roc_auc_score(yva, cands["none"]["p_raw_va"], sample_weight=w) for w in W_va])
    mitigation_report = {}
    for name, c in cands.items():
        bs = boot_gap_samples(yva, c["flags_va"], groups_va, W_va)
        max_gap = np.maximum.reduce([bs[a][k] for a in FAIRNESS_ATTRS for k in ("recall_gap", "fpr_gap")])
        auc_bs = np.array([roc_auc_score(yva, c["p_raw_va"], sample_weight=w) for w in W_va])
        vm = c["val"]["metrics"]
        mitigation_report[name] = {
            "label": MITIGATION_LABEL[name], "n_iter": c["n_iter"],
            "val_roc_auc": vm["roc_auc"], "val_roc_auc_delta_vs_none": r4(vm["roc_auc"] - base_val["roc_auc"]),
            "val_roc_auc_delta_ci95": ci_summary(auc_bs - auc_none_bs, None)["ci95"],
            "val_max_recall_gap": vm["max_recall_gap"], "val_max_fpr_gap": vm["max_fpr_gap"],
            "val_gaps": {a: {"recall_gap": c["val"]["fairness"][a]["recall_gap"],
                             "fpr_gap": c["val"]["fairness"][a]["fpr_gap"]} for a in FAIRNESS_ATTRS + DIAGNOSTIC_ATTRS},
            "val_max_gap": r4(max(vm["max_recall_gap"], vm["max_fpr_gap"])),
            "val_max_gap_delta_vs_none": r4(max(vm["max_recall_gap"], vm["max_fpr_gap"])
                                            - max(base_val["max_recall_gap"], base_val["max_fpr_gap"])),
            "val_max_gap_delta_ci95": ci_summary(max_gap - max_gap_none, None)["ci95"],
            "val_fairness_gates_failed": fairness_key(vm)[0],
            "eligible_auc_within_tolerance": name == "none" or name in eligible,
            "chosen": name == chosen,
        }
    rule = ("Decided on validation T3 only (test T4 untouched): a candidate is eligible if its T3 ROC-AUC is at most "
            f"{MITIGATION_AUC_TOLERANCE} below no-mitigation; among eligible candidates take the one that fails the "
            "fewest fairness gates, then has the smallest largest gap; keep it only if that is strictly better than "
            "no mitigation.")
    print(f"[v3] mitigation candidates on T3: " + ", ".join(
        f"{k}: AUC {v['val_roc_auc']:.3f} maxgap {v['val_max_gap']:.3f}" for k, v in mitigation_report.items())
        + f" -> chosen: {chosen}")

    # ---------------------------------------------------------------- 6. isotonic calibration on T3
    calibrated, cal_time = {}, {}
    for name, c in cands.items():
        with Timer() as tc:
            cal = CalibratedClassifierCV(FrozenEstimator(c["pipe"]), method="isotonic").fit(Xva, yva)
        calibrated[name], cal_time[name] = cal, tc.s
    v3 = calibrated[chosen]
    v3_base = cands[chosen]["pipe"]
    models["v3"] = v3
    scorers["v3"] = lambda X, m=v3, b=v3_base: (proba(m, X), proba(b, X))
    runs_meta["v3"] = {
        "algorithm": "HistGradientBoostingClassifier + isotonic calibration on T3 (CalibratedClassifierCV, frozen base)",
        "params": {**tuned, "l2_regularization": HGB_L2, "max_iter": cands[chosen]["n_iter"], "early_stopping": False,
                   "random_state": seed_int("s1_v3_hgb"), "calibration": "isotonic, fitted on T3 (3,000 rows)",
                   "tuning": f"{len(HGB_GRID)} configs x staged n_iter (<= {HGB_MAX_ITER}) on T3 log-loss",
                   "mitigation": chosen},
        "mitigation": chosen, "train_time_s": r4(cands[chosen]["fit_time_s"] + cal_time[chosen]),
        "final_fit_time_s": r4(cands[chosen]["fit_time_s"]), "calibration_time_s": r4(cal_time[chosen]),
        "tuning_time_s": r4(t_tune.s), "mitigation_selection_time_s": r4(t_mit.s), "start": t0_v3}
    v3_build_s = time.perf_counter() - pc_v3_start  # tuning + mitigation choice (incl. T3 bootstrap) + calibration

    # ---------------------------------------------------------------- 7. test-term (T4) evaluation
    ev_te, ev_va, flags_te, order_te, tie_info, p_te, perf_bs = {}, {}, {}, {}, {}, {}, {}
    run_work_s = {"v1": runs_meta["v1"]["train_time_s"], "v2": runs_meta["v2"]["train_time_s"], "v3": v3_build_s}
    for v in VERSIONS:
        with Timer() as t_ev:
            prim, sec = scorers[v](Xte)
            fl, order, info = flag_top(prim, sec, tb_te)
            ev_te[v] = evaluate(yte, prim, fl, groups_te)
            flags_te[v], order_te[v], tie_info[v], p_te[v] = fl, order, info, prim
            pv, sv = scorers[v](Xva)
            flv, _, _ = flag_top(pv, sv, tb_va)
            ev_va[v] = evaluate(yva, pv, flv, groups_va)
            # headline-metric CIs on T4; the same Poisson weights for every version give paired differences
            perf_bs[v] = {"roc_auc": np.array([roc_auc_score(yte, prim, sample_weight=w) for w in W_te]),
                          "pr_auc": np.array([average_precision_score(yte, prim, sample_weight=w) for w in W_te]),
                          "recall_at_capacity": (W_te @ (fl & (yte == 1)).astype(float))
                          / (W_te @ (yte == 1).astype(float))}
        run_work_s[v] += t_ev.s
    perf_ci = {v: {k: ci_summary(smp, None) for k, smp in perf_bs[v].items()} for v in VERSIONS}
    auc_diff = {f"{a}_minus_{b}": {"diff": r4(ev_te[a]["metrics"]["roc_auc"] - ev_te[b]["metrics"]["roc_auc"]),
                                   **ci_summary(perf_bs[a]["roc_auc"] - perf_bs[b]["roc_auc"], None)}
                for a, b in (("v1", "v3"), ("v1", "v2"), ("v3", "v2"))}
    raw_auc_v3 = r4(roc_auc_score(yte, proba(v3_base, Xte)))

    # T4 ablation of the mitigation candidates (all calibrated on T3 the same way)
    ablation_te = {}
    t_abl0 = time.perf_counter()
    for name in cands:
        pc, ps = proba(calibrated[name], Xte), proba(cands[name]["pipe"], Xte)
        fl, _, _ = flag_top(pc, ps, tb_te)
        ev = evaluate(yte, pc, fl, groups_te)
        bs = boot_gap_samples(yte, fl, groups_te, W_te)
        ablation_te[name] = {
            "test_roc_auc": ev["metrics"]["roc_auc"], "test_roc_auc_raw": r4(roc_auc_score(yte, ps)),
            "test_recall_at_capacity": ev["metrics"]["recall_at_capacity"], "test_ece": ev["metrics"]["ece"],
            "test_max_recall_gap": ev["metrics"]["max_recall_gap"], "test_max_fpr_gap": ev["metrics"]["max_fpr_gap"],
            "test_gaps": {a: {"recall_gap": ev["fairness"][a]["recall_gap"], "fpr_gap": ev["fairness"][a]["fpr_gap"],
                              "recall_gap_ci95": ci_summary(bs[a]["recall_gap"])["ci95"],
                              "fpr_gap_ci95": ci_summary(bs[a]["fpr_gap"])["ci95"]}
                          for a in FAIRNESS_ATTRS + DIAGNOSTIC_ATTRS}}
        mitigation_report[name].update(ablation_te[name])
    run_work_s["v3"] += time.perf_counter() - t_abl0
    mit_alt = chosen if chosen != "none" else min((c for c in mitigation_report if c != "none"),
                                                   key=lambda c: mitigation_report[c]["val_max_gap"])
    mr_n, mr_a = mitigation_report["none"], mitigation_report[mit_alt]
    ci_d = mr_a["val_max_gap_delta_ci95"]
    decision_text = (
        ("Kept" if chosen != "none" else "Not kept") + f" '{MITIGATION_LABEL[mit_alt]}'. Decision on T3: largest gated gap "
        f"{mr_n['val_max_gap'] * 100:.1f} pp without mitigation vs {mr_a['val_max_gap'] * 100:.1f} pp with it (paired 95 % "
        f"CI of the change {ci_d[0] * 100:+.1f} to {ci_d[1] * 100:+.1f} pp"
        + (", so the improvement is not statistically clear" if ci_d[0] < 0 < ci_d[1] else "")
        + f"); T3 ROC-AUC change {mr_a['val_roc_auc_delta_vs_none']:+.3f}. Check on T4: weak-internet FPR gap "
        f"{mr_n['test_gaps']['remote_connectivity']['fpr_gap'] * 100:.1f} -> "
        f"{mr_a['test_gaps']['remote_connectivity']['fpr_gap'] * 100:.1f} pp, first-gen FPR gap "
        f"{mr_n['test_gaps']['first_gen']['fpr_gap'] * 100:.1f} -> {mr_a['test_gaps']['first_gen']['fpr_gap'] * 100:.1f} pp, "
        f"largest gated gap {max(mr_n['test_max_recall_gap'], mr_n['test_max_fpr_gap']) * 100:.1f} -> "
        f"{max(mr_a['test_max_recall_gap'], mr_a['test_max_fpr_gap']) * 100:.1f} pp, ROC-AUC "
        f"{mr_a['test_roc_auc'] - mr_n['test_roc_auc']:+.3f}.")

    # ---------------------------------------------------------------- 8. laptop measurements + artifacts
    ops, art, saved_at = {}, {}, {}
    for v in VERSIONS:
        with Timer() as t_ops:
            lat = latency_ms(models[v], Xte)
            bt = batch_seconds(models[v], Xall)
            art[v] = save_artifact(models[v], v)
        saved_at[v] = time.time()
        run_work_s[v] += t_ops.s
        ops[v] = {"train_time_s": runs_meta[v]["train_time_s"], "latency_ms": lat, "latency_ms_p50": lat["p50"],
                  "batch_12k_rows_s": r4(bt), "model_size_kb": art[v]["size_kb"],
                  "model_size_kb_uncompressed": art[v]["size_kb_uncompressed"],
                  "within_5mb_budget": bool(art[v]["size_kb"] / 1024 <= MODEL_SIZE_BUDGET_MB)}
        ev_te[v]["metrics"]["latency_ms_p50"] = lat["p50"]
        print(f"[ops] {v}: p50 {lat['p50']:.2f} ms, batch 12k {bt:.2f}s, size {art[v]['size_kb']:.0f} KB")

    # ---------------------------------------------------------------- 9. gates, champion / challenger
    gates = {v: check_gates(ev_te[v]["metrics"]) for v in VERSIONS}
    passed_all = {v: all(g["passed"] for g in gates[v]) for v in VERSIONS}
    passed_nonfair = {v: all(g["passed"] for g in gates[v] if g["kind"] != "fairness") for v in VERSIONS}
    ranking = sorted(VERSIONS, key=lambda v: (ev_te[v]["metrics"]["roc_auc"], ev_te[v]["metrics"]["pr_auc"]),
                     reverse=True)
    champion = next((v for v in ranking if passed_all[v]), None)
    challenger = next((v for v in ranking if v != champion and passed_nonfair[v]), None)
    # model described by the model card / importance / solved example: champion, else best non-fairness passer
    focus = champion or challenger or ranking[0]
    stage = {}
    for v in VERSIONS:
        failed = [g["gate"] for g in gates[v] if not g["passed"]]
        stage[v] = ("champion" if v == champion else "challenger" if v == challenger else "not promoted")
        runs_meta[v]["failed_gates"] = failed
    print(f"[gates] passed_all {passed_all} -> champion {champion}, challenger {challenger}")

    # ---------------------------------------------------------------- 10. CIs for subgroup gaps on T4
    fairness_ci = {}
    for v in VERSIONS:
        bs = boot_gap_samples(yte, flags_te[v], groups_te, W_te)
        fairness_ci[v] = {a: {"recall_gap": ci_summary(bs[a]["recall_gap"]), "fpr_gap": ci_summary(bs[a]["fpr_gap"])}
                          for a in FAIRNESS_ATTRS + DIAGNOSTIC_ATTRS}

    # ---------------------------------------------------------------- 11. permutation importance (focus model)
    with Timer() as t_pi:
        pi = permutation_importance(models[focus], Xte, yte, scoring="roc_auc", n_repeats=10,
                                    random_state=seed_int("s1_perm_importance"), n_jobs=1)
    imp = sorted(({"feature": f, "label": PRETTY[f], "mean": r4(m), "std": r4(s)}
                  for f, m, s in zip(ead.FEATURES, pi.importances_mean, pi.importances_std)),
                 key=lambda d: -d["mean"])

    # ---------------------------------------------------------------- 12. risk bands + solved example
    pv_focus, sv_focus = scorers[focus](Xva)
    _, order_va, _ = flag_top(pv_focus, sv_focus, tb_va)
    cut_high = float(pv_focus[order_va[int(round(0.20 * len(va))) - 1]])
    cut_med = float(pv_focus[order_va[int(round(0.40 * len(va))) - 1]])

    def band(p):
        return "high" if p >= cut_high else "medium" if p >= cut_med else "low"

    bands_te = pd.Series([band(p) for p in p_te[focus]]).value_counts(normalize=True)
    risk_bands = {"model": focus, "derived_on": "T3 (validation) score distribution, frozen for T4 and online use",
                  "high_if_probability_at_least": r4(cut_high), "medium_if_probability_at_least": r4(cut_med),
                  "meaning": {"high": "advisor outreach list (top 20 % on T3)", "medium": "watch list / automated LMS "
                              "nudge (next 20 %)", "low": "no action"},
                  "share_of_T4_students": {b: r4(bands_te.get(b, 0.0)) for b in ("high", "medium", "low")}}
    ex_pos = int(round(0.10 * len(te)))  # pre-declared rule: the T4 student at the 90th percentile of risk
    ex_idx = int(order_te[focus][ex_pos])
    ex_row = te.iloc[[ex_idx]]
    ex_p = float(p_te[focus][ex_idx])
    ref = {f: (float(tr[f].median()) if f in ead.NUMERIC_FEATURES else str(tr[f].mode().iloc[0])) for f in ead.FEATURES}
    contribs = []
    for f in ead.FEATURES:
        alt = ex_row[ead.FEATURES].copy()
        alt[f] = ref[f]
        p_alt = float(proba(models[focus], alt)[0])
        val = ex_row[f].iloc[0]
        contribs.append({"feature": f, "label": PRETTY[f], "value": val if isinstance(val, str) else r4(val),
                         "reference_value": ref[f] if isinstance(ref[f], str) else r4(ref[f]),
                         "risk_if_set_to_reference": r4(p_alt), "contribution_pp": r4((ex_p - p_alt) * 100)})
    contribs.sort(key=lambda d: -abs(d["contribution_pp"]))
    ref_row = pd.DataFrame([ref])[ead.FEATURES]
    p_ref = float(proba(models[focus], ref_row)[0])
    solved_example = {
        "model": focus, "model_stage": stage[focus],
        "student_key": ex_row.student_key.iloc[0] + " (synthetic, pseudonymised)", "term": "T4",
        "selection_rule": "pre-declared: the T4 student ranked at the 90th percentile of predicted risk",
        "inputs": {f: (ex_row[f].iloc[0] if isinstance(ex_row[f].iloc[0], str) else r4(ex_row[f].iloc[0]))
                   for f in ead.FEATURES},
        "risk_probability": r4(ex_p), "risk_band": band(ex_p),
        "rank_in_T4": f"{ex_pos + 1} of {len(te)} (top {100 * (ex_pos + 1) / len(te):.0f} %)",
        "in_advisor_outreach_list_T4": bool(flags_te[focus][ex_idx]),
        "explanation_method": ("feature ablation to the training median (mode for program): contribution = risk now "
                               "minus risk with only that feature set to the reference value"),
        "top_factors": contribs[:4], "all_factors": contribs,
        "risk_of_median_reference_student": r4(p_ref),
        "sum_of_contributions_pp": r4(sum(c["contribution_pp"] for c in contribs)),
        "gap_to_reference_pp": r4((ex_p - p_ref) * 100),
        "actual_synthetic_outcome": int(ex_row.at_risk.iloc[0]),
        "note": "evaluation-only attributes (gender, first_gen, remote_connectivity) are not model inputs and not shown",
    }

    # ---------------------------------------------------------------- 13. artifacts load in a fresh process
    check_code = f"""
import sys, json
sys.path.insert(0, {str(SIMS)!r})
import joblib, numpy as np, pandas as pd
from common import rng
df = pd.read_csv({str(DATA_FILE)!r}); t4 = df[df.term == 'T4'].reset_index(drop=True)
out = {{}}
for v in {VERSIONS!r}:
    m = joblib.load({str(ART)!r} + '/' + v + '.joblib')
    p = m.predict_proba(t4)[:, 1]          # full raw rows: ids, label and evaluation-only columns included
    sh = t4.copy(); g = rng('s1_shuffle_check')
    for c in ['gender', 'first_gen', 'remote_connectivity', 'at_risk', 'student_key']:
        sh[c] = g.permutation(sh[c].to_numpy())
    p2 = m.predict_proba(sh)[:, 1]
    out[v] = {{'p': p.tolist(), 'max_abs_diff_when_sensitive_shuffled': float(np.abs(p - p2).max())}}
print(json.dumps(out))
"""
    with Timer() as t_chk:
        res = subprocess.run([sys.executable, "-c", check_code], cwd=str(ART), capture_output=True, text=True,
                             timeout=180)
    if res.returncode != 0:
        raise RuntimeError("fresh-process artifact check failed:\n" + res.stderr[-3000:])
    chk = json.loads(res.stdout.strip().splitlines()[-1])
    artifact_checks = {}
    for v in VERSIONS:
        diff = float(np.abs(np.array(chk[v]["p"]) - p_te[v]).max())
        artifact_checks[v] = {"loaded_in_fresh_process_from_other_cwd": True,
                              "max_abs_diff_vs_in_process": diff,
                              "max_abs_diff_when_sensitive_columns_shuffled": chk[v]["max_abs_diff_when_sensitive_shuffled"],
                              "passed": bool(diff < 1e-9 and chk[v]["max_abs_diff_when_sensitive_shuffled"] < 1e-12)}
        assert artifact_checks[v]["passed"], (v, artifact_checks[v])
    print(f"[check] fresh-process load + sensitive-shuffle invariance OK ({t_chk.s:.1f}s)")

    # ---------------------------------------------------------------- 14. tracking, registry, model card
    created = now_iso()
    run_ids = {}
    runs = []
    for v in VERSIONS:
        rm = runs_meta[v]
        rid = hashlib.sha256(json.dumps({"exp": EXPERIMENT, "v": v, "data": data_sha, "code": code_sha,
                                         "params": rm["params"]}, sort_keys=True, default=str).encode()).hexdigest()[:16]
        run_ids[v] = rid
        mt, mv = ev_te[v]["metrics"], ev_va[v]["metrics"]
        run = {"run_id": rid, "run_name": f"{v}-{rm['algorithm'].split(' ')[0]}", "experiment": EXPERIMENT,
               "status": "FINISHED", "start_time": time.strftime("%Y-%m-%dT%H:%M:%S%z", time.localtime(rm["start"])),
               "end_time": time.strftime("%Y-%m-%dT%H:%M:%S%z", time.localtime(saved_at[v])),
               "duration_s": r4(run_work_s[v]), "params": rm["params"],
               "metrics": {**{f"val_{k}": mv[k] for k in ("roc_auc", "pr_auc", "recall_at_capacity", "ece", "brier")},
                           **{f"test_{k}": mt[k] for k in ("roc_auc", "pr_auc", "recall_at_capacity",
                                                            "precision_at_capacity", "f1_at_capacity", "brier", "ece",
                                                            "max_recall_gap", "max_fpr_gap")},
                           "test_roc_auc_ci95_lo": perf_ci[v]["roc_auc"]["ci95"][0],
                           "test_roc_auc_ci95_hi": perf_ci[v]["roc_auc"]["ci95"][1],
                           "train_time_s": rm["train_time_s"], "latency_ms_p50": ops[v]["latency_ms_p50"],
                           "batch_12k_rows_s": ops[v]["batch_12k_rows_s"], "model_size_kb": ops[v]["model_size_kb"]},
               "data_version": data_sha, "code_version": code_sha, "data_generator_version": gen_sha,
               "tags": {"model_version": v, "stage": stage[v], "mitigation": rm["mitigation"],
                        "passed_all_gates": passed_all[v], "machine": "MacBook Air M2 laptop (local)",
                        "data": "synthetic"},
               "artifacts": [art[v]["path"]]}
        if v == "v3":
            run["metrics"]["tuning_time_s"] = rm["tuning_time_s"]
            run["metrics"]["mitigation_selection_time_s"] = rm["mitigation_selection_time_s"]
            run["child_runs"] = ([{"run_name": f"v3-tune-{tr_['trial']:02d}", "params": {k: tr_[k] for k in (
                "learning_rate", "max_leaf_nodes", "min_samples_leaf", "l2_regularization", "best_n_iter")},
                "metrics": {k: tr_[k] for k in ("val_log_loss", "val_roc_auc", "fit_time_s")}} for tr_ in trials]
                + [{"run_name": f"v3-mitigation-{k}", "params": {"mitigation": k, "n_iter": mr["n_iter"]},
                    "metrics": {kk: mr[kk] for kk in ("val_roc_auc", "val_max_recall_gap", "val_max_fpr_gap",
                                                      "val_max_gap", "test_roc_auc", "test_max_recall_gap",
                                                      "test_max_fpr_gap")},
                    "tags": {"chosen": mr["chosen"]}} for k, mr in mitigation_report.items()])
        runs.append(run)
    for run in runs:
        run["duration_note"] = ("sum of the measured stages of this run (training / tuning / calibration, evaluation incl. "
                                "bootstrap CIs, latency + batch measurement, artifact save); the three runs were "
                                "interleaved in one script, so end_time - start_time is longer")

    existing = {}
    if MLRUNS.exists():
        try:
            existing = json.loads(MLRUNS.read_text())
        except json.JSONDecodeError:
            existing = {}
    if not isinstance(existing, dict):
        existing = {"_previous_unrecognised_content": existing}
    existing.setdefault("format", "experiment-tracking style run log (MLflow / Vertex AI Experiments concepts), local")
    existing.setdefault("experiments", {})
    existing["experiments"][EXPERIMENT] = {"updated": created, "script": rel(SCRIPT), "runs": runs}
    MLRUNS.write_text(json.dumps(existing, indent=2, default=str))

    versions_reg = {}
    for v in VERSIONS:
        versions_reg[v] = {
            "version": v, "run_id": run_ids[v], "algorithm": runs_meta[v]["algorithm"], "params": runs_meta[v]["params"],
            "mitigation": runs_meta[v]["mitigation"], "artifact": art[v], "created": created, "stage": stage[v],
            "metrics_test_T4": {k: ev_te[v]["metrics"][k] for k in (
                "roc_auc", "pr_auc", "recall_at_capacity", "precision_at_capacity", "f1_at_capacity", "brier", "ece",
                "max_recall_gap", "max_fpr_gap", "latency_ms_p50")},
            "metrics_test_T4_ci95": {k: perf_ci[v][k]["ci95"] for k in perf_ci[v]},
            "metrics_validation_T3": {k: ev_va[v]["metrics"][k] for k in ("roc_auc", "pr_auc", "recall_at_capacity",
                                                                          "ece")},
            "operational": {k: ops[v][k] for k in ("train_time_s", "batch_12k_rows_s", "model_size_kb",
                                                   "within_5mb_budget")},
            "gates": [{k: g[k] for k in ("gate", "op", "threshold", "value", "passed")} for g in gates[v]],
            "passed_all_gates": passed_all[v], "passed_non_fairness_gates": passed_nonfair[v],
            "failed_gates": runs_meta[v]["failed_gates"]}
    registry = {
        "registry": "local file-based model registry (mirrors Vertex AI Model Registry concepts: model, versions, "
                    "aliases); synthetic-data simulation",
        "model_name": MODEL_NAME, "created": created,
        "data_version": {"file": rel(DATA_FILE), "sha256": data_sha, "rows": int(len(df)),
                         "split": data_summary["split"]},
        "code_version": {"script": rel(SCRIPT), "sha256": code_sha, "data_generator": rel(GEN_FILE),
                         "data_generator_sha256": gen_sha},
        "aliases": {"champion": champion, "challenger": challenger},
        "promotion_policy": ("champion = highest test ROC-AUC (tie: PR-AUC) among versions passing ALL gates; "
                             "challenger = next-best version passing all non-fairness gates; if no version passes all "
                             "gates, champion stays empty and a human review is required"),
        "gates": GATES,
        "feature_schema": {"inputs": ead.FEATURES, "numeric": ead.NUMERIC_FEATURES,
                           "categorical": ead.CATEGORICAL_FEATURES,
                           "evaluation_only_never_inputs": ead.EVALUATION_ONLY, "label": ead.LABEL},
        "serving_contract": {"load": "joblib.load(<artifact>) with 04_Simulation/sims on sys.path "
                                     "(pipelines reference module earlyalert_data)",
                             "input": "pandas DataFrame of raw feature columns; extra columns are ignored",
                             "output": "predict_proba(X)[:, 1] = risk probability",
                             "ranking_for_capacity": "sort by probability; ties broken by the base model's raw score "
                                                     "(v3) then by a fixed-seed random number",
                             "risk_bands": risk_bands},
        "versions": versions_reg,
    }
    (ART / "registry.json").write_text(json.dumps(registry, indent=2, default=str))

    # ---------------------------------------------------------------- 15. findings text (from computed numbers)
    M = {v: ev_te[v]["metrics"] for v in VERSIONS}
    F = {v: ev_te[v]["fairness"] for v in VERSIONS}
    n_pos_te = M["v3"]["positives"]
    rg_ci_w = np.mean([fairness_ci[v][a]["recall_gap"]["ci95"][1] - fairness_ci[v][a]["recall_gap"]["ci95"][0]
                       for v in VERSIONS for a in FAIRNESS_ATTRS]) / 2
    gate_fail = {v: [g["gate"] for g in gates[v] if not g["passed"]] for v in VERSIONS}
    only_recall_fail = all(gate_fail[v] == ["Max subgroup recall gap"] for v in VERSIONS)

    def worst_recall(v):
        a = max(FAIRNESS_ATTRS, key=lambda a_: F[v][a_]["recall_gap"])
        return F[v][a]["recall_gap"], F[v][a]["higher_recall_group"]

    d13 = auc_diff["v1_minus_v3"]
    tied = d13["ci95"][0] < 0 < d13["ci95"][1]
    d13_t3 = ev_va["v1"]["metrics"]["roc_auc"] - mitigation_report[chosen]["val_roc_auc"]  # v3 before calibration on T3
    if tied:
        auc_verdict = "v1 and v3 are statistically tied"
    elif d13["diff"] > 0:
        auc_verdict = "v1 is at least as good as v3"
    else:
        auc_verdict = "v3 is at least as good as v1"
    # what the kept (or best) mitigation made worse, and whether the T4 CIs separate
    worse = []
    for a in FAIRNESS_ATTRS:
        for kk, nm in (("recall_gap", "recall"), ("fpr_gap", "FPR")):
            b0, b1 = mr_n["test_gaps"][a][kk], mr_a["test_gaps"][a][kk]
            if b1 > b0 + 0.005:
                worse.append(f"the {ATTR_SHORT[a]} {nm} gap rose from {b0 * 100:.1f} to {b1 * 100:.1f} pp")
    ci0, ci1 = (mr_n["test_gaps"]["remote_connectivity"]["fpr_gap_ci95"],
                mr_a["test_gaps"]["remote_connectivity"]["fpr_gap_ci95"])
    ci_overlap = ci0[0] <= ci1[1] and ci1[0] <= ci0[1]
    v3_fails_fair = [g["gate"] for g in gates["v3"] if g["kind"] == "fairness" and not g["passed"]]
    caveats = ((["the T4 confidence intervals of the weak-internet gap overlap"] if ci_overlap else []) + worse
               + ([f"v3 still fails the {' and '.join(x.lower() for x in v3_fails_fair)} gate"] if v3_fails_fair else []))
    if champion:
        gate_sentence = f"Gates: {champion} passed all six gates and is the champion; challenger: {challenger or 'none'}."
    elif only_recall_fail:
        gate_sentence = ("Gates: every version passed the AUC, recall, calibration, FPR-gap and latency gates but failed "
                         "the 5 pp recall-gap gate (" + "; ".join(
                             f"{v} {worst_recall(v)[0] * 100:.1f} pp, higher recall for {worst_recall(v)[1]} students"
                             for v in VERSIONS) + f"), so no champion was promoted; {challenger} is challenger pending "
                                                  "human review.")
    else:
        gate_sentence = (f"Gates: no version passed all six gates, so no champion was promoted (human review needed); "
                         f"best non-fairness passer: {challenger or 'none'}.")
    key_findings = [
        (f"On the unseen term T4 ({len(te):,} synthetic students, {M['v3']['base_rate']:.1%} at risk) ROC-AUC was "
         f"{M['v1']['roc_auc']:.3f} (v1 logistic regression), {M['v2']['roc_auc']:.3f} (v2 random forest) and "
         f"{M['v3']['roc_auc']:.3f} (v3 gradient boosting + isotonic). v1 minus v3 is {d13['diff']:+.3f} on T4 (95 % CI "
         f"{d13['ci95'][0]:+.3f} to {d13['ci95'][1]:+.3f}, test-sampling noise only) and {d13_t3:+.3f} on T3, so "
         f"{auc_verdict} on this data."),
        (f"At advisor capacity (top 20 % = {M['v3']['flagged']} students) the versions reach "
         f"{min(M[v]['recall_at_capacity'] for v in VERSIONS):.0%}-{max(M[v]['recall_at_capacity'] for v in VERSIONS):.0%}"
         f" of the {n_pos_te} at-risk students at {min(M[v]['precision_at_capacity'] for v in VERSIONS):.0%}-"
         f"{max(M[v]['precision_at_capacity'] for v in VERSIONS):.0%} precision; ECE is {M['v1']['ece']:.3f} / "
         f"{M['v2']['ece']:.3f} / {M['v3']['ece']:.3f} for v1 / v2 / v3 (gate 0.05)."),
        (f"Weak home internet cuts recorded LMS activity, but coursework and prior CGPA dominate the models, so the effect "
         f"on who is flagged is small: unmitigated gradient boosting flagged not-at-risk weak-internet students "
         f"{mr_n['test_gaps']['remote_connectivity']['fpr_gap'] * 100:.1f} pp more often; '{MITIGATION_LABEL[mit_alt]}' "
         f"({'kept' if chosen != 'none' else 'not kept'}) cut that to "
         f"{mr_a['test_gaps']['remote_connectivity']['fpr_gap'] * 100:.1f} pp and the first-gen FPR gap from "
         f"{mr_n['test_gaps']['first_gen']['fpr_gap'] * 100:.1f} to {mr_a['test_gaps']['first_gen']['fpr_gap'] * 100:.1f} "
         f"pp, with ROC-AUC {mr_a['test_roc_auc'] - mr_n['test_roc_auc']:+.3f} on T4"
         + (f"; but {', '.join(caveats[:-1]) + ' and ' + caveats[-1] if len(caveats) > 1 else caveats[0]}."
            if caveats else ".")),
        gate_sentence,
        (f"On the laptop v3 is {ops['v3']['model_size_kb']:.0f} KB, answers one student in "
         f"{ops['v3']['latency_ms_p50']:.1f} ms (p50) and scores all 12,000 rows in {fmt_s(ops['v3']['batch_12k_rows_s'])};"
         f" the 300-tree forest is {ops['v2']['model_size_kb'] / 1024:.1f} MB compressed, "
         f"{'above' if not ops['v2']['within_5mb_budget'] else 'within'} the 5 MB budget."),
        (f"With only {n_pos_te} at-risk students in one term, a subgroup recall gap has a 95 % CI of about "
         f"+/-{rg_ci_w * 100:.0f} pp, so a 5 pp fairness gate cannot be verified tightly from a single term."),
    ]
    limitations = [
        "All students are synthetic and the connectivity measurement bias was built into the generator on purpose; "
        "the numbers show how the workflow and the audit behave, not how a model would perform on real TUF records.",
        (f"Subgroup recall gaps rest on only {min(g['positives'] for a in FAIRNESS_ATTRS for g in F['v1'][a]['groups'].values())}"
         f"-{max(g['positives'] for a in FAIRNESS_ATTRS for g in F['v1'][a]['groups'].values())} at-risk students per "
         "group in one term, so their bootstrap CIs are wide and pass/fail on the 5 pp gate is partly sampling luck; "
         "production should pool several terms or gate on the CI."),
        "Promotion (champion / challenger) and the gates both use T4, so the selected version's T4 scores are slightly "
        "optimistic; hyper-parameters and the mitigation choice were fixed on T3 to keep those steps off the test term.",
        (f"Latency, batch and training times were measured on a MacBook Air M2 laptop without a network hop while other "
         f"simulations were running (1-minute load average {load_start[0]:.1f} at start and {os.getloadavg()[0]:.1f} near "
         f"the end, 8 cores), so treat them as indicative; a managed CPU endpoint adds network round-trip time and runs "
         f"on different CPUs."),
        "Ablation-to-median explanations are approximate: features are correlated and contributions do not add up to "
        "the gap between the student and the median student.",
    ]

    # model card for the focus model
    mt = M[focus]
    fair_lines = []
    for a in FAIRNESS_ATTRS + DIAGNOSTIC_ATTRS:
        for lv in LEVELS[a]:
            g = F[focus][a]["groups"][lv]
            fair_lines.append(f"| {ATTR_SHORT[a].replace('*', ' (diagnostic)')} | {g['name']} | {g['n']} | "
                              f"{g['base_rate']:.3f} | {g['flagged_share']:.3f} | {g['recall']:.3f} | {g['fpr']:.3f} |")
    gap_lines = [f"| {ATTR_SHORT[a].replace('*', ' (diagnostic, not gated)')} | {F[focus][a]['recall_gap']:.3f} "
                 f"[{fairness_ci[focus][a]['recall_gap']['ci95'][0]:.3f}, {fairness_ci[focus][a]['recall_gap']['ci95'][1]:.3f}] | "
                 f"{F[focus][a]['fpr_gap']:.3f} [{fairness_ci[focus][a]['fpr_gap']['ci95'][0]:.3f}, "
                 f"{fairness_ci[focus][a]['fpr_gap']['ci95'][1]:.3f}] |" for a in FAIRNESS_ATTRS + DIAGNOSTIC_ATTRS]
    gate_lines = [f"| {g['gate']} | {g['op']} {g['threshold']} | {g['value']} | {'PASS' if g['passed'] else 'FAIL'} |"
                  for g in gates[focus]]
    mit_lines = [f"| {mr['label']} | {mr['val_roc_auc']:.3f} | {mr['val_max_gap']:.3f} | {mr['test_roc_auc']:.3f} | "
                 f"{mr['test_gaps']['first_gen']['fpr_gap']:.3f} | {mr['test_gaps']['remote_connectivity']['fpr_gap']:.3f} | "
                 f"{'yes' if mr['chosen'] else 'no'} |" for mr in mitigation_report.values()]
    status_line = ("PROMOTED (registry alias: champion)" if focus == champion else
                   f"NOT PROMOTED (registry alias: {stage[focus]})")
    decision_line = ("Champion: passed all six quality gates on the test term T4." if focus == champion else
                     "No version passed all six quality gates, so the champion alias is empty and a human review is "
                     f"required. This card documents {focus}, the {stage[focus]} (failed: "
                     f"{', '.join(runs_meta[focus]['failed_gates'])}).")
    card = f"""# Model card: EarlyAlert risk model {focus} - {status_line}

**Registry decision:** {decision_line}

*Synthetic-data simulation (CCP "Cloud for AI", S1). Every number below comes from `sims/s1_earlyalert_mlops.py`
run on synthetic students; timings were measured on a MacBook Air M2 laptop (local). Nothing here describes real students.*

## Model details
- Name / version: `{MODEL_NAME}` / `{focus}` (run `{run_ids[focus]}`), registry alias: **{stage[focus]}**
- Algorithm: {runs_meta[focus]['algorithm']}
- Parameters: `{json.dumps(runs_meta[focus]['params'], default=str)}`
- Bias mitigation: {MITIGATION_LABEL.get(runs_meta[focus]['mitigation'], runs_meta[focus]['mitigation'])}
- Artifact: `{art[focus]['path']}` ({art[focus]['size_kb']:.0f} KB, joblib compress={JOBLIB_COMPRESS}; sha256 `{art[focus]['sha256'][:16]}...`)
- Data version: `{rel(DATA_FILE)}` sha256 `{data_sha}`
- Code version: `{rel(SCRIPT)}` sha256 `{code_sha}`; generator sha256 `{gen_sha}`
- Created: {created}

## Intended use
- Users: about {advisors['value']} academic advisors and program coordinators ({advisors['status']}).
- Weekly batch scoring of about {students['value']:,} students plus on-demand scoring when an advisor opens a profile.
- Output: risk probability, band (low / medium / high) and the top contributing factors. **The model recommends; an
  advisor decides.** Students can contest outreach.
- Out of scope: automatic penalties, admission or scholarship decisions, any decision without a human advisor.

## Inputs
- Weeks 1-6 aggregates: {', '.join(ead.NUMERIC_FEATURES)}; plus program (one-hot).
- Evaluation-only (never inputs): {', '.join(ead.EVALUATION_ONLY)}. Verified: predictions are identical when these
  columns are shuffled (max difference {artifact_checks[focus]['max_abs_diff_when_sensitive_columns_shuffled']:.1e}).

## Data and split (temporal, no student in two terms)
- Train T1+T2 ({data_summary['split']['train']['rows']:,} rows), validation T3 ({data_summary['split']['validation']['rows']:,};
  tuning, mitigation choice, isotonic calibration, band cut-offs), test T4 ({data_summary['split']['test']['rows']:,}; gates).
- At-risk base rate by term: {', '.join(f"{k} {v:.1%}" for k, v in data_summary['base_rate_by_term'].items())}.
- Drift built in: more recorded-lecture minutes each term (x1.6 by T4) and lower attendance in T3-T4.

## Performance on the test term T4
| Metric | Value |
|---|---|
| ROC-AUC | {mt['roc_auc']:.3f} |
| PR-AUC | {mt['pr_auc']:.3f} |
| Recall @ top 20 % ({mt['flagged']} flagged) | {mt['recall_at_capacity']:.3f} |
| Precision @ top 20 % | {mt['precision_at_capacity']:.3f} |
| F1 @ top 20 % | {mt['f1_at_capacity']:.3f} |
| Brier score | {mt['brier']:.4f} |
| ECE (10 bins) | {mt['ece']:.4f} |
| Single-row latency p50 / p95 (laptop) | {ops[focus]['latency_ms']['p50']:.2f} / {ops[focus]['latency_ms']['p95']:.2f} ms |
| Batch scoring, 12,000 rows (laptop) | {fmt_s(ops[focus]['batch_12k_rows_s'])} |

## Quality gates (T4)
| Gate | Rule | Value | Result |
|---|---|---|---|
{chr(10).join(gate_lines)}

## Fairness audit (T4, top-20 % threshold)
| Attribute | Group | n | Base rate | Flagged | Recall | FPR |
|---|---|---|---|---|---|---|
{chr(10).join(fair_lines)}

Gaps with 95 % bootstrap CIs ({N_BOOT} Poisson replicates, flags held fixed):

| Attribute | Recall gap [95 % CI] | FPR gap [95 % CI] |
|---|---|---|
{chr(10).join(gap_lines)}

## Bias mitigation {'(used by this model)' if focus == 'v3' else "tried for v3 (this card's model uses none)"} - decided on T3, checked on T4
Mechanism: students on weak home internet log fewer LMS logins, active minutes, video minutes and forum posts for the
same true engagement, and they are more often first-generation students. Candidates:

| Candidate | T3 ROC-AUC | T3 largest gated gap | T4 ROC-AUC | T4 first-gen FPR gap | T4 internet FPR gap | Chosen |
|---|---|---|---|---|---|---|
{chr(10).join(mit_lines)}

Rule: {rule}

Decision: {decision_text}

## Risk bands
High if probability >= {risk_bands['high_if_probability_at_least']:.3f}, medium if >= {risk_bands['medium_if_probability_at_least']:.3f}
(cut-offs from T3, frozen). Share of T4 students: {', '.join(f"{k} {v:.1%}" for k, v in risk_bands['share_of_T4_students'].items())}.

## Explanations
Permutation importance on T4 (drop in ROC-AUC when a feature is shuffled), top 5:
{chr(10).join(f"- {d['label']}: {d['mean']:.4f} (+/- {d['std']:.4f})" for d in imp[:5])}

Per-student factors use ablation to the training median (see the solved example in `results/{KEY}.json`).

## Limitations and risks
{chr(10).join(f"- {s}" for s in limitations)}

## Human oversight and monitoring
- Advisors see factors, not just a score; outreach is supportive, never punitive; students can contest it.
- AI that evaluates learning outcomes is classed high-risk under EU AI Act Annex III 3(b) (project research note,
  SPEC section 6); we follow that standard voluntarily: human decision, logging, documentation (this card).
- Re-check the fairness gaps every term (pooled across terms), watch for feature drift (video minutes, attendance) and recalibrate
  on the latest term when ECE exceeds 0.05.
"""
    for old in ART.glob("model_card_*.md"):  # never leave a card for a previous focus model behind
        old.unlink()
    (ART / f"model_card_{focus}.md").write_text(card)

    # ---------------------------------------------------------------- 16. tables
    run_rows = []
    for v in VERSIONS:
        m = M[v]
        run_rows.append({
            "version": v, "run_id": run_ids[v], "algorithm": runs_meta[v]["algorithm"], "mitigation": runs_meta[v]["mitigation"],
            "stage": stage[v], "train_time_s": ops[v]["train_time_s"],
            "tuning_time_s": runs_meta[v].get("tuning_time_s", 0.0), "model_size_kb": ops[v]["model_size_kb"],
            "latency_ms_p50": ops[v]["latency_ms"]["p50"], "latency_ms_p95": ops[v]["latency_ms"]["p95"],
            "batch_12k_rows_s": ops[v]["batch_12k_rows_s"], "roc_auc": m["roc_auc"], "pr_auc": m["pr_auc"],
            "recall_at_top20": m["recall_at_capacity"], "precision_at_top20": m["precision_at_capacity"],
            "f1_at_top20": m["f1_at_capacity"], "brier": m["brier"], "ece": m["ece"],
            "recall_gap_gender": F[v]["gender"]["recall_gap"], "recall_gap_first_gen": F[v]["first_gen"]["recall_gap"],
            "fpr_gap_gender": F[v]["gender"]["fpr_gap"], "fpr_gap_first_gen": F[v]["first_gen"]["fpr_gap"],
            "fpr_gap_internet_diagnostic": F[v]["remote_connectivity"]["fpr_gap"],
            "passed_all_gates": passed_all[v], "val_roc_auc_T3": ev_va[v]["metrics"]["roc_auc"]})
    pd.DataFrame(run_rows).to_csv(TABLES / "s1_runs.csv", index=False)
    pd.DataFrame([{"version": v, **{k: g[k] for k in ("gate", "kind", "metric", "op", "threshold", "value", "passed")}}
                  for v in VERSIONS for g in gates[v]]).to_csv(TABLES / "s1_gates.csv", index=False)
    pd.DataFrame([{"version": v, "attribute": a, "gated": a in FAIRNESS_ATTRS, "group": g["name"], "n": g["n"],
                   "positives": g["positives"], "base_rate": g["base_rate"], "flagged_share": g["flagged_share"],
                   "recall": g["recall"], "fpr": g["fpr"], "precision": g["precision"],
                   "recall_gap": F[v][a]["recall_gap"], "recall_gap_ci_lo": fairness_ci[v][a]["recall_gap"]["ci95"][0],
                   "recall_gap_ci_hi": fairness_ci[v][a]["recall_gap"]["ci95"][1], "fpr_gap": F[v][a]["fpr_gap"],
                   "fpr_gap_ci_lo": fairness_ci[v][a]["fpr_gap"]["ci95"][0],
                   "fpr_gap_ci_hi": fairness_ci[v][a]["fpr_gap"]["ci95"][1]}
                  for v in VERSIONS for a in FAIRNESS_ATTRS + DIAGNOSTIC_ATTRS
                  for g in F[v][a]["groups"].values()]).to_csv(TABLES / "s1_fairness.csv", index=False)
    pd.DataFrame([{"candidate": k, **{kk: vv for kk, vv in mr.items() if not isinstance(vv, (dict, list))},
                   "val_roc_auc_delta_ci_lo": mr["val_roc_auc_delta_ci95"][0],
                   "val_roc_auc_delta_ci_hi": mr["val_roc_auc_delta_ci95"][1],
                   "val_max_gap_delta_ci_lo": mr["val_max_gap_delta_ci95"][0],
                   "val_max_gap_delta_ci_hi": mr["val_max_gap_delta_ci95"][1],
                   "test_fpr_gap_first_gen": mr["test_gaps"]["first_gen"]["fpr_gap"],
                   "test_fpr_gap_internet": mr["test_gaps"]["remote_connectivity"]["fpr_gap"],
                   "test_recall_gap_first_gen": mr["test_gaps"]["first_gen"]["recall_gap"],
                   "test_recall_gap_gender": mr["test_gaps"]["gender"]["recall_gap"],
                   "test_fpr_gap_gender": mr["test_gaps"]["gender"]["fpr_gap"]}
                  for k, mr in mitigation_report.items()]).to_csv(TABLES / "s1_mitigation.csv", index=False)
    pd.DataFrame(trials).to_csv(TABLES / "s1_v3_tuning.csv", index=False)
    tables = ["s1_runs", "s1_gates", "s1_fairness", "s1_mitigation", "s1_v3_tuning"]

    # ---------------------------------------------------------------- 17. figures
    plt = style()
    colors = {}
    neutral = iter([PALETTE["ink"], PALETTE["slate"], PALETTE["grey1"]])
    for v in VERSIONS:
        colors[v] = PALETTE["red"] if v == champion else next(neutral)

    def tag(v):
        return VLABEL[v] + (" (champion)" if v == champion else " (challenger)" if v == challenger else "")

    chart_data = {}
    # (a) model comparison
    fig, ax = plt.subplots(figsize=(7.5, 4.0))
    cats, keys = ["ROC-AUC", "PR-AUC", "Recall @ top 20 %"], ["roc_auc", "pr_auc", "recall_at_capacity"]
    x, w = np.arange(3), 0.26
    for i, v in enumerate(VERSIONS):
        vals = [M[v][k] for k in keys]
        lo = [max(0.0, vals[j] - perf_ci[v][k]["ci95"][0]) for j, k in enumerate(keys)]
        hi = [max(0.0, perf_ci[v][k]["ci95"][1] - vals[j]) for j, k in enumerate(keys)]
        bars = ax.bar(x + (i - 1) * w, vals, w * 0.92, color=colors[v], label=tag(v), yerr=[lo, hi],
                      error_kw={"ecolor": PALETTE["slate"], "lw": 0.8, "capsize": 2})
        for b, val, h in zip(bars, vals, hi):
            ax.text(b.get_x() + b.get_width() / 2, val + h + 0.01, f"{val:.2f}", ha="center", va="bottom", fontsize=8.5,
                    color=PALETTE["ink"])
    for xi, thr in ((0, 0.80), (2, 0.60)):
        ax.hlines(thr, xi - 1.55 * w, xi + 1.55 * w, colors=PALETTE["ink"], linestyles="--", lw=1.1)
        ax.text(xi + 1.6 * w, thr, f"gate\n{thr:.2f}", va="center", fontsize=7.5, color=PALETTE["slate"])
    ax.set_xticks(x, cats)
    ax.set_ylim(0, 1.08)
    ax.set_ylabel("Score on test term T4")
    ax.set_title("EarlyAlert: three tracked runs on the unseen term (T4)")
    ax.text(2.5, 1.06, "whiskers: 95 % bootstrap CI", ha="right", va="top", fontsize=7.5, color=PALETTE["slate"])
    ax.legend(loc="upper center", bbox_to_anchor=(0.5, -0.09), ncol=3, fontsize=8.3)
    ax.grid(axis="x", visible=False)
    savefig(fig, "s1_model_comparison")
    plt.close(fig)
    chart_data["s1_model_comparison"] = {
        "categories": cats, "series": [{"name": tag(v), "version": v, "values": [M[v][k] for k in keys],
                                        "ci95": [perf_ci[v][k]["ci95"] for k in keys],
                                        "color": colors[v], "highlight": v == champion} for v in VERSIONS],
        "gates": {"ROC-AUC": 0.80, "Recall @ top 20 %": 0.60}, "y_label": "Score on test term T4"}

    # (b) ROC curves
    fig, ax = plt.subplots(figsize=(7.5, 4.0))
    roc_series = []
    for v in VERSIONS:
        fpr, tpr, _ = roc_curve(yte, p_te[v])
        ax.plot(fpr, tpr, color=colors[v], lw=2.4 if v == champion else 1.6, label=f"{tag(v)}  AUC {M[v]['roc_auc']:.3f}")
        op_fpr = F[v]["gender"]["groups"]["F"]["fpr"]  # placeholder overwritten below
        neg = yte == 0
        op_fpr = float((flags_te[v] & neg).sum() / neg.sum())
        op_tpr = M[v]["recall_at_capacity"]
        ax.scatter([op_fpr], [op_tpr], color=colors[v], s=30, zorder=4, edgecolor="white", linewidth=0.8)
        idx = np.unique(np.linspace(0, len(fpr) - 1, min(len(fpr), 200)).astype(int))
        roc_series.append({"name": tag(v), "version": v, "auc": M[v]["roc_auc"], "fpr": [r4(a) for a in fpr[idx]],
                           "tpr": [r4(b) for b in tpr[idx]], "color": colors[v],
                           "operating_point_top20": {"fpr": r4(op_fpr), "tpr": r4(op_tpr)}})
    ax.plot([0, 1], [0, 1], ls="--", color=PALETTE["line"], lw=1)
    ax.annotate("dots: advisor capacity\n(top 20 % flagged)", xy=(0.27, 0.62), fontsize=8, color=PALETTE["slate"])
    ax.set_xlabel("False-positive rate (not-at-risk students flagged)")
    ax.set_ylabel("True-positive rate (recall)")
    ax.set_title("ROC curves on test term T4")
    ax.legend(loc="lower right", fontsize=8.3)
    ax.set_xlim(0, 1)
    ax.set_ylim(0, 1.01)
    savefig(fig, "s1_roc")
    plt.close(fig)
    chart_data["s1_roc"] = {"series": roc_series, "x_label": "False-positive rate", "y_label": "True-positive rate"}

    # (c) calibration
    fig, ax = plt.subplots(figsize=(7.5, 4.0))
    cal_series = []
    top = 0.0
    min_bin = 20  # bins with fewer students are drawn hollow and not joined (too noisy to read as a trend)
    for v in VERSIONS:
        b = ev_te[v]["calibration_bins"]
        xs, ys = [d["mean_predicted"] for d in b], [d["observed_rate"] for d in b]
        top = max(top, max(xs), max(ys))
        big = [d for d in b if d["n"] >= min_bin]
        small = [d for d in b if d["n"] < min_bin]
        ax.plot([d["mean_predicted"] for d in big], [d["observed_rate"] for d in big], marker="o", ms=4.5,
                color=colors[v], lw=2.2 if v == champion else 1.5, label=f"{tag(v)}  ECE {M[v]['ece']:.3f}")
        if small:
            ax.scatter([d["mean_predicted"] for d in small], [d["observed_rate"] for d in small], s=24,
                       facecolor="white", edgecolor=colors[v], linewidth=1.1, zorder=3)
        cal_series.append({"name": tag(v), "version": v, "ece": M[v]["ece"], "mean_predicted": xs, "observed_rate": ys,
                           "n_per_bin": [d["n"] for d in b], "color": colors[v]})
    lim = min(1.0, top + 0.05)
    ax.plot([0, lim], [0, lim], ls="--", color=PALETTE["line"], lw=1, label="perfect calibration")
    ax.set_xlim(0, lim)
    ax.set_ylim(0, lim + 0.03)
    ax.set_xlabel("Mean predicted risk (10 equal-width bins)")
    ax.set_ylabel("Observed at-risk rate")
    ax.set_title("Calibration on test term T4 (gate: ECE <= 0.05)")
    ax.text(lim * 0.985, lim * 0.03, f"hollow marker = bin with fewer than {min_bin} students (not joined)", ha="right",
            fontsize=7.5, color=PALETTE["slate"])
    ax.legend(loc="upper left", fontsize=8.3)
    savefig(fig, "s1_calibration")
    plt.close(fig)
    chart_data["s1_calibration"] = {"series": cal_series, "gate_ece": 0.05, "bins": 10,
                                    "draw_hollow_if_n_below": min_bin}

    # (d) fairness: subgroup recall / FPR (dumbbells) + gaps vs 5 pp gate
    attrs = FAIRNESS_ATTRS + DIAGNOSTIC_ATTRS
    rows = [(v, a) for v in VERSIONS for a in attrs]
    ys = np.arange(len(rows))[::-1].astype(float)
    fig, axes = plt.subplots(1, 3, figsize=(7.5, 4.3), sharey=True, gridspec_kw={"width_ratios": [1, 1, 1.3]})
    fair_rows = []
    gmax = max(max(fairness_ci[v][a][k]["ci95"][1] for k in ("recall_gap", "fpr_gap")) for v, a in rows)
    xlab = gmax + 0.062
    for (v, a), yv in zip(rows, ys):
        s, ci = F[v][a], fairness_ci[v][a]
        ga, gb = s["groups"][LEVELS[a][0]], s["groups"][LEVELS[a][1]]
        for ax, kk in ((axes[0], "recall"), (axes[1], "fpr")):
            ax.plot([ga[kk], gb[kk]], [yv, yv], color=colors[v], lw=1.6, alpha=0.85)
            ax.scatter([ga[kk]], [yv], marker="o", s=26, color=colors[v], zorder=3)
            ax.scatter([gb[kk]], [yv], marker="s", s=26, facecolor="white", edgecolor=colors[v], zorder=3, linewidth=1.2)
        gated = a in FAIRNESS_ATTRS
        for off, kk, filled in ((0.18, "recall_gap", False), (-0.18, "fpr_gap", True)):
            val = s[kk]
            colr = (PALETTE["ok"] if val <= 0.05 else PALETTE["fail"]) if gated else PALETTE["grey1"]
            axes[2].barh(yv + off, val, height=0.32, color=colr if filled else "white", edgecolor=colr, linewidth=1.2)
            lo, hi = ci[kk]["ci95"]
            axes[2].plot([lo, hi], [yv + off, yv + off], color=PALETTE["ink"], lw=0.8)
            axes[2].text(xlab, yv + off, f"{val * 100:.1f}", va="center", ha="right", fontsize=7,
                         color=colr if gated else PALETTE["slate"], fontweight="bold" if gated and val > 0.05 else None)
        fair_rows.append({"version": v, "attribute": a, "gated": gated,
                          "groups": {ga["name"]: {"recall": ga["recall"], "fpr": ga["fpr"]},
                                     gb["name"]: {"recall": gb["recall"], "fpr": gb["fpr"]}},
                          "higher_recall_group": s["higher_recall_group"], "higher_fpr_group": s["higher_fpr_group"],
                          "recall_gap": s["recall_gap"], "recall_gap_ci95": ci["recall_gap"]["ci95"],
                          "fpr_gap": s["fpr_gap"], "fpr_gap_ci95": ci["fpr_gap"]["ci95"],
                          "recall_gap_pass": bool(s["recall_gap"] <= 0.05) if gated else None,
                          "fpr_gap_pass": bool(s["fpr_gap"] <= 0.05) if gated else None})
    for yb in ys[::len(attrs)][1:] + 0.5:
        for ax in axes:
            ax.axhline(yb, color=PALETTE["line"], lw=0.8)
    axes[2].axvline(0.05, ls="--", color=PALETTE["ink"], lw=1.1)
    axes[2].text(0.052, ys[0] + 0.55, "gate 5 pp", fontsize=7.5, color=PALETTE["ink"], va="bottom")
    axes[0].set_yticks(ys, [f"{v} · {ATTR_SHORT[a]}" for v, a in rows], fontsize=8)
    for lab, (v, a) in zip(axes[0].get_yticklabels(), rows):
        if v == champion:
            lab.set_color(PALETTE["red"])
            lab.set_fontweight("bold")
    axes[0].set_title("Recall by subgroup", fontsize=10.5)
    axes[1].set_title("False-positive rate", fontsize=10.5)
    axes[2].set_title("Gap (pp) vs 5 pp gate", fontsize=10.5)
    axes[0].set_xlabel("recall", fontsize=9)
    axes[1].set_xlabel("FPR", fontsize=9)
    axes[2].set_xlabel("hollow = recall gap, filled = FPR gap; line = 95 % CI", fontsize=7.5)
    axes[2].set_xlim(0, xlab + 0.002)
    axes[2].xaxis.set_major_formatter(plt.FuncFormatter(lambda val, _: f"{val * 100:.0f}"))
    for ax in axes:
        ax.grid(axis="y", visible=False)
        ax.set_ylim(ys[-1] - 0.7, ys[0] + 0.9)
    fig.suptitle("Fairness audit at the top-20 % threshold (test term T4)", fontweight="bold", fontsize=12, y=0.975)
    fig.text(0.01, -0.01, "circle = female / first-gen / weak home internet; square = male / continuing-gen / good "
             "internet.  * internet = diagnostic (bias mechanism), not gated.  green = within gate, red = fails gate.",
             fontsize=7.2, color=PALETTE["slate"])
    fig.tight_layout()
    fig.subplots_adjust(top=0.84)
    savefig(fig, "s1_fairness")
    plt.close(fig)
    chart_data["s1_fairness"] = {"rows": fair_rows, "gate": 0.05, "threshold": "top 20 % of T4 by predicted risk",
                                 "ci": f"95 % Poisson bootstrap, {N_BOOT} replicates, flags fixed"}

    # (e) permutation importance (focus model)
    top8 = imp[:8][::-1]
    fig, ax = plt.subplots(figsize=(7.5, 4.0))
    col = PALETTE["red"] if focus == champion else PALETTE["slate"]
    ax.barh([d["label"] for d in top8], [d["mean"] for d in top8], xerr=[d["std"] for d in top8], color=col,
            error_kw={"ecolor": PALETTE["ink"], "lw": 0.8, "capsize": 2})
    for i, d in enumerate(top8):
        ax.text(d["mean"] + d["std"] + 0.002, i, f"{d['mean']:.3f}", va="center", fontsize=8.5)
    ax.set_xlabel("Drop in ROC-AUC on T4 when the feature is shuffled (mean of 10 repeats)")
    ttl = f"What drives {focus}'s ranking (permutation importance)"
    if focus != champion:
        ttl += " - NOT PROMOTED"
    ax.set_title(ttl)
    ax.grid(axis="y", visible=False)
    ax.set_xlim(0, max(d["mean"] + d["std"] for d in top8) * 1.18)
    savefig(fig, "s1_importance")
    plt.close(fig)
    chart_data["s1_importance"] = {"model": focus, "promoted": focus == champion,
                                   "features": [d["label"] for d in imp[:8]], "mean": [d["mean"] for d in imp[:8]],
                                   "std": [d["std"] for d in imp[:8]], "metric": "drop in ROC-AUC (T4)"}

    # (f) mitigation candidates (extra figure for the fairness section)
    names = list(mitigation_report)
    short = {"none": "none", "robust_features": "drop internet\ntelemetry", "reweighing": "reweighing"}
    xx = np.arange(len(names))
    fig, axes = plt.subplots(1, 2, figsize=(7.5, 4.0), gridspec_kw={"width_ratios": [1, 1.45]})
    for ax in axes:
        if chosen != "none":
            ax.axvspan(names.index(chosen) - 0.47, names.index(chosen) + 0.47, color=PALETTE["red"], alpha=0.08, lw=0)
    for j, (k, lab_, colr) in enumerate((("val_roc_auc", "T3 (decision)", PALETTE["grey1"]),
                                         ("test_roc_auc", "T4 (check)", PALETTE["ink"]))):
        vals = [mitigation_report[n][k] for n in names]
        axes[0].scatter(xx + (j - 0.5) * 0.3, vals, s=40, color=colr, label=lab_, zorder=3)
        for xv, val in zip(xx + (j - 0.5) * 0.3, vals):
            axes[0].text(xv, val + 0.0012, f"{val:.3f}", ha="center", va="bottom", fontsize=7.3)
    allv = [mitigation_report[n][k] for n in names for k in ("val_roc_auc", "test_roc_auc")]
    axes[0].set_ylim(min(allv) - 0.012, max(allv) + 0.012)
    axes[0].set_xlim(-0.6, len(names) - 0.4)
    axes[0].set_title("ROC-AUC (zoomed axis)", fontsize=10.5)
    axes[0].legend(fontsize=7.5, loc="lower center", ncol=2)
    axes[0].grid(axis="x", visible=False)
    series = (("first_gen", "first-gen", PALETTE["ink"], None), ("remote_connectivity", "weak internet*", PALETTE["slate"], "//"),
              ("gender", "gender", PALETTE["grey1"], None))
    ymax = 0.0
    for j, (a, lab_, colr, hatch) in enumerate(series):
        vals = [mitigation_report[n]["test_gaps"][a]["fpr_gap"] for n in names]
        cis = [mitigation_report[n]["test_gaps"][a]["fpr_gap_ci95"] for n in names]
        pos = xx + (j - 1) * 0.27
        axes[1].bar(pos, vals, 0.25, color=colr, label=lab_, hatch=hatch, edgecolor="white", linewidth=0.5)
        for p_, val, c_ in zip(pos, vals, cis):
            axes[1].plot([p_, p_], c_, color=PALETTE["ink"], lw=0.8)
            axes[1].text(p_, val + 0.0012, f"{val * 100:.1f}", ha="center", va="bottom", fontsize=7,
                         bbox={"boxstyle": "square,pad=0.08", "fc": "white", "ec": "none", "alpha": 0.85})
            ymax = max(ymax, c_[1])
    axes[1].axhline(0.05, ls="--", color=PALETTE["ink"], lw=1.1)
    axes[1].text(-0.55, 0.0505, "gate 5 pp", fontsize=7.5, ha="left", va="bottom")
    axes[1].set_ylim(0, max(ymax, 0.05) + 0.008)
    axes[1].set_xlim(-0.6, len(names) - 0.4)
    axes[1].yaxis.set_major_formatter(plt.FuncFormatter(lambda val, _: f"{val * 100:.0f}"))
    axes[1].set_ylabel("FPR gap on T4 (pp)")
    axes[1].set_title("False-positive-rate gaps on T4 (95 % CI)", fontsize=10.5)
    axes[1].legend(fontsize=7.5, loc="upper center", bbox_to_anchor=(0.5, -0.16), ncol=3)
    axes[1].grid(axis="x", visible=False)
    for ax in axes:
        ax.set_xticks(xx, [short[n] for n in names], fontsize=8)
        for lab, n in zip(ax.get_xticklabels(), names):
            if n == chosen and n != "none":
                lab.set_color(PALETTE["red"])
                lab.set_fontweight("bold")
    fig.suptitle("v3 bias-mitigation candidates: decided on T3, checked on T4", fontweight="bold", fontsize=12, y=0.975)
    fig.text(0.01, -0.02, ("shaded / red label = kept for v3.  " if chosen != "none" else "no candidate kept.  ")
             + "* weak internet vs good internet: diagnostic, not a gated group.", fontsize=7.2, color=PALETTE["slate"])
    fig.tight_layout()
    fig.subplots_adjust(top=0.84)
    savefig(fig, "s1_mitigation")
    plt.close(fig)
    chart_data["s1_mitigation"] = {
        "candidates": [MITIGATION_LABEL[n] for n in names], "chosen": MITIGATION_LABEL[chosen],
        "val_roc_auc": [mitigation_report[n]["val_roc_auc"] for n in names],
        "test_roc_auc": [mitigation_report[n]["test_roc_auc"] for n in names],
        "test_fpr_gap": {a: [mitigation_report[n]["test_gaps"][a]["fpr_gap"] for n in names]
                         for a in FAIRNESS_ATTRS + DIAGNOSTIC_ATTRS},
        "test_fpr_gap_ci95": {a: [mitigation_report[n]["test_gaps"][a]["fpr_gap_ci95"] for n in names]
                              for a in FAIRNESS_ATTRS + DIAGNOSTIC_ATTRS}, "gate": 0.05}
    chart_data["gates_table"] = {"columns": ["gate", "threshold"] + VERSIONS,
                                 "rows": [[g["gate"], f"{g['op']} {g['threshold']}"]
                                          + [("PASS" if gates[v][i]["passed"] else "FAIL") for v in VERSIONS]
                                          for i, g in enumerate(GATES)]}
    figures = ["s1_model_comparison", "s1_roc", "s1_calibration", "s1_fairness", "s1_importance", "s1_mitigation"]

    # ---------------------------------------------------------------- 18. result payload
    runtime = time.perf_counter() - t_all
    extra_assumptions = {
        "generator_constants": {"value": ead.GEN_PARAMS, "status": "assumption",
                                "note": "synthetic latent model; see sims/earlyalert_data.py docstring"},
        "cohort_size_per_term": {"value": N_PER_TERM, "status": "assumption (task spec)"},
        "terms_and_split": {"value": SPLIT, "status": "assumption (task spec)"},
        "drift_schedule": {"value": TERM_DRIFT, "status": "assumption",
                           "note": "measurement drift in video minutes + slight attendance decline"},
        "advisor_capacity_share": {"value": CAPACITY, "status": "assumption (task spec)",
                                   "derivation": f"{advisors['value']} advisors x "
                                                 f"{int(round(CAPACITY * students['value'] / advisors['value']))} "
                                                 f"students each = {int(round(CAPACITY * students['value'])):,} = "
                                                 f"{CAPACITY:.0%} of {students['value']:,} students"},
        "quality_gates": {"value": GATES, "status": "assumption (task spec)"},
        "mitigation_auc_tolerance": {"value": MITIGATION_AUC_TOLERANCE, "status": "assumption (task spec)"},
        "mitigation_candidates": {"value": {k: MITIGATION_LABEL[k] for k in cand_cfg}, "status": "assumption",
                                  "connectivity_sensitive_features": ead.CONNECTIVITY_SENSITIVE},
        "hgb_search_space": {"value": {"grid": HGB_GRID, "max_iter": HGB_MAX_ITER, "l2_regularization": HGB_L2,
                                       "selection": "T3 log-loss"}, "status": "assumption"},
        "random_forest": {"value": "300 trees, sklearn defaults otherwise; trained on all cores, served with n_jobs=1",
                          "status": "assumption"},
        "ties_at_capacity_cut": {"value": "exactly round(0.2 n) flagged; ties broken by raw score then fixed-seed random",
                                 "status": "assumption"},
        "bootstrap": {"value": f"{N_BOOT} Poisson replicates, flags fixed", "status": "assumption"},
        "latency_method": {"value": f"median of {N_LATENCY_CALLS} predict_proba calls on prebuilt one-row DataFrames "
                                    "after 25 warm-up calls; batch = median of 3 runs on all 12,000 rows",
                           "status": "measurement method"},
        "model_size_budget_mb": {"value": MODEL_SIZE_BUDGET_MB, "status": "assumption (SPEC: model < 5 MB)",
                                 "note": "informational, not a task gate"},
        "risk_bands": {"value": "high = top 20 % of T3 scores, medium = next 20 %, cut-offs frozen", "status": "assumption"},
    }
    payload = {
        "title": "S1 EarlyAlert: from synthetic data to a gated model registry",
        "question": ("Can a small CPU-only early-warning model pass quality, calibration, fairness and latency gates on "
                     "an unseen term, and which version should the registry promote (champion / challenger)?"),
        "setup": {
            "scenario_from_config": {"students": students, "advisors": advisors},
            "data": {"generator": rel(GEN_FILE), "stream": DATA_STREAM, "terms": TERMS, "n_per_term": N_PER_TERM,
                     "features": ead.FEATURES, "evaluation_only": ead.EVALUATION_ONLY, "label": ead.LABEL,
                     "status": "synthetic"},
            "split": SPLIT, "advisor_capacity_share": CAPACITY, "gates": GATES,
            "models": {v: {"algorithm": runs_meta[v]["algorithm"], "params": runs_meta[v]["params"]} for v in VERSIONS},
            "prices_used": "none (S1 uses no prices from assumptions.json)",
            "machine": {**machine_info(), "load_average_1_5_15_at_start": load_start,
                        "load_average_1_5_15_at_end": [round(x, 2) for x in os.getloadavg()],
                        "note": "other simulations ran concurrently on the same laptop; timings are indicative"},
            "extra_assumptions": extra_assumptions,
        },
        "results": {
            "data": data_summary,
            "models": {v: {"stage": stage[v], "run_id": run_ids[v], "metrics_test_T4": M[v],
                           "metrics_validation_T3": ev_va[v]["metrics"],
                           "metrics_validation_T3_note": ("T3 was used to tune, choose the mitigation and fit the "
                                                          "isotonic calibration of v3, so its T3 numbers are in-sample "
                                                          "(ECE near 0 by construction)" if v == "v3" else
                                                          "out-of-sample (T3 not used to fit this version)"),
                           "fairness_test_T4": F[v],
                           "fairness_gap_ci95_T4": fairness_ci[v], "calibration_bins_T4": ev_te[v]["calibration_bins"],
                           "capacity_cut_T4": tie_info[v], "operational": ops[v], "gates": gates[v],
                           "passed_all_gates": passed_all[v], "passed_non_fairness_gates": passed_nonfair[v],
                           "failed_gates": runs_meta[v]["failed_gates"], "artifact": art[v]} for v in VERSIONS},
            "v3_raw_score_roc_auc_T4": raw_auc_v3,
            "headline_metric_ci95_T4": {v: {k: perf_ci[v][k]["ci95"] for k in perf_ci[v]} for v in VERSIONS},
            "roc_auc_paired_differences_T4": auc_diff,
            "run_work_time_s": {v: r4(run_work_s[v]) for v in VERSIONS},
            "v3_tuning": {"trials": trials, "best": best_trial, "tuning_time_s": r4(t_tune.s)},
            "v3_mitigation": {"rule": rule, "chosen": chosen, "chosen_label": MITIGATION_LABEL[chosen],
                              "decision_text": decision_text,
                              "best_alternative_by_T3_gap": mit_alt, "candidates": mitigation_report,
                              "selection_time_s": r4(t_mit.s)},
            "registry": {"champion": champion, "challenger": challenger, "ranking_by_test_roc_auc": ranking,
                         **({"champion_train_time_s": ops[champion]["train_time_s"],
                             "champion_train_time_note": "final fit + calibration of the champion, measured on a "
                                                         "MacBook Air M2 laptop (local); excludes hyper-parameter tuning"}
                            if champion else {}),
                         "focus_model_for_card": focus, "registry_file": rel(ART / "registry.json"),
                         "model_card": rel(ART / f"model_card_{focus}.md"), "mlruns": rel(MLRUNS)},
            "risk_bands": risk_bands,
            "permutation_importance": {"model": focus, "scoring": "roc_auc", "n_repeats": 10, "features": imp,
                                       "time_s": r4(t_pi.s)},
            "solved_example": solved_example,
            "artifact_checks": artifact_checks,
            "runtime_s": r4(runtime),
        },
        "chart_data": chart_data,
        "figures": figures,
        "tables": tables,
        "key_findings": key_findings,
        "limitations": limitations,
        "labels": {
            "measured_on_laptop": ("train_time_s, final_fit_time_s, calibration_time_s, tuning_time_s, latency_ms "
                                   "(p50/p95/p99), batch_12k_rows_s, model_size_kb - measured on a MacBook Air M2 laptop "
                                   "(local), with other simulations running at the same time (see setup.machine load "
                                   "averages), so timings are indicative"),
            "computed_on_synthetic_data": ("ROC-AUC, PR-AUC, recall/precision/F1 at top 20 %, Brier, ECE, subgroup "
                                           "recall/FPR gaps and CIs, permutation importance, solved example - computed on "
                                           "synthetic students (no real data)"),
            "modelled": "none - S1 contains no network delays or cloud GPU speeds",
            "prices": "none - S1 uses no prices",
            "assumptions": "generator constants, drift schedule, advisor capacity, gates: setup.extra_assumptions",
        },
    }
    out = save_result(KEY, payload)
    print(f"[done] {out} in {runtime:.1f}s; champion={champion}, challenger={challenger}")
    for s in key_findings:
        print(" -", s)


if __name__ == "__main__":
    main()
