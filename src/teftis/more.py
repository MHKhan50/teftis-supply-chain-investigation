"""More of an investigation: products that share an ingredient lot, temperature rules per product, GS1 barcodes and
EPCIS events, logger exports from common brands, lots and quantities read from delivery notes, data quality checks,
a mock recall drill, supplier risk, a timeline and a flow diagram, regulator report and recall notice drafts, a
daily logger check, an Urdu summary, and a tamper-evident case log.

Drafts only: TEFTİŞ never sends a notice, releases or destroys stock.
"""
from __future__ import annotations

import csv
import hashlib
import json
import re
import shutil
import subprocess
import tempfile
import time
from collections import Counter, defaultdict
from dataclasses import asdict
from datetime import date, datetime, timedelta
from pathlib import Path

from . import trace
from .coldchain import Reading, Rule
from .trace import Move

BLUE, YELLOW, GREEN, RED = "#1F5AA6", "#F2B705", "#5BAE5B", "#D62828"


# ------------------------------------------------------------------------------------------- shared lots
def shared(moves: list[Move], lot: str) -> dict[str, set[str]]:
    """From a complaint about one product lot: its source lots, and every other product lot made from them."""
    sources = trace.source_lots(moves, lot)
    out = {}
    for s in sources:
        siblings = trace.affected_lots(moves, s) - {s, lot} - sources
        if siblings:
            out[s] = siblings
    return out


# ------------------------------------------------------------------------------------------ product rules
PROFILES = {
    "vaccine": Rule(2, 8, 30, 25, 0, 15),           # most vaccines: 2-8 °C, never frozen
    "insulin": Rule(2, 8, 60, 30, 0, 15),           # unopened in the fridge; brief room temperature tolerated
    "biologic": Rule(2, 8, 30, 25, 0, 15),
    "chilled food": Rule(0, 5, 120, 8, -2, 15),     # UK legal limit 8 °C, good practice 5 °C
    "fresh meat": Rule(-1, 4, 60, 7, -3, 15),
    "dairy": Rule(0, 5, 120, 8, -2, 15),
    "frozen": Rule(-40, -18, 120, -12, -60, 15),
    "ambient medicine": Rule(15, 25, 240, 30, 2, 30),
}


def profile(name: str) -> Rule:
    if name not in PROFILES:
        raise ValueError(f"profile must be one of: {', '.join(PROFILES)}")
    return PROFILES[name]


# ---------------------------------------------------------------------------------------------- GS1
AI = {"00": ("sscc", 18), "01": ("gtin", 14), "02": ("content_gtin", 14), "10": ("batch", None),
      "11": ("production_date", 6), "13": ("pack_date", 6), "15": ("best_before", 6), "17": ("expiry", 6),
      "21": ("serial", None), "30": ("count", None), "37": ("units", None), "310": ("net_kg", 7),
      "400": ("order", None), "414": ("location_gln", 13)}
GS = "\x1d"


def gs1(code: str) -> dict[str, str]:
    """A GS1-128 or GS1 DataMatrix element string, with or without (AI) brackets: '(01)0950...(10)ABC(17)271231'."""
    out = {}
    if "(" in code:
        for ai, val in re.findall(r"\((\d{2,4})\)([^(]+)", code):
            key = AI.get(ai, AI.get(ai[:3], (ai, None)))[0]
            out[key] = _gs1_value(key, ai, val.strip())
        return out
    s = code.replace("]C1", "").replace("]d2", "")
    while s:
        ai = next((a for a in sorted(AI, key=len, reverse=True) if s.startswith(a)), None)
        if ai is None:
            break
        key, n = AI[ai]
        s = s[len(ai):]
        if n:
            val, s = s[:n], s[n:]
        else:
            val, _, s = s.partition(GS)
        out[key] = _gs1_value(key, ai, val)
    return out


def _gs1_value(key: str, ai: str, val: str) -> str:
    if key in ("expiry", "best_before", "production_date", "pack_date") and re.fullmatch(r"\d{6}", val):
        yy, mm, dd = int(val[:2]), int(val[2:4]), int(val[4:])
        if dd == 0:                                     # GS1: day 00 means the last day of the month
            dd = ((date(2000 + yy + (mm == 12), mm % 12 + 1, 1)) - timedelta(days=1)).day
        return date(2000 + yy, mm, dd).isoformat()
    if key == "net_kg" and len(val) == 7:
        return str(int(val[1:]) / 10 ** int(val[0]))
    return val


# --------------------------------------------------------------------------------------------- EPCIS
def _lot_of(epc: str) -> str:
    m = re.search(r"lgtin:[\d.]+\.([^.]+)$", epc) or re.search(r"/10/([^/?]+)", epc)
    if m:
        return m.group(1)
    m = re.search(r"sgtin:[\d.]+\.(\d+)$", epc)
    return epc if not m else epc


def _site(e: dict, key: str) -> str:
    v = e.get(key) or {}
    return (v.get("id") if isinstance(v, dict) else v) or ""


def epcis_moves(doc: dict) -> list[Move]:
    """EPCIS 2.0 JSON events as movements: shipping and receiving between sites, retail selling, destroying, and
    TransformationEvents (input lots made into output lots)."""
    body = doc.get("epcisBody") or doc
    events = body.get("eventList") or doc.get("eventList") or []
    out = []
    for e in events:
        day = date.fromisoformat(str(e.get("eventTime", ""))[:10]) if e.get("eventTime") else date.today()
        step = str(e.get("bizStep", "")).rsplit(":", 1)[-1].rsplit("/", 1)[-1].lower()
        qty = {(_lot_of(q.get("epcClass", ""))): float(q.get("quantity", 0)) for q in e.get("quantityList", [])}
        for epc in e.get("epcList", []):
            qty[_lot_of(epc)] = qty.get(_lot_of(epc), 0) + 1
        if e.get("type") == "TransformationEvent":
            ins = [_lot_of(q.get("epcClass", "")) for q in e.get("inputQuantityList", [])] + \
                  [_lot_of(x) for x in e.get("inputEPCList", [])]
            outs = [_lot_of(q.get("epcClass", "")) for q in e.get("outputQuantityList", [])] + \
                   [_lot_of(x) for x in e.get("outputEPCList", [])]
            out += [Move(o, i, o, 0, day, "made_from") for i in ins for o in outs]
            continue
        src = next((s.get("source") for s in e.get("sourceList", []) if s.get("source")), "") or _site(e, "bizLocation")
        dst = next((d.get("destination") for d in e.get("destinationList", []) if d.get("destination")), "")
        for lot, q in qty.items():
            if step in ("shipping", "departing") and dst:
                out.append(Move(lot, src, dst, q, day, "ship"))
            elif step in ("retail_selling", "dispensing"):
                out.append(Move(lot, _site(e, "bizLocation"), "", q, day, "sold"))
            elif step in ("destroying", "decommissioning"):
                out.append(Move(lot, _site(e, "bizLocation"), "", q, day, "destroyed"))
    return out


# ------------------------------------------------------------------------------------------ logger files
def load_logger_export(path: Path, location: str = "", logger: str = "") -> list[Reading]:
    """CSV exports from data loggers (Testo, ELPRO, Sensitech, LogTag and others): finds the time and temperature
    columns by their headings, skips the export's header lines, accepts °F."""
    lines = Path(path).read_text(encoding="utf-8-sig", errors="replace").splitlines()
    start = next((i for i, ln in enumerate(lines) if re.search(r"(time|date)", ln, re.I) and
                  re.search(r"(temp|°c|°f|\bc\b)", ln, re.I)), 0)
    delim = ";" if lines[start].count(";") > lines[start].count(",") else ("\t" if "\t" in lines[start] else ",")
    rows = list(csv.reader(lines[start:], delimiter=delim))
    head = [h.strip().lower() for h in rows[0]]
    ti = next((i for i, h in enumerate(head) if "time" in h), None)
    di = next((i for i, h in enumerate(head) if "date" in h and i != ti), None)
    if ti is None:
        ti, di = di, None
    te = next(i for i, h in enumerate(head) if "temp" in h or "°c" in h or "°f" in h)
    fahrenheit = "°f" in head[te] or "(f)" in head[te]
    out = []
    for r in rows[1:]:
        if len(r) <= max(ti, te) or not r[te].strip():
            continue
        stamp = (r[di] + " " + r[ti]) if di is not None else r[ti]
        t = _parse_time(stamp.strip())
        if t is None:
            continue
        v = float(r[te].replace(",", ".").strip())
        out.append(Reading(logger or Path(path).stem, location or Path(path).stem, t,
                           round((v - 32) * 5 / 9, 2) if fahrenheit else v))
    return sorted(out, key=lambda x: x.t)


def _parse_time(s: str) -> datetime | None:
    for fmt in ("%Y-%m-%dT%H:%M:%S", "%Y-%m-%d %H:%M:%S", "%Y-%m-%d %H:%M", "%d/%m/%Y %H:%M:%S", "%d/%m/%Y %H:%M",
                "%d.%m.%Y %H:%M:%S", "%d.%m.%Y %H:%M", "%m/%d/%Y %H:%M:%S", "%m/%d/%Y %I:%M:%S %p"):
        try:
            return datetime.strptime(s, fmt)
        except ValueError:
            continue
    try:
        return datetime.fromisoformat(s)
    except ValueError:
        return None


# ------------------------------------------------------------------------------------------ delivery notes
LOT = re.compile(r"\b(?:lot|batch|lot no\.?|batch no\.?)\s*[:#]?\s*([A-Z0-9][A-Z0-9\-/]{2,})", re.I)
QTY = re.compile(r"\b(?:qty|quantity|units|cases)\s*[:#]?\s*(\d+(?:\.\d+)?)", re.I)
DATE = re.compile(r"\b(\d{4}-\d{2}-\d{2}|\d{1,2}[/.-]\d{1,2}[/.-]\d{2,4})\b")


def note_moves(text: str, src: str, dst: str) -> list[Move]:
    """Lots and quantities from a delivery note's text (each line with a lot and a quantity)."""
    day = date.today()
    m = DATE.search(text)
    if m:
        raw = m.group(1)
        for fmt in ("%Y-%m-%d", "%d/%m/%Y", "%d-%m-%Y", "%d.%m.%Y", "%d/%m/%y"):
            try:
                day = datetime.strptime(raw, fmt).date()
                break
            except ValueError:
                continue
    out = []
    for line in text.splitlines():
        lot, qty = LOT.search(line), QTY.search(line)
        if lot and qty:
            out.append(Move(lot.group(1), src, dst, float(qty.group(1)), day, "ship"))
    return out


def ocr(path: Path) -> str:
    """Text of a photographed or scanned delivery note (tesseract; brew install tesseract poppler)."""
    if not shutil.which("tesseract"):
        raise RuntimeError("install tesseract: brew install tesseract")
    if Path(path).suffix.lower() == ".pdf":
        with tempfile.TemporaryDirectory() as d:
            subprocess.run(["pdftoppm", "-r", "300", "-png", str(path), f"{d}/p"], check=True, capture_output=True)
            return "\n".join(subprocess.run(["tesseract", str(p), "-"], capture_output=True, text=True).stdout
                             for p in sorted(Path(d).glob("p*.png")))
    return subprocess.run(["tesseract", str(path), "-"], capture_output=True, text=True).stdout


# -------------------------------------------------------------------------------------------- data quality
def quality(moves: list[Move], today: date | None = None) -> list[str]:
    """Problems in the records that would make a recall miss stock: duplicates, zero or negative quantities,
    future dates, lots shipped before they were made, sales from sites that never received the lot."""
    today = today or date.today()
    issues = []
    for k, n in Counter((m.lot, m.src, m.dst, m.qty, m.day, m.kind) for m in moves).items():
        if n > 1:
            issues.append(f"duplicate record ×{n}: {k[0]} {k[1]}→{k[2]} {k[3]:g} on {k[4]}")
    made = {}
    for m in moves:
        if m.kind == "made_from":
            made[m.dst] = min(made.get(m.dst, m.day), m.day)
    received = defaultdict(set)
    for m in sorted(moves, key=lambda m: m.day):
        if m.kind != "made_from" and m.qty <= 0:
            issues.append(f"{m.lot}: quantity {m.qty:g} on {m.day} ({m.kind})")
        if m.day > today:
            issues.append(f"{m.lot}: dated in the future ({m.day})")
        if m.kind == "ship" and m.lot in made and m.day < made[m.lot]:
            issues.append(f"{m.lot}: shipped on {m.day}, before it was made on {made[m.lot]}")
        if m.kind == "ship":
            received[m.lot].add(m.dst)
        if m.kind in ("sold", "used") and m.src not in received[m.lot] and \
                not any(x.kind == "ship" and x.src == m.src and x.lot == m.lot for x in moves):
            issues.append(f"{m.lot}: sold at {m.src}, which has no record of receiving it")
    return issues


# ------------------------------------------------------------------------------------------- mock recall
def drill(moves: list[Move], lot: str, target_hours: float = 4.0) -> dict:
    """A mock recall: how long the trace takes, how much of what left the origin is accounted for (sold, used,
    destroyed or still at a known site), and whether every site's numbers add up."""
    t0 = time.perf_counter()
    sites = trace.trace(moves, lot)
    lots = trace.affected_lots(moves, lot)
    secs = time.perf_counter() - t0
    shipped_out = sum(m.qty for m in moves if m.kind == "ship" and m.lot in lots and
                      m.src not in {x.dst for x in moves if x.kind == "ship" and x.lot in lots})
    ends = sum(s.sold for s in sites.values()) + sum(max(0.0, s.may_remain) for s in sites.values()
                                                     if s.received > 0)
    bad = [s.name for s in sites.values() if not s.balance_ok and s.received > 0]
    accounted = min(1.0, ends / shipped_out) if shipped_out else 1.0
    return {"lot": lot, "seconds": round(secs, 3), "sites": len(sites), "shipped": shipped_out,
            "accounted_for": round(accounted * 100, 1), "sites_with_gaps": bad,
            "passed": accounted >= 0.999 and not bad,
            "note": f"FSA guidance expects a full trace within {target_hours:g} hours; records were traced in "
                    f"{secs:.3f} s, so the time that matters is getting the records."}


# ------------------------------------------------------------------------------------------- supplier risk
def supplier_risk(incidents: list[dict], deliveries: list[dict] | None = None,
                  today: date | None = None) -> list[dict]:
    """Risk per supplier from its incident history (date, supplier, severity 1-3), weighted by how recent, per 100
    deliveries when delivery counts are given."""
    today = today or date.today()
    score = defaultdict(float)
    count = Counter()
    for i in incidents:
        age = (today - date.fromisoformat(i["date"])).days
        w = 0.5 ** (age / 365)                      # an incident counts half after a year
        score[i["supplier"]] += float(i.get("severity", 1)) * w
        count[i["supplier"]] += 1
    n_del = Counter({d["supplier"]: int(d["deliveries"]) for d in (deliveries or [])})
    out = []
    for s in set(score) | set(n_del):
        rate = score[s] / n_del[s] * 100 if n_del.get(s) else score[s]
        out.append({"supplier": s, "incidents": count[s], "score": round(rate, 2),
                    "level": "high" if rate >= 3 else "medium" if rate >= 1 else "low"})
    return sorted(out, key=lambda r: -r["score"])


# ------------------------------------------------------------------------------------------------ pictures
def timeline_svg(moves: list[Move], lot: str) -> str:
    """Every movement of the affected lots on one time line: blue = shipped, yellow = made, green = sold or used,
    red = destroyed."""
    lots = trace.affected_lots(moves, lot)
    ev = sorted((m for m in moves if m.lot in lots or (m.kind == "made_from" and m.dst in lots)), key=lambda m: m.day)
    if not ev:
        return ""
    d0, d1 = ev[0].day, ev[-1].day
    span = max(1, (d1 - d0).days)
    W, row = 760, 22
    H = 60 + row * len(ev)
    col = {"ship": BLUE, "made_from": YELLOW, "sold": GREEN, "used": GREEN, "destroyed": RED}
    parts = [f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 {W} {H}" font-family="Helvetica,Arial">',
             f'<text x="10" y="20" font-size="14" font-weight="bold">Timeline: lot {lot}</text>']
    for i, m in enumerate(ev):
        x = 230 + (m.day - d0).days / span * (W - 260)
        y = 45 + i * row
        label = (f"{m.src} → {m.dst}" if m.kind == "ship" else f"made from {m.src}" if m.kind == "made_from"
                 else f"{m.kind} at {m.src}")
        parts.append(f'<circle cx="{x:.1f}" cy="{y}" r="6" fill="{col.get(m.kind, BLUE)}"/>'
                     f'<text x="10" y="{y + 4}" font-size="11">{m.day} {m.lot}</text>'
                     f'<text x="{min(x + 10, W - 200):.1f}" y="{y + 4}" font-size="11">{label}'
                     f'{"" if m.kind == "made_from" else f" ({m.qty:g})"}</text>')
    parts.append("</svg>")
    return "".join(parts)


def flow_svg(moves: list[Move], lot: str) -> str:
    """Where the stock went, as a left-to-right flow: origin, then each tier of sites; line width = quantity."""
    lots = trace.affected_lots(moves, lot)
    ships = [m for m in moves if m.kind == "ship" and m.lot in lots]
    if not ships:
        return ""
    tier, frontier = {}, {m.src for m in ships} - {m.dst for m in ships}
    for s in frontier:
        tier[s] = 0
    changed = True
    while changed:
        changed = False
        for m in ships:
            if m.src in tier and tier.get(m.dst, -1) < tier[m.src] + 1:
                tier[m.dst] = tier[m.src] + 1
                changed = True
    cols = defaultdict(list)
    for s, t in sorted(tier.items(), key=lambda kv: (kv[1], kv[0])):
        cols[t].append(s)
    W = 220 * (max(cols) + 1) + 40
    H = max(len(v) for v in cols.values()) * 60 + 60
    pos = {s: (30 + 220 * t, 50 + i * 60) for t, ss in cols.items() for i, s in enumerate(ss)}
    top = max(m.qty for m in ships) or 1
    parts = [f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 {W} {H}" font-family="Helvetica,Arial">',
             f'<text x="10" y="20" font-size="14" font-weight="bold">Where lot {lot} went</text>']
    for m in ships:
        (x1, y1), (x2, y2) = pos[m.src], pos[m.dst]
        parts.append(f'<line x1="{x1 + 160}" y1="{y1 + 15}" x2="{x2}" y2="{y2 + 15}" stroke="{BLUE}" '
                     f'stroke-opacity="0.6" stroke-width="{1 + 7 * m.qty / top:.1f}"><title>{m.qty:g} on {m.day}'
                     f'</title></line>')
    sites = trace.trace(moves, lot)
    for s, (x, y) in pos.items():
        bad = s in sites and not sites[s].balance_ok
        parts.append(f'<rect x="{x}" y="{y}" width="160" height="30" rx="5" fill="#fff" stroke="'
                     f'{RED if bad else BLUE}" stroke-width="{2 if bad else 1}"/><text x="{x + 8}" y="{y + 19}" '
                     f'font-size="11">{s[:22]}</text>')
    parts.append("</svg>")
    return "".join(parts)


# ------------------------------------------------------------------------------------------------- drafts
REGULATORS = {
    "FSA": "Food Standards Agency (UK): food incident report",
    "FSS": "Food Standards Scotland: food incident report",
    "MHRA": "MHRA (UK): defective medicines report",
    "DRAP": "Drug Regulatory Authority of Pakistan: product recall report",
    "PFA": "Punjab Food Authority: food safety incident report",
}


def regulator_report(regulator: str, lot: str, product: str, reason: str, rows: list[dict], company: str,
                     contact: str) -> str:
    if regulator not in REGULATORS:
        raise ValueError(f"regulator must be one of {', '.join(REGULATORS)}")
    remain = sum(max(0.0, float(r["may_remain"])) for r in rows)
    gaps = [r["site"] for r in rows if r["check"] != "OK"]
    L = [f"# DRAFT: {REGULATORS[regulator]}", "", "*Draft for the responsible person to check and send. Not sent.*", "",
         f"- **Company:** {company}", f"- **Contact:** {contact}", f"- **Product:** {product}",
         f"- **Lot / batch:** {lot}", f"- **Reason:** {reason}", f"- **Date prepared:** {date.today():%d %B %Y}",
         f"- **Sites that received the lot:** {len(rows)}", f"- **Quantity that may remain in the chain:** {remain:g}",
         f"- **Sites with incomplete records:** {', '.join(gaps) or 'none'}", "", "## Distribution", "",
         "| Site | Received | Sold or used | May remain | Records |", "|---|---|---|---|---|"]
    L += [f"| {r['site']} | {r['received']:g} | {r['sold_or_used']:g} | {r['may_remain']:g} | {r['check']} |"
          for r in rows]
    L += ["", "## Action proposed", "", "- Stop sale and withdraw from the sites above.",
          "- Point-of-sale notice where the product reached consumers.", "- Root cause: to be completed.", ""]
    return "\n".join(L)


def recall_notice(site: str, lot: str, product: str, reason: str, contact: str, lang: str = "en") -> str:
    text = {
        "en": f"PRODUCT RECALL: {product}, lot {lot}\n\nTo: {site}\n\nPlease stop selling and remove from sale all "
              f"stock of {product}, lot {lot}, straight away. Reason: {reason}. Keep the stock apart and do not "
              f"destroy it until we tell you. Reply with the quantity you hold.\n\nContact: {contact}",
        "ur": f"پروڈکٹ واپسی: {product}، لاٹ {lot}\n\nبنام: {site}\n\nبراہِ کرم {product} لاٹ {lot} کی فروخت فوراً "
              f"بند کریں اور تمام اسٹاک شیلف سے ہٹا دیں۔ وجہ: {reason}۔ اسٹاک الگ رکھیں اور ہماری ہدایت تک ضائع نہ "
              f"کریں۔ اپنے پاس موجود مقدار بتائیں۔\n\nرابطہ: {contact}",
    }
    return "DRAFT, not sent\n\n" + text.get(lang, text["en"])


def urdu_summary(lot: str, rows: list[dict]) -> str:
    remain = sum(max(0.0, float(r["may_remain"])) for r in rows)
    gaps = [r["site"] for r in rows if r["check"] != "OK"]
    return (f"لاٹ {lot}: {len(rows)} جگہوں تک پہنچا۔ ممکنہ طور پر {remain:g} یونٹ ابھی سپلائی چین میں ہیں۔ "
            + (f"ان جگہوں کا ریکارڈ نامکمل ہے: {'، '.join(gaps)}۔" if gaps else "تمام جگہوں کا حساب پورا ہے۔"))


# -------------------------------------------------------------------------------------------- daily check
def daily_check(readings: list[Reading], rule: Rule, now: datetime | None = None, hours: int = 24) -> dict:
    """The last day's readings per location: excursions and logger silence (no reading for 2 intervals)."""
    from .coldchain import excursions
    now = now or max((r.t for r in readings), default=datetime.now())
    recent = [r for r in readings if r.t >= now - timedelta(hours=hours)]
    ex = excursions(recent, rule)
    silent = []
    for loc in {r.location for r in readings}:
        last = max((r.t for r in readings if r.location == loc), default=None)
        if last is None or (now - last).total_seconds() / 60 > 2 * rule.interval_min:
            silent.append(f"{loc}: no reading since {last}")
    return {"excursions": [asdict(e) for e in ex], "silent": silent, "alert": bool(ex or silent)}


# ---------------------------------------------------------------------------------------------- case log
def log_case(path: Path, event: str, detail: dict) -> str:
    """Append to a hash-chained case log: each line holds the previous line's hash, so an edit shows."""
    path = Path(path)
    prev = "0" * 64
    if path.exists():
        last = [ln for ln in path.read_text(encoding="utf-8").splitlines() if ln.strip()]
        if last:
            prev = json.loads(last[-1])["hash"]
    rec = {"time": datetime.now().isoformat(timespec="seconds"), "event": event, "detail": detail, "prev": prev}
    rec["hash"] = hashlib.sha256(json.dumps(rec, sort_keys=True, default=str).encode()).hexdigest()
    with open(path, "a", encoding="utf-8") as f:
        f.write(json.dumps(rec, default=str) + "\n")
    return rec["hash"]


def verify_log(path: Path) -> bool:
    prev = "0" * 64
    for ln in Path(path).read_text(encoding="utf-8").splitlines():
        rec = json.loads(ln)
        h = rec.pop("hash")
        digest = hashlib.sha256(json.dumps(rec, sort_keys=True, default=str).encode()).hexdigest()
        if rec["prev"] != prev or digest != h:
            return False
        prev = h
    return True
