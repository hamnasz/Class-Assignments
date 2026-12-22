"""Pattern 2 - Resource pooling.

Part A: dedicated servers for each service vs one shared pool, over one day.
Part B: a "noisy neighbour" inside the pool, with and without guaranteed shares.
All demand figures (vCPU per hour of the day) are planning assumptions.
"""
import math

HEADROOM = 1.20  # 20% spare capacity above the peak

DEMAND = {  # vCPU needed in each hour, 00:00 to 23:00
    "LMS":       [6, 4, 4, 4, 4, 6, 10, 22, 44, 58, 64, 60, 48, 50, 46, 38, 28, 24, 30, 40, 44, 36, 22, 12],
    "Admission": [6, 4, 3, 3, 3, 4, 6, 8, 12, 14, 16, 18, 18, 18, 20, 22, 24, 28, 34, 44, 58, 72, 80, 60],
    "SIS":       [2, 2, 2, 2, 2, 2, 4, 10, 20, 24, 24, 22, 16, 20, 22, 18, 10, 6, 4, 4, 3, 3, 2, 2],
    "Library":   [30, 36, 40, 40, 38, 30, 16, 8, 8, 10, 10, 10, 12, 12, 12, 12, 14, 16, 18, 18, 16, 14, 12, 20],
}


def dedicated_vs_pool():
    peaks = {s: max(d) for s, d in DEMAND.items()}
    total = [sum(d[h] for d in DEMAND.values()) for h in range(24)]
    dedicated = sum(math.ceil(p * HEADROOM) for p in peaks.values())
    pooled = math.ceil(max(total) * HEADROOM)
    used = sum(total)
    return {
        "peaks": peaks,
        "total_by_hour": total,
        "dedicated_vcpu": dedicated,
        "pooled_vcpu": pooled,
        "saving_pct": round(100 * (1 - pooled / dedicated), 1),
        "dedicated_utilisation_pct": round(100 * used / (24 * dedicated), 1),
        "pooled_utilisation_pct": round(100 * used / (24 * pooled), 1),
    }


def no_isolation(requests, capacity):
    """Everyone is served in proportion to what they ask for."""
    total = sum(requests.values())
    if total <= capacity:
        return dict(requests)
    return {s: capacity * r / total for s, r in requests.items()}


def guaranteed_shares(requests, capacity, guarantees):
    """Each service gets its guarantee first; spare capacity is shared equally
    between the services that still want more (max-min fairness)."""
    given = {s: min(r, guarantees[s]) for s, r in requests.items()}
    spare = capacity - sum(given.values())
    while spare > 1e-9:
        hungry = [s for s in requests if requests[s] - given[s] > 1e-9]
        if not hungry:
            break
        slice_ = spare / len(hungry)
        for s in hungry:
            extra = min(slice_, requests[s] - given[s])
            given[s] += extra
            spare -= extra
    return given


def noisy_neighbour(capacity):
    """21:00 on a deadline day: a library indexing job goes out of control."""
    normal = {s: d[21] for s, d in DEMAND.items()}
    asked = dict(normal, Library=400)
    guarantees = {"LMS": 0.30 * capacity, "Admission": 0.45 * capacity,
                  "SIS": 0.10 * capacity, "Library": 0.15 * capacity}

    def pct(given):
        return {s: round(100 * given[s] / asked[s], 1) for s in asked}

    return {
        "asked": asked,
        "no_isolation_pct": pct(no_isolation(asked, capacity)),
        "guaranteed_pct": pct(guaranteed_shares(asked, capacity, guarantees)),
    }


def run():
    a = dedicated_vs_pool()
    return {"pooling": a, "noisy_neighbour": noisy_neighbour(a["pooled_vcpu"])}
