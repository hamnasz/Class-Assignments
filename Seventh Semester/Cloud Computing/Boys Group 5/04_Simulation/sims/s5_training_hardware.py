#!/usr/bin/env python3
"""S5 - Training hardware: CPU vs GPU vs TPU, Spot capacity, and worked sizing problems.

Engineering question
    Which compute should the university rent to (re)train its models, is Spot capacity worth the
    interruption risk, and how much GPU memory does the TUF Assist 8B LLM need?

Parts
    1. LibraryVision fine-tuning job: hours and cost per run for every hardware option in
       assumptions.json, on-demand vs Spot (event-driven Monte Carlo, 2,000 runs per option),
       Pareto set and the cheapest option (our recommendation rule). Spot price basis (task brief):
       on-demand x (1 - spot_discount); the per-hardware Spot snapshots (prices.spot_hour) are
       reported as an alternative on the same simulated hours.
    2. Laptop anchor: measured PyTorch CPU training throughput (MobileNetV3-Small, random data).
    3. EarlyAlert retraining: CPU job vs GPU instance when provisioning dominates (champion training
       time from results/s1_earlyalert.json when present, else our own HistGradientBoosting fit).
    4. Worked sizing problem: TUF Assist 8B LLM memory (weights + KV cache + overhead) vs GPU memory.

Honesty: all data synthetic. Laptop timings are measured on a MacBook Air M2 (local). Cloud
throughputs, startup times, Spot behaviour and prices are read from config/assumptions.json at run
time with their status labels (prices may be replaced later, so none are hard-coded here).

Run:  cd 04_Simulation && python3 sims/s5_training_hardware.py
"""
from __future__ import annotations

import pathlib
import sys

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))
from common import (CONFIG, PALETTE, RESULTS, TABLES, Timer, file_sha256, load_assumptions,  # noqa: E402
                    machine_info, rng, save_result, savefig, style)

import json  # noqa: E402
import math  # noqa: E402
import os  # noqa: E402
import time  # noqa: E402

import numpy as np  # noqa: E402
import pandas as pd  # noqa: E402

T_SCRIPT = time.perf_counter()
KEY = "s5_training_hardware"
A = load_assumptions()
A_SHA = file_sha256(CONFIG / "assumptions.json")   # provenance: which assumptions file this run used
TR = A["training"]
PR = A["prices"]

LAPTOP = "measured on a MacBook Air M2 laptop (local)"
MODELLED = "modelled (assumption)"

# ----------------------------------------------------------------------------------------------
# Constants that are NOT in assumptions.json. Task-brief constants are listed in setup; anything
# we chose ourselves is also listed in setup.extra_assumptions (EXTRA below).
# ----------------------------------------------------------------------------------------------
N_RUNS = 2000                    # Monte Carlo runs per hardware option (task brief)
HW_LABEL = {"cpu_16vcpu": "CPU 16 vCPU", "t4": "T4", "l4": "L4", "a100_40gb": "A100 40GB",
            "h100_80gb": "H100 80GB", "tpu_v5e_4chips": "TPU v5e x4"}
SENS_RATES = [0.05, 0.15, 0.3, 0.5, 1.0, 2.0, 3.0, 4.0, 5.0, 6.0]   # preemptions/hour sweep
TORCH_THREADS = 4                # task brief
TORCH_BATCH = 32                 # task brief
TORCH_WARMUP, TORCH_STEPS = 3, 20
TORCH_BUDGET_S = 90.0            # wall-clock guard so the script stays < 3 min on a shared laptop
N_CLASSES = 10                   # extra assumption: LibraryVision categories (only the last layer)
HGB_THREADS = 4                  # extra assumption: pin OpenMP to the M2's 4 performance cores
HGB_ROWS_SMALL = 6000            # task brief (fallback measurement)
HGB_ROWS_TERM = 12000 * 16       # scale check: 12,000 students x 16 weekly snapshots (SPEC)
HGB_PARAMS = dict(max_iter=200, learning_rate=0.05, max_leaf_nodes=31, early_stopping=False)
S1_CHAMPION_TIME_PATH = ("results", "registry", "champion_train_time_s")   # wired from sims/s1_earlyalert_mlops.py

# LLM worked sizing problem (task brief): Llama-3-8B-like configuration
LLM = {"params": 8.0e9, "layers": 32, "kv_heads": 8, "head_dim": 128, "streams": 16,
       "tokens_per_stream": 2000, "runtime_overhead": 0.10, "kv_bytes_per_value": 2}
PRECISIONS = [("FP16", 2.0), ("INT8", 1.0), ("INT4", 0.5)]          # bytes per weight
GPUS = [("l4", "L4 24 GB", 24.0), ("a100_40gb", "A100 40 GB", 40.0), ("h100_80gb", "H100 80 GB", 80.0)]
GPUS_BY_KEY = {k: {"label": lab, "capacity_gb": cap} for k, lab, cap in GPUS}
LLM_DESIGN = ("INT4", "l4")      # frozen architecture decision (SPEC section 3): 4-bit AWQ on 1x L4.
#                                  This script checks that design; it does not optimise it.
GB = 1e9                         # decimal gigabytes throughout the LLM sizing

EXTRA = [
    {"name": "spot_price_basis", "status": "task brief",
     "value": "Spot price = on-demand x (1 - prices.spot_discount) for every option",
     "note": "prices.spot_hour (per-hardware snapshots, mixed sources) is reported as an alternative on the same "
             "simulated hours and does not drive the recommendation."},
    {"name": "spot_preemption_process", "status": "assumption (S5 model)",
     "value": "Poisson in wall-clock time while the VM runs (startup, compute and restart phases)",
     "note": "A preemption inside startup or restart restarts that phase; inside compute it loses "
             "the work since the last checkpoint and then pays restart_overhead_min."},
    {"name": "checkpoint_mechanics", "status": "assumption (S5 model)",
     "value": "checkpoint every checkpoint_interval_min of compute progress; save time ~0",
     "note": "A ~20 MB CNN checkpoint saves in seconds."},
    {"name": "spot_billing_and_capacity", "status": "assumption (S5 model)",
     "value": "all wall-clock hours billed at the Spot price; capacity available again within "
              "restart_overhead_min (no stockouts)"},
    {"name": "recommendation_rule", "status": "assumption (S5 decision rule)",
     "value": "lowest mean cost per run among all 12 options; ties -> lower p90 cost -> fewer hours",
     "note": "No deadline is imposed; time differences are reported alongside."},
    {"name": "torch_anchor_num_classes", "value": N_CLASSES, "status": "illustrative",
     "note": "Number of LibraryVision categories; only changes the final layer."},
    {"name": "hgb_openmp_threads", "value": HGB_THREADS, "status": "assumption (measurement setting)",
     "note": "On this M2 all 8 cores (incl. efficiency cores) fit HGB slower than 4 threads."},
    {"name": "earlyalert_synthetic_data", "status": "assumption (synthetic)",
     "value": "11 engagement/academic features + latent engagement factor; used only to time the fit"},
    {"name": "earlyalert_cloud_fit_time", "status": "assumption",
     "value": "a cloud CPU VM fits the model about as fast as the laptop",
     "note": "GPU rows also show the best case fit = 0 s, which needs no speed-up assumption."},
    {"name": "n2_standard_2_startup_min", "value": TR["startup_overhead_min"]["value"]["cpu_16vcpu"],
     "status": "assumption", "note": "Startup of the small CPU VM taken equal to cpu_16vcpu startup."},
    {"name": "llm_kv_cache_precision", "value": "FP16 (2 bytes) for all weight precisions",
     "status": "assumption", "note": "Serving engines keep the KV cache in 16-bit unless FP8 KV is "
                                     "enabled; FP8 shown as a variant."},
    {"name": "llm_query_heads", "value": 32, "status": "assumption (Llama-3-8B-like)",
     "note": "Only used for the 'without GQA' comparison."},
    {"name": "llm_vocab_hidden_for_awq_refinement", "value": {"vocab": 128256, "hidden": 4096, "awq_group": 128},
     "status": "assumption (Llama-3-8B-like)",
     "note": "Only used for the realistic 4-bit footprint note (embedding + LM head kept FP16)."},
    {"name": "fit_label_thresholds", "value": "fits if <= 100 % of nominal memory; 'tight' if > 90 %",
     "status": "assumption (labelling only)"},
]


def hw_label(hw: str) -> str:
    return HW_LABEL.get(hw, hw)


# ---------------------------------------------------------------- price status helpers (from the file)
def _status_word(s: str) -> str:
    return "list price, checked 10 Dec 2026" if s == "verified" else s


def spot_status(hw: str) -> str:
    od, dc = PR["gpu_hour"][hw]["status"], PR["spot_discount"]["status"]
    overall = "verified" if od == dc == "verified" else ("illustrative" if "illustrative" in (od, dc) else "assumption")
    return f"{overall} (derived: on-demand {od} x (1 - spot_discount {dc}))"


def on_demand_price_note() -> str:
    gh = PR["gpu_hour"]
    stats = {v["status"] for v in gh.values()}
    if len(stats) == 1:
        return f"on-demand prices {_status_word(stats.pop())}"
    ver = [k for k, v in gh.items() if v["status"] == "verified"]
    oth = [f"{hw_label(k)} {v['status']}" for k, v in gh.items() if v["status"] != "verified"]
    if ver:
        return "on-demand list prices checked 10 Dec 2026" + (f" (except {', '.join(oth)})" if oth else "")
    return "on-demand prices: " + ", ".join(oth)


def snapshot_providers() -> list[str]:
    provs = set()
    for v in PR.get("spot_hour", {}).values():
        note = (v.get("note") or "") + " " + (v.get("source") or "")
        for p in ("AWS", "GCP", "Azure"):
            if p in note:
                provs.add(p)
    return sorted(provs)


# ==============================================================================================
# Part 1 - LibraryVision fine-tuning: on-demand vs Spot Monte Carlo
# ==============================================================================================
def simulate_spot(work_h, startup_h, ckpt_h, restart_h, rate_h, n_runs, gen):
    """Event-driven Monte Carlo of a checkpointed training job on Spot capacity.

    Preemptions arrive as a Poisson process (rate_h per wall-clock hour) whenever the VM runs.
    Startup and restart phases are atomic (a preemption inside them restarts the phase).
    During compute, a preemption loses the progress since the last checkpoint (checkpoints every
    ckpt_h hours of progress; ckpt_h=None means no checkpoints), then a restart phase follows.
    Returns per-run wall-clock hours, interruptions and the extra-time breakdown (hours).
    """
    hours = np.empty(n_runs)
    n_int = np.zeros(n_runs, dtype=int)
    lost_compute = np.zeros(n_runs)     # work that had to be redone
    lost_phase = np.zeros(n_runs)       # time burnt in interrupted startup/restart phases
    restart_time = np.zeros(n_runs)     # completed restart phases
    scale = 1.0 / rate_h if rate_h > 0 else None

    def gap():
        return gen.exponential(scale) if scale is not None else math.inf

    for r in range(n_runs):
        t = lc = lp = rt = 0.0
        k = 0
        while True:                                    # 1) initial startup (atomic)
            g = gap()
            if g >= startup_h:
                t += startup_h
                break
            t += g; k += 1; lp += g
        done = 0.0                                     # checkpointed progress (hours of compute)
        while True:                                    # 2) compute from the last checkpoint
            g = gap()
            remaining = work_h - done
            if g >= remaining:
                t += remaining
                break
            t += g; k += 1
            reached = done + g
            saved = math.floor(reached / ckpt_h + 1e-9) * ckpt_h if ckpt_h else 0.0
            saved = min(saved, reached)
            lc += reached - saved
            done = saved
            while True:                                # 3) restart: re-provision + reload (atomic)
                g = gap()
                if g >= restart_h:
                    t += restart_h; rt += restart_h
                    break
                t += g; k += 1; lp += g
        hours[r], n_int[r], lost_compute[r], lost_phase[r], restart_time[r] = t, k, lc, lp, rt
    return {"hours": hours, "interruptions": n_int, "lost_compute_h": lost_compute,
            "lost_phase_h": lost_phase, "restart_h": restart_time}


def pct(a, q):
    return float(np.percentile(a, q))


def pareto_mask(h, c):
    """True where no other option is at least as fast AND as cheap (and strictly better in one)."""
    h, c = np.asarray(h), np.asarray(c)
    mask = np.ones(len(h), dtype=bool)
    for i in range(len(h)):
        better = (h <= h[i]) & (c <= c[i]) & ((h < h[i]) | (c < c[i]))
        better[i] = False
        mask[i] = not better.any()
    return mask


def part1_libraryvision():
    images = TR["libraryvision_images"]["value"]
    epochs = TR["libraryvision_epochs"]["value"]
    passes = images * epochs
    rate = TR["spot_preemptions_per_hour"]["value"]
    ckpt_h = TR["checkpoint_interval_min"]["value"] / 60
    restart_h = TR["restart_overhead_min"]["value"] / 60
    disc = PR["spot_discount"]["value"]
    hws = list(TR["throughput_img_per_s"]["value"].keys())

    options, points, samples = {}, [], {}
    for hw in hws:
        thr = TR["throughput_img_per_s"]["value"][hw]
        work_h = passes / thr / 3600
        startup_h = TR["startup_overhead_min"]["value"][hw] / 60
        od_price = PR["gpu_hour"][hw]["value"]
        spot_price = od_price * (1 - disc)
        od_hours = work_h + startup_h
        od_cost = od_hours * od_price
        gen = rng(f"s5_spot_{hw}")                     # one generator per option, created once
        sim = simulate_spot(work_h, startup_h, ckpt_h, restart_h, rate, N_RUNS, gen)
        h = sim["hours"]
        c = h * spot_price
        extra_min = (h - od_hours) * 60
        assert np.allclose(h - od_hours, sim["lost_compute_h"] + sim["lost_phase_h"] + sim["restart_h"])
        samples[hw] = {"hours": h, "cost": c, "interruptions": sim["interruptions"]}
        spot = {
            "price_usd_per_h": spot_price, "price_status": spot_status(hw),
            "mean_hours": float(h.mean()), "p50_hours": pct(h, 50), "p90_hours": pct(h, 90),
            "p99_hours": pct(h, 99), "max_hours": float(h.max()),
            "mean_cost_usd": float(c.mean()), "p50_cost_usd": pct(c, 50), "p90_cost_usd": pct(c, 90),
            "p99_cost_usd": pct(c, 99), "max_cost_usd": float(c.max()),
            "mean_interruptions": float(sim["interruptions"].mean()),
            "p_any_interruption": float((sim["interruptions"] > 0).mean()),
            "mean_extra_min": float(extra_min.mean()),
            "mean_lost_compute_min": float(sim["lost_compute_h"].mean() * 60),
            "mean_restart_and_lost_phase_min": float((sim["restart_h"] + sim["lost_phase_h"]).mean() * 60),
            "check_interruptions_vs_rate_x_hours": float(rate * h.mean()),
        }
        snap = PR.get("spot_hour", {}).get(hw)            # per-hardware Spot snapshot, if the file has one
        if snap is not None:
            cs = h * snap["value"]
            spot["snapshot_price"] = {
                "price_usd_per_h": snap["value"], "status": snap.get("status"), "note": snap.get("note"),
                "implied_discount": 1 - snap["value"] / od_price,
                "mean_cost_usd": float(cs.mean()), "p90_cost_usd": pct(cs, 90), "max_cost_usd": float(cs.max())}
        options[hw] = {
            "label": hw_label(hw), "throughput_img_s": thr, "compute_h": work_h,
            "startup_min": TR["startup_overhead_min"]["value"][hw],
            "price_status": PR["gpu_hour"][hw]["status"], "price_unit": PR["gpu_hour"][hw]["unit"],
            "price_source": PR["gpu_hour"][hw].get("source"),
            "on_demand": {"price_usd_per_h": od_price, "hours": od_hours, "cost_usd": od_cost},
            "spot": spot,
            "images_per_usd_on_demand": passes / od_cost,
            "images_per_usd_spot_mean": passes / spot["mean_cost_usd"],
        }
        points.append({"hardware": hw, "label": hw_label(hw), "pricing": "on-demand",
                       "mean_hours": od_hours, "p90_hours": od_hours, "mean_cost": od_cost,
                       "p90_cost": od_cost, "price_usd_per_h": od_price})
        points.append({"hardware": hw, "label": hw_label(hw), "pricing": "spot",
                       "mean_hours": spot["mean_hours"], "p90_hours": spot["p90_hours"],
                       "mean_cost": spot["mean_cost_usd"], "p90_cost": spot["p90_cost_usd"],
                       "price_usd_per_h": spot_price})

    # sanity (Wald): E[interruptions] = rate x E[hours]; the CPU option should see ~1.3-1.4 interruptions
    for hw in hws:
        s = options[hw]["spot"]
        assert abs(s["mean_interruptions"] - s["check_interruptions_vs_rate_x_hours"]) < \
            0.15 * max(s["check_interruptions_vs_rate_x_hours"], 0.05) + 0.02, hw

    mask = pareto_mask([p["mean_hours"] for p in points], [p["mean_cost"] for p in points])
    for p, m in zip(points, mask):
        p["pareto"] = bool(m)
    rec = sorted(points, key=lambda p: (round(p["mean_cost"], 9), p["p90_cost"], p["mean_hours"]))[0]
    for p in points:
        p["recommended"] = p is rec
    p90_mask = pareto_mask([p["p90_hours"] for p in points], [p["p90_cost"] for p in points])
    fastest = min(points, key=lambda p: p["mean_hours"])
    rec_hw = rec["hardware"]
    od_same = options[rec_hw]["on_demand"]
    pricing_word = {"spot": "Spot", "on-demand": "on-demand"}
    rec_label = f"{rec['label']} {pricing_word[rec['pricing']]}"
    recommended = {
        "hardware": rec_hw, "pricing": rec["pricing"], "label": rec_label,
        "rule": "lowest mean cost per run (all 12 options)",
        "mean_cost_usd": rec["mean_cost"], "p90_cost_usd": rec["p90_cost"],
        "mean_hours": rec["mean_hours"], "p90_hours": rec["p90_hours"],
        "is_pareto_mean": rec["pareto"], "is_pareto_p90": bool(p90_mask[points.index(rec)]),
        "saving_vs_same_hw_on_demand_pct": 100 * (1 - rec["mean_cost"] / od_same["cost_usd"]),
        "fastest_option": {"label": f"{fastest['label']} {pricing_word[fastest['pricing']]}",
                           "mean_hours": fastest["mean_hours"], "mean_cost_usd": fastest["mean_cost"]},
        "fastest_cost_multiple": fastest["mean_cost"] / rec["mean_cost"],
        "minutes_slower_than_fastest": (rec["mean_hours"] - fastest["mean_hours"]) * 60,
    }
    pareto_set = [f"{p['label']} {pricing_word[p['pricing']]}"
                  for p in sorted([p for p in points if p["pareto"]], key=lambda p: p["mean_hours"])]

    # ---- alternative price basis: per-hardware Spot snapshots (prices.spot_hour), same simulated hours ----
    alt = None
    if all("snapshot_price" in options[hw]["spot"] for hw in hws):
        alt_pts = []
        for hw in hws:
            o = options[hw]
            alt_pts.append({"option": f"{o['label']} on-demand", "hardware": hw, "pricing": "on-demand",
                            "mean_hours": o["on_demand"]["hours"], "mean_cost": o["on_demand"]["cost_usd"]})
            alt_pts.append({"option": f"{o['label']} Spot", "hardware": hw, "pricing": "spot",
                            "mean_hours": o["spot"]["mean_hours"],
                            "mean_cost": o["spot"]["snapshot_price"]["mean_cost_usd"]})
        amask = pareto_mask([p["mean_hours"] for p in alt_pts], [p["mean_cost"] for p in alt_pts])
        ranked = sorted(alt_pts, key=lambda p: p["mean_cost"])
        rec_alt = next(p for p in alt_pts if p["hardware"] == rec_hw and p["pricing"] == rec["pricing"])
        win = ranked[0]
        alt = {"basis": "prices.spot_hour per-hardware Spot snapshots (mixed sources and statuses; see setup.prices)",
               "providers_in_snapshot_notes": snapshot_providers(),
               "cheapest": win["option"], "cheapest_hardware": win["hardware"],
               "cheapest_mean_cost_usd": win["mean_cost"], "cheapest_mean_hours": win["mean_hours"],
               "cheapest_snapshot_note": (options[win["hardware"]]["spot"]["snapshot_price"]["note"]
                                          if win["pricing"] == "spot" else None),
               "cheapest_snapshot_status": (options[win["hardware"]]["spot"]["snapshot_price"]["status"]
                                            if win["pricing"] == "spot" else None),
               "recommended_mean_cost_usd_on_this_basis": rec_alt["mean_cost"],
               "ranking": [{"option": p["option"], "mean_cost_usd": p["mean_cost"], "mean_hours": p["mean_hours"]}
                           for p in ranked],
               "pareto_set": [p["option"] for p in sorted([q for q, m in zip(alt_pts, amask) if m],
                                                          key=lambda q: q["mean_hours"])],
               "recommended_is_pareto_on_this_basis": bool(amask[alt_pts.index(rec_alt)]),
               "same_winner_as_primary": win["hardware"] == rec_hw and win["pricing"] == rec["pricing"]}

    # ---- sensitivity: Spot preemption rate x checkpointing, for the recommended hardware ----
    thr = TR["throughput_img_per_s"]["value"][rec_hw]
    work_h = passes / thr / 3600
    startup_h = TR["startup_overhead_min"]["value"][rec_hw] / 60
    spot_price = PR["gpu_hour"][rec_hw]["value"] * (1 - disc)
    sens = {"hardware": rec_hw, "rates_per_h": SENS_RATES, "on_demand_cost_usd": od_same["cost_usd"],
            "runs_per_point": N_RUNS, "price_basis": "on-demand x (1 - spot_discount)", "series": {}}
    for ck_name, ck in ((f"checkpoint_{TR['checkpoint_interval_min']['value']:g}min", ckpt_h),
                        ("no_checkpoint", None)):
        means, p90s, skipped = [], [], []
        for lam in SENS_RATES:
            if ck is None and lam * work_h > 5:        # restart-from-scratch would almost never finish
                means.append(None); p90s.append(None); skipped.append(lam)
                continue
            gen = rng(f"s5_spot_sens_{rec_hw}_{ck_name}_{lam}")
            hh = simulate_spot(work_h, startup_h, ck, restart_h, lam, N_RUNS, gen)["hours"]
            means.append(float((hh * spot_price).mean()))
            p90s.append(float(np.percentile(hh * spot_price, 90)))
        be = None          # break-even preemption rate where the mean Spot cost reaches the on-demand cost
        for i in range(1, len(SENS_RATES)):
            a, b = means[i - 1], means[i]
            if a is not None and b is not None and a < od_same["cost_usd"] <= b:
                be = SENS_RATES[i - 1] + (od_same["cost_usd"] - a) / (b - a) * (SENS_RATES[i] - SENS_RATES[i - 1])
                break
        sens["series"][ck_name] = {"mean_cost_usd": means, "p90_cost_usd": p90s, "skipped_rates": skipped,
                                   "break_even_rate_per_h": be,
                                   "break_even_note": None if be is not None else
                                   f"Spot stays cheaper than on-demand up to {SENS_RATES[-1]}/h (grid max)"}
    return {"job": {"images": images, "epochs": epochs, "image_passes": passes},
            "spot_model": {"preemptions_per_hour": rate, "checkpoint_interval_min": ckpt_h * 60,
                           "restart_overhead_min": restart_h * 60, "spot_discount": disc,
                           "runs_per_option": N_RUNS},
            "spot_price_basis": {"primary": "uniform: on-demand x (1 - prices.spot_discount) (task brief)",
                                 "alternative": "per-hardware prices.spot_hour snapshots (reported only)"},
            "options": options, "points": points, "pareto_set": pareto_set,
            "recommended": recommended, "alternative_spot_price_basis": alt, "sensitivity": sens}, samples


# ==============================================================================================
# Part 3 - EarlyAlert: measured HGB fit time and CPU-vs-GPU cost per training run
# ==============================================================================================
def synth_earlyalert(n, gen):
    """Synthetic weekly engagement features (only used to time the fit; no tuning to a result)."""
    z = gen.standard_normal(n)                                         # latent engagement
    cgpa = np.clip(2.9 + 0.45 * gen.standard_normal(n) + 0.15 * z, 1.0, 4.0)
    credit = gen.choice([12, 15, 18, 21], size=n, p=[0.15, 0.55, 0.25, 0.05])
    logins = gen.poisson(np.exp(1.7 + 0.35 * z))
    active_min = np.exp(4.9 + 0.45 * z + 0.4 * gen.standard_normal(n))
    submissions = gen.binomial(4, 1 / (1 + np.exp(-(1.4 + 0.9 * z))))
    late_ratio = np.clip(gen.beta(1.3, 6.0, n) * np.exp(-0.35 * z), 0, 1)
    quiz = np.clip(66 + 8 * z + 12 * (cgpa - 2.9) + 10 * gen.standard_normal(n), 0, 100)
    forum = gen.poisson(np.exp(0.1 + 0.4 * z))
    attendance = np.clip(gen.beta(9, 2, n) + 0.04 * z, 0, 1)
    video = np.exp(3.8 + 0.5 * z + 0.6 * gen.standard_normal(n))
    week = gen.integers(1, 17, n)
    X = np.column_stack([logins, active_min, submissions, late_ratio, quiz, forum, attendance, video,
                         cgpa, credit, week]).astype(float)
    logit = (-2.3 - 0.8 * z - 1.5 * (cgpa - 2.9) + 1.5 * (late_ratio - 0.17) - 0.03 * (quiz - 66)
             + 0.08 * (credit - 15) - 1.2 * (attendance - 0.82))
    y = (gen.random(n) < 1 / (1 + np.exp(-logit))).astype(int)
    return X, y


def time_hgb_fit(n_rows, repeats, stream):
    from sklearn.ensemble import HistGradientBoostingClassifier
    from threadpoolctl import threadpool_limits
    gen = rng(stream)
    X, y = synth_earlyalert(n_rows, gen)
    seed = int(gen.integers(0, 2**31 - 1))
    times = []
    with threadpool_limits(limits=HGB_THREADS, user_api="openmp"):
        HistGradientBoostingClassifier(**HGB_PARAMS, random_state=seed).fit(X[:2000], y[:2000])  # warm-up
        for _ in range(repeats):
            with Timer() as t:
                HistGradientBoostingClassifier(**HGB_PARAMS, random_state=seed).fit(X, y)
            times.append(t.s)
    return {"rows": n_rows, "features": X.shape[1], "positive_rate": float(y.mean()),
            "fit_times_s": [round(v, 4) for v in times], "median_fit_s": float(np.median(times)),
            "threads": HGB_THREADS, "params": HGB_PARAMS, "label": LAPTOP}


def read_s1_fit_time():
    """Champion training time from S1 (exact key path); otherwise None + the reason."""
    p = RESULTS / "s1_earlyalert.json"
    if not p.exists():
        return None, "results/s1_earlyalert.json not present at run time; used our own measurement"
    try:
        s1 = json.loads(p.read_text())
    except Exception as e:  # pragma: no cover
        return None, f"results/s1_earlyalert.json unreadable ({e}); used our own measurement"
    node = s1
    for k in S1_CHAMPION_TIME_PATH:
        node = node.get(k) if isinstance(node, dict) else None
    reg = (s1.get("results") or {}).get("registry") or {}
    if isinstance(node, (int, float)) and not isinstance(node, bool) and node > 0:
        return {"seconds": float(node), "path": ".".join(S1_CHAMPION_TIME_PATH), "champion": reg.get("champion"),
                "note": reg.get("champion_train_time_note"),
                "s1_generated": (s1.get("_meta") or {}).get("generated")}, None
    if reg and reg.get("champion") is None:
        return None, "S1 promoted no champion (no version passed all gates); used our own measurement"
    return None, (f"results/s1_earlyalert.json has no {'.'.join(S1_CHAMPION_TIME_PATH)}; "
                  "used our own measurement")


def read_s1_context():
    """Per-version training times from S1 (context only; the champion time is read separately)."""
    p = RESULTS / "s1_earlyalert.json"
    if not p.exists():
        return None
    try:
        s1 = json.loads(p.read_text())
        models = s1["results"]["models"]
        versions = {v: {"stage": m.get("stage"), "train_time_s": (m.get("operational") or {}).get("train_time_s")}
                    for v, m in models.items()}
    except Exception:  # pragma: no cover - S1 schema changed; context is optional
        return None
    times = [v["train_time_s"] for v in versions.values() if isinstance(v["train_time_s"], (int, float))]
    return {"s1_generated": (s1.get("_meta") or {}).get("generated"),
            "champion": ((s1.get("results") or {}).get("registry") or {}).get("champion"),
            "versions": versions, "min_train_time_s": min(times) if times else None,
            "max_train_time_s": max(times) if times else None,
            "label": "from S1, measured on a MacBook Air M2 laptop (local); context only"}


def part3_earlyalert():
    small = time_hgb_fit(HGB_ROWS_SMALL, 5, "s5_earlyalert_6k")
    term = time_hgb_fit(HGB_ROWS_TERM, 3, "s5_earlyalert_term")
    s1, s1_reason = read_s1_fit_time()
    s1_ctx = read_s1_context()
    if s1 is not None:
        fit_s = s1["seconds"]
        source = (f"S1 champion ({s1['champion']}) final fit + calibration on the laptop CPU "
                  f"(results/s1_earlyalert.json: {s1['path']})")
        source_label = "from S1, measured on a MacBook Air M2 laptop (local)"
        finding_subject = f"the S1 champion ({s1['champion']}) trains (fit + calibration) in"
    else:
        fit_s = small["median_fit_s"]
        source = f"own HistGradientBoosting fit, {HGB_ROWS_SMALL:,} synthetic rows, {HGB_THREADS} threads (median of 5)"
        source_label = LAPTOP
        finding_subject = f"a HistGradientBoosting fit on {HGB_ROWS_SMALL:,} synthetic rows takes"

    st = TR["startup_overhead_min"]["value"]
    rows_def = [
        ("cpu_n2_standard_2", "CPU job, 2 vCPU (n2-standard-2 class)", "cpu", PR["cpu_serving_hour"], st["cpu_16vcpu"]),
        ("cpu_16vcpu", "CPU job, 16 vCPU (n2-standard-16 class)", "cpu", PR["gpu_hour"]["cpu_16vcpu"], st["cpu_16vcpu"]),
        ("t4", "GPU instance, 1x T4 + 4 vCPU", "gpu", PR["gpu_hour"]["t4"], st["t4"]),
        ("l4", "GPU instance, 1x L4 (g2-standard-4)", "gpu", PR["gpu_hour"]["l4"], st["l4"]),
    ]
    rows = []
    for key, label, kind, price, startup_min in rows_def:
        def cost(fit_seconds, startup_min=startup_min, price=price):
            billed_min = startup_min + fit_seconds / 60
            return billed_min, billed_min / 60 * price["value"]
        bm, c = cost(fit_s)
        bm_term, c_term = cost(term["median_fit_s"])
        r = {"option": key, "label": label, "kind": kind, "price_usd_per_h": price["value"],
             "price_status": price["status"], "startup_min": startup_min, "fit_s": fit_s,
             "billed_min": bm, "cost_per_run_usd": c, "provisioning_share": startup_min / bm,
             "cost_per_run_usd_term_scale": c_term, "billed_min_term_scale": bm_term}
        if kind == "gpu":    # best case for the GPU: an infinitely fast fit (no speed-up assumption)
            r["cost_per_run_usd_gpu_fit0"] = cost(0.0)[1]
            r["note"] = "scikit-learn HGB runs on CPU only, so the GPU would sit idle"
        rows.append(r)
    cpu16 = next(r for r in rows if r["option"] == "cpu_16vcpu")
    cheapest_gpu = min((r for r in rows if r["kind"] == "gpu"), key=lambda r: r["cost_per_run_usd_gpu_fit0"])
    cheapest = min(rows, key=lambda r: r["cost_per_run_usd"])
    return {
        "fit_time_used_s": fit_s, "fit_time_source": source, "fit_time_label": source_label,
        "finding_subject": finding_subject,
        "s1_status": "used" if s1 is not None else s1_reason, "s1_match": s1, "s1_context": s1_ctx,
        "own_measurement_6k_rows": small, "own_measurement_term_scale": term,
        "options": rows,
        "cheapest_option": cheapest["label"],
        "price_statuses": {r["label"]: r["price_status"] for r in rows},
        "cpu16_vs_cheapest_gpu_best_case": {
            "cpu16_cost_usd": cpu16["cost_per_run_usd"], "gpu_label": cheapest_gpu["label"],
            "gpu_short": hw_label(cheapest_gpu["option"]),
            "gpu_cost_fit0_usd": cheapest_gpu["cost_per_run_usd_gpu_fit0"],
            "cpu16_saving_pct": 100 * (1 - cpu16["cost_per_run_usd"] / cheapest_gpu["cost_per_run_usd_gpu_fit0"]),
            "cpu16_provisioning_share": cpu16["provisioning_share"],
        },
    }


# ==============================================================================================
# Part 2 - Laptop anchor: PyTorch CPU training throughput (measured)
# ==============================================================================================
def part2_torch_anchor():
    import torch
    import torchvision
    torch.set_num_threads(TORCH_THREADS)
    gen = rng("s5_torch_anchor")
    torch.manual_seed(int(gen.integers(0, 2**31 - 1)))            # model init seeded from common.rng
    model = torchvision.models.mobilenet_v3_small(weights=None, num_classes=N_CLASSES)   # no download
    model.train()
    opt = torch.optim.SGD(model.parameters(), lr=0.01, momentum=0.9)
    loss_fn = torch.nn.CrossEntropyLoss()
    pool = [(torch.from_numpy(gen.standard_normal((TORCH_BATCH, 3, 224, 224), dtype=np.float32)),
             torch.from_numpy(gen.integers(0, N_CLASSES, TORCH_BATCH))) for _ in range(2)]
    load_before = os.getloadavg()
    steps, warm_times = [], []
    t_loop = time.perf_counter()
    stopped_early = False
    for i in range(TORCH_WARMUP + TORCH_STEPS):
        x, y = pool[i % 2]
        t0 = time.perf_counter()
        opt.zero_grad(set_to_none=True)
        loss = loss_fn(model(x), y)
        loss.backward()
        opt.step()
        dt = time.perf_counter() - t0
        (warm_times if i < TORCH_WARMUP else steps).append(dt)
        if (time.perf_counter() - t_loop > TORCH_BUDGET_S and len(steps) >= 5
                and i < TORCH_WARMUP + TORCH_STEPS - 1):
            stopped_early = True
            break
    load_after = os.getloadavg()
    st = np.array(steps)
    img_s = TORCH_BATCH * len(st) / st.sum()
    passes = TR["libraryvision_images"]["value"] * TR["libraryvision_epochs"]["value"]
    n_params = sum(p.numel() for p in model.parameters())
    return {
        "model": "torchvision mobilenet_v3_small (weights=None, random init)", "params": n_params,
        "num_classes": N_CLASSES, "batch": TORCH_BATCH, "input": "random 3x224x224 float32",
        "threads": TORCH_THREADS, "warmup_steps": TORCH_WARMUP, "steps_measured": len(st),
        "steps_planned": TORCH_STEPS, "stopped_early_by_time_guard": stopped_early,
        "throughput_img_s": float(img_s), "median_step_s": float(np.median(st)),
        "p10_step_s": pct(st, 10), "p90_step_s": pct(st, 90), "step_times_s": [round(float(v), 4) for v in st],
        "warmup_step_times_s": [round(float(v), 4) for v in warm_times],
        "load_avg_1_5_15_before": [round(v, 2) for v in load_before],
        "load_avg_1_5_15_after": [round(v, 2) for v in load_after],
        "torch_version": torch.__version__, "torchvision_version": torchvision.__version__,
        "implied_laptop_hours_for_libraryvision_job": passes / img_s / 3600,
        "label": LAPTOP,
        "interpretation": ("Sanity anchor only. It uses a lighter network than the EfficientNet-B0-class "
                           "throughputs in assumptions.json, a different CPU and a different software stack "
                           "(PyTorch on Apple ARM), so it does not validate the assumed cloud CPU number."),
    }


# ==============================================================================================
# Part 4 - Worked sizing problem: TUF Assist 8B LLM memory
# ==============================================================================================
def part4_llm():
    L, kvh, hd, kvb = LLM["layers"], LLM["kv_heads"], LLM["head_dim"], LLM["kv_bytes_per_value"]
    streams, toks, oh = LLM["streams"], LLM["tokens_per_stream"], LLM["runtime_overhead"]
    kv_tok = L * 2 * kvh * hd * kvb                          # bytes per token
    kv_stream = kv_tok * toks
    kv_total = kv_stream * streams
    per = {}
    for name, bpw in PRECISIONS:
        w = LLM["params"] * bpw
        sub = w + kv_total
        ovh = oh * sub
        tot = sub + ovh
        fit = {}
        for gkey, glabel, cap in GPUS:
            util = tot / (cap * GB)
            max_streams = max(0, math.floor((cap * GB / (1 + oh) - w) / kv_stream))
            fit[gkey] = {"gpu": glabel, "capacity_gb": cap, "fits": bool(util <= 1.0),
                         "status": "does not fit" if util > 1 else ("fits (tight)" if util > 0.9 else "fits"),
                         "utilisation_pct": 100 * util, "headroom_gb": cap - tot / GB,
                         "max_streams_at_2000_tokens": max_streams}
        per[name] = {"bytes_per_weight": bpw, "weights_gb": w / GB, "kv_cache_gb": kv_total / GB,
                     "subtotal_gb": sub / GB, "overhead_gb": ovh / GB, "total_gb": tot / GB,
                     "total_gib": tot / 2**30, "fit": fit}
    kv_tok_mha = L * 2 * 32 * hd * kvb                        # 32 query heads -> one KV head each
    kv_total_fp8 = L * 2 * kvh * hd * 1 * toks * streams
    vocab, hidden, group = 128256, 4096, 128
    emb_head = 2 * vocab * hidden                              # untied embedding + LM head params
    linear = LLM["params"] - emb_head
    awq_bpw = (group * 0.5 + 2 + 0.5) / group                  # 4-bit weights + FP16 scale + 4-bit zero
    awq_w = linear * awq_bpw + emb_head * 2
    awq_total = (awq_w + kv_total) * (1 + oh)
    d_prec, d_gpu = LLM_DESIGN
    design = per[d_prec]["fit"][d_gpu]
    steps = [
        {"step": 1, "what": "Weight memory = parameters x bytes per weight",
         "formula": "8.0e9 x {2, 1, 0.5} B", "values_gb": {n: per[n]["weights_gb"] for n, _ in PRECISIONS}},
        {"step": 2, "what": "KV-cache bytes per token = layers x 2 (K and V) x KV heads x head_dim x bytes",
         "formula": f"{L} x 2 x {kvh} x {hd} x {kvb} B", "value_bytes": kv_tok, "value_kib": kv_tok / 1024},
        {"step": 3, "what": "KV cache per stream = bytes per token x tokens per stream",
         "formula": f"{kv_tok:,} B x {toks:,}", "value_gb": kv_stream / GB},
        {"step": 4, "what": "KV cache for all streams", "formula": f"{kv_stream / GB:.3f} GB x {streams}",
         "value_gb": kv_total / GB, "tokens_in_cache": toks * streams},
        {"step": 5, "what": "Subtotal = weights + KV cache",
         "values_gb": {n: per[n]["subtotal_gb"] for n, _ in PRECISIONS}},
        {"step": 6, "what": f"Runtime overhead = {oh:.0%} of the subtotal (CUDA context, activations, fragmentation)",
         "values_gb": {n: per[n]["overhead_gb"] for n, _ in PRECISIONS}},
        {"step": 7, "what": f"Total = subtotal x {1 + oh:.2f}", "values_gb": {n: per[n]["total_gb"] for n, _ in PRECISIONS}},
        {"step": 8, "what": "Fit check against nominal GPU memory (utilisation %)",
         "values_pct": {n: {g: per[n]["fit"][g]["utilisation_pct"] for g, _, _ in GPUS} for n, _ in PRECISIONS}},
        {"step": 9, "what": f"Max concurrent {toks:,}-token streams = (capacity / {1 + oh:.2f} - weights) / KV per stream",
         "values": {n: {g: per[n]["fit"][g]["max_streams_at_2000_tokens"] for g, _, _ in GPUS} for n, _ in PRECISIONS}},
    ]
    return {
        "units": "GB = 10^9 bytes; GPU capacities are nominal product sizes",
        "model": {k: LLM[k] for k in ("params", "layers", "kv_heads", "head_dim")},
        "workload": {"concurrent_streams": streams, "tokens_per_stream": toks, "tokens_in_cache": streams * toks},
        "runtime_overhead_applies_to": "weights + KV cache",
        "kv_cache_bytes_per_token": kv_tok, "kv_cache_gb_per_stream": kv_stream / GB, "kv_cache_gb_total": kv_total / GB,
        "steps": steps, "per_precision": per,
        "design_check": {"precision": d_prec, "gpu": dict(GPUS_BY_KEY[d_gpu]), **design,
                         "source": "frozen architecture decision (SPEC section 3), checked here"},
        "without_gqa": {"kv_bytes_per_token_mha_32_heads": kv_tok_mha,
                        "kv_cache_gb_total": kv_tok_mha * toks * streams / GB,
                        "gqa_saving_factor": kv_tok_mha / kv_tok},
        "fp8_kv_variant": {"kv_cache_gb_total": kv_total_fp8 / GB,
                           "int4_total_gb": (LLM["params"] * 0.5 + kv_total_fp8) * (1 + oh) / GB},
        "realistic_awq_int4_note": {
            "assumption": "embedding + LM head (vocab 128,256 x hidden 4,096, untied) kept in FP16; "
                          "other weights 4-bit with an FP16 scale and 4-bit zero per group of 128",
            "weights_gb": awq_w / GB, "total_gb": awq_total / GB,
            "design_gpu_utilisation_pct": 100 * awq_total / (GPUS_BY_KEY[d_gpu]["capacity_gb"] * GB),
            "label": "modelled approximation, not a measured checkpoint size"},
    }


# ==============================================================================================
# Figures
# ==============================================================================================
def _overlaps(bb, others, pad=2.0):
    for o in others:
        if not (bb.x1 + pad < o.x0 or bb.x0 - pad > o.x1 or bb.y1 + pad < o.y0 or bb.y0 - pad > o.y1):
            return True
    return False


def fig_time_vs_cost(plt, lv):
    from matplotlib.lines import Line2D
    from matplotlib.ticker import FixedLocator, FuncFormatter, NullLocator
    from matplotlib.transforms import Bbox
    pts = lv["points"]
    rec = next(p for p in pts if p["recommended"])
    fig, ax = plt.subplots(figsize=(7.5, 4.0))
    ax.set_xscale("log")
    ax.set_yscale("log")
    hs = [p["mean_hours"] for p in pts]
    cs = [p["mean_cost"] for p in pts]
    ax.set_xlim(min(hs) / 1.45, max(hs) * 1.6)
    ax.set_ylim(min(cs) / 1.6, max(cs) * 1.7)
    by = {(p["hardware"], p["pricing"]): p for p in pts}
    hws = list(dict.fromkeys(p["hardware"] for p in pts))
    for hw in hws:                                       # thin link: on-demand -> Spot of same hardware
        a, b = by[(hw, "on-demand")], by[(hw, "spot")]
        ax.plot([a["mean_hours"], b["mean_hours"]], [a["mean_cost"], b["mean_cost"]],
                color=PALETTE["line"], lw=1.3, zorder=1)
    par = sorted([p for p in pts if p["pareto"]], key=lambda p: p["mean_hours"])
    ax.plot([p["mean_hours"] for p in par], [p["mean_cost"] for p in par], ls=(0, (5, 3)),
            color=PALETTE["ink"], lw=1.1, alpha=0.75, zorder=2)
    for p in pts:
        is_rec = p["recommended"]
        if p["pricing"] == "on-demand":
            ax.scatter(p["mean_hours"], p["mean_cost"], s=70 if is_rec else 46, marker="o", zorder=4,
                       facecolor=PALETTE["red"] if is_rec else "white",
                       edgecolor=PALETTE["red"] if is_rec else PALETTE["ink"], linewidth=1.4)
        else:
            ax.scatter(p["mean_hours"], p["mean_cost"], s=90 if is_rec else 52, marker="^", zorder=4,
                       facecolor=PALETTE["red"] if is_rec else PALETTE["slate"],
                       edgecolor=PALETTE["red_dark"] if is_rec else PALETTE["slate"], linewidth=1.0)
    handles = [Line2D([], [], marker="o", ls="", mfc="white", mec=PALETTE["ink"], label="On-demand"),
               Line2D([], [], marker="^", ls="", mfc=PALETTE["slate"], mec=PALETTE["slate"],
                      label=f"Spot (mean of {N_RUNS:,} runs)"),
               Line2D([], [], ls=(0, (5, 3)), color=PALETTE["ink"], label="Pareto frontier"),
               Line2D([], [], marker="^" if rec["pricing"] == "spot" else "o", ls="", mfc=PALETTE["red"],
                      mec=PALETTE["red_dark"], label="Our choice (lowest cost)")]
    leg = ax.legend(handles=handles, loc="upper center", fontsize=8.5, handletextpad=0.4, borderaxespad=0.3)
    txt = (f"Our choice: {rec['label']} {'Spot' if rec['pricing'] == 'spot' else 'on-demand'}\n"
           f"${rec['mean_cost']:.3f} per run, {rec['mean_hours']:.2f} h (mean)")
    ann = ax.annotate(txt, (rec["mean_hours"], rec["mean_cost"]), xytext=(0.60, 0.10), textcoords="axes fraction",
                      ha="left", va="bottom", fontsize=9.5, fontweight="bold", color=PALETTE["red"],
                      arrowprops=dict(arrowstyle="-|>", color=PALETTE["red"], lw=1.2, shrinkA=2, shrinkB=6), zorder=6)
    # labels: one per hardware at its on-demand marker; greedy placement avoiding overlaps
    fig.canvas.draw()
    rend = fig.canvas.get_renderer()
    blockers = [leg.get_window_extent(rend), ann.get_window_extent(rend)]
    for p in pts:
        x, y = ax.transData.transform((p["mean_hours"], p["mean_cost"]))
        blockers.append(Bbox([[x - 5, y - 5], [x + 5, y + 5]]))
    placed = []
    cands = [(7, -1, "left", "center"), (-7, -1, "right", "center"), (0, 8, "center", "bottom"),
             (0, -9, "center", "top"), (7, 7, "left", "bottom"), (-7, 7, "right", "bottom"),
             (7, -9, "left", "top"), (-7, -9, "right", "top")]
    inside = ax.get_window_extent(rend)
    for hw in hws:
        p = by[(hw, "on-demand")]
        for dx, dy, ha, va in cands:
            t = ax.annotate(p["label"], (p["mean_hours"], p["mean_cost"]), xytext=(dx, dy),
                            textcoords="offset points", ha=ha, va=va, fontsize=9, color=PALETTE["ink"], zorder=5)
            bb = t.get_window_extent(rend)
            ok = (not _overlaps(bb, placed + blockers, pad=1.0)
                  and bb.x0 >= inside.x0 and bb.x1 <= inside.x1 and bb.y0 >= inside.y0 and bb.y1 <= inside.y1)
            if ok:
                placed.append(bb)
                break
            t.remove()
        else:
            t = ax.annotate(p["label"], (p["mean_hours"], p["mean_cost"]), xytext=(7, -1),
                            textcoords="offset points", ha="left", va="center", fontsize=9, color=PALETTE["ink"])
            placed.append(t.get_window_extent(rend))
    xt = [v for v in (0.1, 0.25, 0.5, 1, 2, 5, 10, 20, 50) if ax.get_xlim()[0] <= v <= ax.get_xlim()[1]]
    yt = [v for v in (0.05, 0.1, 0.2, 0.5, 1, 2, 5, 10, 20, 50) if ax.get_ylim()[0] <= v <= ax.get_ylim()[1]]
    ax.xaxis.set_major_locator(FixedLocator(xt))
    ax.xaxis.set_minor_locator(NullLocator())
    ax.xaxis.set_major_formatter(FuncFormatter(lambda v, _: f"{v:g} h"))
    ax.yaxis.set_major_locator(FixedLocator(yt))
    ax.yaxis.set_minor_locator(NullLocator())
    ax.yaxis.set_major_formatter(FuncFormatter(lambda v, _: f"${v:g}"))
    ax.set_xlabel("Hours per training run (log scale)")
    ax.set_ylabel("Cost per run, USD (log scale)")
    ax.set_title("Time vs cost per LibraryVision fine-tuning run", loc="left")
    disc = PR["spot_discount"]
    note = on_demand_price_note()
    fig.text(0.01, -0.035,
             f"Modelled, not cloud measurements. {note[0].upper() + note[1:]}; Spot = on-demand x "
             f"(1 - {disc['value']:.0%}, {disc['status']});\nthroughputs {TR['throughput_img_per_s']['status']}; "
             f"Spot interruptions simulated (Poisson, {TR['spot_preemptions_per_hour']['value']}/h).",
             fontsize=7.8, color=PALETTE["slate"], va="top")
    return fig


def _nice_width(span, target_bins):
    raw = span / target_bins
    mag = 10 ** math.floor(math.log10(raw))
    for m in (1, 2, 2.5, 5, 10):
        if m * mag >= raw:
            return m * mag
    return 10 * mag


def spot_hist_data(costs):
    lo = float(costs.min())
    width = _nice_width(max(float(costs.max()) - lo, 1e-9), 22)
    start = math.floor(lo / width) * width
    edges = np.arange(start, float(costs.max()) + width * 1.0001, width)
    counts, edges = np.histogram(costs, bins=edges)
    return edges, counts, width


def fig_spot_distribution(plt, lv, samples):
    from matplotlib.ticker import FuncFormatter, MaxNLocator
    rec = lv["recommended"]
    hw = rec["hardware"] if rec["pricing"] == "spot" else "l4"
    costs = samples[hw]["cost"]
    o = lv["options"][hw]
    od_cost = o["on_demand"]["cost_usd"]
    s = o["spot"]
    edges, counts, width = spot_hist_data(costs)
    perc = 100 * counts / counts.sum()
    srt = np.sort(perc)[::-1]
    spike = float(srt[0])
    second = float(srt[1]) if len(srt) > 1 else 0.0
    broken = second > 0 and spike > 3 * second
    lo_hi = max(second * 2.4, 1.0) if broken else spike * 1.18
    if broken:
        fig = plt.figure(figsize=(7.5, 4.0))
        gs = fig.add_gridspec(2, 1, height_ratios=[1, 3.2], hspace=0.07)
        ax_t = fig.add_subplot(gs[0])
        ax = fig.add_subplot(gs[1], sharex=ax_t)
        axes = (ax_t, ax)
    else:
        fig, ax = plt.subplots(figsize=(7.5, 4.0))
        ax_t, axes = ax, (ax,)
    for a in axes:
        a.bar(edges[:-1], perc, width=width * 0.92, align="edge", color=PALETTE["red"], zorder=3)
        a.axvline(od_cost, color=PALETTE["ink"], ls=(0, (5, 3)), lw=1.4, zorder=2)
        a.axvline(s["mean_cost_usd"], color=PALETTE["red_dark"], lw=1.3, zorder=4)
    ax.set_ylim(0, lo_hi)
    i_spk = int(np.argmax(perc))
    if broken:
        top_lo = max(lo_hi * 1.05, spike - 8.0)
        top_hi = spike + 0.5 * (spike - top_lo)
        ax_t.set_ylim(top_lo, top_hi)
        ax_t.yaxis.set_major_locator(MaxNLocator(3))
        ax_t.spines["bottom"].set_visible(False)
        ax_t.tick_params(axis="x", which="both", bottom=False, labelbottom=False)
        kw = dict(marker=[(-1, -0.5), (1, 0.5)], markersize=10, linestyle="none", color=PALETTE["slate"],
                  mec=PALETTE["slate"], mew=1.2, clip_on=False)
        ax_t.plot([0], [0], transform=ax_t.transAxes, **kw)
        ax.plot([0], [1], transform=ax.transAxes, **kw)
        ax.yaxis.set_label_coords(-0.075, 0.66)
    ax_t.text(edges[i_spk + 1] + width * 0.6, spike,
              f"{spike:.1f}% of runs cost ${edges[i_spk]:.3f}-{edges[i_spk + 1]:.3f} "
              f"({100 * (1 - s['p_any_interruption']):.1f}% had no interruption)",
              ha="left", va="center", fontsize=9, color=PALETTE["red_dark"])
    ax_t.text(od_cost - width * 0.3, ax_t.get_ylim()[1], f"On-demand ${od_cost:.3f}", ha="right", va="top",
              fontsize=9, color=PALETTE["ink"])
    ax.text(edges[i_spk + 1] + width * 0.6, lo_hi * 0.97,
            f"Spot mean ${s['mean_cost_usd']:.3f} (dark line)  |  p90 ${s['p90_cost_usd']:.3f}",
            ha="left", va="top", fontsize=8.8, color=PALETTE["red_dark"])
    below = 100 * (1 - s["max_cost_usd"] / od_cost)
    ax.text(0.63, 0.58,
            f"{N_RUNS:,} simulated Spot runs\n"
            f"P(at least 1 interruption) = {100 * s['p_any_interruption']:.1f}%\n"
            f"p99 ${s['p99_cost_usd']:.3f}  |  worst ${s['max_cost_usd']:.3f}\n"
            f"Worst run is {below:.0f}% below on-demand",
            transform=ax.transAxes, ha="center", va="center", fontsize=9, color=PALETTE["ink"],
            bbox=dict(boxstyle="round,pad=0.4", fc=PALETTE["panel"], ec=PALETTE["line"]), zorder=6)
    ax.set_xlim(edges[0] - width, od_cost + width * 2)
    ax.xaxis.set_major_formatter(FuncFormatter(lambda v, _: f"${v:.3f}"))
    ax.set_xlabel("Cost per fine-tuning run (USD)")
    ax.set_ylabel("Share of simulated runs (%, axis broken)" if broken else "Share of simulated runs (%)")
    ax_t.set_title(f"{hw_label(hw)} Spot: cost per run vs on-demand", loc="left")
    sm = lv["spot_model"]
    od_st = PR["gpu_hour"][hw]["status"]
    od_word = "on-demand list price (checked 10 Dec 2026)" if od_st == "verified" else f"on-demand {od_st} price"
    fig.text(0.01, -0.035,
             f"Modelled: {sm['preemptions_per_hour']} interruptions/h (Poisson), {sm['checkpoint_interval_min']:.0f}-min "
             f"checkpoints, {sm['restart_overhead_min']:.0f}-min restart. Spot price = {od_word} x "
             f"(1 - {PR['spot_discount']['value']:.0%} {PR['spot_discount']['status']} discount).",
             fontsize=7.8, color=PALETTE["slate"], va="top")
    hist = {"hardware": hw, "bin_edges_usd": [round(float(e), 5) for e in edges],
            "counts": [int(c) for c in counts], "percent": [round(float(v), 3) for v in perc],
            "figure_y_axis": "broken (two panels) because one bin holds most runs" if broken else "linear",
            "on_demand_cost_usd": od_cost, "spot_mean_usd": s["mean_cost_usd"], "spot_p90_usd": s["p90_cost_usd"],
            "spot_p99_usd": s["p99_cost_usd"], "spot_max_usd": s["max_cost_usd"],
            "p_any_interruption": s["p_any_interruption"]}
    return fig, hist


def fig_llm_memory(plt, llm):
    cats = [n for n, _ in PRECISIONS]
    per = llm["per_precision"]
    w = np.array([per[c]["weights_gb"] for c in cats])
    kv = np.array([per[c]["kv_cache_gb"] for c in cats])
    oh = np.array([per[c]["overhead_gb"] for c in cats])
    tot = w + kv + oh
    d_prec, d_gpu = LLM_DESIGN
    fig, ax = plt.subplots(figsize=(7.5, 4.0))
    x = np.arange(len(cats))
    bw = 0.52
    ax.bar(x, w, bw, color=PALETTE["ink"], label="Weights", zorder=3)
    ax.bar(x, kv, bw, bottom=w, color=PALETTE["slate"],
           label=f"KV cache ({LLM['streams']} x {LLM['tokens_per_stream']:,} tokens)", zorder=3)
    ax.bar(x, oh, bw, bottom=w + kv, color=PALETTE["grey2"],
           label=f"Runtime overhead ({LLM['runtime_overhead']:.0%})", zorder=3)
    ri = cats.index(d_prec)
    ax.bar(x[ri], tot[ri], bw, fill=False, edgecolor=PALETTE["red"], linewidth=2.2, zorder=4)
    gpu_short = GPUS_BY_KEY[d_gpu]["label"]
    box = dict(boxstyle="square,pad=0.12", fc="white", ec="none")
    for i, c in enumerate(cats):
        util = per[c]["fit"][d_gpu]["utilisation_pct"]
        ax.text(x[i], tot[i] + 1.3, f"{tot[i]:.1f} GB", ha="center", va="bottom", fontsize=10,
                fontweight="bold", color=PALETTE["red"] if i == ri else PALETTE["ink"], zorder=6, bbox=box)
        ax.text(x[i], tot[i] + 6.4, f"{util:.0f}% of {gpu_short}", ha="center", va="bottom",
                fontsize=8.5, color=PALETTE["red"] if i == ri else PALETTE["slate"], zorder=6, bbox=box)
    line_style = {d_gpu: (PALETTE["red"], "-")}
    for gkey, glabel, cap in GPUS:
        col, ls = line_style.get(gkey, (PALETTE["slate"] if cap < 60 else PALETTE["grey1"], (0, (5, 3))))
        ax.axhline(cap, color=col, ls=ls, lw=1.4, zorder=2)
        ax.text(x[-1] + bw / 2 + 0.55, cap + 0.6, glabel, ha="right", va="bottom", fontsize=9, color=col)
    labels = []
    for c in cats:
        ms = per[c]["fit"][d_gpu]["max_streams_at_2000_tokens"]
        nm = f"{c} (AWQ)" if c == "INT4" else c
        labels.append(f"{nm} weights\nmax {ms} streams on {gpu_short.split()[0]}")
    ax.set_xticks(x, labels)
    for i, lab in enumerate(ax.get_xticklabels()):
        if i == ri:
            lab.set_color(PALETTE["red"])
            lab.set_fontweight("bold")
    ax.set_xlim(-0.6, x[-1] + bw / 2 + 0.6)
    ax.set_ylim(0, max(cap for _, _, cap in GPUS) * 1.09)
    ax.set_ylabel("GPU memory needed (GB)")
    ax.set_title("TUF Assist 8B LLM: memory needed vs GPU memory", loc="left")
    ax.legend(loc="upper left", fontsize=8.5, bbox_to_anchor=(0.0, 0.86))
    fig.text(0.01, -0.035, f"Modelled arithmetic (Llama-3-8B-like: {LLM['layers']} layers, {LLM['kv_heads']} KV heads, "
             f"head_dim {LLM['head_dim']}; FP16 KV cache; GB = 10^9 bytes); nominal GPU memory. Not measured on a GPU.",
             fontsize=7.8, color=PALETTE["slate"], va="top")
    chart = {"categories": cats, "series": {"Weights": w.round(3).tolist(), "KV cache": kv.round(3).tolist(),
                                            "Runtime overhead": oh.round(3).tolist()},
             "totals_gb": tot.round(3).tolist(), "gpu_lines_gb": {lab: cap for _, lab, cap in GPUS},
             "highlight": {"precision": d_prec, "gpu": GPUS_BY_KEY[d_gpu]["label"]},
             "utilisation_pct_on_design_gpu": [round(per[c]["fit"][d_gpu]["utilisation_pct"], 1) for c in cats],
             "max_streams_on_design_gpu": [per[c]["fit"][d_gpu]["max_streams_at_2000_tokens"] for c in cats]}
    return fig, chart


# ==============================================================================================
# Main
# ==============================================================================================
def main():
    timings = {}
    with Timer() as t:
        lv, samples = part1_libraryvision()
    timings["monte_carlo_s"] = t.s
    with Timer() as t:
        ea = part3_earlyalert()                 # sklearn first (keeps its OpenMP timing clean)
    timings["earlyalert_s"] = t.s
    with Timer() as t:
        anchor = part2_torch_anchor()
    timings["torch_anchor_s"] = t.s
    llm = part4_llm()

    # ---------------- table ----------------
    rows = []
    for p in lv["points"]:
        o = lv["options"][p["hardware"]]
        s = o["spot"]
        spot = p["pricing"] == "spot"
        snap = s.get("snapshot_price") if spot else None
        rows.append({
            "hardware": p["hardware"], "label": p["label"], "pricing": p["pricing"],
            "throughput_img_s": o["throughput_img_s"], "compute_h": round(o["compute_h"], 4),
            "startup_min": o["startup_min"], "price_usd_per_h": round(p["price_usd_per_h"], 4),
            "price_status": s["price_status"] if spot else o["price_status"],
            "mean_hours": round(p["mean_hours"], 4), "p50_hours": round(s["p50_hours"] if spot else p["mean_hours"], 4),
            "p90_hours": round(p["p90_hours"], 4), "p99_hours": round(s["p99_hours"] if spot else p["mean_hours"], 4),
            "mean_cost_usd": round(p["mean_cost"], 4), "p90_cost_usd": round(p["p90_cost"], 4),
            "p99_cost_usd": round(s["p99_cost_usd"] if spot else p["mean_cost"], 4),
            "max_cost_usd": round(s["max_cost_usd"] if spot else p["mean_cost"], 4),
            "mean_interruptions": round(s["mean_interruptions"], 4) if spot else 0.0,
            "p_any_interruption": round(s["p_any_interruption"], 4) if spot else 0.0,
            "images_per_usd": round(lv["job"]["image_passes"] / p["mean_cost"]),
            "pareto_optimal": p["pareto"], "recommended": p["recommended"],
            "alt_spot_snapshot_price_usd_per_h": snap["price_usd_per_h"] if snap else None,
            "alt_spot_snapshot_status": snap["status"] if snap else None,
            "alt_spot_snapshot_mean_cost_usd": round(snap["mean_cost_usd"], 4) if snap else None,
            "alt_spot_snapshot_p90_cost_usd": round(snap["p90_cost_usd"], 4) if snap else None,
            "label_status": (f"modelled hours ({TR['throughput_img_per_s']['status']} throughputs, startup "
                             f"{TR['startup_overhead_min']['status']}"
                             + (", simulated Spot interruptions" if spot else "")
                             + "); cost = hours x price (see price_status)"),
        })
    table_name = "s5_hardware"
    pd.DataFrame(rows).to_csv(TABLES / f"{table_name}.csv", index=False)

    # ---------------- figures ----------------
    plt = style()
    plt.rcParams["text.parse_math"] = False            # '$' in labels is a currency sign, not maths
    fig = fig_time_vs_cost(plt, lv)
    savefig(fig, "s5_time_vs_cost")
    plt.close(fig)
    fig, hist = fig_spot_distribution(plt, lv, samples)
    savefig(fig, "s5_spot_distribution")
    plt.close(fig)
    fig, llm_chart = fig_llm_memory(plt, llm)
    savefig(fig, "s5_llm_memory")
    plt.close(fig)

    # ---------------- findings ----------------
    rec = lv["recommended"]
    rh = rec["hardware"]
    o_rec = lv["options"][rh]
    cpu = lv["options"].get("cpu_16vcpu")
    sens = lv["sensitivity"]["series"]
    ck_key = next(k for k in sens if k.startswith("checkpoint"))
    be = sens[ck_key]["break_even_rate_per_h"]
    s_rec = o_rec["spot"]
    per = llm["per_precision"]
    d_prec, d_gpu = LLM_DESIGN
    dfit = per[d_prec]["fit"][d_gpu]
    ea16 = ea["cpu16_vs_cheapest_gpu_best_case"]
    alt = lv["alternative_spot_price_basis"]
    fits_all = all(per[n]["fit"][d_gpu]["fits"] for n, _ in PRECISIONS)
    f1 = (f"LibraryVision fine-tune ({lv['job']['images']:,} images x {lv['job']['epochs']} epochs): {rec['label']} is "
          f"the cheapest of {len(lv['points'])} options at ${rec['mean_cost_usd']:.3f} per run ({rec['mean_hours']:.2f} h), "
          f"vs ${o_rec['on_demand']['cost_usd']:.3f} on {o_rec['label']} on-demand, "
          f"${rec['fastest_option']['mean_cost_usd']:.2f} on the fastest ({rec['fastest_option']['label']}, "
          f"{rec['fastest_option']['mean_hours']:.2f} h)"
          + (f" and ${cpu['on_demand']['cost_usd']:.2f} on a 16-vCPU CPU VM ({cpu['on_demand']['hours']:.1f} h)." if cpu else "."))
    if alt is None:
        f2 = f"{rec['label']} is on the time-cost Pareto frontier ({len(lv['pareto_set'])} of {len(lv['points'])} options)."
    elif alt["same_winner_as_primary"]:
        f2 = (f"{rec['label']} is Pareto-optimal and stays the cheapest when the per-hardware Spot snapshots in "
              f"assumptions.json replace the uniform {PR['spot_discount']['value']:.0%} discount "
              f"(${alt['recommended_mean_cost_usd_on_this_basis']:.3f} per run).")
    else:
        note = alt["cheapest_snapshot_note"] or ""
        src = next((f"an {p} snapshot" if p == "AWS" else f"a {p} snapshot"
                    for p in ("AWS", "GCP", "Azure") if p in note), "a snapshot")
        cheaper = 100 * (1 - alt["cheapest_mean_cost_usd"] / alt["recommended_mean_cost_usd_on_this_basis"])
        dmin = (alt["cheapest_mean_hours"] - rec["mean_hours"]) * 60
        both = "under both price bases" if (rec["is_pareto_mean"] and alt["recommended_is_pareto_on_this_basis"]) \
            else "under the primary price basis"
        f2 = (f"{rec['label']} is Pareto-optimal {both}; using the per-hardware Spot snapshots in assumptions.json "
              f"instead of a uniform {PR['spot_discount']['value']:.0%} discount, {alt['cheapest']} ({src}) is "
              f"{cheaper:.0f}% cheaper at ${alt['cheapest_mean_cost_usd']:.3f} but {abs(dmin):.0f} min "
              f"{'slower' if dmin > 0 else 'faster'}.")
    be_txt = (f"Spot stays cheaper on average up to about {be:.1f} interruptions/h"
              if be is not None else f"Spot stays cheaper on average at every simulated rate up to "
                                     f"{SENS_RATES[-1]:g}/h")
    f3 = (f"With {lv['spot_model']['preemptions_per_hour']} interruptions/h and "
          f"{lv['spot_model']['checkpoint_interval_min']:.0f}-min checkpoints, {100 * s_rec['p_any_interruption']:.1f}% "
          f"of {o_rec['label']} Spot runs were interrupted; the worst of {N_RUNS:,} runs cost "
          f"${s_rec['max_cost_usd']:.3f} vs ${o_rec['on_demand']['cost_usd']:.3f} on-demand, and {be_txt}.")
    ctx = ea["s1_context"]
    s1_clause = (f" (S1 versions: {ctx['min_train_time_s']:.2f}-{ctx['max_train_time_s']:.2f} s)"
                 if (ctx and not ea["s1_match"] and ctx["min_train_time_s"] is not None) else "")
    f4 = (f"EarlyAlert retraining: {ea['finding_subject']} {ea['fit_time_used_s']:.1f} s on the laptop{s1_clause}, so "
          f"provisioning is {100 * ea16['cpu16_provisioning_share']:.1f}% of billed time; a 16-vCPU CPU job costs "
          f"${ea16['cpu16_cost_usd']:.3f} per run, {ea16['cpu16_saving_pct']:.0f}% less than the cheapest GPU instance "
          f"({ea16['gpu_short']}) even with a zero-second fit.")
    f5 = (f"TUF Assist 8B ({LLM['streams']} streams x {LLM['tokens_per_stream']:,} tokens, "
          f"+{LLM['runtime_overhead']:.0%} overhead) needs {per['FP16']['total_gb']:.1f} GB at FP16, "
          f"{per['INT8']['total_gb']:.1f} GB at INT8 and {per['INT4']['total_gb']:.1f} GB at INT4 "
          f"(KV cache {llm['kv_cache_gb_total']:.1f} GB): "
          + (f"all fit one {GPUS_BY_KEY[d_gpu]['label']}, but " if fits_all else "")
          + f"{d_prec} uses {dfit['utilisation_pct']:.0f}% and leaves room for "
          f"{dfit['max_streams_at_2000_tokens']} streams vs {per['FP16']['fit'][d_gpu]['max_streams_at_2000_tokens']} "
          f"at FP16" + (", so A100/H100 are not needed for memory." if dfit["fits"] else "."))
    la = anchor["load_avg_1_5_15_before"][0]
    f6 = (f"Laptop anchor (measured, load average {la:.1f}): PyTorch trained MobileNetV3-Small at "
          f"{anchor['throughput_img_s']:.0f} img/s on {TORCH_THREADS} M2 CPU threads "
          f"(~{anchor['implied_laptop_hours_for_libraryvision_job']:.0f} h for the LibraryVision job), a sanity check "
          f"only that does not validate the assumed cloud CPU throughput.")
    findings = [f1, f2, f3, f4, f5, f6]

    provs = snapshot_providers()
    gh = PR["gpu_hour"]
    ver = [k for k, v in gh.items() if v["status"] == "verified"]
    oth = [f"{hw_label(k)} ({v['status']})" for k, v in gh.items() if v["status"] != "verified"]
    od_sent = ("on-demand prices are list prices checked 10 Dec 2026" + (f" except {', '.join(oth)}" if oth else "")
               if ver else "on-demand prices are " + ", ".join(sorted({v["status"] for v in gh.values()})))
    lim1 = (f"Throughputs ({TR['throughput_img_per_s']['status']}), startup times "
            f"({TR['startup_overhead_min']['status']}) and the Spot discount ({PR['spot_discount']['status']}) are "
            f"assumptions and {od_sent}; "
            + (f"the per-hardware Spot snapshots mix {' and '.join(provs)} sources and " if len(provs) > 1 else "")
            + "Spot prices change daily, so costs are indicative, not quotes.")
    limitations = [
        lim1,
        "Spot interruptions are a Poisson process at a fixed rate with capacity always back after the restart "
        "overhead; real preemptions cluster and stockouts can delay a restart by hours (more time, not more cost).",
        "The LLM sizing is arithmetic: it ignores activation peaks, CUDA graphs and paged-attention block rounding, "
        f"and real 4-bit checkpoints keep the embedding and output layers in FP16 (about "
        f"{llm['realistic_awq_int4_note']['weights_gb'] - per['INT4']['weights_gb']:.1f} GB more); the fit verdicts do "
        "not change.",
        "Laptop timings come from a fanless MacBook Air M2 that other jobs may share (load average recorded) and use "
        "a different model and software stack from the cloud options; they are sanity anchors, not inputs.",
        "EarlyAlert costs assume a cloud CPU fits the model about as fast as the laptop; a slower VM would add "
        "seconds against minutes of provisioning.",
    ]
    assert 3 <= len(findings) <= 6 and 2 <= len(limitations) <= 5

    price_statuses = {"on_demand_gpu_hour": {k: v["status"] for k, v in PR["gpu_hour"].items()},
                      "spot_discount": PR["spot_discount"]["status"],
                      "spot_hour_snapshots": {k: v.get("status") for k, v in PR.get("spot_hour", {}).items()},
                      "cpu_serving_hour": PR["cpu_serving_hour"]["status"]}
    labels = {
        "measured_on_laptop": (f"{LAPTOP}: laptop_anchor (PyTorch MobileNetV3-Small training img/s and step times), "
                               "earlyalert_training.own_measurement_* (HistGradientBoosting fit seconds)"
                               + ("; earlyalert_training.fit_time_used_s comes from S1, also measured on the laptop"
                                  if ea["s1_match"] else "")
                               + ("; earlyalert_training.s1_context (S1 per-version train times, laptop, context only)"
                                  if ea["s1_context"] else "")),
        "modelled": (f"{MODELLED}: LibraryVision hours (throughputs + startup + simulated Spot interruptions), Spot "
                     "sensitivity sweep, EarlyAlert cloud billed minutes, all LLM memory numbers (arithmetic, not "
                     "measured on a GPU)"),
        "prices": (f"from assumptions.json with their status - {on_demand_price_note()}; Spot = on-demand x "
                   f"(1 - spot_discount, {PR['spot_discount']['status']}); EarlyAlert small CPU VM "
                   f"{PR['cpu_serving_hour']['status']}; per-hardware Spot snapshots reported as an alternative"),
        "price_statuses": price_statuses,
        "nominal": "GPU memory capacities (24/40/80 GB) are nominal product sizes, not checked today",
        "never": "no number in this result is a real cloud measurement",
    }

    setup = {
        "assumptions_file": "config/assumptions.json (read at run time)",
        "assumptions_sha256_12": A_SHA,
        "training": {k: TR[k] for k in ("libraryvision_images", "libraryvision_epochs", "throughput_img_per_s",
                                        "startup_overhead_min", "spot_preemptions_per_hour",
                                        "checkpoint_interval_min", "restart_overhead_min")},
        "prices": {"gpu_hour": PR["gpu_hour"], "spot_discount": PR["spot_discount"],
                   "spot_hour": PR.get("spot_hour"), "cpu_serving_hour": PR["cpu_serving_hour"],
                   "note": A.get("prices_provisional_note")},
        "formulas": {
            "compute_hours": "images x epochs / throughput / 3600",
            "on_demand_hours": "compute_hours + startup_overhead_min / 60",
            "on_demand_cost": "on_demand_hours x price",
            "spot_price": "price x (1 - spot_discount)  [alternative: prices.spot_hour per hardware]",
            "spot_hours": "event-driven Monte Carlo: Poisson interruptions, lost work since last checkpoint, "
                          "restart overhead per interruption",
            "spot_cost": "spot_hours x spot_price",
            "earlyalert_cost_per_run": "(startup_min + fit_s / 60) / 60 x price",
            "llm_total": "(params x bytes_per_weight + layers x 2 x kv_heads x head_dim x 2 B x streams x tokens) x 1.10",
        },
        "task_brief_constants": {
            "monte_carlo_runs_per_option": N_RUNS,
            "torch_anchor": {"model": "mobilenet_v3_small (weights=None)", "batch": TORCH_BATCH, "image": "224x224",
                             "warmup_steps": TORCH_WARMUP, "measured_steps": TORCH_STEPS, "threads": TORCH_THREADS,
                             "time_guard_s": TORCH_BUDGET_S},
            "earlyalert_fallback_rows": HGB_ROWS_SMALL,
            "earlyalert_s1_key_path": ".".join(S1_CHAMPION_TIME_PATH),
            "earlyalert_term_scale_rows": HGB_ROWS_TERM,
            "hgb_params": HGB_PARAMS,
            "llm": dict(LLM, status="task brief (Llama-3-8B-like config)"),
            "gpu_memory_gb": {k: {"label": lab, "capacity_gb": cap, "status": "nominal product memory size"}
                              for k, lab, cap in GPUS},
        },
        "rng_streams": [f"s5_spot_{hw}" for hw in lv["options"]] +
                       ["s5_spot_sens_<hw>_<checkpoint>_<rate>", "s5_torch_anchor", "s5_earlyalert_6k",
                        "s5_earlyalert_term"],
        "extra_assumptions": EXTRA,
    }

    tvc_points = [{k: (round(v, 5) if isinstance(v, float) else v) for k, v in p.items()} for p in lv["points"]]
    for p in tvc_points:
        if p["pricing"] == "spot":
            snap = lv["options"][p["hardware"]]["spot"].get("snapshot_price")
            p["alt_snapshot_mean_cost"] = round(snap["mean_cost_usd"], 5) if snap else None
    par_sorted = sorted([p for p in lv["points"] if p["pareto"]], key=lambda p: p["mean_hours"])
    chart_data = {
        "s5_time_vs_cost": {
            "x": "mean hours per run (log scale)", "y": "mean cost per run, USD (log scale)",
            "points": tvc_points,
            "pareto_line": {"hours": [round(p["mean_hours"], 5) for p in par_sorted],
                            "cost": [round(p["mean_cost"], 5) for p in par_sorted],
                            "labels": [f"{p['label']} {'Spot' if p['pricing'] == 'spot' else 'on-demand'}"
                                       for p in par_sorted]},
            "highlight": rec["label"],
            "price_basis": "Spot = on-demand x (1 - spot_discount); alt_snapshot_mean_cost uses prices.spot_hour",
        },
        "s5_spot_distribution": hist,
        "s5_llm_memory": llm_chart,
        "spot_sensitivity": {"hardware": lv["sensitivity"]["hardware"], "rates_per_h": SENS_RATES,
                             "on_demand_cost_usd": lv["sensitivity"]["on_demand_cost_usd"],
                             "series_mean_cost_usd": {k: v["mean_cost_usd"] for k, v in sens.items()},
                             "break_even_rate_per_h": {k: v["break_even_rate_per_h"] for k, v in sens.items()}},
        "earlyalert_cost_per_run": {
            "categories": [r["label"] for r in ea["options"]],
            "cost_per_run_usd": [round(r["cost_per_run_usd"], 5) for r in ea["options"]],
            "gpu_best_case_fit0_usd": [round(r["cost_per_run_usd_gpu_fit0"], 5) if r["kind"] == "gpu" else None
                                       for r in ea["options"]],
            "billed_min": [round(r["billed_min"], 3) for r in ea["options"]],
            "fit_s": round(ea["fit_time_used_s"], 4), "fit_source": ea["fit_time_source"],
        },
        "laptop_anchor": {"model": "MobileNetV3-Small", "img_s": round(anchor["throughput_img_s"], 2),
                          "step_times_s": anchor["step_times_s"]},
    }

    timings["total_before_save_s"] = time.perf_counter() - T_SCRIPT
    results = {
        "libraryvision": {k: v for k, v in lv.items() if k != "points"},
        "laptop_anchor": anchor,
        "earlyalert_training": ea,
        "llm_memory_sizing": llm,
        "machine": machine_info(),
        "runtime": {k: round(v, 2) for k, v in timings.items()},
    }
    payload = {
        "title": "S5 - Training hardware: CPU vs GPU vs TPU, Spot capacity and sizing",
        "question": ("Which compute should we rent to (re)train LibraryVision and EarlyAlert, is Spot capacity "
                     "worth the interruption risk, and how much GPU memory does the TUF Assist 8B LLM need?"),
        "setup": setup, "results": results, "chart_data": chart_data,
        "figures": ["s5_time_vs_cost", "s5_spot_distribution", "s5_llm_memory"],
        "tables": [f"{table_name}.csv"],
        "key_findings": findings, "limitations": limitations, "labels": labels,
    }
    out = save_result(KEY, payload)
    print(f"saved {out}  ({time.perf_counter() - T_SCRIPT:.1f} s)")
    for f in findings:
        print(" -", f)


if __name__ == "__main__":
    main()
