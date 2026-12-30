"""Writes the investigation as a case file a quality or food-safety officer can sign off: what was found, the
evidence for each line, what is missing, and the proposed actions. Nothing is sent, released or destroyed."""
from __future__ import annotations

from .coldchain import Excursion, LotReview, Rule
from .trace import source_lots


def recall_md(lot: str, rows: list[dict], moves, origin: set[str]) -> str:
    gaps = [r for r in rows if r["check"] != "OK"]
    remain = sum(max(0.0, r["may_remain"]) for r in rows)
    out = [f"# Recall case file: lot {lot}", "",
           f"{len(rows)} sites received affected stock; up to **{remain:g} units may still be on hand**. "
           f"{len(gaps)} site(s) have records that do not add up.", "",
           "## Lots covered", "", f"- Recalled: {lot}"]
    made = sorted({r_lot for r in rows for r_lot in r["lots"].split(", ")} - {lot})
    if made:
        out.append(f"- Made from it (also affected): {', '.join(made)}")
    src = sorted(source_lots(moves, lot))
    if src:
        out.append(f"- Its own source lots (check the supplier): {', '.join(src)}")
    out += ["", "## Sites to contact", "", "| Site | Lots | Received | Sent on | Sold / used | May remain | Records |",
            "|---|---|---|---|---|---|---|"]
    for r in rows:
        out.append(f"| {r['site']} | {r['lots']} | {r['received']:g} | {r['sent_on']:g} | {r['sold_or_used']:g} | "
                   f"{r['may_remain']:g} | {r['check']} |")
    out += ["", "## Proposed actions (for approval)", "",
            "- [ ] Ask every site above with stock possibly remaining to stop sale and quarantine it.",
            "- [ ] Get the missing records from sites marked 'a record is missing' before closing the case.",
            "- [ ] Notify the regulator as your procedure requires (in the UK, the Food Standards Agency for food).",
            "", "Nothing has been sent. A person approves every notice.", ""]
    return "\n".join(out)


def coldchain_md(reviews: list[LotReview], exc: list[Excursion], rule: Rule) -> str:
    q = [r for r in reviews if r.reasons]
    out = [f"# Cold-chain case file ({rule.low:g}–{rule.high:g} °C)", "",
           f"{len(exc)} excursion(s) found; {len(q)} of {len(reviews)} lot stays proposed for QA review.", "",
           "## Excursions", "", "| Location | Start | End | Minutes | Peak / lowest | Side |",
           "|---|---|---|---|---|---|"]
    for e in exc:
        out.append(f"| {e.location} | {e.start:%Y-%m-%d %H:%M} | {e.end:%Y-%m-%d %H:%M} | {e.minutes:.0f} | "
                   f"{e.peak:.1f} °C | {e.side} |")
    out += ["", "## Lots", "", "| Lot | Location | Minutes out | Peak | Lowest | MKT | Proposal | Reasons |",
            "|---|---|---|---|---|---|---|---|"]
    for r in reviews:
        m = f"{r.mkt:.1f} °C" if r.mkt is not None else "–"
        out.append(f"| {r.lot} | {r.location} | {r.minutes_out:g} | {r.peak:.1f} | {r.lowest:.1f} | {m} | "
                   f"{r.proposal} | {'; '.join(r.reasons) or '–'} |")
    out += ["", "MKT: USP <1160>, ΔH/R = 10,000 K. A logger gap is reported as missing evidence.", "",
            "The proposals are for a qualified person to decide; no stock has been released or destroyed.", ""]
    return "\n".join(out)
