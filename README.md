# TEFTİŞ: records-based investigation of product recalls and cold-chain excursions

[![tests](https://github.com/MHKhan50/teftis-supply-chain-investigation/actions/workflows/tests.yml/badge.svg)](https://github.com/MHKhan50/teftis-supply-chain-investigation/actions/workflows/tests.yml)

*Teftiş* is Turkish for inspection (*tafteesh* in Urdu). When something goes wrong in a supply chain, the first hours
go on pulling records together: where did the lot go, how much may still be on a shelf, which batches sat in the
fridge that warmed up, and is any record missing? TEFTİŞ does that from the movement and logger records and writes
a case file a quality or food-safety officer can sign off. It never sends a notice, releases or destroys stock.

## Easy start (no terminal needed)

1. Download this repository (green **Code** button → **Download ZIP**) and unzip it, or clone it.
2. On a Mac, double-click **`start.command`** (the first time, right-click → Open, because it was downloaded).
   On Windows or Linux, run `python -m teftis.ui` after `pip install -e .`.
3. A page opens in your browser. Pick the task, choose your files, press **Run**. The result and every file it
   writes appear on the page, with download links.

The page runs only on your computer and needs the private link printed in the window; nothing is uploaded anywhere.
It is built from the command line, so it always offers exactly what the tool can do.

## Recall tracing

```bash
teftis recall examples/recall/moves.csv --lot FLOUR-0412
```

The movement log has one row per movement: `lot, from, to, qty, date, kind`. `kind` is `ship`, `sold`, `used` or
`destroyed`, or `made_from` for a production step (`from` = input lot, `to` = the lot made from it).

- **Forward:** the recalled lot and every lot made from it, at any depth (flour → bread and buns).
- **Backward:** the lot's own source lots, to check with the supplier (flour ← wheat).
- **Per site:** received, sent on, sold or used, and what may still be on hand.
- **Mass balance:** a site that sent on more than it received has a missing record; it is listed first.

On the example, 5 sites received affected stock and up to 490 units may still be on hand. Depot South sent on 20
more units than it received, so a delivery record is missing; TEFTİŞ flags it instead of treating the site as clear.

## Cold-chain excursions

```bash
teftis coldchain examples/coldchain/readings.csv examples/coldchain/stays.csv --low 2 --high 8 --minutes 60
```

Logger readings (`logger, location, time, temp_c`) and storage stays (`lot, location, from, to`) give, for each lot:

| Check | Rule |
|---|---|
| Time outside the range | consecutive readings on one side of the range; a run lasts until the next reading back inside |
| Allowance | more minutes outside the range than allowed for the product → review |
| Hard limits | any reading above the hard upper limit, or at or below 0 °C (possible freezing) → review |
| Mean kinetic temperature | USP <1160> formula, ΔH/R = 10,000 K; MKT above the upper limit → review |
| Logger gaps | time with no readings is missing evidence, never a safe period; over the allowance → review |

![Cold-chain example](figures/coldchain_example.png)

On the example: insulin lot INS-5521 spent 105 minutes above 8 °C (peak 11.9 °C) against a 60-minute allowance and
is proposed for QA review; vaccine lot VAC-1180 entered Fridge A after the excursion and is within allowance; lot
EPO-3307 had only one 15-minute reading over 8 °C but its logger was silent for 105 minutes, so it is proposed for
review because the evidence is missing.

Data from a Masmatix Business Suite cold store (chamber temperature logs) or pharmacy (batch and expiry) can be
exported to these CSV layouts.

## More tools

`teftis recall` now also writes `timeline.svg`, `flow.svg` (where the stock went; sites with missing records in
red), a recall notice draft per site in `notices/`, an Urdu summary in the case file, and with `--regulator FSA`
(or FSS, MHRA, DRAP, PFA) the regulator report draft. Every case is added to a hash-chained `case_log.jsonl`.

| Command | What it does |
|---|---|
| `teftis shared MOVES --lot L` | from a complaint: the source lots, and every other product made from them |
| `teftis quality MOVES` | duplicates, zero or negative quantities, future dates, shipped before made, sold where never received |
| `teftis drill MOVES --lot L` | mock recall: quantity accounted for, sites with gaps, pass or fail |
| `teftis risk incidents.csv [--deliveries d.csv]` | supplier risk from incident history, recent incidents weighted more |
| `teftis coldchain ... --profile vaccine` | rules for vaccine, insulin, biologic, chilled food, fresh meat, dairy, frozen or ambient medicine |
| `teftis daily readings.csv` | the last 24 hours: excursions and loggers that went silent (exit 1, for a schedule) |
| `teftis logger export.csv --location "Fridge A"` | Testo, ELPRO, Sensitech, LogTag and similar exports (°C or °F) into readings |
| `teftis notes photo.jpg note.pdf --from Depot --to "Shop 1"` | lots and quantities from delivery notes (OCR) into movements to check |
| `teftis epcis events.json` | GS1 EPCIS 2.0 events (shipping, selling, destroying, transformations) into movements |
| `teftis barcode "(01)...(10)...(17)..."` | a GS1 barcode: GTIN, batch, expiry, serial |

## How reliable the checks are

Measured by `eval/sim_bench.py` (2 seconds) on simulated supply chains and fridges where the true answer is known.

**Recall tracing**: 300 random networks per row (plant, 1-3 production steps, 2-4 depots, 6-20 shops), then ship
records deleted at random, as when a delivery note is never entered. Counted over every site that truly holds
affected stock at the end:

| Delivery records lost | Site listed | Not listed, but a missing record is flagged at it or at its sender | Silent miss |
|---|---|---|---|
| 0 | 100.0% (on-hand exact: 100.0%) | 0.0% | 0.0% |
| 1 | 96.3% | 2.7% | 1.0% |
| 2 | 92.7% | 5.7% | 1.6% |
| 4 | 84.5% | 12.3% | 3.2% |

With complete records the trace is exact. With lost records, most gaps show up as a mass-balance flag. The silent
misses are shops whose only delivery note is lost and that recorded no sale afterwards: nothing in the records
points to them, except that their supplier appears to still hold the stock. That is why a recall must count what is
physically on the shelf at every depot listed as holding stock.

**Cold chain**: 400 fridge-days simulated minute by minute (door openings, defrosts, power cuts of 5-200 minutes,
logger dropouts). The truth uses every minute; TEFTİŞ sees only the logger.

| Logger interval | Lots that need review, flagged | Missed | Fine lots flagged | …of which only for missing logger data |
|---|---|---|---|---|
| 5 min | 100.0% | 0 of 188 | 61 | 61 |
| 15 min | 95.7% | 8 of 188 | 62 | 62 |
| 30 min | 92.5% | 14 of 188 | 69 | 69 |

Every false alarm comes from a logger gap longer than the allowance: by design, time without readings is missing
evidence, never a safe period. The misses at 15 and 30 minutes are short excursions that fell between two readings,
so a 5-minute logging interval is worth it for products with a short allowance.

![Simulated recall and cold-chain checks](figures/sim_bench.png)

## Limits

- The records are taken as given; TEFTİŞ shows where they do not add up but cannot find what was never recorded
  (1-3% silent misses in the simulation above when delivery notes are lost).
- The benchmark is simulated; real record errors (wrong lot numbers, typed quantities) are not modelled yet.
- Allowances and limits differ by product; set them from the product's stability data, not the defaults.
- Proposals are for a qualified person (QA or a food-safety officer) to decide.

## Development

```bash
python3 -m venv .venv && source .venv/bin/activate
pip install -e ".[dev]"
ruff check src tests figures eval && pytest -q
python eval/sim_bench.py                  # reliability benchmark, 2 seconds
```

## Several companies and warehouses, FSA alerts and Business Suite stock

```bash
teftis network --log Supplier=supplier_moves.csv --log Buyer=buyer_moves.csv --links links.csv \
               --company Buyer --lot B-9
teftis fsa-alerts stock.csv --since 2026-12-01
teftis fsa-alerts "Faisalabad shop=batches.json" "Lahore shop=lahore.json"
```

- **Across companies and warehouses.** Each company keeps its own log, site names and lot codes. `links.csv`
  (`kind,company_a,code_a,company_b,code_b`) says which lots are the same physical lot (the supplier's S-77 is the
  buyer's B-9) and which sites are the same place. The trace runs over the joined log and the totals are split back
  per company, with linked sites counted as shared.
- **FSA alerts.** Product recall notices, allergy alerts and food alerts for action from the Food Standards
  Agency's open API (Open Government Licence), compared with the stock at each site by product name and batch code.
  Each match is graded: batch matches (hold the stock and confirm), product matches but the batch differs, or the
  alert lists no batch. The command exits 1 when any batch matches, so it can run on a schedule. It never recalls
  anything itself. `TEFTIS_LOCAL_ONLY=1` stops the fetch; `--file` checks alerts saved earlier.
- **Business Suite stock.** Batch lists saved from the Masmatix Business Suite (`itemName`, `batchNumber`,
  `quantity`, `expiresOn`) are read directly; `SITE=file.json` names the shop each file came from.


## Use it as an MCP server

MCP (Model Context Protocol) is the open standard agents and AI apps use to find and call each other's tools.
`teftis-mcp` (or `python -m teftis.mcp_server`) starts TEFTİŞ as an MCP server over stdio, with no extra packages:
its commands become tools that MUAVİN, other agents, or any MCP client can call. Commands that serve, send, publish
or delete are not offered, so a person still takes those steps. A client configuration looks like:

```json
{"mcpServers": {"teftis": {"command": "teftis-mcp"}}}
```

## Authors

**Muzammal Hussain** — Software engineer, data scientist and AI researcher based in Glasgow, United Kingdom
(ORCID: 0009-0001-2570-5686).
