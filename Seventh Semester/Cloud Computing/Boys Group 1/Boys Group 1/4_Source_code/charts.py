"""Draws the result charts from results.json data."""
import matplotlib

matplotlib.use("Agg")
import matplotlib.pyplot as plt
from matplotlib import font_manager

BLUE, GREY, RED, AMBER, GREEN = "#2B62A8", "#A7AEB8", "#D32A2A", "#D98A00", "#1F8A70"
INK, SOFT = "#262626", "#5F6670"
_have = {f.name for f in font_manager.fontManager.ttflist}
FONT = next(f for f in ("Calibri", "Carlito", "DejaVu Sans") if f in _have)
plt.rcParams.update({
    "font.family": FONT, "font.size": 13, "text.color": INK,
    "axes.edgecolor": "#C9CDD3", "axes.labelcolor": SOFT, "xtick.color": SOFT, "ytick.color": INK,
    "axes.spines.top": False, "axes.spines.right": False, "axes.titlesize": 15,
    "axes.titleweight": "bold", "axes.titlelocation": "left", "axes.titlepad": 12,
})


def bars(ax, labels, values, title, colors, fmt="{:g}"):
    y = range(len(labels))[::-1]
    ax.barh(y, values, color=colors, height=0.55)
    ax.set_yticks(list(y), labels)
    ax.set_title(title)
    ax.set_xlim(0, (max(values) or 1) * 1.18)
    ax.spines[["left", "bottom"]].set_visible(False)
    ax.tick_params(length=0)
    ax.set_xticks([])
    for yy, v in zip(y, values):
        ax.text(v + max(values) * 0.015, yy, fmt.format(v), va="center", color=INK)


def save(fig, out, name):
    fig.tight_layout(w_pad=3)
    fig.savefig(out / name, dpi=170, facecolor="white")
    plt.close(fig)


def draw(r, out):
    p1 = r["p1"]
    fig, ax = plt.subplots(1, 2, figsize=(11, 3.4))
    c = ["crash_no_checks", "crash_checks_only", "crash_checks_retry"]
    bars(ax[0], ["No health checks", "Health checks", "Health checks + retry"],
         [p1[k]["failed"] for k in c], "Failed requests after a server crash (of 1,200)",
         [GREY, GREY, BLUE])
    bars(ax[1], ["Round robin", "Least connections"],
         [p1["slow_round_robin"]["p95_ms"], p1["slow_least_conn"]["p95_ms"]],
         "p95 time with one slow server (ms)", [GREY, BLUE], "{:.0f}")
    save(fig, out, "p1_distribution.png")

    from patterns.p2_resource_pooling import DEMAND
    a = r["p2"]["pooling"]
    fig, ax = plt.subplots(figsize=(11, 4.4))
    ax.stackplot(range(24), *DEMAND.values(), labels=DEMAND.keys(),
                 colors=[RED, BLUE, AMBER, GREEN], edgecolor="white", linewidth=1.5)
    for cap, text in ((a["dedicated_vcpu"], "Dedicated servers"), (a["pooled_vcpu"], "Shared pool")):
        ax.axhline(cap, color=INK, lw=1.6, ls="--" if "Ded" in text else "-")
        ax.text(23, cap + 4, f"{text}: {cap} vCPU", ha="right")
    ax.set(xlim=(0, 23), ylim=(0, 285), xlabel="Hour of the day", ylabel="vCPU in use")
    ax.set_xticks(range(0, 24, 3), [f"{h:02d}:00" for h in range(0, 24, 3)])
    ax.set_title("Peaks at different hours let one pool replace four server groups")
    h, l = ax.get_legend_handles_labels()
    ax.legend(h[::-1], l[::-1], frameon=False, loc="upper left", ncols=4, bbox_to_anchor=(0, 0.86))
    save(fig, out, "p2_pooling.png")

    n = r["p2"]["noisy_neighbour"]
    fig, ax = plt.subplots(1, 2, figsize=(11, 3.2))
    s = list(n["asked"])
    for x, key, t in ((ax[0], "no_isolation_pct", "No isolation: demand met (%)"),
                      (ax[1], "guaranteed_pct", "Guaranteed shares: demand met (%)")):
        bars(x, s, [n[key][k] for k in s], t, [BLUE] * 3 + [GREY], "{:.0f}%")
        x.set_xlim(0, 118)
    save(fig, out, "p2_noisy_neighbour.png")

    g, load = r["p34"]["scalability"], r["p34"]["load"]
    fig, ax = plt.subplots(figsize=(11, 4.2))
    ax.plot(load["growth"], color=INK, lw=2, ls="--")
    ax.text(119, 1000, " Demand", va="center")
    for k, col, t in (("horizontal", BLUE, " More servers"), ("vertical", AMBER, " Bigger server"),
                      ("fixed_3", GREY, " Fixed (3)")):
        cap = [40 * v for v in g[k]["series"]]
        ax.plot(cap, color=col, lw=2.4, drawstyle="steps-post")
        ax.text(119, cap[-1], t, va="center")
    ax.set(xlim=(0, 119), ylim=(0, 1750), xlabel="Minutes", ylabel="Capacity (requests/s)")
    ax.set_title("A bigger server hits a ceiling; adding servers keeps following demand")
    save(fig, out, "p3_scalability.png")

    e = r["p34"]["elasticity"]
    fig, axs = plt.subplots(3, 1, figsize=(11, 7.4), sharex=True)
    need = [v / 40 for v in load["day"]]
    for ax, k, t in zip(axs, ("fixed_peak", "elastic", "elastic_scheduled"),
                        ("Fixed for the peak", "Elastic (reactive)", "Elastic + schedule")):
        ax.fill_between(range(1440), e[k]["series"], color=BLUE, alpha=0.22, lw=0, step="post")
        ax.plot(e[k]["series"], color=BLUE, lw=2, drawstyle="steps-post")
        ax.plot(need, color=RED, lw=1.6)
        v = e[k]
        ax.set_title(f"{t}: ${v['cost_usd']:.2f} per day, {v['slo_breach_min']} slow minutes", fontsize=13)
        ax.set(ylim=(0, 62), xlim=(0, 1439), ylabel="Instances")
    axs[0].text(20, 53, "running", color=INK, va="bottom")
    axs[0].text(20, 8, "minimum needed", color=INK)
    axs[-1].set_xticks(range(0, 1440, 180),
                       [f"{(12 + h) % 24:02d}:00" for h in range(0, 24, 3)])
    save(fig, out, "p4_elasticity.png")

    b = r["p5"]
    k = ["private_only", "burst_everything", "burst_guarded"]
    lab = ["Private only", "Burst everything", "Burst with rules"]
    fig, ax = plt.subplots(1, 3, figsize=(12.5, 3.1))
    bars(ax[0], lab, [b[i]["all_done_after_h"] for i in k], "Hours until all jobs done",
         [GREY, GREY, BLUE])
    bars(ax[1], lab, [b[i]["sensitive_jobs_sent_out"] for i in k], "Sensitive jobs sent out",
         [GREY, GREY, BLUE])
    bars(ax[2], lab, [b[i]["public_cloud_cost_usd"] for i in k], "Public cloud cost",
         [GREY, GREY, BLUE], "${:.2f}")
    save(fig, out, "p5_bursting.png")

    p6 = r["p6"]
    fig, ax = plt.subplots(figsize=(11, 3.7))
    bars(ax, ["Zone lost, 1 copy", "Zone lost, 3 copies", "30 files corrupted, 3 copies",
              "Ransomware, 3 copies only", "Ransomware, restored from backup"],
         [p6["single_copy_after_zone_loss"], p6["three_copies_after_zone_loss"],
          p6["readable_after_corruption"], p6["replicas_after_ransomware"],
          p6["after_backup_restore"]],
         f"Correct files still readable (of {p6['files']})", [GREY, BLUE, BLUE, GREY, BLUE])
    save(fig, out, "p6_storage.png")
