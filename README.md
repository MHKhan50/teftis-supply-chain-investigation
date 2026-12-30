# TEFTİŞ: records-based investigation of product recalls and cold-chain excursions

[![tests](https://github.com/MHKhan50/teftis-supply-chain-investigation/actions/workflows/tests.yml/badge.svg)](https://github.com/MHKhan50/teftis-supply-chain-investigation/actions/workflows/tests.yml)

*Teftiş* is Turkish for inspection (*tafteesh* in Urdu). When something goes wrong in a supply chain, the first hours
go on pulling records together: where did the lot go, how much may still be on a shelf, which batches sat in the
fridge that warmed up, and is any record missing? TEFTİŞ does that from the movement and logger records and writes
a case file a quality or food-safety officer can sign off. It never sends a notice, releases or destroys stock.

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

## Limits

- The records are taken as given; TEFTİŞ shows where they do not add up but cannot find what was never recorded.
- Allowances and limits differ by product; set them from the product's stability data, not the defaults.
- Proposals are for a qualified person (QA or a food-safety officer) to decide.

## Development

```bash
python3 -m venv .venv && source .venv/bin/activate
pip install -e ".[dev]"
ruff check src tests figures && pytest -q
```

## Authors

**Muzammal Hussain** — Software engineer, data scientist and AI researcher based in Glasgow, United Kingdom
(ORCID: 0009-0001-2570-5686).
