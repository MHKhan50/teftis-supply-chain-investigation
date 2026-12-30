"""Recall tracing: where did an affected lot go, how much of it may still be out there, and do the numbers add up?

Input is a movement log, one row per movement of a lot: `lot, from, to, qty, date, kind`. Shipments, sales and
use have `kind` ship, sold, used or destroyed (for sold/used/destroyed, `from` is the site). A production step has
`kind=made_from`, `from` = the input lot and `to` = the output lot made from it.

From a recalled lot, TEFTİŞ follows every path forward (ingredient lot → product batch → depot → shop), and from
a complaint it follows the path back to the source lots.

For every site that received the lot it reports what came in, what went out and what was sold or used there, so the
quantity that may still be on the shelf is known. A mass balance per site flags sites where more left than arrived,
which means a missing record, not a safe site.
"""
from __future__ import annotations

import csv
from collections import defaultdict, deque
from dataclasses import dataclass, field
from datetime import date
from pathlib import Path


@dataclass
class Move:
    lot: str
    src: str
    dst: str
    qty: float
    day: date
    kind: str = "ship"        # ship | made_from | sold | used | destroyed


def load_moves(path: Path) -> list[Move]:
    out = []
    with open(path, newline="", encoding="utf-8") as f:
        for n, r in enumerate(csv.DictReader(f), 2):
            try:
                out.append(Move(r["lot"].strip(), r["from"].strip(), r["to"].strip(), float(r["qty"]),
                                date.fromisoformat(r["date"].strip()), (r.get("kind") or "ship").strip()))
            except (KeyError, ValueError) as e:
                raise ValueError(f"{path} line {n}: {e}") from e
    return out


@dataclass
class Site:
    name: str
    lots: set[str] = field(default_factory=set)
    received: float = 0.0
    sent_on: float = 0.0
    sold: float = 0.0              # sold, used or destroyed here
    first: date | None = None

    @property
    def may_remain(self) -> float:
        return self.received - self.sent_on - self.sold

    @property
    def balance_ok(self) -> bool:
        return self.may_remain >= -1e-9


def affected_lots(moves: list[Move], lot: str) -> set[str]:
    """The recalled lot and every lot made from it, at any depth."""
    children = defaultdict(set)
    for m in moves:
        if m.kind == "made_from":
            children[m.src].add(m.dst)        # input lot -> output lot
    seen, q = {lot}, deque([lot])
    while q:
        for c in children[q.popleft()] - seen:
            seen.add(c)
            q.append(c)
    return seen


def source_lots(moves: list[Move], lot: str) -> set[str]:
    """Backward: every input lot the given lot was made from, at any depth."""
    parents = defaultdict(set)
    for m in moves:
        if m.kind == "made_from":
            parents[m.dst].add(m.src)
    seen, q = set(), deque([lot])
    while q:
        for p in parents[q.popleft()] - seen:
            seen.add(p)
            q.append(p)
    return seen


def trace(moves: list[Move], lot: str) -> dict[str, Site]:
    lots = affected_lots(moves, lot)
    sites: dict[str, Site] = {}

    def site(name):
        return sites.setdefault(name, Site(name))

    for m in sorted(moves, key=lambda m: m.day):
        if m.lot not in lots or m.kind == "made_from":
            continue
        if m.kind == "ship":
            s = site(m.dst)
            s.lots.add(m.lot)
            s.received += m.qty
            s.first = s.first or m.day
            if m.src in sites:
                sites[m.src].sent_on += m.qty
            else:
                site(m.src).lots.add(m.lot)          # the origin (plant) appears as a sender
                sites[m.src].sent_on += m.qty
        elif m.kind in ("sold", "used", "destroyed"):
            site(m.src).sold += m.qty
            site(m.src).lots.add(m.lot)
    return sites


def notice_rows(sites: dict[str, Site], origin_sites: set[str]) -> list[dict]:
    """Sites that received affected stock, most stock possibly remaining first."""
    rows = []
    for s in sites.values():
        if s.name in origin_sites and s.received == 0:
            continue
        rows.append({"site": s.name, "lots": ", ".join(sorted(s.lots)), "received": s.received,
                     "sent_on": s.sent_on, "sold_or_used": s.sold, "may_remain": round(s.may_remain, 3),
                     "first_delivery": s.first.isoformat() if s.first else "",
                     "check": "OK" if s.balance_ok else "more left than arrived: a record is missing"})
    rows.sort(key=lambda r: (r["check"] == "OK", -r["may_remain"]))
    return rows
