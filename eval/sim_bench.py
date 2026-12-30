"""How reliable are TEFTİŞ's two checks? Simulated supply chains and fridges where the true answer is known.

    python eval/sim_bench.py          # about a minute; writes eval/results.json and figures/sim_bench.png

Recall tracing. 300 random networks (a plant, 1-3 production steps, 2-4 depots, 6-20 shops; stock is split, shipped,
sold, used or left on hand). With complete records the true answer is known exactly. Then k ship records are deleted
at random (k = 0, 1, 2, 4), as happens when a delivery note is never entered, and we ask, for every site that truly
holds affected stock: does TEFTİŞ list it, and if it does not, does it flag a missing record at that site or at the
sender of the lost delivery?
A site that is neither listed nor flagged is a *silent miss*: the outcome that matters most in a recall.

Cold chain. 400 fridge-days, simulated minute by minute (normal 3.5-5.5 °C; door openings, defrost cycles, power cuts
of 5-200 minutes; 0-2 logger dropouts). The truth uses every minute: more than 60 minutes outside 2-8 °C, any minute
above 25 °C or at or below 0 °C, or MKT above 8 °C means the lot needs review. TEFTİŞ sees only the logger, sampled
every 5, 15 or 30 minutes, and decides from that.
"""

from __future__ import annotations

import json
import random
import sys
from datetime import date, datetime, timedelta
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
from teftis import coldchain, trace  # noqa: E402

D0 = date(2026, 11, 1)


# ------------------------------------------------------------------ recall


def network(rng: random.Random):
    moves, truth = [], {}  # truth: site -> affected units truly on hand at the end
    lot = "RAW-1"
    lots = [lot]
    for i in range(rng.randint(1, 3)):
        child = f"P{i}-{rng.randint(100, 999)}"
        moves.append(trace.Move(child, lots[-1], child, 0, D0, "made_from"))
        lots.append(child)
    depots = [f"Depot{i}" for i in range(rng.randint(2, 4))]
    shops = [f"Shop{i}" for i in range(rng.randint(6, 20))]
    hold = {}
    for lt in lots[1:]:
        qty = rng.randint(200, 800)
        split = _split(qty, len(depots), rng)
        for d, q in zip(depots, split, strict=True):
            if q:
                moves.append(trace.Move(lt, "Plant", d, q, D0 + timedelta(days=1)))
                hold[(d, lt)] = hold.get((d, lt), 0) + q
    for (d, lt), q in list(hold.items()):
        targets = rng.sample(shops, k=min(len(shops), rng.randint(1, 4)))
        send = _split(int(q * rng.uniform(0.5, 1.0)), len(targets), rng)
        for s, n in zip(targets, send, strict=True):
            if n:
                moves.append(trace.Move(lt, d, s, n, D0 + timedelta(days=2)))
                hold[(d, lt)] -= n
                hold[(s, lt)] = hold.get((s, lt), 0) + n
    for (site, lt), q in list(hold.items()):
        if site.startswith("Shop") and q and rng.random() < 0.7:
            sold = rng.randint(0, q)
            if sold:
                moves.append(trace.Move(lt, site, "customer", sold, D0 + timedelta(days=3), "sold"))
                hold[(site, lt)] -= sold
    for (site, _lt), q in hold.items():
        if q > 0:
            truth[site] = truth.get(site, 0) + q
    return moves, lot, truth


def _split(total: int, parts: int, rng: random.Random) -> list[int]:
    cuts = sorted(rng.randint(0, total) for _ in range(parts - 1))
    return [b - a for a, b in zip([0, *cuts], [*cuts, total], strict=True)]


def recall_bench(rng: random.Random) -> dict:
    out = {}
    for k in (0, 1, 2, 4):
        holders = listed = flagged_only = silent = 0
        qty_err = []
        for _ in range(300):
            moves, lot, truth = network(rng)
            ships = [i for i, m in enumerate(moves) if m.kind == "ship"]
            drop = set(rng.sample(ships, k=min(k, len(ships))))
            seen = [m for i, m in enumerate(moves) if i not in drop]
            sites = trace.trace(seen, lot)
            dropped = [moves[i] for i in drop]
            for site, q in truth.items():
                holders += 1
                if site in sites and sites[site].received > 0:
                    listed += 1
                    qty_err.append(abs(sites[site].may_remain - q))
                elif (site in sites and not sites[site].balance_ok) or any(
                    m.dst == site and m.src in sites and not sites[m.src].balance_ok for m in dropped
                ):
                    flagged_only += 1  # the site itself, or the sender of its lost delivery
                else:
                    silent += 1
        out[str(k)] = {
            "sites_holding_stock": holders,
            "listed": round(listed / holders, 4),
            "not_listed_but_missing_record_flagged": round(flagged_only / holders, 4),
            "silent_miss": round(silent / holders, 4),
            "on_hand_exact_when_listed": round(sum(e < 1e-9 for e in qty_err) / max(1, len(qty_err)), 4),
        }
    return out


# ------------------------------------------------------------------ cold chain


def fridge_day(rng: random.Random) -> list[float]:
    t = [rng.uniform(3.5, 5.5)] * 1440
    temps = [x + rng.gauss(0, 0.25) for x in t]
    for _ in range(rng.choice([0, 0, 1, 1, 2, 3])):
        start, dur = rng.randrange(0, 1400), rng.choice([5, 10, 20, 40, 70, 100, 140, 200])
        peak = rng.choice([8.5, 10, 12, 15, 30]) if rng.random() < 0.85 else rng.choice([1.0, -0.5])
        for m in range(start, min(1440, start + dur)):
            frac = min(1, (m - start + 1) / 15)  # warms or cools over about 15 minutes
            temps[m] = temps[m] * (1 - frac) + peak * frac
    return temps


def truth_review(temps: list[float], rule: coldchain.Rule) -> bool:
    out = sum(t > rule.high or t < rule.low for t in temps)
    return (
        out > rule.max_minutes_out
        or max(temps) > rule.hard_high
        or min(temps) <= rule.hard_low
        or coldchain.mkt(temps) > rule.high
    )


def cold_bench(rng: random.Random) -> dict:
    out = {}
    days = []
    for _ in range(400):
        temps = fridge_day(rng)
        dropouts = [
            (s, s + rng.choice([20, 45, 90, 150]))
            for s in (rng.randrange(0, 1300) for _ in range(rng.choice([0, 0, 0, 1, 2])))
        ]
        days.append((temps, dropouts))
    t0 = datetime(2026, 12, 10)
    for interval in (5, 15, 30):
        rule = coldchain.Rule(interval_min=interval)
        tp = fn = fp = tn = 0
        fp_gap = 0
        for temps, dropouts in days:
            readings = [
                coldchain.Reading("L", "F", t0 + timedelta(minutes=m), round(temps[m], 1))
                for m in range(0, 1440, interval)
                if not any(a <= m < b for a, b in dropouts)
            ]
            stay = coldchain.Stay("LOT", "F", t0, t0 + timedelta(minutes=1439))
            r = coldchain.review([stay], readings, rule)[0]
            flagged, truth = bool(r.reasons), truth_review(temps, rule)
            if truth and flagged:
                tp += 1
            elif truth:
                fn += 1
            elif flagged:
                fp += 1
                fp_gap += all("missing evidence" in x for x in r.reasons)
            else:
                tn += 1
        out[str(interval)] = {
            "needs_review": tp + fn,
            "sensitivity": round(tp / max(1, tp + fn), 4),
            "specificity": round(tn / max(1, tn + fp), 4),
            "missed": fn,
            "false_alarms": fp,
            "false_alarms_only_for_missing_evidence": fp_gap,
        }
    return out


def main() -> None:
    rng = random.Random(20261230)
    out = {"recall": recall_bench(rng), "coldchain": cold_bench(rng)}
    (ROOT / "eval" / "results.json").write_text(json.dumps(out, indent=1))
    print(json.dumps(out, indent=1))
    figure(out)


def figure(out: dict) -> None:
    import matplotlib

    matplotlib.use("Agg")
    import matplotlib.pyplot as plt

    blue, yellow, green, red = "#1F5AA6", "#F2B705", "#5BAE5B", "#D62828"
    fig, ax = plt.subplots(1, 2, figsize=(11, 4))
    ks = list(out["recall"])
    listed = [out["recall"][k]["listed"] * 100 for k in ks]
    flag = [out["recall"][k]["not_listed_but_missing_record_flagged"] * 100 for k in ks]
    silent = [out["recall"][k]["silent_miss"] * 100 for k in ks]
    ax[0].bar(ks, listed, color=green, label="listed")
    ax[0].bar(ks, flag, bottom=listed, color=yellow, label="not listed, missing record flagged")
    ax[0].bar(ks, silent, bottom=[a + b for a, b in zip(listed, flag, strict=True)], color=red, label="silent miss")
    ax[0].set_xlabel("ship records deleted per network")
    ax[0].set_ylabel("sites truly holding affected stock (%)")
    ax[0].set_ylim(0, 100)
    ax[0].set_title("Recall tracing")
    ax[0].legend(loc="lower left", fontsize=8, facecolor="white", framealpha=0.95)
    iv = list(out["coldchain"])
    ax[1].plot(
        [int(i) for i in iv],
        [out["coldchain"][i]["sensitivity"] * 100 for i in iv],
        "o-",
        color=blue,
        label="needs review, flagged (sensitivity)",
    )
    ax[1].plot(
        [int(i) for i in iv],
        [out["coldchain"][i]["specificity"] * 100 for i in iv],
        "s--",
        color=red,
        label="fine, not flagged (specificity)",
    )
    ax[1].set_xlabel("logger interval (minutes)")
    ax[1].set_ylim(50, 101)
    ax[1].set_xticks([5, 15, 30])
    ax[1].set_title("Cold-chain review decisions")
    ax[1].legend(frameon=False, loc="lower left", fontsize=8)
    for a in ax:
        a.spines[["top", "right"]].set_visible(False)
    fig.tight_layout()
    (ROOT / "figures").mkdir(exist_ok=True)
    fig.savefig(ROOT / "figures" / "sim_bench.png", dpi=150)


if __name__ == "__main__":
    main()
