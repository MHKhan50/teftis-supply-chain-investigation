"""Several warehouses and companies, and the FSA's public recall and allergy alerts.

* Network: each company or warehouse keeps its own movement log, with its own site names and its own lot codes.
  A links file joins them: the same physical lot under two codes (the supplier's lot and the buyer's lot), and
  the same site under two names (a depot that is the supplier's "customer 114" and the buyer's "Leeds DC").
  The merged log can be traced across every company, and the result is split back per company.
* FSA alerts: Product Recall Information Notices (PRIN), Allergy Alerts (AA) and Food Alerts for Action (FAFA)
  from the Food Standards Agency's open API (Open Government Licence), checked against stock held at each site
  by product name and batch code. A match is a lead for a person to confirm, never an automatic recall.
"""

from __future__ import annotations

import csv
import json
import re
import urllib.parse
import urllib.request
from collections.abc import Callable
from dataclasses import dataclass
from datetime import date
from pathlib import Path

from .trace import Move, load_moves, notice_rows, trace


# -------------------------------------------------------------------------------------------- network
class _Union:
    def __init__(self):
        self.parent: dict[str, str] = {}

    def find(self, x: str) -> str:
        self.parent.setdefault(x, x)
        while self.parent[x] != x:
            self.parent[x] = self.parent[self.parent[x]]
            x = self.parent[x]
        return x

    def join(self, a: str, b: str) -> None:
        ra, rb = self.find(a), self.find(b)
        if ra != rb:
            self.parent[max(ra, rb)] = min(ra, rb)


def load_links(path: Path | None) -> list[dict]:
    """CSV: kind (lot|site), company_a, code_a, company_b, code_b."""
    if not path:
        return []
    with open(path, newline="", encoding="utf-8") as f:
        rows = [{k: (v or "").strip() for k, v in r.items()} for r in csv.DictReader(f)]
    bad = [i for i, r in enumerate(rows, 2) if r.get("kind") not in ("lot", "site")]
    if bad:
        raise ValueError(f"links rows {bad}: kind must be lot or site")
    return rows


def merge(logs: dict[str, list[Move]], links: list[dict]) -> tuple[list[Move], dict[str, str]]:
    """One movement log for the network. Codes become 'Company/code'; linked codes share one name.
    Returns the moves and, for each merged name, the company that owns it (or 'shared')."""
    u = _Union()
    for r in links:
        u.join(f"{r['kind']}:{r['company_a']}/{r['code_a']}", f"{r['kind']}:{r['company_b']}/{r['code_b']}")

    def name(kind: str, company: str, code: str) -> str:
        return u.find(f"{kind}:{company}/{code}").split(":", 1)[1]

    owner: dict[str, str] = {}
    out = []
    for company, moves in logs.items():
        for m in moves:
            lot = name("lot", company, m.lot)
            src = name("lot" if m.kind == "made_from" else "site", company, m.src)
            dst = name("lot" if m.kind == "made_from" else "site", company, m.dst)
            out.append(Move(lot, src, dst, m.qty, m.day, m.kind))
            for n in (src, dst) if m.kind != "made_from" else ():
                if n:
                    owner[n] = company if owner.get(n, company) == company else "shared"
    return out, owner


def network_trace(logs: dict[str, Path], links: Path | None, company: str, lot: str) -> dict:
    moves, owner = merge({c: load_moves(p) for c, p in logs.items()}, load_links(links))
    u = _Union()
    for r in load_links(links):
        u.join(f"lot:{r['company_a']}/{r['code_a']}", f"lot:{r['company_b']}/{r['code_b']}")
    start = u.find(f"lot:{company}/{lot}").split(":", 1)[1]
    sites = trace(moves, start)
    origin = {m.src for m in moves if m.lot == start and m.kind == "ship"} - {m.dst for m in moves if m.lot == start}
    rows = notice_rows(sites, origin)
    per: dict[str, dict] = {}
    for r in rows:
        c = r["site"].split("/", 1)[0] if owner.get(r["site"], "") != "shared" else "shared"
        d = per.setdefault(c, {"sites": 0, "received": 0.0, "may_remain": 0.0, "gaps": 0})
        d["sites"] += 1
        d["received"] += r["received"]
        d["may_remain"] += r["may_remain"]
        d["gaps"] += r["check"] != "OK"
    return {"lot": start, "rows": rows, "by_company": per}


# ----------------------------------------------------------------------------------------- FSA alerts
FSA = "https://data.food.gov.uk/food-alerts/id.json"
STOP = {"the", "and", "with", "of", "in", "a", "g", "kg", "ml", "x", "pack", "recalls", "recall", "because"}


def fetch_fsa(since: str, types: tuple[str, ...] = ("PRIN", "AA", "FAFA"), opener: Callable | None = None,
              limit: int = 200) -> list[dict]:
    import os

    if os.environ.get("TEFTIS_LOCAL_ONLY", "").lower() in ("1", "true", "yes"):
        raise RuntimeError("TEFTIS_LOCAL_ONLY is on: the FSA alerts were not fetched")
    items: list[dict] = []
    for t in types:
        q = urllib.parse.urlencode({"since": f"{since}T00:00:00Z", "type": t, "_limit": limit, "_view": "full"})
        req = urllib.request.Request(f"{FSA}?{q}", headers={"Accept": "application/json",
                                                             "User-Agent": "teftis (recall checks)"})
        with (opener or urllib.request.urlopen)(req, timeout=30) as r:
            items += json.loads(r.read().decode("utf-8")).get("items", [])
    return items


def _as_list(v) -> list:
    return v if isinstance(v, list) else ([] if v is None else [v])


def _label(v) -> str:
    return v.get("label", "") if isinstance(v, dict) else str(v or "")


def parse_alert(item: dict) -> dict:
    products = []
    for p in _as_list(item.get("productDetails")):
        batches = []
        for b in _as_list(p.get("batchDescription")):
            batches += [str(x) for x in _as_list(b.get("batchCode"))]
            batches += [str(x) for x in _as_list(b.get("lotNumber"))]
        products.append({"name": str(p.get("productName", "")), "pack": str(p.get("packSizeDescription", "")),
                         "batches": [x for x in batches if x],
                         "allergens": [_label(a) for a in _as_list(p.get("allergen"))]})
    allergens = sorted({_label(a) for pr in _as_list(item.get("problem")) for a in _as_list(pr.get("allergen"))}
                       | {a for p in products for a in p["allergens"]} - {""})
    kind = _as_list(item.get("type"))
    kind = (kind[0].get("@id", kind[0].get("label", "")) if kind and isinstance(kind[0], dict)
            else str(kind[0]) if kind else "")
    rb = item.get("reportingBusiness")
    return {"id": item.get("notation", ""), "type": kind.rstrip("/").split("/")[-1],
            "title": item.get("title", ""), "created": item.get("created", ""),
            "business": str(rb.get("commonName", "")) if isinstance(rb, dict) else "",
            "url": item.get("alertURL", ""), "products": products, "allergens": allergens}


def _words(s: str) -> set[str]:
    return {w for w in re.findall(r"[a-z0-9]+", s.lower()) if w not in STOP and not w.isdigit() and len(w) > 1}


def _code(s: str) -> str:
    return re.sub(r"[^A-Z0-9]", "", str(s).upper())


@dataclass
class StockLine:
    site: str
    product: str
    lot: str
    qty: float
    best_before: str = ""


def load_stock(path: Path, site: str = "") -> list[StockLine]:
    """CSV: site, product, lot, qty[, best_before] (a stock count or a stock export), or JSON batches saved from
    the Masmatix Business Suite (GET /api/pharmacy/batches, or any desk's batch list): itemName (or productName,
    name), batchNumber, quantity, expiresOn. JSON has no site column, so `site` names the shop it came from."""
    path = Path(path)
    if path.suffix.lower() == ".json":
        data = json.loads(path.read_text(encoding="utf-8"))
        rows = data.get("content", data.get("items", [])) if isinstance(data, dict) else data
        out = []
        for r in rows:
            item = r.get("item") if isinstance(r.get("item"), dict) else r
            name = item.get("itemName") or item.get("productName") or item.get("name") or ""
            out.append(StockLine(r.get("site") or site or "Business Suite", str(name).strip(),
                                 str(r.get("batchNumber") or r.get("lot") or "").strip(),
                                 float(r.get("quantity") or 0), str(r.get("expiresOn") or "")))
        return out
    out = []
    with open(path, newline="", encoding="utf-8-sig") as f:
        for r in csv.DictReader(f):
            out.append(StockLine(r["site"].strip(), r["product"].strip(), (r.get("lot") or "").strip(),
                                 float(r.get("qty") or 0), (r.get("best_before") or "").strip()))
    return out


def match_alerts(alerts: list[dict], stock: list[StockLine], min_overlap: float = 0.6) -> list[dict]:
    hits = []
    for a in alerts:
        for p in a["products"]:
            pw = _words(p["name"])
            if not pw:
                continue
            codes = {_code(b) for b in p["batches"] if _code(b)}
            for s in stock:
                sw = _words(s.product)
                overlap = len(pw & sw) / len(pw) if sw else 0
                if overlap < min_overlap:
                    continue
                lot = _code(s.lot)
                if codes and lot and any(c == lot or (len(c) >= 4 and c in lot) for c in codes):
                    level = "batch matches: hold this stock and confirm"
                elif codes:
                    level = "product matches, batch differs: check the label"
                else:
                    level = "product matches, the alert lists no batch: check the label"
                hits.append({"alert": a["id"], "type": a["type"], "title": a["title"], "site": s.site,
                             "product": s.product, "lot": s.lot, "qty": s.qty, "level": level, "url": a["url"],
                             "allergens": ", ".join(a["allergens"])})
    rank = {"b": 0, "p": 1}
    hits.sort(key=lambda h: (rank.get(h["level"][0], 2), "differs" in h["level"], h["site"]))
    return hits


def today_iso() -> str:
    return date.today().isoformat()
