"""Runs all six pattern experiments, saves results/results.json and the charts.

    python run_all.py            everything (about 1.5 minutes)
    python run_all.py --quick    one trial for the HTTP tests (about 30 seconds)
"""
import json
import platform
import sys
from pathlib import Path

from patterns import p1_workload_distribution as p1
from patterns import p2_resource_pooling as p2
from patterns import p34_scaling as p34
from patterns import p5_cloud_bursting as p5
from patterns import p6_redundant_storage as p6

OUT = Path(__file__).parent / "results"


def table(title, rows, cols):
    print(f"\n{title}\n" + "-" * len(title))
    width = max(len(r) for r in rows) + 2
    print(" " * width + "".join(f"{c:>24}" for c in cols))
    for name, row in rows.items():
        print(f"{name:<{width}}" + "".join(f"{row[c]!s:>24}" for c in cols))


def main():
    trials = 1 if "--quick" in sys.argv else 3
    OUT.mkdir(exist_ok=True)
    print("Cloud Architecture Patterns lab - Boys Group 1, SE-415")
    print(f"Python {platform.python_version()} on {platform.system()}; synthetic data only")

    r = {"p1": p1.run(trials)}
    table("Pattern 1  Workload distribution (real HTTP servers)", r["p1"],
          ["failed", "p50_ms", "p95_ms", "throughput_rps"])

    r["p2"] = p2.run()
    a = r["p2"]["pooling"]
    print(f"\nPattern 2  Resource pooling\n---------------------------\n"
          f"dedicated {a['dedicated_vcpu']} vCPU at {a['dedicated_utilisation_pct']}% use | "
          f"pooled {a['pooled_vcpu']} vCPU at {a['pooled_utilisation_pct']}% use | "
          f"{a['saving_pct']}% less capacity")
    n = r["p2"]["noisy_neighbour"]
    print("demand met, no isolation     ", n["no_isolation_pct"])
    print("demand met, guaranteed shares", n["guaranteed_pct"])

    r["p34"] = p34.run()
    cols = ["served_pct", "avg_latency_ms", "slo_breach_min", "peak_instances", "cost_usd"]
    table("Pattern 3  Dynamic scalability (2 h growth)", r["p34"]["scalability"], cols)
    table("Pattern 4  Elastic capacity (24 h deadline day)", r["p34"]["elasticity"], cols)

    r["p5"] = p5.run()
    table("Pattern 5  Cloud bursting", r["p5"],
          ["burst_jobs", "sensitive_jobs_sent_out", "finished_on_time_pct", "all_done_after_h",
           "public_cloud_cost_usd"])

    r["p6"] = p6.run()
    print("\nPattern 6  Redundant storage (real files)\n" + "-" * 41)
    for k, v in r["p6"].items():
        print(f"{k:<32}{v}")

    (OUT / "results.json").write_text(json.dumps(r, indent=1))
    try:
        import charts
        charts.draw(r, OUT)
        print("\nSaved results/results.json and charts in results/")
    except ImportError:
        print("\nSaved results/results.json (install matplotlib to draw the charts)")


if __name__ == "__main__":
    main()
