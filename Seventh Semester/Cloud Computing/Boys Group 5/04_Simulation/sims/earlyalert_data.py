"""EarlyAlert synthetic cohort generator (used by S1 and any later EarlyAlert simulation).

All data produced here is SYNTHETIC. No real student, record or institution data is used.

Public API
----------
generate_cohort(term_index, n, stream, drift=None) -> pandas.DataFrame
    One row per student-term. Engagement features are aggregates over teaching weeks 1-6
    (an early-warning model must act early, so nothing after week 6 is used).
    Every term is an independent synthetic cohort: the same `stream` + a different
    `term_index` gives different students (no person appears in two terms), and the same
    arguments always give byte-identical data (randomness comes only from common.rng()).

Columns
-------
term (str "T<k>"), student_key (opaque pseudonymous token, e.g. "psk-3f9a0c1d2e"),
model inputs (FEATURES):
    logins_per_week          mean LMS logins per week, weeks 1-6 (weekly Poisson counts)
    active_minutes_per_week  mean LMS active minutes per week (capped at 1,500: idle time-out)
    submission_rate          share of the 8 assignments due in weeks 1-6 that were submitted
    late_ratio               share of submitted assignments that were late (0 if none submitted)
    quiz_avg                 average quiz score, 0-100
    forum_posts              discussion-forum posts in weeks 1-6 (count)
    attendance_rate          share of the 24 in-person sessions attended in weeks 1-6
    video_minutes_per_week   mean recorded-lecture minutes streamed per week
    prior_cgpa               cumulative GPA before this term, 0-4
    credit_load              credit hours this term, 12-21 (capped at 15 for students on probation)
    program                  CS, AI, SE, DS, BBA, PharmD
evaluation-only attributes (EVALUATION_ONLY; never model inputs):
    gender (F/M), first_gen (0/1), remote_connectivity (0/1 = weak home internet)
label:
    at_risk (0/1) = fails a course, withdraws, or ends the term with GPA < 2.0

Latent model (constants in GEN_PARAMS)
--------------------------------------
* program ~ fixed mix; gender depends on program (e.g. PharmD has more female students).
* first_gen ~ Bernoulli(0.38). First-generation students more often work part-time
  (0.30 vs 0.15) and have slightly lower academic preparation (-0.15 SD): a modest, real
  difference in true risk, as reported in education research.
* remote_connectivity: P = 0.45 for first-gen students, 0.15 otherwise (correlates with first_gen).
* ability a ~ N(0,1) (shifted for first-gen); true engagement e correlates with ability (0.35),
  is slightly higher for female students (+0.12 SD) and lower for students who work (-0.30 SD).
* Observed behaviour is generated from a and e (plus program effects and noise).

MEASUREMENT-BIAS MECHANISM (the fairness problem the S1 audit must catch):
    remote_connectivity changes ONLY what the LMS records, never true engagement or true risk.
    For the same true engagement, a student on weak home internet logs 0.62x the logins,
    0.70x the active minutes, 0.75x the streamed video minutes and 0.85x the forum posts
    (batched sessions, time-outs, downloading instead of streaming). A model that reads low
    telemetry as disengagement will over-flag these students - and, through the correlation,
    first-generation students.

Label (latent logit; Bernoulli draw):
    intercept
    - 1.7 x (prior_cgpa - 2.95)                       strongest single predictor
    - 0.45 x e                                        true engagement (telemetry only proxies it)
    - 0.035 x (quiz mastery - 64)                     quiz mastery = quiz_avg minus any quiz_shift
    - 2.0 x (submission_rate - 0.85)
    + 1.0 x late_ratio
    + 1.3 x sigmoid((0.73 - attendance_rate) / 0.012) threshold: 75 % attendance rule (exam bar)
    + 1.2 x (1 - submission_rate) x max(0, (65 - quiz mastery) / 15)   interaction: cannot compensate
    + 0.6 x sigmoid((2.0 - prior_cgpa) / 0.05)        threshold: academic probation
    + 0.15 x max(0, credit_load - 17) x [prior_cgpa < 2.6]   interaction: overload when weak
    + 0.35 x works_part_time (unobserved) + program difficulty (-0.20 .. +0.20)
    + N(0, 0.9) unobserved factors + 2.2 x life shock (Bernoulli 0.05: illness, family, finance)
    at_risk = Bernoulli(sigmoid(logit)) OR a profile-independent non-academic withdrawal (Bernoulli 0.02).
    The intercept was fixed once so the T1 base rate is about 17 % (spec: 15-20 %).

Drift (dict, all keys optional; later terms use it)
--------------------------------------------------
    video_minutes_scale  x multiplier on recorded video minutes (more recorded content). Measurement
                         shift: true risk is unchanged, so video minutes become a weaker/shifted signal.
    attendance_shift     + change in the per-session attendance probability (behaviour shift; the
                         75 % rule still applies, so true risk responds).
    logins_scale         x multiplier on logins (e.g. a mobile app with auto-login). Measurement shift.
    quiz_shift           + points on every quiz score (harder/easier quizzes). Measurement shift.
    remote_share_shift   + change in P(remote_connectivity) for every student.
    base_rate_shift      + change in the label logit intercept (e.g. stricter grading).
    concept_shift        0..1: the feature-to-risk relation changes. At 1 the quiz and late-work weights
                         double, the attendance-rule and engagement weights halve.

Helpers for model pipelines (module-level so joblib artifacts load from any script that has
sims/ on sys.path): select_model_inputs(df), select_connectivity_robust_inputs(df).
"""
from __future__ import annotations

import hashlib
import pathlib
import sys

import numpy as np
import pandas as pd

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))
from common import rng as _common_rng  # noqa: E402

PROGRAMS = ("CS", "AI", "SE", "DS", "BBA", "PharmD")

NUMERIC_FEATURES = [
    "logins_per_week", "active_minutes_per_week", "submission_rate", "late_ratio", "quiz_avg",
    "forum_posts", "attendance_rate", "video_minutes_per_week", "prior_cgpa", "credit_load",
]
CATEGORICAL_FEATURES = ["program"]
FEATURES = NUMERIC_FEATURES + CATEGORICAL_FEATURES
EVALUATION_ONLY = ["gender", "first_gen", "remote_connectivity"]
LABEL = "at_risk"
ID_COLUMNS = ["term", "student_key"]
COLUMNS = ID_COLUMNS + FEATURES + EVALUATION_ONLY + [LABEL]
# LMS telemetry whose recorded value depends on the student's home internet (see mechanism above)
CONNECTIVITY_SENSITIVE = ["logins_per_week", "active_minutes_per_week", "video_minutes_per_week", "forum_posts"]
ROBUST_FEATURES = [f for f in FEATURES if f not in CONNECTIVITY_SENSITIVE]

DRIFT_KEYS = ("video_minutes_scale", "attendance_shift", "logins_scale", "quiz_shift", "remote_share_shift",
              "base_rate_shift", "concept_shift")

# Every generator constant (status: assumption - scenario design choices, synthetic data)
GEN_PARAMS = {
    "program_share": {"CS": 0.24, "AI": 0.14, "SE": 0.16, "DS": 0.10, "BBA": 0.22, "PharmD": 0.14},
    "p_female_by_program": {"CS": 0.34, "AI": 0.36, "SE": 0.38, "DS": 0.42, "BBA": 0.46, "PharmD": 0.68},
    "lms_intensity_by_program": {"CS": 1.10, "AI": 1.12, "SE": 1.05, "DS": 1.05, "BBA": 0.85, "PharmD": 0.80},
    "difficulty_logit_by_program": {"CS": 0.10, "AI": 0.15, "SE": 0.00, "DS": 0.05, "BBA": -0.20, "PharmD": 0.20},
    "p_first_gen": 0.38,
    "p_remote_if_first_gen": 0.45,
    "p_remote_if_not_first_gen": 0.15,
    "p_works_part_time_if_first_gen": 0.30,
    "p_works_part_time_if_not_first_gen": 0.15,
    "ability_shift_first_gen_sd": -0.15,
    "engagement_ability_corr": 0.35,
    "engagement_shift_female_sd": 0.12,
    "engagement_shift_works_sd": -0.30,
    "connectivity_recording_factor": {"logins": 0.62, "active_minutes": 0.70, "video_minutes": 0.75,
                                      "forum_posts": 0.85},
    "assignments_due_weeks_1_6": 8,
    "sessions_weeks_1_6": 24,
    "attendance_rule": 0.75,
    "label_weights": {
        "prior_cgpa_per_point": -1.7, "true_engagement": -0.45, "quiz_per_point": -0.035,
        "submission_rate": -2.0, "late_ratio": 1.0, "attendance_rule_step": 1.3,
        "submission_x_low_quiz": 1.2, "probation_step": 0.6, "overload_per_credit_if_cgpa_lt_2_6": 0.15,
        "works_part_time": 0.35,
    },
    "label_noise_sd": 0.9,
    "life_shock_p": 0.05,
    "life_shock_logit": 2.2,
    "p_non_academic_withdrawal": 0.02,
    "intercept": -4.3,
}


def _sigmoid(x):
    return 1.0 / (1.0 + np.exp(-x))


def _drift(drift: dict | None) -> dict:
    d = {"video_minutes_scale": 1.0, "attendance_shift": 0.0, "logins_scale": 1.0, "quiz_shift": 0.0,
         "remote_share_shift": 0.0, "base_rate_shift": 0.0, "concept_shift": 0.0}
    if drift:
        unknown = set(drift) - set(DRIFT_KEYS)
        if unknown:
            raise ValueError(f"unknown drift keys: {sorted(unknown)}; allowed: {DRIFT_KEYS}")
        d.update({k: float(v) for k, v in drift.items()})
    return d


def generate_cohort(term_index: int, n: int, stream: str, drift: dict | None = None,
                    return_latent: bool = False):
    """Generate one synthetic term cohort (see module docstring for the full model).

    term_index: 1, 2, 3, ... (used in the random stream name and the 'term' column)
    n: number of students in the cohort
    stream: name of the random stream; the generator is common.rng(f"{stream}|term{term_index}")
    drift: optional dict with keys in DRIFT_KEYS (missing keys = no drift)
    return_latent: if True also return a DataFrame of latent variables (diagnostics only)
    """
    P = GEN_PARAMS
    W = P["label_weights"]
    d = _drift(drift)
    g = _common_rng(f"{stream}|term{int(term_index)}")
    c = float(np.clip(d["concept_shift"], 0.0, 1.0))

    # --- who the students are -------------------------------------------------------------
    prog_idx = g.choice(len(PROGRAMS), size=n, p=[P["program_share"][p] for p in PROGRAMS])
    program = np.array(PROGRAMS, dtype=object)[prog_idx]
    p_female = np.array([P["p_female_by_program"][p] for p in PROGRAMS])[prog_idx]
    lms = np.array([P["lms_intensity_by_program"][p] for p in PROGRAMS])[prog_idx]
    difficulty = np.array([P["difficulty_logit_by_program"][p] for p in PROGRAMS])[prog_idx]

    female = g.random(n) < p_female
    first_gen = g.random(n) < P["p_first_gen"]
    p_remote = np.where(first_gen, P["p_remote_if_first_gen"], P["p_remote_if_not_first_gen"])
    remote = g.random(n) < np.clip(p_remote + d["remote_share_shift"], 0.0, 1.0)
    works = g.random(n) < np.where(first_gen, P["p_works_part_time_if_first_gen"],
                                   P["p_works_part_time_if_not_first_gen"])

    ability = g.normal(size=n) + P["ability_shift_first_gen_sd"] * first_gen
    rho = P["engagement_ability_corr"]
    engagement = (rho * ability + np.sqrt(1 - rho ** 2) * g.normal(size=n)
                  + P["engagement_shift_female_sd"] * female + P["engagement_shift_works_sd"] * works)

    # --- prior record and load ----------------------------------------------------------------
    prior_cgpa = np.clip(2.95 + 0.40 * ability + 0.10 * engagement + g.normal(0, 0.28, n), 0.5, 4.0)
    credit_load = np.clip(np.round(g.normal(16.8, 1.6, n)), 12, 21)
    credit_load = np.where(prior_cgpa < 2.0, np.minimum(credit_load, 15), credit_load)  # probation cap

    # --- LMS telemetry (recorded values; connectivity changes only these) ---------------------
    cf = P["connectivity_recording_factor"]
    habit = g.normal(0, 0.25, n)  # shared "LMS habit" noise for logins and minutes
    lam = (4.8 * lms * np.exp(0.40 * engagement + 0.08 * ability + habit) * d["logins_scale"]
           * np.where(remote, cf["logins"], 1.0))
    weekly = g.gamma(5.0, 1 / 5.0, size=(n, 6))  # week-to-week variation
    logins_per_week = g.poisson(lam[:, None] * weekly).mean(axis=1)

    active_minutes = np.minimum(1500.0, 140 * lms * np.exp(0.45 * engagement + 0.08 * ability + habit
                                                           + g.normal(0, 0.30, n))
                                * np.where(remote, cf["active_minutes"], 1.0))  # LMS idle time-out cap
    video_minutes = (45 * lms * np.exp(0.35 * engagement + g.normal(0, 0.55, n)) * d["video_minutes_scale"]
                     * np.where(remote, cf["video_minutes"], 1.0))
    forum_posts = g.poisson(1.6 * lms * np.exp(0.5 * engagement + 0.15 * ability)
                            * np.where(remote, cf["forum_posts"], 1.0))

    # --- coursework and attendance (not affected by home internet) ----------------------------
    n_assign = P["assignments_due_weeks_1_6"]
    p_sub = _sigmoid(2.0 + 1.1 * engagement + 0.30 * ability - 0.35 * works + g.normal(0, 0.45, n))
    submitted = g.binomial(n_assign, p_sub)
    submission_rate = submitted / n_assign
    p_late = _sigmoid(-1.8 - 0.6 * engagement + 0.45 * works + 0.12 * (credit_load - 16.8) + g.normal(0, 0.4, n))
    late = g.binomial(submitted, p_late)
    late_ratio = np.where(submitted > 0, late / np.maximum(submitted, 1), 0.0)

    quiz_mastery = np.clip(64 + 9.5 * ability + 4.0 * engagement - 12 * difficulty + g.normal(0, 7.5, n), 0, 100)
    quiz_avg = np.clip(quiz_mastery + d["quiz_shift"], 0, 100)

    n_sess = P["sessions_weeks_1_6"]
    p_att = _sigmoid(2.3 + 0.85 * engagement + 0.10 * ability - 0.40 * works + g.normal(0, 0.45, n))
    attendance_rate = g.binomial(n_sess, np.clip(p_att + d["attendance_shift"], 0.0, 1.0)) / n_sess

    # --- label: latent risk -------------------------------------------------------------------
    z = (P["intercept"] + d["base_rate_shift"]
         + W["prior_cgpa_per_point"] * (prior_cgpa - 2.95)
         + W["true_engagement"] * (1 - 0.5 * c) * engagement
         + W["quiz_per_point"] * (1 + c) * (quiz_mastery - 64)
         + W["submission_rate"] * (submission_rate - 0.85)
         + W["late_ratio"] * (1 + c) * late_ratio
         + W["attendance_rule_step"] * (1 - 0.5 * c) * _sigmoid((0.73 - attendance_rate) / 0.012)
         + W["submission_x_low_quiz"] * (1 - submission_rate) * np.maximum(0, (65 - quiz_mastery) / 15)
         + W["probation_step"] * _sigmoid((2.0 - prior_cgpa) / 0.05)
         + W["overload_per_credit_if_cgpa_lt_2_6"] * np.maximum(0, credit_load - 17) * (prior_cgpa < 2.6)
         + W["works_part_time"] * works + difficulty
         + g.normal(0, P["label_noise_sd"], n)
         + P["life_shock_logit"] * (g.random(n) < P["life_shock_p"]))
    academic = g.random(n) < _sigmoid(z)
    non_academic = g.random(n) < P["p_non_academic_withdrawal"]  # relocation, finance, family: profile-independent
    at_risk = (academic | non_academic).astype(int)

    keys = [("psk-" + hashlib.sha256(f"{stream}|{term_index}|{i}".encode()).hexdigest()[:10]) for i in range(n)]
    df = pd.DataFrame({
        "term": f"T{int(term_index)}",
        "student_key": keys,
        "logins_per_week": np.round(logins_per_week, 2),
        "active_minutes_per_week": np.round(active_minutes, 1),
        "submission_rate": np.round(submission_rate, 3),
        "late_ratio": np.round(late_ratio, 3),
        "quiz_avg": np.round(quiz_avg, 1),
        "forum_posts": forum_posts.astype(int),
        "attendance_rate": np.round(attendance_rate, 3),
        "video_minutes_per_week": np.round(video_minutes, 1),
        "prior_cgpa": np.round(prior_cgpa, 2),
        "credit_load": credit_load.astype(int),
        "program": program.astype(str),
        "gender": np.where(female, "F", "M"),
        "first_gen": first_gen.astype(int),
        "remote_connectivity": remote.astype(int),
        "at_risk": at_risk,
    })[COLUMNS]
    if return_latent:
        latent = pd.DataFrame({"ability": ability, "true_engagement": engagement, "works_part_time": works.astype(int),
                               "risk_logit": z, "quiz_mastery": quiz_mastery})
        return df, latent
    return df


# ---- picklable pipeline helpers (keep at module level) -------------------------------------
def select_model_inputs(df: pd.DataFrame) -> pd.DataFrame:
    """Keep only the model inputs; drops ids, label and evaluation-only attributes if present."""
    return df.loc[:, FEATURES]


def select_connectivity_robust_inputs(df: pd.DataFrame) -> pd.DataFrame:
    """Model inputs without the LMS telemetry whose recorded value depends on home internet."""
    return df.loc[:, ROBUST_FEATURES]
