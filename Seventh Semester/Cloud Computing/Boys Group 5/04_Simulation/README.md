# Cloud for AI — CCP Simulations (Task 8: Prototype, Simulation or Demonstration)

Group: Abdullah Azhar (2023-BS-AI-150) · Hassan (2023-BS-AI-176) · Rihab (2023-BS-AI-177) · Ahtisham (2023-BS-AI-166) · Abdullah Mehfoz (2023-BS-AI-170)
Course: Cloud Computing, BS Artificial Intelligence (7th semester), The University of Faisalabad — submitted to Ms. Maryam Tanveer.

Nine small, reproducible simulations provide every number used in the report, presentation and documentary.
**No cloud resources were deployed and no real student data was used.** Data is synthetic; compute timings were
measured on a MacBook Air (Apple M2) laptop; network delays and cloud GPU speeds are modelled; prices are official
list prices checked on 10 December 2026 or are labelled *illustrative* in `config/assumptions.json`.

| ID | Script | Question it answers |
|----|--------|---------------------|
| S1 | `sims/s1_earlyalert_mlops.py` | Train/track/register three EarlyAlert versions; do they pass the quality and fairness gates? |
| S2 | `sims/s2_serving_loadtest.py` (+ `sims/serving/app.py`) | A real FastAPI model API: auth, validation, champion/challenger split, rollback; latency under load |
| S3 | `sims/s3_edge_vs_cloud.py` | LibraryVision: INT8 vs FP32 timing; edge vs cloud end-to-end latency and bandwidth |
| S4 | `sims/s4_chatbot_cost.py` | TUF Assist serving: always-on vs autoscaling vs scale-to-zero vs managed API; monthly cost worksheet and optimisation waterfall |
| S5 | `sims/s5_training_hardware.py` | CPU vs GPU vs TPU training time/cost, Spot with checkpoints, LLM GPU-memory sizing |
| S6 | `sims/s6_drift_retraining.py` | Data/concept drift (PSI, KS) over future terms and three retraining policies |
| S7 | `sims/s7_canary_rollout.py` | Canary with automatic rollback vs blue-green vs big-bang (blast radius) |
| S8 | `sims/s8_semantic_cache.py` | Edge semantic answer cache (real TF-IDF similarity): hit rate vs wrong-answer risk |
| S9 | `sims/s9_outage_availability.py` | Campus WAN outages: availability of each service, cloud-only vs hybrid; sync backlog |

## Run

```bash
cd 04_Simulation
python3 run_all.py            # all nine, in dependency order (S1 S8 S3 S5 S7 S2 S6 S4 S9)
python3 run_all.py s4 s9      # selected simulations only
```

Requirements: Python 3.11 and the packages in `requirements.txt` (no GPU needed). Close other heavy apps before running:
S2, S3 and S5 time real computations on your machine, so their timing numbers vary slightly between runs; everything
else is deterministic (fixed seed `20261210`, one named random stream per purpose — see `sims/common.py`).

## Outputs

- `results/results.json` — every result, merged (each simulation also writes `results/<key>.json`)
- `results/figures/` — charts (PNG for the report, SVG for the video); `results/tables/` — CSV tables
- `results/run_log.json` — what ran, how long, success
- `artifacts/` — EarlyAlert models, registry (`registry.json`), model card, experiment runs (`mlruns.json`), API logs,
  and LibraryVision ONNX models (the large ONNX files are not included in the ZIP; `s3_edge_vs_cloud.py` recreates them)
- `data/` — the synthetic datasets (EarlyAlert cohort, FAQ intents)

## Honesty labels used everywhere

*measured on a laptop* · *modelled (assumption)* · *list price checked 10 Dec 2026* · *illustrative* · *scenario assumption*
