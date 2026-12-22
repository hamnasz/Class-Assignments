"""Run every simulation in dependency order on a quiet machine and rebuild results/results.json.

    cd 04_Simulation && python3 run_all.py            # all
    python3 run_all.py s4 s9                           # only some (keys or prefixes)

Order: S1 (EarlyAlert MLOps) -> S8 (semantic cache) -> S3 (edge vs cloud) -> S5 (training hardware)
       -> S7 (canary) -> S2 (serving API load test) -> S6 (drift) -> S4 (chatbot cost) -> S9 (outages)
Timing benchmarks (S2, S3, S5) are measured on the local laptop; close other heavy apps first.
"""
import glob
import json
import subprocess
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent
ORDER = ['s1', 's8', 's3', 's5', 's7', 's2', 's6', 's4', 's9']
SKIP = {'common.py', 'earlyalert_data.py'}


def script_for(key):
    cands = sorted(p for p in glob.glob(str(ROOT / 'sims' / f'{key}_*.py')) if Path(p).name not in SKIP)
    # S2: the runnable is the load test (it starts the FastAPI app itself)
    lt = [c for c in cands if 'loadtest' in c]
    return lt[0] if lt else (cands[0] if cands else None)


def main():
    want = sys.argv[1:] or ORDER
    log = []
    t_all = time.time()
    for key in ORDER:
        if not any(key == w or key.startswith(w) for w in want):
            continue
        sc = script_for(key)
        if not sc:
            print(f'[{key}] no script found — skipped')
            log.append({'key': key, 'status': 'missing'})
            continue
        print(f'[{key}] running {Path(sc).name} ...', flush=True)
        t0 = time.time()
        r = subprocess.run([sys.executable, sc], cwd=str(ROOT), capture_output=True, text=True)
        dt = time.time() - t0
        ok = r.returncode == 0
        print(f'[{key}] {"OK" if ok else "FAILED"} in {dt:.1f}s')
        if not ok:
            print(r.stdout[-2000:])
            print(r.stderr[-3000:])
        log.append({'key': key, 'script': Path(sc).name, 'seconds': round(dt, 1), 'ok': ok})
    (ROOT / 'results' / 'run_log.json').write_text(json.dumps({'runs': log, 'total_s': round(time.time() - t_all, 1),
                                                              'finished': time.strftime('%Y-%m-%d %H:%M:%S')}, indent=2))
    bad = [x for x in log if not x.get('ok')]
    print('done' if not bad else f'{len(bad)} failed: {bad}')
    sys.exit(1 if bad else 0)


if __name__ == '__main__':
    main()
