import csv
import json

from teftis import network
from teftis.cli import main


def _csv(path, header, rows):
    with open(path, "w", newline="") as f:
        w = csv.writer(f)
        w.writerow(header)
        w.writerows(rows)
    return path


def test_network_trace(tmp_path):
    h = ["lot", "from", "to", "qty", "date", "kind"]
    sup = _csv(tmp_path / "sup.csv", h, [["S-77", "Plant", "Cust114", 100, "2026-12-01", "ship"],
                                         ["S-77", "Plant", "Cust200", 50, "2026-12-01", "ship"]])
    buy = _csv(tmp_path / "buy.csv", h, [["B-9", "LeedsDC", "Shop1", 60, "2026-12-03", "ship"],
                                         ["B-9", "Shop1", "", 20, "2026-12-04", "sold"],
                                         ["B-9", "LeedsDC", "Shop2", 50, "2026-12-03", "ship"]])
    links = _csv(tmp_path / "links.csv", ["kind", "company_a", "code_a", "company_b", "code_b"],
                 [["lot", "Supplier", "S-77", "Buyer", "B-9"], ["site", "Supplier", "Cust114", "Buyer", "LeedsDC"]])
    res = network.network_trace({"Supplier": sup, "Buyer": buy}, links, "Buyer", "B-9")
    rows = {r["site"]: r for r in res["rows"]}
    assert res["lot"] == "Buyer/B-9" or res["lot"] == "Supplier/S-77"
    leeds = rows["Buyer/LeedsDC"] if "Buyer/LeedsDC" in rows else rows["Supplier/Cust114"]
    assert leeds["received"] == 100 and leeds["sent_on"] == 110 and leeds["check"] != "OK"   # 10 more left
    assert rows["Buyer/Shop1"]["may_remain"] == 40 and rows["Supplier/Cust200"]["may_remain"] == 50
    assert res["by_company"]["shared"]["gaps"] == 1 and res["by_company"]["Buyer"]["sites"] == 2
    assert main(["network", "--log", f"Supplier={sup}", "--log", f"Buyer={buy}", "--links", str(links),
                 "--company", "Supplier", "--lot", "S-77"]) == 0


ALERTS = {"items": [
    {"notation": "FSA-PRIN-08-2026", "title": "Brioche Pasquier recalls Pitch Chocolate and Hazelnut Brioches",
     "type": ["http://data.food.gov.uk/food-alerts/def/PRIN"], "created": "2026-12-20",
     "alertURL": "https://www.food.gov.uk/news-alerts/alert/fsa-prin-08-2026",
     "reportingBusiness": {"commonName": "Brioche Pasquier"},
     "productDetails": [{"productName": "Pitch Chocolate and Hazelnut Brioches", "packSizeDescription": "225g",
                         "batchDescription": [{"batchCode": "UK 034"}]}]},
    {"notation": "FSA-AA-90-2026", "title": "Shop recalls Veg Samosas because of undeclared milk",
     "type": "AA", "productDetails": {"productName": "Veg Samosas"},
     "problem": [{"allergen": [{"label": "Milk"}]}]}]}


def test_fsa_matching(tmp_path):
    stock = _csv(tmp_path / "stock.csv", ["site", "product", "lot", "qty"],
                 [["Glasgow", "Pasquier Pitch Chocolate Hazelnut Brioches 6pk", "UK034", 12],
                  ["Leeds", "Pitch Chocolate & Hazelnut Brioches", "UK 101", 4],
                  ["Leeds", "Veg Samosas x4", "", 30], ["Leeds", "Plain Naan", "N1", 9]])
    alerts = [network.parse_alert(i) for i in ALERTS["items"]]
    assert alerts[0]["type"] == "PRIN" and alerts[0]["products"][0]["batches"] == ["UK 034"]
    assert alerts[1]["allergens"] == ["Milk"] and alerts[0]["business"] == "Brioche Pasquier"
    hits = network.match_alerts(alerts, network.load_stock(stock))
    assert [(h["site"], h["level"].split(":")[0]) for h in hits] == [
        ("Glasgow", "batch matches"), ("Leeds", "product matches, the alert lists no batch"),
        ("Leeds", "product matches, batch differs")]
    f = tmp_path / "alerts.json"
    f.write_text(json.dumps(ALERTS))
    assert main(["fsa-alerts", str(stock), "--file", str(f), "--out", str(tmp_path / "o")]) == 1
    assert (tmp_path / "o" / "fsa_alert_matches.csv").read_text().count("FSA-") == 3


def test_fsa_fetch_uses_the_open_api(monkeypatch):
    seen = []

    class R:
        def __init__(self, req):
            seen.append(req.full_url)

        def __enter__(self):
            return self

        def __exit__(self, *a):
            return False

        def read(self):
            return json.dumps({"items": [ALERTS["items"][0]]}).encode()

    items = network.fetch_fsa("2026-12-01", ("PRIN",), opener=lambda req, timeout: R(req))
    assert len(items) == 1 and "type=PRIN" in seen[0] and "since=2026-12-01T00%3A00%3A00Z" in seen[0]
    monkeypatch.setenv("TEFTIS_LOCAL_ONLY", "1")
    import pytest

    with pytest.raises(RuntimeError):
        network.fetch_fsa("2026-12-01", ("PRIN",), opener=lambda req, timeout: R(req))


def test_business_suite_batches(tmp_path):
    f = tmp_path / "batches.json"
    f.write_text(json.dumps([{"itemName": "Veg Samosas", "batchNumber": "VS-1", "quantity": 7,
                              "expiresOn": "2027-01-10"}]))
    s = network.load_stock(f, "Faisalabad shop")
    assert s[0].site == "Faisalabad shop" and s[0].lot == "VS-1" and s[0].qty == 7
    a = tmp_path / "alerts.json"
    a.write_text(json.dumps(ALERTS))
    assert main(["fsa-alerts", f"Faisalabad shop={f}", "--file", str(a), "--out", str(tmp_path / "o")]) == 0
    assert "Faisalabad shop" in (tmp_path / "o" / "fsa_alert_matches.csv").read_text()
