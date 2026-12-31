"""teftis recall MOVES.csv --lot LOT [--out out]
teftis coldchain READINGS.csv STAYS.csv [--low 2 --high 8 --minutes 60] [--out out]
"""
from __future__ import annotations

import argparse
import csv
import re
import sys
from pathlib import Path

from . import casefile, coldchain, trace


def _network(a) -> int:
    import json as _json
    from datetime import date as _date
    from datetime import timedelta as _td

    from . import network

    if a.cmd == "network":
        logs = {}
        for item in a.log:
            name, _, path = item.partition("=")
            if not path:
                print("--log needs COMPANY=moves.csv", file=sys.stderr)
                return 2
            logs[name.strip()] = Path(path)
        res = network.network_trace(logs, a.links, a.company, a.lot)
        print(f"lot {res['lot']} across {len(logs)} logs")
        for r in res["rows"]:
            print(f"  {r['site']:<28} received {r['received']:>8g}  may remain {r['may_remain']:>8g}  {r['check']}")
        for c, d in res["by_company"].items():
            print(f"{c}: {d['sites']} site(s), {d['may_remain']:g} may remain, {d['gaps']} with missing records")
        return 0
    since = a.since or (_date.today() - _td(days=30)).isoformat()
    raw = (_json.loads(a.file.read_text(encoding="utf-8")).get("items", []) if a.file
           else network.fetch_fsa(since))
    alerts = [network.parse_alert(i) for i in raw]
    stock = []
    for s in a.stock:
        name, _, path = str(s).partition("=") if "=" in str(s) else ("", "", str(s))
        stock += network.load_stock(Path(path), name)
    hits = network.match_alerts(alerts, stock)
    a.out.mkdir(parents=True, exist_ok=True)
    f = a.out / "fsa_alert_matches.csv"
    with open(f, "w", newline="", encoding="utf-8") as fh:
        w = csv.DictWriter(fh, fieldnames=["alert", "type", "level", "site", "product", "lot", "qty", "allergens",
                                            "title", "url"])
        w.writeheader()
        w.writerows(hits)
    print(f"{len(alerts)} alerts since {since}; {len(hits)} possible match(es) in your stock -> {f}")
    for h in hits[:20]:
        print(f"  {h['alert']} {h['site']}: {h['product']} lot {h['lot'] or '-'} ({h['qty']:g}) - {h['level']}")
    return 1 if any(h["level"].startswith("batch") for h in hits) else 0


def main(argv=None) -> int:
    p = argparse.ArgumentParser(prog="teftis", description="Recall tracing and cold-chain excursion review")
    sub = p.add_subparsers(dest="cmd", required=True)
    r = sub.add_parser("recall")
    r.add_argument("moves", type=Path)
    r.add_argument("--lot", required=True)
    r.add_argument("--out", type=Path, default=Path("out"))
    r.add_argument("--product", default="")
    r.add_argument("--reason", default="")
    r.add_argument("--company", default="")
    r.add_argument("--contact", default="")
    r.add_argument("--regulator", choices=["FSA", "FSS", "MHRA", "DRAP", "PFA"], help="also draft the regulator report")
    nw = sub.add_parser("network", help="trace a lot across several companies' or warehouses' movement logs")
    nw.add_argument("--log", action="append", required=True, help="COMPANY=moves.csv, once per company or warehouse")
    nw.add_argument("--links", type=Path, help="CSV kind,company_a,code_a,company_b,code_b joining lots and sites")
    nw.add_argument("--company", required=True, help="the company whose lot code you give")
    nw.add_argument("--lot", required=True)
    fa = sub.add_parser("fsa-alerts", help="FSA recall and allergy alerts checked against your stock at each site")
    fa.add_argument("stock", nargs="+", help="CSV site,product,lot,qty[,best_before], or Business "
                    "Suite batch JSON (SITE=batches.json names its shop)")
    fa.add_argument("--since", help="YYYY-MM-DD (default: 30 days ago)")
    fa.add_argument("--file", type=Path, help="alerts saved earlier (the API's JSON) instead of fetching")
    fa.add_argument("--out", type=Path, default=Path("out"))
    c = sub.add_parser("coldchain")
    c.add_argument("readings", type=Path)
    c.add_argument("stays", type=Path)
    c.add_argument("--low", type=float, default=2.0)
    c.add_argument("--high", type=float, default=8.0)
    c.add_argument("--minutes", type=float, default=60.0, help="allowed minutes outside range per stay")
    c.add_argument("--hard-high", type=float, default=25.0)
    c.add_argument("--interval", type=float, default=15.0, help="logger interval in minutes")
    c.add_argument("--profile", help="rules for a product type: vaccine, insulin, biologic, chilled food, fresh meat, "
                   "dairy, frozen, ambient medicine")
    c.add_argument("--out", type=Path, default=Path("out"))
    sh = sub.add_parser("shared", help="from a complaint: the source lots and every other product made from them")
    sh.add_argument("moves", type=Path)
    sh.add_argument("--lot", required=True)
    q = sub.add_parser("quality", help="record problems that would make a recall miss stock")
    q.add_argument("moves", type=Path)
    dr = sub.add_parser("drill", help="mock recall: time, quantity accounted for, sites with gaps")
    dr.add_argument("moves", type=Path)
    dr.add_argument("--lot", required=True)
    rk = sub.add_parser("risk", help="supplier risk from incidents (CSV: date,supplier,severity)")
    rk.add_argument("incidents", type=Path)
    rk.add_argument("--deliveries", type=Path, help="CSV: supplier,deliveries")
    nt = sub.add_parser("notes", help="read lots and quantities from delivery notes (photos, PDFs or text) into moves")
    nt.add_argument("files", nargs="+", type=Path)
    nt.add_argument("--from", dest="src", required=True)
    nt.add_argument("--to", dest="dst", required=True)
    nt.add_argument("--out", type=Path, default=Path("out/moves_from_notes.csv"))
    ep = sub.add_parser("epcis", help="GS1 EPCIS 2.0 JSON events into a movement log")
    ep.add_argument("file", type=Path)
    ep.add_argument("--out", type=Path, default=Path("out/moves_from_epcis.csv"))
    bc = sub.add_parser("barcode", help="read a GS1 barcode string: GTIN, batch, expiry, serial")
    bc.add_argument("code")
    lg = sub.add_parser("logger", help="a logger export (Testo, ELPRO, Sensitech, LogTag...) into readings.csv")
    lg.add_argument("file", type=Path)
    lg.add_argument("--location", required=True)
    lg.add_argument("--out", type=Path, default=Path("out/readings.csv"))
    dc = sub.add_parser("daily", help="last 24 hours: excursions and silent loggers (exit 1 if any)")
    dc.add_argument("readings", type=Path)
    dc.add_argument("--profile", default="vaccine")
    a = p.parse_args(argv)
    if a.cmd in ("network", "fsa-alerts"):
        return _network(a)
    if a.cmd not in ("recall", "coldchain"):
        return _more(a)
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
        from . import more
        case = (casefile.recall_md(a.lot, rows, moves, origin) + "\n## خلاصہ (اردو)\n\n"
                + more.urdu_summary(a.lot, rows) + "\n")
        (a.out / "recall_case.md").write_text(case, encoding="utf-8")
        (a.out / "timeline.svg").write_text(more.timeline_svg(moves, a.lot), encoding="utf-8")
        (a.out / "flow.svg").write_text(more.flow_svg(moves, a.lot), encoding="utf-8")
        product, reason = a.product or a.lot, a.reason or "to be completed"
        notices = a.out / "notices"
        notices.mkdir(exist_ok=True)
        for r in rows:
            if float(r["received"]) > 0:
                safe = re.sub(r"\W+", "_", r["site"]).strip("_")
                (notices / f"{safe}.txt").write_text(more.recall_notice(r["site"], a.lot, product, reason,
                                                                         a.contact or a.company), encoding="utf-8")
        if a.regulator:
            (a.out / f"report_{a.regulator}.md").write_text(more.regulator_report(
                a.regulator, a.lot, product, reason, rows, a.company, a.contact), encoding="utf-8")
        more.log_case(a.out / "case_log.jsonl", "recall traced", {"lot": a.lot, "sites": len(rows)})
        print(f"{len(rows)} sites; written to {a.out}/recall_case.md (with timeline, flow chart and notice drafts)")
        return 0
    if a.profile:
        from . import more
        rule = more.profile(a.profile)
    else:
        rule = coldchain.Rule(a.low, a.high, a.minutes, a.hard_high, interval_min=a.interval)
    rd = coldchain.load_readings(a.readings)
    rv = coldchain.review(coldchain.load_stays(a.stays), rd, rule)
    ex = coldchain.excursions(rd, rule)
    (a.out / "coldchain_case.md").write_text(casefile.coldchain_md(rv, ex, rule), encoding="utf-8")
    print(f"{len(ex)} excursions, {sum(bool(r.reasons) for r in rv)} lot stays for QA review; "
          f"written to {a.out}/coldchain_case.md")
    return 0


def _more(a) -> int:
    import json

    from . import more
    if a.cmd == "shared":
        for src, prods in more.shared(trace.load_moves(a.moves), a.lot).items():
            print(f"source {src} also went into: {', '.join(sorted(prods))}")
    elif a.cmd == "quality":
        issues = more.quality(trace.load_moves(a.moves))
        print("\n".join(f"- {i}" for i in issues) or "No problems found.")
        return 1 if issues else 0
    elif a.cmd == "drill":
        print(json.dumps(more.drill(trace.load_moves(a.moves), a.lot), indent=1))
    elif a.cmd == "risk":
        with open(a.incidents, encoding="utf-8") as f:
            inc = list(csv.DictReader(f))
        dl = None
        if a.deliveries:
            with open(a.deliveries, encoding="utf-8") as f:
                dl = list(csv.DictReader(f))
        for r in more.supplier_risk(inc, dl):
            print(f"- {r['supplier']}: {r['level']} ({r['score']}, {r['incidents']} incidents)")
    elif a.cmd in ("notes", "epcis"):
        moves = []
        if a.cmd == "notes":
            for f in a.files:
                text = f.read_text(encoding="utf-8") if f.suffix.lower() in (".txt", ".md") else more.ocr(f)
                moves += more.note_moves(text, a.src, a.dst)
        else:
            moves = more.epcis_moves(json.loads(a.file.read_text(encoding="utf-8")))
        a.out.parent.mkdir(parents=True, exist_ok=True)
        with open(a.out, "w", newline="", encoding="utf-8") as f:
            w = csv.writer(f)
            w.writerow(["lot", "from", "to", "qty", "date", "kind"])
            for m in moves:
                w.writerow([m.lot, m.src, m.dst, m.qty, m.day.isoformat(), m.kind])
        print(f"{len(moves)} movements written to {a.out}; check them before tracing")
    elif a.cmd == "barcode":
        print(json.dumps(more.gs1(a.code), indent=1))
    elif a.cmd == "logger":
        rd = more.load_logger_export(a.file, a.location)
        a.out.parent.mkdir(parents=True, exist_ok=True)
        with open(a.out, "w", newline="", encoding="utf-8") as f:
            w = csv.writer(f)
            w.writerow(["logger", "location", "time", "temp_c"])
            for r in rd:
                w.writerow([r.logger, r.location, r.t.isoformat(), r.temp])
        print(f"{len(rd)} readings written to {a.out}")
    elif a.cmd == "daily":
        res = more.daily_check(coldchain.load_readings(a.readings), more.profile(a.profile))
        for e in res["excursions"]:
            print(f"EXCURSION {e['location']}: {e['minutes']:.0f} min, peak {e['peak']} °C ({e['side']})")
        for s in res["silent"]:
            print("SILENT", s)
        print("all within limits" if not res["alert"] else "check the above")
        return 1 if res["alert"] else 0
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
