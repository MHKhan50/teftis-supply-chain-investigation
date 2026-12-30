"""teftis recall MOVES.csv --lot LOT [--out out]
teftis coldchain READINGS.csv STAYS.csv [--low 2 --high 8 --minutes 60] [--out out]
"""
from __future__ import annotations

import argparse
import csv
from pathlib import Path

from . import casefile, coldchain, trace


def main(argv=None) -> int:
    p = argparse.ArgumentParser(prog="teftis", description="Recall tracing and cold-chain excursion review")
    sub = p.add_subparsers(dest="cmd", required=True)
    r = sub.add_parser("recall")
    r.add_argument("moves", type=Path)
    r.add_argument("--lot", required=True)
    r.add_argument("--out", type=Path, default=Path("out"))
    c = sub.add_parser("coldchain")
    c.add_argument("readings", type=Path)
    c.add_argument("stays", type=Path)
    c.add_argument("--low", type=float, default=2.0)
    c.add_argument("--high", type=float, default=8.0)
    c.add_argument("--minutes", type=float, default=60.0, help="allowed minutes outside range per stay")
    c.add_argument("--hard-high", type=float, default=25.0)
    c.add_argument("--interval", type=float, default=15.0, help="logger interval in minutes")
    c.add_argument("--out", type=Path, default=Path("out"))
    a = p.parse_args(argv)
    a.out.mkdir(parents=True, exist_ok=True)
    if a.cmd == "recall":
        moves = trace.load_moves(a.moves)
        if not any(a.lot in (m.lot, m.src, m.dst) for m in moves):
            raise SystemExit(f"lot {a.lot} is not in {a.moves}")
        sites = trace.trace(moves, a.lot)
        origin = {m.src for m in moves if m.kind == "ship" and m.lot in trace.affected_lots(moves, a.lot)} - \
            {m.dst for m in moves if m.kind == "ship"}
        rows = trace.notice_rows(sites, origin)
        with open(a.out / "recall_sites.csv", "w", newline="") as f:
            w = csv.DictWriter(f, fieldnames=list(rows[0]) if rows else ["site"])
            w.writeheader()
            w.writerows(rows)
        (a.out / "recall_case.md").write_text(casefile.recall_md(a.lot, rows, moves, origin), encoding="utf-8")
        print(f"{len(rows)} sites; written to {a.out}/recall_case.md")
        return 0
    rule = coldchain.Rule(a.low, a.high, a.minutes, a.hard_high, interval_min=a.interval)
    rd = coldchain.load_readings(a.readings)
    rv = coldchain.review(coldchain.load_stays(a.stays), rd, rule)
    ex = coldchain.excursions(rd, rule)
    (a.out / "coldchain_case.md").write_text(casefile.coldchain_md(rv, ex, rule), encoding="utf-8")
    print(f"{len(ex)} excursions, {sum(bool(r.reasons) for r in rv)} lot stays for QA review; "
          f"written to {a.out}/coldchain_case.md")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
