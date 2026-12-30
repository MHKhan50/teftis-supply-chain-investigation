"""Cold-chain excursion review: which temperature readings left the allowed range, for how long, which lots were in
that place at that time, and what the mean kinetic temperature (MKT) says about the whole period.

Readings come from data loggers: `logger, location, time, temp_c`. Stock presence comes from storage intervals:
`lot, location, from, to`. Each product has an allowed range (2–8 °C for most refrigerated medicines) and an
allowance for short excursions (minutes outside range, and a hard upper limit). TEFTİŞ never releases or destroys
stock: it groups the evidence and proposes "within allowance" or "quarantine for QA review"; a qualified person
decides.

MKT follows the formula in USP <1160> and WHO TRS 961 Annex 9: T_mkt = (ΔH/R) / -ln(mean(exp(-ΔH/(R·T_i)))),
with ΔH/R = 10,000 K by default (ΔH = 83.144 kJ/mol). Gaps in the logger record longer than the logging interval
are reported, because a gap is missing evidence, not evidence of a safe period.
"""
from __future__ import annotations

import csv
import math
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from pathlib import Path

DH_R = 10_000.0      # K


@dataclass
class Reading:
    logger: str
    location: str
    t: datetime
    temp: float


@dataclass
class Stay:
    lot: str
    location: str
    start: datetime
    end: datetime


@dataclass
class Rule:
    low: float = 2.0
    high: float = 8.0
    max_minutes_out: float = 60.0      # total time outside range allowed per stay
    hard_high: float = 25.0            # any reading above this means quarantine
    hard_low: float = 0.0              # freezing damages many biologics
    interval_min: float = 15.0         # logging interval; longer gaps are reported


@dataclass
class Excursion:
    location: str
    start: datetime
    end: datetime
    minutes: float
    peak: float
    side: str                          # high | low


@dataclass
class LotReview:
    lot: str
    location: str
    minutes_out: float
    peak: float
    lowest: float
    mkt: float | None
    gaps: list[tuple[datetime, datetime]] = field(default_factory=list)
    reasons: list[str] = field(default_factory=list)

    @property
    def proposal(self) -> str:
        return "quarantine for QA review" if self.reasons else "within allowance"


def _dt(s: str) -> datetime:
    return datetime.fromisoformat(s.strip().replace("Z", "+00:00"))


def load_readings(path: Path) -> list[Reading]:
    with open(path, newline="", encoding="utf-8") as f:
        return sorted((Reading(r["logger"], r["location"], _dt(r["time"]), float(r["temp_c"]))
                       for r in csv.DictReader(f)), key=lambda r: (r.location, r.t))


def load_stays(path: Path) -> list[Stay]:
    with open(path, newline="", encoding="utf-8") as f:
        return [Stay(r["lot"], r["location"], _dt(r["from"]), _dt(r["to"])) for r in csv.DictReader(f)]


def mkt(temps_c: list[float], dh_r: float = DH_R) -> float:
    if not temps_c:
        raise ValueError("no readings")
    k = [t + 273.15 for t in temps_c]
    mean = sum(math.exp(-dh_r / x) for x in k) / len(k)
    return dh_r / -math.log(mean) - 273.15


def _state(t: float, rule: Rule) -> str | None:
    return "high" if t > rule.high else "low" if t < rule.low else None


def excursions(readings: list[Reading], rule: Rule) -> list[Excursion]:
    """Runs of consecutive readings on the same side of the range. A run lasts from its first out-of-range reading to
    the next reading that is not on the same side (or one logging interval after its last reading)."""
    out = []
    step = timedelta(minutes=rule.interval_min)
    by_loc: dict[str, list[Reading]] = {}
    for r in readings:
        by_loc.setdefault(r.location, []).append(r)
    for loc, rs in by_loc.items():
        run: list[Reading] = []
        side = None
        for r in [*rs, None]:
            st = _state(r.temp, rule) if r is not None else None
            if run and st != side:
                end = r.t if r is not None else run[-1].t + step
                peak = max(x.temp for x in run) if side == "high" else min(x.temp for x in run)
                out.append(Excursion(loc, run[0].t, end, (end - run[0].t).total_seconds() / 60, peak, side))
                run = []
            if st is not None:
                if not run:
                    side = st
                run.append(r)
    return sorted(out, key=lambda e: e.start)


def review(stays: list[Stay], readings: list[Reading], rule: Rule) -> list[LotReview]:
    exc = excursions(readings, rule)
    out = []
    for s in stays:
        rs = [r for r in readings if r.location == s.location and s.start <= r.t <= s.end]
        mine = [e for e in exc if e.location == s.location and e.start < s.end and e.end > s.start]
        minutes = sum((min(e.end, s.end) - max(e.start, s.start)).total_seconds() / 60 for e in mine)
        gaps = []
        prev = s.start
        for r in rs + [Reading("", s.location, s.end, float("nan"))]:
            if (r.t - prev).total_seconds() / 60 > rule.interval_min * 1.5:
                gaps.append((prev, r.t))
            prev = r.t
        lr = LotReview(s.lot, s.location, round(minutes, 1),
                       max((r.temp for r in rs), default=float("nan")),
                       min((r.temp for r in rs), default=float("nan")),
                       round(mkt([r.temp for r in rs]), 2) if rs else None, gaps)
        if not rs:
            lr.reasons.append("no logger readings for this stay")
        if minutes > rule.max_minutes_out:
            lr.reasons.append(f"{minutes:.0f} min outside {rule.low:g}–{rule.high:g} °C "
                              f"(allowance {rule.max_minutes_out:g} min)")
        if rs and lr.peak > rule.hard_high:
            lr.reasons.append(f"peak {lr.peak:.1f} °C above the hard limit {rule.hard_high:g} °C")
        if rs and lr.lowest <= rule.hard_low:
            lr.reasons.append(f"lowest {lr.lowest:.1f} °C at or below {rule.hard_low:g} °C (possible freezing)")
        if lr.mkt is not None and lr.mkt > rule.high:
            lr.reasons.append(f"MKT {lr.mkt:.1f} °C above {rule.high:g} °C")
        gap_min = sum((b - a).total_seconds() / 60 for a, b in gaps)
        if gap_min > rule.max_minutes_out:
            lr.reasons.append(f"{gap_min:.0f} min with no readings (missing evidence)")
        out.append(lr)
    return out
