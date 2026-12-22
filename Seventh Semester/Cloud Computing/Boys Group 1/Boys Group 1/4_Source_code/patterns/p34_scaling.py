"""Patterns 3 and 4 - Dynamic scalability and elastic resource capacity.

A minute-by-minute model of the admission portal.
Pattern 3 asks: can the system GROW with the load?   (one bigger server vs more servers)
Pattern 4 asks: does capacity also SHRINK on time?   (a full deadline day, with cost)
"""
import math
import random

RPS_PER_INSTANCE = 40     # requests/second one instance can serve
TARGET = 0.65             # autoscaler keeps average utilisation near 65%
BOOT_MIN = 3              # minutes before a new instance is ready
MIN_N, MAX_N = 3, 60
SCALE_IN_COOLDOWN = 10    # minutes between two scale-in steps
QUEUE_SECONDS = 8         # requests waiting longer than this are dropped
BASE_MS = 90              # response time on an idle instance
SLO_MS = 1000
PRICE = 0.05              # assumed USD per instance-hour (not a provider quote)


def growth_load():
    """Two hours in which traffic grows steadily from 50 to 1000 requests/s."""
    return [50 + 950 * m / 119 for m in range(120)]


def deadline_day(seed=173):
    """24 hours, noon to noon. At 21:30 a reminder SMS goes to every applicant and
    traffic jumps within about five minutes; the form closes at midnight."""
    rnd, load = random.Random(seed), []
    for m in range(1440):
        h = 12 + m / 60                       # 12.0 = noon, 24.0 = midnight
        day = 170 * math.exp(-((h - 13) / 3.5) ** 2) + 120 * math.exp(-((h - 35.5) / 2.0) ** 2)
        rush = 1050 / (1 + math.exp(-(h - 21.55) * 70)) if h < 24 else 0
        load.append((50 + day + rush) * rnd.uniform(0.95, 1.05))
    return load


def simulate(load, policy, start=MIN_N, schedule=None):
    """policy(minute, demand_rps, running) -> wanted number of instances."""
    ready, booting, queue, last_in = start, [], 0.0, -99
    log = {"instances": [], "latency": [], "dropped": 0.0, "served": 0.0, "inst_min": 0,
           "slo_breach_min": 0, "util": []}
    seen = load[0]
    for m, rps in enumerate(load):
        ready += sum(n for t, n in booting if t == m)
        booting = [(t, n) for t, n in booting if t > m]
        have = ready + sum(n for _, n in booting)
        want = policy(m, seen, have)
        if schedule:
            want = max(want, schedule(m))
        want = max(MIN_N, min(MAX_N, want))
        if want > have:
            booting.append((m + BOOT_MIN, want - have))
        elif want < ready and not booting and m - last_in >= SCALE_IN_COOLDOWN:
            ready = max(want, ready - max(1, ready // 5))  # at most 20% per step
            last_in = m
        _serve(log, rps, ready * RPS_PER_INSTANCE, queue)
        queue = log["queue"]
        n = ready + sum(k for _, k in booting)
        log["instances"].append(n)
        log["inst_min"] += n
        seen = rps  # the autoscaler only knows the previous minute
    return _summary(log, sum(load) * 60)


def _serve(log, rps, cap, queue):
    arrived, room = rps * 60, cap * 60
    work = queue + arrived
    served = min(work, room)
    left = work - served
    limit = cap * QUEUE_SECONDS
    dropped = max(0, left - limit)
    log["queue"] = left - dropped
    util = min(1.0, work / room) if room else 1.0
    wait = 1000 * log["queue"] / cap if cap else QUEUE_SECONDS * 1000
    latency = BASE_MS / max(0.08, 1 - util) + wait
    log["served"] += served
    log["dropped"] += dropped
    log["latency"].append(latency)
    log["util"].append(util)
    if latency > SLO_MS or dropped > 0:
        log["slo_breach_min"] += 1


def _summary(log, arrived):
    return {
        "arrived": round(arrived),
        "served_pct": round(100 * log["served"] / arrived, 2),
        "dropped_pct": round(100 * log["dropped"] / arrived, 2),
        "still_queued": round(log["queue"]),
        "ledger_error": round(arrived - log["served"] - log["dropped"] - log["queue"], 3),
        "avg_latency_ms": round(sum(log["latency"]) / len(log["latency"])),
        "slo_breach_min": log["slo_breach_min"],
        "avg_utilisation_pct": round(100 * sum(log["util"]) / len(log["util"]), 1),
        "peak_instances": max(log["instances"]),
        "instance_hours": round(log["inst_min"] / 60, 1),
        "cost_usd": round(log["inst_min"] / 60 * PRICE, 2),
        "series": log["instances"],
    }


def needed(rps):
    return math.ceil(rps / (RPS_PER_INSTANCE * TARGET))


def fixed(n):
    return lambda m, rps, have: n


def scale_out_only(m, rps, have):
    return max(have, needed(rps))


def elastic(m, rps, have):
    want = needed(rps)
    if want < have and rps > have * RPS_PER_INSTANCE * 0.50:
        return have          # dead band: do not shrink while still 50% busy
    return want


def pre_scale(m):
    """Known event: hold at least 48 instances from 21:15 until midnight."""
    return 48 if 555 <= m < 720 else 0


def vertical(load):
    """One server that moves to the next size at 65% use; each move is a 2 min restart."""
    sizes, i, down, queue = [2, 4, 8, 16], 0, 0, 0.0   # size in instance units
    log = {"instances": [], "latency": [], "dropped": 0.0, "served": 0.0, "inst_min": 0,
           "slo_breach_min": 0, "util": []}
    for rps in load:
        if down == 0 and i < 3 and rps > sizes[i] * RPS_PER_INSTANCE * TARGET:
            i, down = i + 1, 2
        cap = 0 if down else sizes[i] * RPS_PER_INSTANCE
        _serve(log, rps, cap, queue)
        queue = log["queue"]
        down = max(0, down - 1)
        log["instances"].append(sizes[i])
        log["inst_min"] += sizes[i]
    return _summary(log, sum(load) * 60)


def run():
    grow, day = growth_load(), deadline_day()
    peak_n = needed(max(day))
    p3 = {
        "fixed_3": simulate(grow, fixed(3)),
        "vertical": vertical(grow),
        "horizontal": simulate(grow, elastic),
    }
    first = needed(day[0])     # the day starts with the right size for noon
    p4 = {
        "fixed_normal": simulate(day, fixed(10), start=10),
        "fixed_peak": simulate(day, fixed(peak_n), start=peak_n),
        "scale_out_only": simulate(day, scale_out_only, start=first),
        "elastic": simulate(day, elastic, start=first),
        "elastic_scheduled": simulate(day, elastic, start=first, schedule=pre_scale),
    }
    return {"scalability": p3, "elasticity": p4,
            "load": {"growth": [round(x, 1) for x in grow], "day": [round(x, 1) for x in day]},
            "peak_rps": round(max(day)), "peak_instances_needed": peak_n}
