# Model card: EarlyAlert risk model v1 - NOT PROMOTED (registry alias: challenger)

**Registry decision:** No version passed all six quality gates, so the champion alias is empty and a human review is required. This card documents v1, the challenger (failed: Max subgroup recall gap).

*Synthetic-data simulation (CCP "Cloud for AI", S1). Every number below comes from `sims/s1_earlyalert_mlops.py`
run on synthetic students; timings were measured on a MacBook Air M2 laptop (local). Nothing here describes real students.*

## Model details
- Name / version: `earlyalert-risk` / `v1` (run `b614ce9f1b5e9db3`), registry alias: **challenger**
- Algorithm: LogisticRegression (standardised numeric + one-hot program)
- Parameters: `{"C": 1.0, "penalty": "l2 (sklearn default)", "solver": "lbfgs", "max_iter": 2000, "scaling": "StandardScaler", "class_weight": null, "calibration": null}`
- Bias mitigation: No mitigation
- Artifact: `artifacts/earlyalert/v1.joblib` (2 KB, joblib compress=3; sha256 `f178fb0550d3cbbb...`)
- Data version: `data/earlyalert_T1-T4.csv` sha256 `a73034882b30fe46c36edbabb91f914185d234beee37c4563ee920e4dd90721d`
- Code version: `sims/s1_earlyalert_mlops.py` sha256 `38bd0a2562d6c91561fb2a32984ff84c2016d1b2d94ec4bdce87d2f95c21d31c`; generator sha256 `4c910cc81bbfcbef29257a1d6d4fb67f7316315c2473cac4bd5b5531d49f1f96`
- Created: 2026-12-10T16:55:13+0500

## Intended use
- Users: about 150 academic advisors and program coordinators (assumption).
- Weekly batch scoring of about 12,000 students plus on-demand scoring when an advisor opens a profile.
- Output: risk probability, band (low / medium / high) and the top contributing factors. **The model recommends; an
  advisor decides.** Students can contest outreach.
- Out of scope: automatic penalties, admission or scholarship decisions, any decision without a human advisor.

## Inputs
- Weeks 1-6 aggregates: logins_per_week, active_minutes_per_week, submission_rate, late_ratio, quiz_avg, forum_posts, attendance_rate, video_minutes_per_week, prior_cgpa, credit_load; plus program (one-hot).
- Evaluation-only (never inputs): gender, first_gen, remote_connectivity. Verified: predictions are identical when these
  columns are shuffled (max difference 0.0e+00).

## Data and split (temporal, no student in two terms)
- Train T1+T2 (6,000 rows), validation T3 (3,000;
  tuning, mitigation choice, isotonic calibration, band cut-offs), test T4 (3,000; gates).
- At-risk base rate by term: T1 17.4%, T2 16.2%, T3 18.2%, T4 17.0%.
- Drift built in: more recorded-lecture minutes each term (x1.6 by T4) and lower attendance in T3-T4.

## Performance on the test term T4
| Metric | Value |
|---|---|
| ROC-AUC | 0.887 |
| PR-AUC | 0.727 |
| Recall @ top 20 % (600 flagged) | 0.710 |
| Precision @ top 20 % | 0.603 |
| F1 @ top 20 % | 0.652 |
| Brier score | 0.0816 |
| ECE (10 bins) | 0.0211 |
| Single-row latency p50 / p95 (laptop) | 2.12 / 4.10 ms |
| Batch scoring, 12,000 rows (laptop) | 4.4 ms |

## Quality gates (T4)
| Gate | Rule | Value | Result |
|---|---|---|---|
| ROC-AUC | >= 0.8 | 0.8875 | PASS |
| Recall@top20 | >= 0.6 | 0.7098 | PASS |
| ECE (10 bins) | <= 0.05 | 0.0211 | PASS |
| Max subgroup recall gap | <= 0.05 | 0.0832 | FAIL |
| Max subgroup FPR gap | <= 0.05 | 0.0202 | PASS |
| Single-row latency p50 (ms) | <= 50.0 | 2.1241 | PASS |

## Fairness audit (T4, top-20 % threshold)
| Attribute | Group | n | Base rate | Flagged | Recall | FPR |
|---|---|---|---|---|---|---|
| gender | female | 1296 | 0.161 | 0.184 | 0.688 | 0.088 |
| gender | male | 1704 | 0.177 | 0.212 | 0.725 | 0.101 |
| first-gen | first-gen | 1145 | 0.194 | 0.234 | 0.757 | 0.108 |
| first-gen | continuing-gen | 1855 | 0.155 | 0.179 | 0.674 | 0.088 |
| internet (diagnostic) | weak home internet | 816 | 0.184 | 0.218 | 0.740 | 0.101 |
| internet (diagnostic) | good internet | 2184 | 0.165 | 0.193 | 0.697 | 0.094 |

Gaps with 95 % bootstrap CIs (1000 Poisson replicates, flags held fixed):

| Attribute | Recall gap [95 % CI] | FPR gap [95 % CI] |
|---|---|---|
| gender | 0.038 [0.002, 0.122] | 0.013 [0.001, 0.037] |
| first-gen | 0.083 [0.011, 0.164] | 0.020 [0.001, 0.043] |
| internet (diagnostic, not gated) | 0.043 [0.003, 0.121] | 0.007 [0.001, 0.034] |

## Bias mitigation tried for v3 (this card's model uses none) - decided on T3, checked on T4
Mechanism: students on weak home internet log fewer LMS logins, active minutes, video minutes and forum posts for the
same true engagement, and they are more often first-generation students. Candidates:

| Candidate | T3 ROC-AUC | T3 largest gated gap | T4 ROC-AUC | T4 first-gen FPR gap | T4 internet FPR gap | Chosen |
|---|---|---|---|---|---|---|
| No mitigation | 0.873 | 0.126 | 0.880 | 0.025 | 0.017 | no |
| Drop internet-dependent telemetry | 0.874 | 0.118 | 0.882 | 0.017 | 0.003 | yes |
| Reweighing (gender x first-gen x label) | 0.872 | 0.119 | 0.880 | 0.019 | 0.023 | no |

Rule: Decided on validation T3 only (test T4 untouched): a candidate is eligible if its T3 ROC-AUC is at most 0.01 below no-mitigation; among eligible candidates take the one that fails the fewest fairness gates, then has the smallest largest gap; keep it only if that is strictly better than no mitigation.

Decision: Kept 'Drop internet-dependent telemetry'. Decision on T3: largest gated gap 12.6 pp without mitigation vs 11.8 pp with it (paired 95 % CI of the change -3.7 to +3.4 pp, so the improvement is not statistically clear); T3 ROC-AUC change +0.001. Check on T4: weak-internet FPR gap 1.7 -> 0.3 pp, first-gen FPR gap 2.5 -> 1.7 pp, largest gated gap 8.3 -> 6.0 pp, ROC-AUC +0.002.

## Risk bands
High if probability >= 0.287, medium if >= 0.106
(cut-offs from T3, frozen). Share of T4 students: high 20.5%, medium 21.0%, low 58.5%.

## Explanations
Permutation importance on T4 (drop in ROC-AUC when a feature is shuffled), top 5:
- Prior CGPA: 0.0488 (+/- 0.0049)
- Submission rate: 0.0255 (+/- 0.0038)
- Quiz average: 0.0199 (+/- 0.0022)
- Attendance rate: 0.0191 (+/- 0.0031)
- Video minutes / week: 0.0032 (+/- 0.0014)

Per-student factors use ablation to the training median (see the solved example in `results/s1_earlyalert.json`).

## Limitations and risks
- All students are synthetic and the connectivity measurement bias was built into the generator on purpose; the numbers show how the workflow and the audit behave, not how a model would perform on real TUF records.
- Subgroup recall gaps rest on only 208-302 at-risk students per group in one term, so their bootstrap CIs are wide and pass/fail on the 5 pp gate is partly sampling luck; production should pool several terms or gate on the CI.
- Promotion (champion / challenger) and the gates both use T4, so the selected version's T4 scores are slightly optimistic; hyper-parameters and the mitigation choice were fixed on T3 to keep those steps off the test term.
- Latency, batch and training times were measured on a MacBook Air M2 laptop without a network hop while other simulations were running (1-minute load average 5.1 at start and 7.2 near the end, 8 cores), so treat them as indicative; a managed CPU endpoint adds network round-trip time and runs on different CPUs.
- Ablation-to-median explanations are approximate: features are correlated and contributions do not add up to the gap between the student and the median student.

## Human oversight and monitoring
- Advisors see factors, not just a score; outreach is supportive, never punitive; students can contest it.
- AI that evaluates learning outcomes is classed high-risk under EU AI Act Annex III 3(b) (project research note,
  SPEC section 6); we follow that standard voluntarily: human decision, logging, documentation (this card).
- Re-check the fairness gaps every term (pooled across terms), watch for feature drift (video minutes, attendance) and recalibrate
  on the latest term when ECE exceeds 0.05.
