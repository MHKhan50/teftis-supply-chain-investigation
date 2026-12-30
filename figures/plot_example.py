"""Timeline of the cold-chain example: Fridge A readings, the allowed range and the excursion."""
from pathlib import Path

import matplotlib

matplotlib.use("Agg")
import matplotlib.pyplot as plt

from teftis import coldchain

ROOT = Path(__file__).resolve().parents[1]
rule = coldchain.Rule()
rd = coldchain.load_readings(ROOT / "examples/coldchain/readings.csv")
fig, ax = plt.subplots(figsize=(8, 3.2))
for loc, c in [("Fridge A", "#1F5AA6"), ("Fridge B", "#5BAE5B")]:
    rs = [r for r in rd if r.location == loc]
    ax.plot([r.t for r in rs], [r.temp for r in rs], "-o", ms=2.5, color=c, label=loc)
ax.axhspan(rule.low, rule.high, color="#5BAE5B", alpha=0.10, label="allowed 2–8 °C")
for e in coldchain.excursions(rd, rule):
    ax.axvspan(e.start, e.end, color="#D62828", alpha=0.18)
ax.set_ylabel("°C")
ax.set_title("Cold-chain example: excursions shaded red; Fridge B has a 105-minute logger gap", fontsize=9)
ax.legend(frameon=False, fontsize=8, ncol=3)
ax.spines[["top", "right"]].set_visible(False)
ax.grid(alpha=0.3)
fig.autofmt_xdate()
fig.tight_layout()
fig.savefig(ROOT / "figures/coldchain_example.png", dpi=180)
