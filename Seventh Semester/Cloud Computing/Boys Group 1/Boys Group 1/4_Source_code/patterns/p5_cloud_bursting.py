"""Pattern 5 - Cloud bursting.

An event simulation of the university's batch cluster in result week.
Jobs normally run on 16 private workers. When the queue is too long, some may
run on public-cloud workers - but only jobs that are allowed to leave campus.
"""
import heapq
import random

PRIVATE_WORKERS = 16
DEADLINE_H = 8            # everything should be finished within 8 hours
BURST_WAIT_MIN = 30       # burst only if the private queue wait is longer than this
VM_BOOT_MIN = 3
VM_PRICE_H = 0.10         # assumed USD per public worker-hour
EGRESS_GB = 0.09          # assumed USD per GB moved out of the public cloud
BUDGET = 15.00            # hard limit for one burst event

KINDS = {  # share of jobs, minutes (min, max), result size GB, may leave campus?
    "lecture video conversion": (0.40, (10, 25), 0.8, True),
    "research simulation":      (0.35, (25, 60), 0.2, True),
    "student transcript (SIS)": (0.25, (4, 10), 0.01, False),
}


def make_jobs(n=360, seed=173):
    rnd, jobs = random.Random(seed), []
    names = list(KINDS)
    weights = [KINDS[k][0] for k in names]
    for i in range(n):
        kind = rnd.choices(names, weights)[0]
        _, (lo, hi), gb, portable = KINDS[kind]
        jobs.append({"id": i, "kind": kind, "at": rnd.uniform(0, 180),
                     "mins": rnd.uniform(lo, hi), "gb": gb, "portable": portable})
    return sorted(jobs, key=lambda j: j["at"])


def simulate(jobs, policy):
    """policy(job, wait_minutes, cost_so_far, job_cost) -> True to run in public cloud."""
    free = [0.0] * PRIVATE_WORKERS
    heapq.heapify(free)
    spent, burst, leaked, ends, waits = 0.0, 0, 0, [], []
    for j in jobs:
        wait = max(0.0, free[0] - j["at"])
        cost = (j["mins"] + VM_BOOT_MIN) / 60 * VM_PRICE_H + j["gb"] * EGRESS_GB
        if policy(j, wait, spent, cost):
            end, wait = j["at"] + VM_BOOT_MIN + j["mins"], VM_BOOT_MIN
            spent += cost
            burst += 1
            leaked += not j["portable"]
        else:
            begin = max(j["at"], heapq.heappop(free))
            end = begin + j["mins"]
            heapq.heappush(free, end)
        ends.append(end)
        waits.append(wait)
    on_time = sum(e <= DEADLINE_H * 60 for e in ends)
    return {
        "jobs": len(jobs),
        "burst_jobs": burst,
        "sensitive_jobs_sent_out": leaked,
        "finished_on_time_pct": round(100 * on_time / len(jobs), 1),
        "all_done_after_h": round(max(ends) / 60, 1),
        "avg_wait_min": round(sum(waits) / len(waits), 1),
        "public_cloud_cost_usd": round(spent, 2),
    }


def private_only(job, wait, spent, cost):
    return False


def burst_everything(job, wait, spent, cost):
    return wait > BURST_WAIT_MIN


def burst_guarded(job, wait, spent, cost):
    return wait > BURST_WAIT_MIN and job["portable"] and spent + cost <= BUDGET


def run():
    jobs = make_jobs()
    return {
        "private_only": simulate(jobs, private_only),
        "burst_everything": simulate(jobs, burst_everything),
        "burst_guarded": simulate(jobs, burst_guarded),
    }
