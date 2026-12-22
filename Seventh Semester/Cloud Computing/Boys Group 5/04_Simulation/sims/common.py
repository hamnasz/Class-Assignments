"""Shared helpers for every simulation script.

- Paths: ROOT (04_Simulation), RESULTS, FIGURES, TABLES, ARTIFACTS, CONFIG
- Reproducibility: SEED and rng(stream) -> numpy Generator with a fixed per-stream seed
- Assumptions: load_assumptions() reads config/assumptions.json (prices, traffic, network, hardware)
- Results: save_result(key, dict) writes results/<key>.json and merges it into results/results.json
- Plot style: style() + PALETTE so every chart in the report/deck/video looks the same
"""
from __future__ import annotations

import hashlib
import json
import os
import platform
import subprocess
import time
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parents[1]
RESULTS = ROOT / "results"
FIGURES = RESULTS / "figures"
TABLES = RESULTS / "tables"
ARTIFACTS = ROOT / "artifacts"
CONFIG = ROOT / "config"
DATA = ROOT / "data"
for _d in (RESULTS, FIGURES, TABLES, ARTIFACTS, CONFIG, DATA):
    _d.mkdir(parents=True, exist_ok=True)

SEED = 20261210

PALETTE = {
    "red": "#D32A2A", "red_dark": "#9F1D1D", "ink": "#1F2937", "slate": "#64748B",
    "line": "#CBD5E1", "panel": "#F3F4F6", "white": "#FFFFFF",
    "device": "#D97706", "edge": "#0D9488", "cloud": "#2563EB",
    "ok": "#16A34A", "warn": "#CA8A04", "fail": "#B91C1C",
    "grey1": "#94A3B8", "grey2": "#CBD5E1",
}
# Ordered series colours: highlight first (our choice), then neutrals/tiers
SERIES = [PALETTE["red"], PALETTE["ink"], PALETTE["slate"], PALETTE["cloud"], PALETTE["edge"], PALETTE["device"],
          PALETTE["grey1"]]


def rng(stream: str = "main") -> np.random.Generator:
    """Deterministic generator per named stream (so adding a stream never changes another)."""
    h = int(hashlib.sha256(f"{SEED}:{stream}".encode()).hexdigest()[:12], 16)
    return np.random.default_rng(h)


def load_assumptions() -> dict:
    p = CONFIG / "assumptions.json"
    with open(p) as f:
        return json.load(f)


def machine_info() -> dict:
    info = {"platform": platform.platform(), "python": platform.python_version(), "processor": platform.processor()}
    try:
        info["cpu"] = subprocess.run(["sysctl", "-n", "machdep.cpu.brand_string"], capture_output=True,
                                     text=True).stdout.strip()
        info["cores"] = int(subprocess.run(["sysctl", "-n", "hw.ncpu"], capture_output=True, text=True).stdout)
        info["ram_gb"] = round(int(subprocess.run(["sysctl", "-n", "hw.memsize"], capture_output=True,
                                                  text=True).stdout) / 2**30)
    except Exception:  # pragma: no cover
        pass
    info["label"] = "MacBook Air (Apple M2) laptop — local measurement, not a cloud machine"
    return info


def _jsonable(o):
    if isinstance(o, (np.integer,)):
        return int(o)
    if isinstance(o, (np.floating,)):
        return float(o)
    if isinstance(o, np.ndarray):
        return o.tolist()
    if isinstance(o, Path):
        return str(o)
    raise TypeError(type(o))


def save_result(key: str, payload: dict) -> Path:
    """Write results/<key>.json and merge into results/results.json (atomic-ish)."""
    payload = dict(payload)
    payload.setdefault("_meta", {})
    payload["_meta"].update({"key": key, "generated": time.strftime("%Y-%m-%d %H:%M:%S"), "seed": SEED})
    out = RESULTS / f"{key}.json"
    out.write_text(json.dumps(payload, indent=2, default=_jsonable))
    merged_p = RESULTS / "results.json"
    merged = json.loads(merged_p.read_text()) if merged_p.exists() else {}
    merged[key] = json.loads(out.read_text())
    tmp = merged_p.with_suffix(".tmp")
    tmp.write_text(json.dumps(merged, indent=2))
    os.replace(tmp, merged_p)
    return out


def style():
    """Matplotlib house style (call once per script before plotting)."""
    import matplotlib
    matplotlib.use("Agg")
    import matplotlib.pyplot as plt
    plt.rcParams.update({
        "font.family": "Arial", "font.size": 10.5, "axes.titlesize": 12, "axes.titleweight": "bold",
        "axes.labelsize": 10.5, "axes.edgecolor": PALETTE["line"], "axes.labelcolor": PALETTE["ink"],
        "axes.spines.top": False, "axes.spines.right": False, "axes.grid": True, "grid.color": "#E5E7EB",
        "grid.linewidth": 0.8, "xtick.color": PALETTE["slate"], "ytick.color": PALETTE["slate"],
        "text.color": PALETTE["ink"], "legend.frameon": False, "figure.dpi": 110, "savefig.dpi": 220,
        "savefig.bbox": "tight", "axes.prop_cycle": matplotlib.cycler(color=SERIES),
    })
    return plt


def savefig(fig, name: str):
    """Save PNG (report) + SVG (video/deck reference) into results/figures/."""
    png = FIGURES / f"{name}.png"
    fig.savefig(png)
    fig.savefig(FIGURES / f"{name}.svg")
    return png


def file_sha256(path: Path, n: int = 12) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()[:n]


class Timer:
    def __enter__(self):
        self.t0 = time.perf_counter()
        return self

    def __exit__(self, *exc):
        self.s = time.perf_counter() - self.t0
