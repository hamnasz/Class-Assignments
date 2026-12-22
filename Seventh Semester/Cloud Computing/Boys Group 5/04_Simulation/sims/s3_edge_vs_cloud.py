"""S3 - LibraryVision: edge-versus-cloud inference timing (compute measured on the laptop, network modelled).

Engineering question
    For the LibraryVision scan tagger, should the CNN run on the scanner itself (device), on the campus edge
    server, or on a cloud GPU (uploading the raw scan or an edge-resized copy)? Compared on end-to-end latency,
    upstream bandwidth and behaviour during campus WAN outages, plus how much INT8 quantisation helps on a CPU.

Honesty labels (also written into results/s3_edge_vs_cloud.json -> "labels")
    measured on a MacBook Air M2 laptop (local): ONNX file sizes, onnxruntime CPU batch-1 latency and batch-32
        throughput, PIL resize / JPEG / normalise timings, synthetic JPEG sizes.
    modelled (assumption): network RTT, uplink and LAN transfer, edge/cloud CPU proxies, end-to-end scenario
        latencies (measured compute x illustrative factors + modelled network), WAN-outage behaviour.
    illustrative: Pi-5 slowdown factor and cloud L4 GPU latency (config/assumptions.json).
    Models use random weights (weights=None): this script measures TIMING ONLY; accuracy is NOT evaluated.

Run:  cd 04_Simulation && python3 sims/s3_edge_vs_cloud.py      (about 1.5-2 minutes on an M2 laptop)
"""
from __future__ import annotations

import io
import math
import os
import pathlib
import shutil
import subprocess
import sys
import tempfile
import threading
import time
import warnings
from collections import Counter

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))
from common import (ARTIFACTS, PALETTE, TABLES, Timer, file_sha256, load_assumptions,  # noqa: E402
                    machine_info, rng, save_result, savefig, style)

KEY = "s3_edge_vs_cloud"
OUT_DIR = ARTIFACTS / "libraryvision"
TMP_DIR = OUT_DIR / "_tmp"  # library temp files (ORT calibration copies, torch caches) stay inside 04_Simulation
TMP_DIR.mkdir(parents=True, exist_ok=True)
os.environ["TMPDIR"] = str(TMP_DIR)
tempfile.tempdir = str(TMP_DIR)
# No network: onnxruntime 1.30 ships built-in telemetry (Microsoft 1DS SDK) that is ON by default on macOS and tries
# HTTPS uploads from a background thread. Switch it off BEFORE onnxruntime is imported (and again via the API below).
os.environ["ORT_DISABLE_TELEMETRY"] = "1"

import numpy as np  # noqa: E402
import pandas as pd  # noqa: E402
from PIL import Image  # noqa: E402
import torch  # noqa: E402
import torchvision  # noqa: E402
import onnx  # noqa: E402
import onnxruntime as ort  # noqa: E402
from onnxruntime.quantization import (CalibrationDataReader, CalibrationMethod, QuantFormat,  # noqa: E402
                                      QuantType, quantize_dynamic, quantize_static)
from onnxruntime.quantization.shape_inference import quant_pre_process  # noqa: E402

warnings.filterwarnings("ignore", category=DeprecationWarning)
warnings.filterwarnings("ignore", category=UserWarning, module=r"torch\..*")
ort.disable_telemetry_events()
ort.set_default_logger_severity(3)

# ------------------------------------------------------------------------------------------------ settings
WARMUP, RUNS = 20, 200                  # batch-1 latency protocol (task spec)
THREADS = (1, 4)                        # 1 = edge-device proxy, 4 = campus-edge-server proxy (task spec)
B32, B32_WARMUP, B32_RUNS = 32, 3, 15   # batch-32 throughput protocol at 4 threads (fixed counts: extra assumption)
BLOCKS, REWARM = 4, 2                   # timed runs interleaved across configurations in blocks (spreads background
B32_BLOCKS, B32_REWARM = 3, 1           # load / thermal drift evenly over FP32 and INT8); untimed re-warm per block
N_MC = 10_000                           # Monte Carlo requests per scenario (task spec)
N_MONTHS = 10_000                       # simulated months for the WAN-outage analysis (extra assumption)
N_CALIB = 32                            # synthetic calibration images for static INT8 (extra assumption)
N_FIDELITY = 8                          # images for the FP32-vs-INT8 output sanity check
N_SCANS = 6                             # full-size synthetic scans for the PIL timings (extra assumption)
SCAN_W, SCAN_H = 2400, 3200             # synthetic 300-dpi scan, portrait (task spec)
JPEG_Q = 90                             # JPEG quality for synthetic scans and 224 px copies (extra assumption)
SCAN_HOURS_PER_DAY = 8                  # library scanning hours, only for the average-rate context (extra assumption)
CAMPUS_UPLINK_MBPS = 1000               # SPEC section 1: two upstream links sharing 1 Gbps
DAYS_PER_MONTH = 30                     # same month length as chatbot_traffic.month_layout
Z95 = 1.6448536269514722                # standard-normal 95th percentile
MEAN = np.array([0.485, 0.456, 0.406], np.float32)  # ImageNet normalisation (torchvision convention)
STD = np.array([0.229, 0.224, 0.225], np.float32)
MODELS = {  # key -> (display name, torchvision constructor)
    "mobilenet_v3_small": ("MobileNetV3-small", torchvision.models.mobilenet_v3_small),
    "resnet50": ("ResNet-50", torchvision.models.resnet50),
}
EDGE_MODEL = "mobilenet_v3_small"       # LibraryVision is a MobileNet-class CNN (SPEC section 2)
SCEN = {
    "A": {"name": "On device / scanner (Pi-5-class)", "tick": "A  On device / scanner\n(Pi-5-class)",
          "tier": "device", "where": "scanner CPU (Raspberry Pi 5 class, 1 core)", "needs_wan": False},
    "B": {"name": "Campus edge server", "tick": "B  Campus edge server", "tier": "edge",
          "where": "campus edge server CPU (4 threads)", "needs_wan": False},
    "C": {"name": "Cloud GPU, raw upload", "tick": "C  Cloud GPU,\nraw upload", "tier": "cloud",
          "where": "cloud L4 GPU", "needs_wan": True},
    "D": {"name": "Cloud GPU, edge-preprocessed", "tick": "D  Cloud GPU,\nedge-preprocessed", "tier": "cloud",
          "where": "cloud L4 GPU", "needs_wan": True},
}
RECOMMENDED = "B"  # SPEC section 3 (frozen architecture): LibraryVision INT8 inference runs on the campus edge server
COMPONENTS = {  # key -> display name (latency breakdown)
    "device_preprocessing": "Device preprocessing",
    "upload_transfer": "Upload transfer",
    "network_rtt": "Network round trip",
    "server_preprocessing": "Server decode/normalise",
    "inference": "Model inference",
}
MEASURED = "measured on a MacBook Air M2 laptop (local)"
MODELLED = "modelled (assumption)"


# ------------------------------------------------------------------------------------- synthetic scan images
def _smooth_field(g, h, w, cells_h, cells_w, channels=1):
    """Low-frequency random field (about -1..1): coarse uniform noise upsampled bicubically, per channel."""
    coarse = g.uniform(-1.0, 1.0, (channels, max(2, cells_h), max(2, cells_w))).astype(np.float32)
    return np.stack([np.asarray(Image.fromarray(c).resize((w, h), Image.Resampling.BICUBIC)) for c in coarse], -1)


def _photo_block(g, h, w):
    """Photo-like colour texture (cover art, archive photo, figure): multi-scale smooth noise."""
    hs, ws = max(8, h // 4), max(8, w // 4)
    acc = np.zeros((hs, ws, 3), np.float32)
    for cells, amp in ((3, 55.0), (9, 32.0), (27, 18.0), (81, 9.0)):
        acc += amp * _smooth_field(g, hs, ws, min(hs, round(cells * h / w)), min(ws, cells), 3)
    small = np.clip(g.uniform(70, 185, 3).astype(np.float32) + acc, 0, 255)
    return np.stack([np.asarray(Image.fromarray(small[..., c]).resize((w, h), Image.Resampling.BICUBIC))
                     for c in range(3)], -1)


def _text_mask(g, h, w, y_range, x_range, xh, pitch, cw, cell, density=0.42, para_p=0.08):
    """Boolean ink mask of text-like lines: words made of random glyph-stroke cells (text-like texture)."""
    rows = np.full(h, -1, np.int64)
    y, n = int(y_range[0]), 0
    while y + xh < y_range[1]:
        if g.random() >= para_p:            # otherwise a blank line (paragraph break)
            rows[y:y + xh] = n
            n += 1
        y += pitch
    if n == 0:
        return np.zeros((h, w), bool)
    words = np.zeros((n, w), bool)
    x0, x1 = int(x_range[0]), int(x_range[1])
    for i in range(n):
        end = x1 if g.random() > 0.15 else int(x0 + (x1 - x0) * g.uniform(0.3, 0.85))  # short last lines
        x = x0
        while x < end:
            length = int(g.integers(2, 11)) * cw
            words[i, x:min(x + length, end)] = True
            x += length + cw
    tex = g.random((h // cell + 1, w // cell + 1)) < density
    tex = np.repeat(np.repeat(tex, cell, axis=0), cell, axis=1)[:h, :w]
    mask = np.zeros((h, w), bool)
    has = rows >= 0
    mask[has] = words[rows[has]] & tex[has]
    return mask


def synth_scan(g, h, w, kind):
    """Synthetic 'scan-like' RGB uint8 image: a printed text page or a book cover / archive photo.

    Built for realistic texture and compressibility (paper tone, uneven light, text strokes, photo blocks,
    sensor grain) - not tuned to hit any target file size; the resulting JPEG sizes are reported as they come.
    """
    s = h / 3200.0                                   # feature scale vs a 300-dpi page (x-height ~20 px)

    def px(v):
        return max(1, int(round(v * s)))

    if kind == "page":
        img = np.empty((h, w, 3), np.float32)
        img[:] = np.array([236.0, 231.0, 218.0], np.float32) + g.normal(0, 4, 3).astype(np.float32)
        img *= 1.0 + 0.035 * _smooth_field(g, h, w, 3, 4)
        mask = _text_mask(g, h, w, (px(260), h - px(260)), (px(250), w - px(250)), px(20), px(50), px(16), px(3))
        if g.random() < 0.5:                         # half of the pages carry a figure / photo
            fh, fw = int(h * g.uniform(0.18, 0.35)), int(w * g.uniform(0.45, 0.75))
            y0, x0 = int(g.uniform(0.15, 0.80) * (h - fh)), (w - fw) // 2
            img[y0:y0 + fh, x0:x0 + fw] = _photo_block(g, fh, fw)
            mask[y0:y0 + fh, x0:x0 + fw] = False
        img[mask] = np.array([30.0, 30.0, 36.0], np.float32) + g.normal(0, 3, 3).astype(np.float32)
    else:                                            # cover / archive photo with a title block
        top, bot = g.uniform(25, 210, 3).astype(np.float32), g.uniform(25, 210, 3).astype(np.float32)
        t = np.linspace(0.0, 1.0, h, dtype=np.float32)[:, None, None]
        img = top * (1 - t) + bot * t + np.zeros((1, w, 1), np.float32)
        fh, fw = int(h * g.uniform(0.40, 0.60)), int(w * g.uniform(0.70, 0.90))
        y0, x0 = int(h * g.uniform(0.30, 0.38)), (w - fw) // 2
        img[y0:y0 + fh, x0:x0 + fw] = _photo_block(g, fh, fw)
        title = _text_mask(g, h, w, (px(250), px(700)), (px(220), w - px(220)), px(95), px(150), px(70), px(12),
                           density=0.5, para_p=0.0)
        author = _text_mask(g, h, w, (h - px(330), h - px(200)), (px(500), w - px(500)), px(40), px(70), px(30),
                            px(5), para_p=0.0)
        lum = float(0.299 * top[0] + 0.587 * top[1] + 0.114 * top[2])
        img[title | author] = (np.array([245.0, 240.0, 225.0], np.float32) if lum < 128
                               else np.array([25.0, 25.0, 30.0], np.float32))
    img += 2.5 * g.standard_normal((h, w, 1), dtype=np.float32)   # paper grain / sensor noise (luma)
    img += 1.0 * g.standard_normal((h, w, 3), dtype=np.float32)   # chroma noise
    return np.clip(img, 0, 255).astype(np.uint8)


def to_tensor(img224):
    """PIL RGB 224x224 -> float32 NCHW, ImageNet-normalised (the model input)."""
    a = np.asarray(img224, dtype=np.float32) * (1.0 / 255.0)
    a = (a - MEAN) / STD
    return np.ascontiguousarray(a.transpose(2, 0, 1)[None])


def small_scan_tensors(stream, n):
    """n model-ready tensors from reduced-size synthetic scans (pages and covers alternate)."""
    g = rng(stream)
    out = []
    for i in range(n):
        arr = synth_scan(g, 640, 480, "page" if i % 2 == 0 else "cover")
        out.append(to_tensor(Image.fromarray(arr).resize((224, 224), Image.Resampling.BILINEAR)))
    return out


# ----------------------------------------------------------------------------------- export + quantisation
def export_onnx(model, path, dynamic):
    kw = {"dynamic_axes": {"input": {0: "batch"}, "logits": {0: "batch"}}} if dynamic else {}
    with warnings.catch_warnings():
        warnings.simplefilter("ignore")
        # dynamo=False: legacy TorchScript exporter (the dynamo exporter needs onnxscript, not installed here)
        torch.onnx.export(model, (torch.zeros(1, 3, 224, 224),), str(path), opset_version=17,
                          input_names=["input"], output_names=["logits"], do_constant_folding=True,
                          dynamo=False, **kw)
    onnx.checker.check_model(str(path))


class ScanCalibrationReader(CalibrationDataReader):
    """Feeds synthetic scan-like 224x224 tensors (batch 1) to the static INT8 calibrator."""

    def __init__(self, tensors):
        self._it = iter(tensors)

    def get_next(self):
        x = next(self._it, None)
        return None if x is None else {"input": x}


def make_session(path, threads):
    so = ort.SessionOptions()
    so.intra_op_num_threads = threads
    so.inter_op_num_threads = 1
    so.execution_mode = ort.ExecutionMode.ORT_SEQUENTIAL
    so.graph_optimization_level = ort.GraphOptimizationLevel.ORT_ENABLE_ALL
    so.log_severity_level = 3
    return ort.InferenceSession(str(path), so, providers=["CPUExecutionProvider"])


def quantize_int8(fp32_path, int8_path, calib, smoke_x):
    """Static QDQ INT8 (preferred); falls back to quantize_dynamic if static quantisation fails."""
    info = {"notes": []}
    pre = TMP_DIR / (fp32_path.stem + "_pre.onnx")
    try:
        quant_pre_process(str(fp32_path), str(pre), skip_symbolic_shape=False)
        src, info["pre_process"] = pre, "quant_pre_process (shape inference + basic graph optimisation)"
    except Exception as e:  # pragma: no cover - recorded, not hidden
        src, info["pre_process"] = fp32_path, "skipped"
        info["notes"].append(f"quant_pre_process failed: {type(e).__name__}: {e}"[:300])
    try:
        quantize_static(str(src), str(int8_path), ScanCalibrationReader(calib), quant_format=QuantFormat.QDQ,
                        per_channel=True, activation_type=QuantType.QInt8, weight_type=QuantType.QInt8,
                        calibrate_method=CalibrationMethod.MinMax)
        make_session(int8_path, 1).run(None, {"input": smoke_x})
        info["method"] = "static"
        info["detail"] = (f"static QDQ, signed INT8 activations and weights (S8S8), per-channel weights, "
                          f"MinMax calibration on {len(calib)} synthetic scan images")
    except Exception as e:  # pragma: no cover - fallback path, recorded
        info["notes"].append(f"static quantisation failed -> quantize_dynamic: {type(e).__name__}: {e}"[:300])
        quantize_dynamic(str(src), str(int8_path), weight_type=QuantType.QInt8, per_channel=True)
        make_session(int8_path, 1).run(None, {"input": smoke_x})
        info["method"] = "dynamic"
        info["detail"] = "quantize_dynamic: INT8 weights, activations quantised at run time"
    ops = Counter(n.op_type for n in onnx.load(str(int8_path)).graph.node)
    info["int8_graph_ops"] = dict(sorted(ops.items(), key=lambda kv: (-kv[1], kv[0])))
    return info


# ----------------------------------------------------------------------------------------------- timing
def time_runs(sess, x, warmup, runs):
    """Wall-clock ms per sess.run() call (perf_counter_ns), after warm-up."""
    feed = {sess.get_inputs()[0].name: x}
    for _ in range(warmup):
        sess.run(None, feed)
    out = np.empty(runs)
    for i in range(runs):
        t0 = time.perf_counter_ns()
        sess.run(None, feed)
        out[i] = (time.perf_counter_ns() - t0) / 1e6
    return out


def interleaved_latency(sessions, x, warmup, runs, blocks, rewarm):
    """Warm up every session, then time `runs` calls per session in `blocks` interleaved blocks.

    Alternating the configuration order block by block spreads background load and thermal drift on a shared,
    fanless laptop evenly over all configurations, so FP32-vs-INT8 ratios are not biased by when a run happened.
    """
    keys = list(sessions)
    for k in keys:
        time_runs(sessions[k], x, warmup, 0)
    per_block = runs // blocks
    out = {k: [] for k in keys}
    for b in range(blocks):
        for k in (keys if b % 2 == 0 else keys[::-1]):
            out[k].append(time_runs(sessions[k], x, rewarm, per_block))
    return {k: np.concatenate(v) for k, v in out.items()}


class ContentionMonitor:
    """Samples other processes' CPU use every `interval` s while the benchmark runs.

    Records aggregate numbers only (CPU% of other processes using >= 50 % of a core) plus the names of other
    simulation scripts of this project (sims/*.py); no other process names are stored.
    """

    def __init__(self, interval=2.0):
        self.interval, self.busy, self.sims = interval, [], set()
        self._stop = threading.Event()
        self._thread = threading.Thread(target=self._run, daemon=True)
        self._own = pathlib.Path(__file__).name

    def _run(self):
        me = os.getpid()
        while not self._stop.is_set():
            try:
                out = subprocess.run(["ps", "-Ao", "pid=,pcpu=,args="], capture_output=True, text=True,
                                     timeout=5).stdout
            except Exception:  # pragma: no cover - monitoring must never break the benchmark
                out = ""
            busy = 0.0
            for line in out.splitlines():
                try:
                    pid, pcpu, args = line.split(None, 2)
                    pid, pcpu = int(pid), float(pcpu)
                except ValueError:
                    continue                                  # wrapped or malformed ps line
                if pid == me:
                    continue
                if pcpu >= 50:
                    busy += pcpu
                toks = args.split()
                if (len(toks) > 1 and "python" in toks[0].rsplit("/", 1)[-1] and toks[1].endswith(".py")
                        and "sims/" in toks[1] and not toks[1].endswith(self._own)):
                    self.sims.add(toks[1].rsplit("/", 1)[-1])
            if out:
                self.busy.append(busy)
            self._stop.wait(self.interval)

    def __enter__(self):
        self._thread.start()
        return self

    def __exit__(self, *exc):
        self._stop.set()
        self._thread.join(timeout=10)

    def summary(self):
        b = np.array(self.busy) if self.busy else np.zeros(1)
        return {"samples": len(self.busy), "interval_s": self.interval,
                "other_busy_cpu_pct_max": round(float(b.max()), 1), "other_busy_cpu_pct_mean": round(float(b.mean()), 1),
                "other_sims_seen": sorted(self.sims)}


def internet_sockets_open():
    """Number of internet sockets this process holds right now (lsof, local only) - evidence of no network use."""
    try:
        out = subprocess.run(["lsof", "-a", "-i", "-p", str(os.getpid())], capture_output=True, text=True,
                             timeout=20).stdout
        return max(0, len(out.strip().splitlines()) - 1) if out.strip() else 0
    except Exception:  # pragma: no cover
        return None


def summ(a, digits=3):
    a = np.asarray(a, float)
    return {"median": round(float(np.median(a)), digits), "p95": round(float(np.percentile(a, 95)), digits),
            "p99": round(float(np.percentile(a, 99)), digits), "mean": round(float(a.mean()), digits),
            "min": round(float(a.min()), digits), "max": round(float(a.max()), digits), "n": int(a.size)}


def bench_preprocessing():
    """PIL timings on full-size synthetic scans (ms). Returns raw samples + synthetic JPEG sizes (KB).

    All scans are generated (and JPEG-encoded) before any timing, and every operation gets one untimed warm-up call
    per image, so allocation churn from building the synthetic images does not leak into the timed calls.
    """
    g = rng("s3_scans")
    scans = []
    for i in range(N_SCANS):
        im = Image.fromarray(synth_scan(g, SCAN_H, SCAN_W, "page" if i % 2 == 0 else "cover"))
        buf = io.BytesIO()
        im.save(buf, "JPEG", quality=JPEG_Q)
        scans.append((im, buf.getvalue()))
    t = {k: [] for k in ("resize", "normalise", "jpeg_encode_224", "jpeg_decode_224", "decode_raw_resize")}
    raw_kb = [len(raw) / 1000 for _, raw in scans]
    small_kb = []

    def clock(fn, reps, key, warm=1):
        res = None
        for _ in range(warm):                        # untimed warm-up for this image
            res = fn()
        for _ in range(reps):
            t0 = time.perf_counter_ns()
            res = fn()
            t[key].append((time.perf_counter_ns() - t0) / 1e6)
        return res

    for im, raw in scans:
        r = clock(lambda: im.resize((224, 224), Image.Resampling.BILINEAR), 5, "resize")
        clock(lambda: to_tensor(r), 10, "normalise")

        def enc():
            b = io.BytesIO()
            r.save(b, "JPEG", quality=JPEG_Q)
            return b.getvalue()
        small = clock(enc, 10, "jpeg_encode_224")
        small_kb.append(len(small) / 1000)
        clock(lambda: Image.open(io.BytesIO(small)).convert("RGB"), 10, "jpeg_decode_224")
        clock(lambda: Image.open(io.BytesIO(raw)).convert("RGB").resize((224, 224), Image.Resampling.BILINEAR),
              3, "decode_raw_resize")
    return {k: np.array(v) for k, v in t.items()}, np.array(raw_kb), np.array(small_kb)


# ------------------------------------------------------------------------------------------- Monte Carlo
def lognormal(g, median, sigma, n):
    return median * np.exp(sigma * g.standard_normal(n))


def boot(g, samples, n):
    """Resample measured timings (keeps their median and run-to-run jitter)."""
    return g.choice(np.asarray(samples, float), size=n, replace=True)


def simulate_outages(g, n_months, per_month, dur_med, dur_sigma, images_per_day, kb_raw, kb_small, drain_mbps):
    """WAN outages: Poisson count per month, lognormal durations (min); scans arrive uniformly over 24 h."""
    n_out = g.poisson(per_month, n_months)
    month_of = np.repeat(np.arange(n_months), n_out)
    dur = lognormal(g, dur_med, dur_sigma, month_of.size)                    # minutes
    month_min = DAYS_PER_MONTH * 1440
    down = np.minimum(np.bincount(month_of, weights=dur, minlength=n_months), month_min)
    n_img = g.poisson(images_per_day / 1440.0 * dur)                         # scans submitted while WAN is down
    hit = np.bincount(month_of, weights=n_img, minlength=n_months)
    # Store-and-forward (FIFO): wait for the WAN to return, then for its turn in the backlog upload.
    out_id = np.repeat(np.arange(dur.size), n_img)
    t_arr = g.random(out_id.size) * dur[out_id]
    order = np.lexsort((t_arr, out_id))
    out_id, t_arr = out_id[order], t_arr[order]
    start = np.concatenate([[0], np.cumsum(n_img)[:-1]])
    pos = np.arange(out_id.size) - start[out_id] + 1                        # 1-based place in the backlog
    wait = dur[out_id] - t_arr
    res = {"months_simulated": n_months, "outages_simulated": int(dur.size),
           "outages_per_month_mean": round(float(n_out.mean()), 3),
           "months_with_outage_pct": round(100 * float((n_out > 0).mean()), 2),
           "outage_duration_min": summ(dur, 1),
           "downtime_min_per_month": summ(down, 1),
           "wan_availability_pct": round(100 * (1 - float(down.mean()) / month_min), 3),
           "scans_per_month": int(images_per_day * DAYS_PER_MONTH),
           "scans_hit_per_month_C_D": summ(hit, 1),
           "scans_hit_pct_of_month_C_D": round(100 * float(hit.mean()) / (images_per_day * DAYS_PER_MONTH), 3),
           "scans_hit_per_month_A_B": 0,
           "drain_rate_mbps": drain_mbps, "backlog_mb_per_outage": {}, "backlog_drain_s_per_outage": {},
           "queued_scan_extra_delay_min": {}}
    for k, kb in (("C", kb_raw), ("D", kb_small)):
        tx_min = kb * 8 / drain_mbps / 1000 / 60                               # minutes per queued scan
        res["backlog_mb_per_outage"][k] = summ(n_img * kb / 1000, 1)
        res["backlog_drain_s_per_outage"][k] = summ(n_img * tx_min * 60, 1)
        res["queued_scan_extra_delay_min"][k] = summ(wait + pos * tx_min, 1) if out_id.size else None
    return res


# --------------------------------------------------------------------------------------------- figures
def fmt_ms(v):
    return f"{v / 1000:.1f} s" if v >= 1000 else (f"{v:.0f} ms" if v >= 10 else f"{v:.1f} ms")


def fig_latency(stats):
    plt = style()
    from matplotlib.patches import Patch, Rectangle
    from matplotlib.ticker import NullFormatter
    tier_col = {"device": PALETTE["device"], "edge": PALETTE["edge"], "cloud": PALETTE["cloud"]}
    fig, ax = plt.subplots(figsize=(7.5, 4.0))
    fig.subplots_adjust(left=0.27, right=0.76, top=0.80, bottom=0.21)
    order = list(SCEN)
    ypos = {k: len(order) - 1 - i for i, k in enumerate(order)}           # A on top
    for k in order:
        st, y, col = stats[k], ypos[k], tier_col[SCEN[k]["tier"]]
        ax.plot([st["p5"], st["p95"]], [y, y], color=col, lw=1.4, zorder=2)
        for v in (st["p5"], st["p95"]):
            ax.plot([v, v], [y - 0.12, y + 0.12], color=col, lw=1.4, zorder=2)
        rec = k == RECOMMENDED
        ax.add_patch(Rectangle((st["p25"], y - 0.28), st["p75"] - st["p25"], 0.56, facecolor=col, alpha=0.30,
                               edgecolor=PALETTE["red"] if rec else col, lw=2.2 if rec else 1.0, zorder=3))
        ax.plot([st["p50"]] * 2, [y - 0.28, y + 0.28], color=col, lw=2.8, zorder=4, solid_capstyle="butt")
        ax.plot(st["p99"], y, marker="D", ms=4.2, color=col, zorder=4)
        if rec:
            ax.text(st["p99"] * 1.18, y, "← our design", va="center", fontsize=9, color=PALETTE["red"],
                    fontweight="bold")
        ax.text(1.03, y, f"{fmt_ms(st['p50'])}  ·  {fmt_ms(st['p95'])}  ·  {fmt_ms(st['p99'])}",
                transform=ax.get_yaxis_transform(), va="center", fontsize=9,
                color=PALETTE["red"] if rec else PALETTE["ink"], fontweight="bold" if rec else "normal")
    ax.text(1.03, len(order) - 0.45, "p50  ·  p95  ·  p99", transform=ax.get_yaxis_transform(), va="center",
            fontsize=8.5, color=PALETTE["slate"])
    ax.set_xscale("log")
    lo = min(stats[k]["p5"] for k in order) / 1.7
    hi = max(stats[k]["p99"] for k in order) * 1.7
    ax.set_xlim(lo, hi)
    ticks = [t for t in (1, 3, 10, 30, 100, 300, 1000, 3000, 10000, 30000, 100000) if lo <= t <= hi]
    ax.set_xticks(ticks)
    ax.set_xticklabels([f"{t / 1000:g} s" if t >= 1000 else f"{t:g} ms" for t in ticks])
    ax.xaxis.set_minor_formatter(NullFormatter())
    ax.set_yticks([ypos[k] for k in order])
    ax.set_yticklabels([SCEN[k]["tick"] for k in order])
    for lbl, k in zip(ax.get_yticklabels(), order):
        if k == RECOMMENDED:
            lbl.set_color(PALETTE["red"])
            lbl.set_fontweight("bold")
    ax.set_ylim(-0.6, len(order) - 0.4)
    ax.grid(axis="y", visible=False)
    ax.set_xlabel("End-to-end latency per scan (log scale)")
    fig.suptitle("LibraryVision: latency per scan, edge vs cloud", x=0.01, ha="left", fontweight="bold",
                 fontsize=12.5)
    handles = [Patch(facecolor=tier_col[t], alpha=0.45, edgecolor=tier_col[t], label=lab)
               for t, lab in (("device", "Device"), ("edge", "Campus edge"), ("cloud", "Cloud"))]
    fig.legend(handles=handles, loc="upper left", bbox_to_anchor=(0.01, 0.925), ncol=3, fontsize=8.8,
               handlelength=1.3, columnspacing=1.2)
    fig.text(0.01, 0.015, "Box p25–p75, thick line median, whiskers p5–p95, diamond p99 · 10,000 simulated scans "
             "per option\nCompute measured on a MacBook Air M2 laptop; network modelled (assumption); Pi-5 factor and "
             "cloud GPU time illustrative.", fontsize=7.4, color=PALETTE["slate"], va="bottom")
    savefig(fig, "s3_latency_scenarios")
    plt.close(fig)


def fig_int8(models_res):
    plt = style()
    from matplotlib.patches import Patch
    fig, axes = plt.subplots(1, 2, figsize=(7.5, 4.0))
    fig.subplots_adjust(left=0.09, right=0.99, top=0.74, bottom=0.21, wspace=0.26)
    x = np.arange(2)
    w = 0.36
    for ax, (mkey, (disp, _)) in zip(axes, MODELS.items()):
        r = models_res[mkey]
        med = {p: [r["latency_ms"][p][str(th)]["median"] for th in THREADS] for p in ("fp32", "int8")}
        p95 = {p: [r["latency_ms"][p][str(th)]["p95"] for th in THREADS] for p in ("fp32", "int8")}
        top = max(max(p95["fp32"]), max(p95["int8"]))
        for off, p, col in ((-w / 2 - 0.01, "fp32", PALETTE["slate"]), (w / 2 + 0.01, "int8", PALETTE["red"])):
            ax.bar(x + off, med[p], w, color=col, zorder=3)
            ax.errorbar(x + off, med[p], yerr=[np.zeros(2), np.array(p95[p]) - np.array(med[p])], fmt="none",
                        ecolor=PALETTE["ink"], elinewidth=0.9, capsize=2.5, zorder=4)
            for xi, m, q in zip(x + off, med[p], p95[p]):
                ax.text(xi, max(m, q) + top * 0.025, f"{m:.1f}" if m < 100 else f"{m:.0f}", ha="center",
                        va="bottom", fontsize=8.8, color=PALETTE["red"] if p == "int8" else PALETTE["ink"])
        for xi, th in zip(x, THREADS):
            sp = r["speedup_int8_vs_fp32"][str(th)]
            ax.text(xi, top * 1.17, f"INT8 {sp:.1f}× faster" if sp >= 1 else f"INT8 {1 / sp:.1f}× slower",
                    ha="center", fontsize=8.8, fontweight="bold",
                    color=PALETTE["red"] if sp >= 1 else PALETTE["fail"])
        ax.set_ylim(0, top * 1.32)
        ax.set_xticks(x)
        ax.set_xticklabels(["1 thread\n(edge device proxy)", "4 threads\n(edge server proxy)"], fontsize=9)
        ax.grid(axis="x", visible=False)
        ax.set_title(disp, fontsize=11.5, pad=16)
        mb = r["file_mb"]
        ax.text(0.5, 1.015, f"model file FP32 {mb['fp32_static']:.1f} MB → INT8 {mb['int8_static']:.1f} MB",
                transform=ax.transAxes, ha="center", va="bottom", fontsize=8.8, color=PALETTE["slate"])
    axes[0].set_ylabel("Batch-1 latency, median (ms)")
    fig.suptitle("INT8 vs FP32 inference on CPU (onnxruntime)", x=0.01, ha="left", fontweight="bold",
                 fontsize=12.5)
    fig.legend(handles=[Patch(color=PALETTE["slate"], label="FP32"),
                        Patch(color=PALETTE["red"], label="INT8 (our edge choice)")],
               loc="upper right", bbox_to_anchor=(0.99, 0.995), ncol=2, fontsize=9)
    fig.text(0.01, 0.015, f"Median of {RUNS} runs after {WARMUP} warm-up runs, interleaved in {BLOCKS} blocks; whisker "
             f"= p95. Measured on a MacBook Air M2 laptop (local),\nonnxruntime CPUExecutionProvider. Random weights "
             f"(weights=None): timing only, accuracy not evaluated.", fontsize=7.4, color=PALETTE["slate"], va="bottom")
    savefig(fig, "s3_int8_speedup")
    plt.close(fig)


# ------------------------------------------------------------------------------------------------- main
def main():
    t_all = time.perf_counter()
    cfg = load_assumptions()
    net, imgs = cfg["network"], cfg["images"]
    for old in OUT_DIR.glob("*.onnx"):          # only this script's own artifacts
        old.unlink()
    step_s = {}

    # 1) synthetic inputs ------------------------------------------------------------------------------------
    with Timer() as tm:
        calib = small_scan_tensors("s3_calib_images", N_CALIB)
        x1 = small_scan_tensors("s3_bench_input", 1)[0]
        fid = small_scan_tensors("s3_fidelity", N_FIDELITY)
        xb32 = np.concatenate(calib[:B32], axis=0)
    step_s["synthetic_inputs"] = round(tm.s, 2)

    # 2) export FP32 ONNX (static batch-1 + dynamic batch) and quantise to INT8 ------------------------------------
    torch_seed = int(rng("s3_torch_init").integers(0, 2**31 - 1))
    paths, models_res = {}, {}
    with Timer() as tm:
        for mkey, (disp, ctor) in MODELS.items():
            torch.manual_seed(torch_seed)
            model = ctor(weights=None).eval()
            n_params = sum(p.numel() for p in model.parameters())
            p = {"fp32": {"static": OUT_DIR / f"{mkey}_fp32_b1.onnx", "dynamic": OUT_DIR / f"{mkey}_fp32_dynbatch.onnx"},
                 "int8": {"static": OUT_DIR / f"{mkey}_int8_b1.onnx", "dynamic": OUT_DIR / f"{mkey}_int8_dynbatch.onnx"}}
            export_onnx(model, p["fp32"]["static"], dynamic=False)
            export_onnx(model, p["fp32"]["dynamic"], dynamic=True)
            q_static = quantize_int8(p["fp32"]["static"], p["int8"]["static"], calib, x1)
            q_dyn = quantize_int8(p["fp32"]["dynamic"], p["int8"]["dynamic"], calib, x1)
            paths[mkey] = p
            models_res[mkey] = {
                "display": disp, "params_million": round(n_params / 1e6, 3),
                "file_mb": {f"{pr}_{sh}": round(p[pr][sh].stat().st_size / 1e6, 2) for pr in p for sh in p[pr]},
                "sha256_12": {f"{pr}_{sh}": file_sha256(p[pr][sh]) for pr in p for sh in p[pr]},
                "quantization": {"batch1_model": q_static, "dynamic_batch_model": q_dyn},
            }
    step_s["export_and_quantize"] = round(tm.s, 2)

    # 3) onnxruntime CPU benchmarks ---------------------------------------------------------------------------
    load_before = [round(v, 2) for v in os.getloadavg()]
    monitor = ContentionMonitor().__enter__()
    # health probe: the same 4-thread workload before and after the benchmark phase (detects contention/throttling)
    probe = make_session(paths["resnet50"]["int8"]["static"], 4)
    probe_before = float(np.median(time_runs(probe, x1, 5, 30)))
    with Timer() as tm:
        sessions = {(m, pr, th): make_session(paths[m][pr]["static"], th)
                    for m in MODELS for pr in ("fp32", "int8") for th in THREADS}
        lat = interleaved_latency(sessions, x1, WARMUP, RUNS, BLOCKS, REWARM)
        del sessions
        sessions = {(m, pr): make_session(paths[m][pr]["dynamic"], 4) for m in MODELS for pr in ("fp32", "int8")}
        tbs = interleaved_latency(sessions, xb32, B32_WARMUP, B32_RUNS, B32_BLOCKS, B32_REWARM)
        del sessions
        thr = {k: {"batch": B32, "threads": 4, "batch_ms": summ(tb, 2),
                   "img_per_s_median": round(B32 / (np.median(tb) / 1000), 1),
                   "img_per_s_mean": round(B32 * tb.size / (tb.sum() / 1000), 1)} for k, tb in tbs.items()}
    step_s["onnxruntime_benchmarks"] = round(tm.s, 2)
    probe_after = float(np.median(time_runs(probe, x1, 5, 30)))
    del probe
    load_after = [round(v, 2) for v in os.getloadavg()]

    slow = imgs["pi5_slowdown_vs_laptop_1thread"]["value"]
    for mkey in MODELS:
        r = models_res[mkey]
        r["latency_ms"] = {prec: {str(th): summ(lat[(mkey, prec, th)]) for th in THREADS} for prec in ("fp32", "int8")}
        r["speedup_int8_vs_fp32"] = {str(th): round(r["latency_ms"]["fp32"][str(th)]["median"]
                                                    / r["latency_ms"]["int8"][str(th)]["median"], 2) for th in THREADS}
        r["throughput_b32_4threads"] = {prec: thr[(mkey, prec)] for prec in ("fp32", "int8")}
        r["throughput_gain_int8"] = round(thr[(mkey, "int8")]["img_per_s_median"]
                                          / thr[(mkey, "fp32")]["img_per_s_median"], 2)
        r["pi5_projection_ms_illustrative"] = {
            prec: round(r["latency_ms"][prec]["1"]["median"] * slow, 2) for prec in ("fp32", "int8")}
        # sanity check only: does the INT8 graph compute (roughly) the same function as FP32 on scan-like inputs?
        s_fp, s_i8 = make_session(paths[mkey]["fp32"]["static"], 4), make_session(paths[mkey]["int8"]["static"], 4)
        cos, rel, agree, norms = [], [], [], []
        for x in fid:
            a = s_fp.run(None, {"input": x})[0].ravel().astype(np.float64)
            b = s_i8.run(None, {"input": x})[0].ravel().astype(np.float64)
            na, nb = float(np.linalg.norm(a)), float(np.linalg.norm(b))
            if na > 0 and nb > 0:  # no epsilon: untrained nets can have tiny logits
                cos.append(float(a @ b) / (na * nb))
                rel.append(float(np.linalg.norm(a - b)) / na)
            agree.append(int(a.argmax() == b.argmax()))
            norms.append(na)
        note = "Sanity check of the quantised graph only. Random weights: says nothing about real accuracy."
        if float(np.median(norms)) < 1e-3:
            note += (" The untrained network has vanishing activations (tiny FP32 logits, BatchNorm is identity in "
                     "eval mode before training); this does not change timing.")
        r["int8_output_sanity_check"] = {
            "cosine_similarity_mean": round(float(np.mean(cos)), 4) if cos else None,
            "cosine_similarity_min": round(float(min(cos)), 4) if cos else None,
            "relative_l2_error_mean": round(float(np.mean(rel)), 4) if rel else None,
            "fp32_logit_l2_norm_median": float(f"{np.median(norms):.3e}"),
            "top1_agreement": f"{sum(agree)}/{len(agree)}", "n_images": len(fid), "note": note}

    # 4) PIL preprocessing timings ------------------------------------------------------------------------------
    with Timer() as tm:
        pre, raw_kb, small_kb = bench_preprocessing()
    step_s["pil_preprocessing"] = round(tm.s, 2)
    monitor.__exit__(None, None, None)            # monitor covered the onnxruntime and PIL timing phases

    # 5) Monte Carlo end-to-end latency -------------------------------------------------------------------------
    rc, rl, up = (net["rtt_campus_to_cloud_ms"]["value"], net["rtt_lan_edge_ms"]["value"],
                  net["uplink_per_device_mbps"]["value"])
    assert rc["dist"] == rl["dist"] == up["dist"] == "lognormal"
    sig_rc = math.log(rc["p95"] / rc["median"]) / Z95
    sig_rl = math.log(rl["p95"] / rl["median"]) / Z95
    sig_up = math.log(up["median"] / up["p95_low"]) / Z95     # p95_low = 5th percentile (95 % of draws are faster)
    lan = net["lan_mbps"]["value"]
    kb_raw, kb_small = imgs["raw_scan_kb"]["value"], imgs["edge_resized_kb"]["value"]
    gpu_ms = imgs["cloud_gpu_cnn_latency_ms"]["value"]
    i8_1t, i8_4t = lat[(EDGE_MODEL, "int8", 1)], lat[(EDGE_MODEL, "int8", 4)]
    n = N_MC
    z = np.zeros(n)
    comps = {}
    g = rng("s3_mc_A")
    comps["A"] = {"device_preprocessing": (boot(g, pre["resize"], n) + boot(g, pre["normalise"], n)) * slow,
                  "upload_transfer": z, "network_rtt": z, "server_preprocessing": z,
                  "inference": boot(g, i8_1t, n) * slow}
    g = rng("s3_mc_B")
    comps["B"] = {"device_preprocessing": (boot(g, pre["resize"], n) + boot(g, pre["jpeg_encode_224"], n)) * slow,
                  "upload_transfer": np.full(n, kb_small * 8 / lan),
                  "network_rtt": lognormal(g, rl["median"], sig_rl, n),
                  "server_preprocessing": boot(g, pre["jpeg_decode_224"], n) + boot(g, pre["normalise"], n),
                  "inference": boot(g, i8_4t, n)}
    g = rng("s3_mc_C")
    comps["C"] = {"device_preprocessing": z,
                  "upload_transfer": kb_raw * 8 / lognormal(g, up["median"], sig_up, n),
                  "network_rtt": lognormal(g, rc["median"], sig_rc, n),
                  "server_preprocessing": boot(g, pre["decode_raw_resize"], n) + boot(g, pre["normalise"], n),
                  "inference": np.full(n, gpu_ms)}
    g = rng("s3_mc_D")
    comps["D"] = {"device_preprocessing": (boot(g, pre["resize"], n) + boot(g, pre["jpeg_encode_224"], n)) * slow,
                  "upload_transfer": kb_small * 8 / lognormal(g, up["median"], sig_up, n),
                  "network_rtt": lognormal(g, rc["median"], sig_rc, n),
                  "server_preprocessing": boot(g, pre["jpeg_decode_224"], n) + boot(g, pre["normalise"], n),
                  "inference": np.full(n, gpu_ms)}
    totals = {k: sum(comps[k].values()) for k in SCEN}
    pct_grid = np.arange(0, 101)
    stats, quantiles = {}, {}
    for k, v in totals.items():
        stats[k] = {f"p{q}": round(float(np.percentile(v, q)), 2) for q in (1, 5, 25, 50, 75, 95, 99)}
        stats[k]["mean"] = round(float(v.mean()), 2)
        quantiles[k] = [round(float(q), 2) for q in np.percentile(v, pct_grid)]
    comp_means = {k: {c: round(float(comps[k][c].mean()), 3) for c in COMPONENTS} for k in SCEN}
    # sensitivity: same random draws, upload size = median size of our synthetic scans instead of the assumption
    sens = {"note": ("same Monte Carlo draws; only the uploaded size changes to the median JPEG size of the "
                     "synthetic scans (q" + str(JPEG_Q) + ")"), "label": MODELLED}
    for k, kb_assumed, kb_syn in (("C", kb_raw, float(np.median(raw_kb))), ("D", kb_small, float(np.median(small_kb)))):
        alt = totals[k] + comps[k]["upload_transfer"] * (kb_syn / kb_assumed - 1.0)
        sens[k] = {"upload_kb": round(kb_syn, 1), "assumed_kb": kb_assumed,
                   **{f"p{q}_ms": round(float(np.percentile(alt, q)), 1) for q in (50, 95, 99)}}
    sens["C"]["C_over_B_p50"] = round(sens["C"]["p50_ms"] / stats["B"]["p50"], 1)

    # 6) bandwidth + WAN outages ----------------------------------------------------------------------------
    per_day = imgs["images_per_day"]["value"]
    wan_kb = {"A": 0.0, "B": 0.0, "C": float(kb_raw), "D": float(kb_small)}
    bw = {}
    for k in SCEN:
        mb_day = per_day * wan_kb[k] / 1000
        bw[k] = {"wan_upload_kb_per_scan": wan_kb[k], "wan_upstream_mb_per_day": round(mb_day, 1),
                 "wan_upstream_gb_per_month": round(mb_day * DAYS_PER_MONTH / 1000, 2),
                 "avg_mbps_over_24h": round(mb_day * 8 / 86400, 4),
                 "avg_mbps_over_scanning_hours": round(mb_day * 8 / (SCAN_HOURS_PER_DAY * 3600), 4),
                 "share_of_campus_uplink_pct_during_scanning_hours":
                     round(100 * mb_day * 8 / (SCAN_HOURS_PER_DAY * 3600) / CAMPUS_UPLINK_MBPS, 3),
                 "lan_mb_per_day_to_edge": round(per_day * kb_small / 1000, 1) if k == "B" else 0.0}
    od = net["wan_outage_duration_min"]["value"]
    assert od["dist"] == "lognormal"
    sig_od = math.log(od["p95"] / od["median"]) / Z95
    outage = simulate_outages(rng("s3_outages"), N_MONTHS, net["wan_outages_per_month"]["value"], od["median"],
                              sig_od, per_day, kb_raw, kb_small, up["median"])

    # 7) tables -------------------------------------------------------------------------------------------------
    rows = []
    for k, sc in SCEN.items():
        rows.append({
            "scenario": k, "name": sc["name"], "tier": sc["tier"], "inference_runs_on": sc["where"],
            "our_design": "yes" if k == RECOMMENDED else "no",
            "p50_ms": stats[k]["p50"], "p95_ms": stats[k]["p95"], "p99_ms": stats[k]["p99"], "mean_ms": stats[k]["mean"],
            **{f"mean_{c}_ms": round(comp_means[k][c], 2) for c in COMPONENTS},
            "wan_upload_kb_per_scan": wan_kb[k], "wan_upstream_mb_per_day": bw[k]["wan_upstream_mb_per_day"],
            "works_during_wan_outage": "no" if sc["needs_wan"] else "yes",
            "scans_hit_per_month_by_wan_outages_mean": (outage["scans_hit_per_month_C_D"]["mean"] if sc["needs_wan"]
                                                       else 0),
            "label": "modelled: laptop-measured compute x illustrative factors + modelled network",
        })
    df_s = pd.DataFrame(rows)
    df_s.to_csv(TABLES / "s3_scenarios.csv", index=False)
    mrows = []
    for mkey, r in models_res.items():
        for prec in ("fp32", "int8"):
            q = r["quantization"]["batch1_model"]
            mrows.append({
                "model": r["display"], "precision": prec.upper(),
                "quantization": "-" if prec == "fp32" else q["detail"],
                "params_million": r["params_million"],
                "file_mb_batch1": r["file_mb"][f"{prec}_static"], "file_mb_dynamic_batch": r["file_mb"][f"{prec}_dynamic"],
                "latency_1t_median_ms": r["latency_ms"][prec]["1"]["median"], "latency_1t_p95_ms": r["latency_ms"][prec]["1"]["p95"],
                "latency_4t_median_ms": r["latency_ms"][prec]["4"]["median"], "latency_4t_p95_ms": r["latency_ms"][prec]["4"]["p95"],
                "speedup_vs_fp32_1t": 1.0 if prec == "fp32" else r["speedup_int8_vs_fp32"]["1"],
                "speedup_vs_fp32_4t": 1.0 if prec == "fp32" else r["speedup_int8_vs_fp32"]["4"],
                "throughput_b32_4t_img_per_s": r["throughput_b32_4threads"][prec]["img_per_s_median"],
                "pi5_projection_ms_illustrative": r["pi5_projection_ms_illustrative"][prec],
                "label": MEASURED + " (pi5 column: x illustrative slowdown)",
            })
    df_m = pd.DataFrame(mrows)
    df_m.to_csv(TABLES / "s3_models.csv", index=False)

    # 8) figures -------------------------------------------------------------------------------------------------
    with Timer() as tm:
        fig_latency(stats)
        fig_int8(models_res)
    step_s["figures"] = round(tm.s, 2)

    # 9) key findings (numbers come from this run) -------------------------------------------------------------
    mn, rn = models_res[EDGE_MODEL], models_res["resnet50"]
    S = stats
    prep_dev = comp_means["A"]["device_preprocessing"]
    big_A = max(COMPONENTS, key=lambda c: comp_means["A"][c])
    big_B = max(COMPONENTS, key=lambda c: comp_means["B"][c])
    if big_A == big_B == "device_preprocessing":
        ab_tail = (f"In both, resizing the 2400x3200 scan on the Pi-5-class scanner (~{prep_dev:.0f} ms) is the "
                   f"largest step, bigger than the INT8 model itself ({comp_means['A']['inference']:.1f} ms on the "
                   f"Pi-5 proxy, {comp_means['B']['inference']:.1f} ms on the edge-server proxy), so a faster "
                   f"resize on the scanner would speed up A, B and D alike.")
    else:
        ab_tail = (f"Largest step: {COMPONENTS[big_A].lower()} for A, {COMPONENTS[big_B].lower()} for B.")
    out_c = outage["backlog_mb_per_outage"]
    findings = [
        (f"Static INT8 quantisation cut MobileNetV3-small batch-1 latency on one M2 core from "
         f"{mn['latency_ms']['fp32']['1']['median']:.1f} to {mn['latency_ms']['int8']['1']['median']:.1f} ms "
         f"({mn['speedup_int8_vs_fp32']['1']:.1f}x) and the file from {mn['file_mb']['fp32_static']:.1f} to "
         f"{mn['file_mb']['int8_static']:.1f} MB; ResNet-50 went from {rn['latency_ms']['fp32']['1']['median']:.0f} to "
         f"{rn['latency_ms']['int8']['1']['median']:.0f} ms ({rn['speedup_int8_vs_fp32']['1']:.1f}x) and "
         f"{rn['file_mb']['fp32_static']:.0f} to {rn['file_mb']['int8_static']:.0f} MB."),
        (f"On-device (A) and campus-edge (B) inference are close: p50 {S['A']['p50']:.0f} vs {S['B']['p50']:.0f} ms, "
         f"p95 {S['A']['p95']:.0f} vs {S['B']['p95']:.0f} ms. " + ab_tail),
        (f"Uploading the raw {kb_raw / 1000:.1f} MB scan to a cloud GPU (C) takes {S['C']['p50'] / 1000:.2f} s at p50 "
         f"and {S['C']['p95'] / 1000:.1f} s at p95, about {S['C']['p50'] / S['B']['p50']:.0f}x the edge option, "
         f"because the per-device uplink dominates; resizing before upload (D) brings it to {S['D']['p50']:.0f} ms "
         f"p50 / {S['D']['p95']:.0f} ms p95."),
        (f"Edge preprocessing cuts upstream image traffic from {bw['C']['wan_upstream_mb_per_day'] / 1000:.1f} GB/day "
         f"(C) to {bw['D']['wan_upstream_mb_per_day']:.0f} MB/day (D), {kb_raw / kb_small:.0f}x less, for "
         f"{per_day:,} scans/day; A and B send no image bytes over the WAN. Even raw upload averages only "
         f"~{bw['C']['avg_mbps_over_scanning_hours']:.1f} Mbps over an {SCAN_HOURS_PER_DAY}-hour scanning day "
         f"({bw['C']['share_of_campus_uplink_pct_during_scanning_hours']:.1f}% of the 1 Gbps campus link), so the "
         f"cost of raw upload is per-scan latency, not link capacity."),
        (f"Across {N_MONTHS:,} simulated months the WAN was down {outage['downtime_min_per_month']['mean']:.0f} min "
         f"per month on average (p95 {outage['downtime_min_per_month']['p95']:.0f} min): C and D would fail or queue "
         f"about {outage['scans_hit_per_month_C_D']['mean']:.0f} scans per month, while A and B keep tagging. With "
         f"store-and-forward, a 95th-percentile outage leaves a {out_c['C']['p95']:.0f} MB backlog for C versus "
         f"{out_c['D']['p95']:.1f} MB for D."),
        (f"The edge server leaves headroom for larger models: ResNet-50 INT8 takes "
         f"{rn['latency_ms']['int8']['4']['median']:.1f} ms on the 4-thread edge-server proxy versus "
         f"~{rn['pi5_projection_ms_illustrative']['int8']:.0f} ms projected for the Pi-5-class scanner."),
    ]
    drift = 100 * (probe_after / probe_before - 1)
    mon = monitor.summary()
    limitations = [
        ("Random weights (weights=None) mean only timing and file size are evidence: FP32-vs-INT8 accuracy was not "
         "evaluated, and the INT8 output comparison only checks that the quantised graph reproduces the FP32 outputs."),
        (f"All compute was measured on one shared, fanless MacBook Air M2 laptop with onnxruntime CPU: a 4-thread "
         f"probe drifted {drift:+.1f}% from the start to the end of the benchmark (other busy processes averaged "
         f"{mon['other_busy_cpu_pct_mean']:.0f}% of a core"
         f"{'; other simulation scripts were running at times' if mon['other_sims_seen'] else ''}), so absolute "
         f"timings carry roughly +/-{max(5.0, abs(drift)):.0f}% uncertainty; interleaving spreads drift and "
         f"background load over the FP32 and INT8 runs, but the 4-thread figures are the most sensitive to it."),
        (f"The Pi-5 scanner is an illustrative {slow}x scaling of one M2 core (also applied to its preprocessing) and "
         f"the edge server is the same laptop at 4 threads; the INT8 speed-up relies on M2 INT8 kernels that a Pi 5 "
         f"or an x86 server may not match."),
        (f"Network time is RTT plus size/bandwidth on warm keep-alive connections (no TCP/TLS handshake or slow "
         f"start), and the cloud GPU is a constant illustrative {gpu_ms:g} ms on a warm endpoint with no cold start "
         f"or queueing, all of which favour the cloud options C and D."),
        (f"Edge and cloud CPU steps use laptop single-thread timings as proxies; our synthetic scans compressed to a "
         f"median {sens['C']['upload_kb'] / 1000:.1f} MB instead of the assumed {kb_raw / 1000:.1f} MB, which would "
         f"lower C's p50 to {sens['C']['p50_ms'] / 1000:.2f} s (still about {sens['C']['C_over_B_p50']:.0f}x the edge "
         f"option); and WAN outages assume scans arrive evenly over 24 h and ignore campus LAN, power or edge-server "
         f"failures, which would also stop B."),
    ]

    # 10) payload --------------------------------------------------------------------------------------------
    def used(section, key):
        return cfg[section][key]

    setup = {
        "models": "torchvision mobilenet_v3_small and resnet50, weights=None (random init, seeded) - timing only",
        "export": ("torch.onnx.export legacy TorchScript exporter (dynamo=False because onnxscript is not "
                   "installed), opset 17; static input 1x3x224x224 for batch-1 latency, dynamic batch axis for "
                   "throughput"),
        "quantization": ("onnxruntime.quantization.quantize_static (QDQ, S8S8, per-channel, MinMax) after "
                         "quant_pre_process; fallback quantize_dynamic if static fails (method recorded per model)"),
        "runtime": {"onnxruntime": ort.__version__, "torch": torch.__version__, "torchvision": torchvision.__version__,
                    "onnx": onnx.__version__, "provider": "CPUExecutionProvider",
                    "onnxruntime_telemetry": "disabled",
                    "session": "graph optimisation ALL, inter_op_num_threads=1, sequential; intra_op 1 or 4"},
        "benchmark_protocol": {"batch1_warmup": WARMUP, "batch1_runs": RUNS, "threads": list(THREADS),
                               "threads_meaning": {"1": "edge device proxy", "4": "campus edge server proxy"},
                               "batch1_interleaving": (f"{RUNS} timed runs per configuration in {BLOCKS} blocks of "
                                                       f"{RUNS // BLOCKS}, configuration order alternating per "
                                                       f"block, {REWARM} untimed re-warm runs per block"),
                               "batch32_warmup": B32_WARMUP, "batch32_runs": B32_RUNS, "batch32_threads": 4,
                               "batch32_interleaving": (f"{B32_BLOCKS} blocks of {B32_RUNS // B32_BLOCKS}, "
                                                        f"{B32_REWARM} untimed re-warm batch per block"),
                               "timer": "time.perf_counter_ns around InferenceSession.run"},
        "monte_carlo": {"requests_per_scenario": N_MC, "edge_model": EDGE_MODEL + " INT8 (static QDQ)",
                        "rng_streams": ["s3_torch_init", "s3_calib_images", "s3_bench_input", "s3_fidelity", "s3_scans",
                                        "s3_mc_A", "s3_mc_B", "s3_mc_C", "s3_mc_D", "s3_outages"],
                        "scenario_paths": {
                            "A": f"device: resize + normalise (x{slow}) -> INT8 1-thread inference (x{slow})",
                            "B": (f"device: resize + JPEG encode (x{slow}) -> {kb_small} KB over {lan} Mbps LAN + LAN "
                                  f"RTT -> edge: JPEG decode + normalise + INT8 4-thread inference"),
                            "C": (f"{kb_raw} KB raw JPEG over per-device uplink + cloud RTT -> cloud: decode + resize "
                                  f"+ normalise -> GPU {gpu_ms} ms"),
                            "D": (f"device: resize + JPEG encode (x{slow}) -> {kb_small} KB over per-device uplink + "
                                  f"cloud RTT -> cloud: JPEG decode + normalise -> GPU {gpu_ms} ms")}},
        "assumptions_used": {
            "network.rtt_campus_to_cloud_ms": used("network", "rtt_campus_to_cloud_ms"),
            "network.rtt_lan_edge_ms": used("network", "rtt_lan_edge_ms"),
            "network.uplink_per_device_mbps": used("network", "uplink_per_device_mbps"),
            "network.lan_mbps": used("network", "lan_mbps"),
            "network.wan_outages_per_month": used("network", "wan_outages_per_month"),
            "network.wan_outage_duration_min": used("network", "wan_outage_duration_min"),
            "images.raw_scan_kb": used("images", "raw_scan_kb"),
            "images.edge_resized_kb": used("images", "edge_resized_kb"),
            "images.images_per_day": used("images", "images_per_day"),
            "images.cloud_gpu_cnn_latency_ms": used("images", "cloud_gpu_cnn_latency_ms"),
            "images.pi5_slowdown_vs_laptop_1thread": used("images", "pi5_slowdown_vs_laptop_1thread"),
        },
        "derived_lognormal_sigma": {"rtt_cloud": round(sig_rc, 4), "rtt_lan": round(sig_rl, 4),
                                    "uplink": round(sig_up, 4), "outage_duration": round(sig_od, 4),
                                    "method": "sigma = ln(p95/median)/1.645; uplink uses ln(median/p95_low)/1.645"},
        "prices": "none used in this simulation",
        "extra_assumptions": [
            {"name": "units", "value": "1 KB = 1,000 bytes; 1 MB = 10^6 bytes; 1 Mbps = 10^6 bit/s", "status": "assumption"},
            {"name": "uplink p95_low meaning", "value": "5th percentile of per-device uplink (95 % of draws are faster)",
             "status": "assumption"},
            {"name": "device preprocessing slowdown", "value": f"resize/normalise/JPEG-encode on the scanner use the same "
             f"{slow}x Pi-5 factor as inference (same CPU)", "status": "illustrative"},
            {"name": "server-side CPU steps", "value": "JPEG decode/resize/normalise on the edge server and in the cloud "
             "take the laptop single-thread time (one edge/cloud vCPU ~ one M2 core)", "status": "assumption"},
            {"name": "connections", "value": "warm keep-alive HTTPS: network time = RTT + size/bandwidth; no TCP/TLS "
             "handshake or slow start", "status": "assumption"},
            {"name": "queueing / cold start", "value": "no queueing at edge or cloud (about 0.035 scans/s on average); "
             "warm GPU endpoint; constant GPU latency", "status": "assumption"},
            {"name": "compute sampling", "value": f"Monte Carlo compute times resampled from the {RUNS} measured runs "
             "(median = measured median); point values median x factor also reported", "status": "assumption"},
            {"name": "preprocessing", "value": f"resize to 224x224 (aspect not kept), PIL bilinear with antialias; JPEG "
             f"quality {JPEG_Q}; {N_SCANS} full-size synthetic scans (pages and covers) generated before timing, one "
             f"untimed warm-up call per operation per image", "status": "assumption"},
            {"name": "INT8 calibration", "value": f"{N_CALIB} synthetic scan-like images, MinMax", "status": "assumption"},
            {"name": "batch-32 throughput", "value": f"{B32_WARMUP} warm-up + {B32_RUNS} timed batches at 4 threads",
             "status": "assumption"},
            {"name": "interleaved timing", "value": f"timed runs split into blocks ({BLOCKS} for batch 1, {B32_BLOCKS} "
             f"for batch 32) alternating across configurations, with untimed re-warm runs per block",
             "status": "assumption"},
            {"name": "outage simulation", "value": f"{N_MONTHS:,} months of {DAYS_PER_MONTH} days; scans arrive evenly "
             f"over 24 h (Poisson, images_per_day/1440 per min); FIFO store-and-forward; backlog drains at the median "
             f"uplink ({up['median']} Mbps); outage minutes summed per month", "status": "assumption"},
            {"name": "scanning hours", "value": f"{SCAN_HOURS_PER_DAY} h/day (only for the average-Mbps context)",
             "status": "assumption"},
            {"name": "campus uplink", "value": f"{CAMPUS_UPLINK_MBPS} Mbps shared (SPEC section 1)", "status": "assumption"},
        ],
    }
    results = {
        "machine": machine_info(),
        "benchmark_conditions": {"loadavg_before": load_before, "loadavg_after": load_after,
                                 "contention_monitor": monitor.summary(),
                                 "health_probe_resnet50_int8_4t_median_ms": {
                                     "before": round(probe_before, 3), "after": round(probe_after, 3),
                                     "drift_pct": round(100 * (probe_after / probe_before - 1), 1)},
                                 "note": ("1/5/15-min load averages (they include this benchmark's own threads); "
                                          "contention_monitor samples other processes' CPU use during the "
                                          "onnxruntime and PIL timing phases; timed runs are interleaved across "
                                          "configurations in blocks so any background load affects FP32 and "
                                          "INT8 alike")},
        "models": models_res,
        "preprocessing_ms": {k: summ(v) for k, v in pre.items()},
        "preprocessing_meaning": {
            "resize": "PIL resize 2400x3200 RGB -> 224x224 (bilinear, antialiased)",
            "normalise": "uint8 224x224 -> float32 NCHW, ImageNet mean/std",
            "jpeg_encode_224": f"JPEG encode of the 224x224 copy (quality {JPEG_Q})",
            "jpeg_decode_224": "JPEG decode of the 224x224 copy",
            "decode_raw_resize": "decode the full 2400x3200 JPEG + resize to 224x224 (cloud path C)"},
        "synthetic_jpeg_kb": {"raw_2400x3200": summ(raw_kb, 1), "resized_224": summ(small_kb, 2),
                              "assumption_raw_kb": kb_raw, "assumption_resized_kb": kb_small,
                              "note": "sanity check only; transfer times use the assumption sizes"},
        "point_estimates_ms": {
            "A_inference_median_x_slowdown": round(float(np.median(i8_1t)) * slow, 3),
            "A_preprocessing_median_x_slowdown": round((float(np.median(pre["resize"]))
                                                        + float(np.median(pre["normalise"]))) * slow, 3),
            "A_preprocessing_unscaled_laptop": round(float(np.median(pre["resize"]))
                                                     + float(np.median(pre["normalise"])), 3),
            "B_inference_median_4t": round(float(np.median(i8_4t)), 3),
            "C_upload_at_median_uplink": round(kb_raw * 8 / up["median"], 2),
            "D_upload_at_median_uplink": round(kb_small * 8 / up["median"], 2),
            "B_lan_transfer": round(kb_small * 8 / lan, 3)},
        "scenarios": {k: {"name": SCEN[k]["name"], "tier": SCEN[k]["tier"], "inference_runs_on": SCEN[k]["where"],
                          "our_design": k == RECOMMENDED, "latency_ms": stats[k], "component_means_ms": comp_means[k],
                          "needs_wan": SCEN[k]["needs_wan"], **bw[k]} for k in SCEN},
        "ratios": {"C_over_B_p50": round(S["C"]["p50"] / S["B"]["p50"], 1),
                   "D_over_B_p50": round(S["D"]["p50"] / S["B"]["p50"], 2),
                   "C_over_D_p50": round(S["C"]["p50"] / S["D"]["p50"], 1),
                   "raw_over_resized_bytes": round(kb_raw / kb_small, 1)},
        "sensitivity_synthetic_jpeg_sizes": sens,
        "wan_outage": outage,
        "runtime_s": {**step_s},
    }
    chart_data = {
        "s3_latency_scenarios": {
            "type": "horizontal box plot, log x-axis (ms)", "categories": [SCEN[k]["name"] for k in SCEN],
            "ids": list(SCEN), "tiers": [SCEN[k]["tier"] for k in SCEN],
            "colors": [PALETTE[SCEN[k]["tier"]] for k in SCEN], "highlight": RECOMMENDED,
            "highlight_color": PALETTE["red"],
            "box": {k: {q: stats[k][q] for q in ("p5", "p25", "p50", "p75", "p95", "p99")} for k in SCEN},
            "quantiles_pct": pct_grid.tolist(), "quantiles_ms": quantiles,
            "label": "modelled end-to-end latency (10,000 simulated scans per option)"},
        "s3_latency_components": {
            "type": "stacked bar (mean ms per component)", "categories": [SCEN[k]["name"] for k in SCEN],
            "series": [{"name": COMPONENTS[c], "values": [round(comp_means[k][c], 2) for k in SCEN]}
                       for c in COMPONENTS]},
        "s3_int8_speedup": {
            "type": "grouped bars per model panel", "categories": ["1 thread (edge device proxy)",
                                                                   "4 threads (campus edge server proxy)"],
            "panels": [{"model": models_res[m]["display"],
                        "series": [{"name": "FP32", "color": PALETTE["slate"],
                                    "median_ms": [models_res[m]["latency_ms"]["fp32"][str(t)]["median"] for t in THREADS],
                                    "p95_ms": [models_res[m]["latency_ms"]["fp32"][str(t)]["p95"] for t in THREADS]},
                                   {"name": "INT8", "color": PALETTE["red"],
                                    "median_ms": [models_res[m]["latency_ms"]["int8"][str(t)]["median"] for t in THREADS],
                                    "p95_ms": [models_res[m]["latency_ms"]["int8"][str(t)]["p95"] for t in THREADS]}],
                        "speedup": [models_res[m]["speedup_int8_vs_fp32"][str(t)] for t in THREADS],
                        "file_mb": {"FP32": models_res[m]["file_mb"]["fp32_static"],
                                    "INT8": models_res[m]["file_mb"]["int8_static"]},
                        "throughput_b32_4t_img_per_s": {
                            "FP32": models_res[m]["throughput_b32_4threads"]["fp32"]["img_per_s_median"],
                            "INT8": models_res[m]["throughput_b32_4threads"]["int8"]["img_per_s_median"]}}
                       for m in MODELS],
            "label": MEASURED},
        "s3_bandwidth": {"type": "bar (MB/day over the WAN)", "categories": [SCEN[k]["name"] for k in SCEN],
                         "values_mb_per_day": [bw[k]["wan_upstream_mb_per_day"] for k in SCEN],
                         "label": "assumption sizes x images_per_day"},
        "s3_wan_outage": {"categories": [SCEN[k]["name"] for k in SCEN],
                          "scans_hit_per_month_mean": [outage["scans_hit_per_month_C_D"]["mean"] if SCEN[k]["needs_wan"]
                                                       else 0 for k in SCEN],
                          "backlog_mb_p95_per_outage": [0, 0, outage["backlog_mb_per_outage"]["C"]["p95"],
                                                        outage["backlog_mb_per_outage"]["D"]["p95"]],
                          "label": MODELLED},
    }
    labels = {
        "measured_on_laptop": (MEASURED + ": ONNX file sizes, onnxruntime CPU batch-1 latency (1 and 4 threads) and "
                               "batch-32 throughput, PIL resize/JPEG/normalise timings, synthetic JPEG sizes, INT8 "
                               "output sanity check"),
        "modelled": (MODELLED + ": network RTT/uplink/LAN transfer, edge/cloud CPU proxies, every end-to-end "
                     "scenario latency (measured compute x illustrative factors + modelled network), bandwidth "
                     "context, WAN-outage simulation"),
        "illustrative": "illustrative (assumptions.json): Pi-5 slowdown factor, cloud L4 GPU CNN latency",
        "scenario_assumptions": "assumption (assumptions.json): images per day, scan sizes, outage frequency/duration",
        "prices": "none used",
        "accuracy": "not evaluated (random weights)",
    }

    shutil.rmtree(TMP_DIR, ignore_errors=True)     # calibration copies, *_pre.onnx and library caches
    results["network_check"] = {
        "onnxruntime_telemetry": "disabled (ORT_DISABLE_TELEMETRY=1 before import + ort.disable_telemetry_events())",
        "internet_sockets_open_at_end": internet_sockets_open(),
        "note": "no network calls by this script; torchvision weights=None (no downloads)"}
    results["runtime_s"]["total"] = round(time.perf_counter() - t_all, 1)
    payload = {
        "title": "S3 - LibraryVision edge vs cloud inference timing",
        "question": ("Where should LibraryVision scan tagging run - on the scanner, on the campus edge server or on "
                     "a cloud GPU (raw or edge-resized upload) - judged by end-to-end latency, upstream bandwidth and "
                     "WAN-outage behaviour, and how much does INT8 quantisation speed up CPU inference?"),
        "setup": setup, "results": results, "chart_data": chart_data,
        "figures": ["s3_latency_scenarios", "s3_int8_speedup"], "tables": ["s3_scenarios.csv", "s3_models.csv"],
        "key_findings": findings, "limitations": limitations, "labels": labels,
    }
    out = save_result(KEY, payload)
    print(f"[{KEY}] saved {out} in {results['runtime_s']['total']} s")
    for k in SCEN:
        print(f"  {k} {SCEN[k]['name']:<34} p50 {S[k]['p50']:>9.1f}  p95 {S[k]['p95']:>9.1f}  p99 {S[k]['p99']:>9.1f} ms")
    for f in findings:
        print("  -", f)


if __name__ == "__main__":
    main()
