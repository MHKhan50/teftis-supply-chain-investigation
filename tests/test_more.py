from datetime import date, datetime, timedelta
from pathlib import Path

from teftis import coldchain, more, trace
from teftis.cli import main
from teftis.trace import Move

EX = Path(__file__).resolve().parents[1] / "examples"


def test_shared_profiles_and_barcodes():
    moves = trace.load_moves(EX / "recall" / "moves.csv")
    s = more.shared(moves, "BREAD-2207")
    assert any("BUNS-2208" in v for v in s.values())
    assert more.profile("frozen").high == -18
    g = more.gs1("(01)09506000134352(17)271200(10)ABC123")
    assert g == {"gtin": "09506000134352", "expiry": "2027-12-31", "batch": "ABC123"}
    raw = more.gs1("0109506000134352" + "10ABC123" + more.GS + "17270630")
    assert raw["batch"] == "ABC123" and raw["expiry"] == "2027-06-30"


def test_epcis_and_notes():
    doc = {"epcisBody": {"eventList": [
        {"type": "TransformationEvent", "eventTime": "2026-11-02T08:00:00Z",
         "inputQuantityList": [{"epcClass": "urn:epc:class:lgtin:4012345.012345.FLOUR-1", "quantity": 50}],
         "outputQuantityList": [{"epcClass": "urn:epc:class:lgtin:4012345.012346.BREAD-9", "quantity": 400}]},
        {"type": "ObjectEvent", "eventTime": "2026-11-03T08:00:00Z", "bizStep": "urn:epcglobal:cbv:bizstep:shipping",
         "quantityList": [{"epcClass": "urn:epc:class:lgtin:4012345.012346.BREAD-9", "quantity": 120}],
         "sourceList": [{"source": "Bakery"}], "destinationList": [{"destination": "Shop 1"}]},
        {"type": "ObjectEvent", "eventTime": "2026-11-04T10:00:00Z", "bizStep": "retail_selling",
         "bizLocation": {"id": "Shop 1"},
         "quantityList": [{"epcClass": "urn:epc:class:lgtin:4012345.012346.BREAD-9", "quantity": 20}]}]}}
    m = more.epcis_moves(doc)
    assert [(x.kind, x.lot) for x in m] == [("made_from", "BREAD-9"), ("ship", "BREAD-9"), ("sold", "BREAD-9")]
    assert m[1].src == "Bakery" and m[1].dst == "Shop 1" and m[1].qty == 120
    note = "DELIVERY NOTE 12/11/2026\nLot: BREAD-9  Qty: 40\nBatch no. BUNS-22 qty 12\nThank you"
    n = more.note_moves(note, "Depot", "Shop 2")
    assert [(x.lot, x.qty) for x in n] == [("BREAD-9", 40.0), ("BUNS-22", 12.0)] and n[0].day == date(2026, 11, 12)


def test_logger_exports(tmp_path):
    f = tmp_path / "testo.csv"
    f.write_text("Testo 174T export\nSerial;12345\n\nDate;Time;Temperature [°C]\n10.12.2026;00:00:00;4,5\n"
                 "10.12.2026;00:15:00;9,1\n")
    r = more.load_logger_export(f, "Fridge A")
    assert [x.temp for x in r] == [4.5, 9.1] and r[1].t == datetime(2026, 12, 10, 0, 15)
    g = tmp_path / "f.csv"
    g.write_text("Time,Temp (F)\n2026-12-10 00:00:00,41\n")
    assert more.load_logger_export(g, "Van")[0].temp == 5.0


def test_quality_drill_and_risk():
    d = date(2026, 11, 1)
    moves = [Move("B1", "F1", "B1", 0, d + timedelta(days=2), "made_from"),
             Move("B1", "Plant", "Depot", 100, d + timedelta(days=1), "ship"),     # before it was made
             Move("B1", "Plant", "Depot", 100, d + timedelta(days=1), "ship"),     # duplicate
             Move("B1", "Shop X", "", 5, d + timedelta(days=4), "sold"),            # never received
             Move("B1", "Plant", "Depot", -3, d + timedelta(days=5), "ship")]
    issues = more.quality(moves, today=date(2026, 12, 1))
    text = " ".join(issues)
    assert "duplicate" in text and "before it was made" in text and "no record of receiving" in text and "-3" in text
    ok = [Move("L", "Plant", "Depot", 100, d, "ship"), Move("L", "Depot", "Shop", 60, d, "ship"),
          Move("L", "Shop", "", 60, d, "sold")]
    r = more.drill(ok, "L")
    assert r["passed"] and r["accounted_for"] == 100.0
    risk = more.supplier_risk([{"date": "2026-11-01", "supplier": "A", "severity": 3},
                               {"date": "2026-10-01", "supplier": "A", "severity": 2},
                               {"date": "2020-01-01", "supplier": "B", "severity": 3}], today=date(2026, 12, 1))
    assert risk[0]["supplier"] == "A" and risk[0]["level"] == "high" and risk[1]["level"] == "low"


def test_pictures_drafts_daily_and_log(tmp_path):
    moves = trace.load_moves(EX / "recall" / "moves.csv")
    assert more.timeline_svg(moves, "FLOUR-0412").startswith("<svg")
    assert "#1F5AA6" in more.flow_svg(moves, "FLOUR-0412")
    rows = [{"site": "Shop 1", "received": 10, "sold_or_used": 4, "may_remain": 6, "check": "OK"}]
    rep = more.regulator_report("FSA", "L1", "Bread", "undeclared sesame", rows, "Bakery Ltd", "qa@bakery.test")
    assert rep.startswith("# DRAFT") and "| Shop 1 | 10 | 4 | 6 | OK |" in rep
    assert "Not sent" in rep and more.recall_notice("Shop 1", "L1", "Bread", "x", "y").startswith("DRAFT, not sent")
    assert "6" in more.urdu_summary("L1", rows)
    rd = coldchain.load_readings(EX / "coldchain" / "readings.csv")
    res = more.daily_check(rd, more.profile("vaccine"))
    assert "excursions" in res and isinstance(res["alert"], bool)
    log = tmp_path / "log.jsonl"
    more.log_case(log, "a", {"x": 1})
    more.log_case(log, "b", {"x": 2})
    assert more.verify_log(log)
    log.write_text(log.read_text().replace('"x": 1', '"x": 9'))
    assert not more.verify_log(log)


def test_cli_recall_with_drafts(tmp_path):
    assert main(["recall", str(EX / "recall" / "moves.csv"), "--lot", "FLOUR-0412", "--product", "Flour",
                 "--reason", "mould", "--regulator", "FSA", "--company", "Bakery", "--out", str(tmp_path)]) == 0
    for f in ("recall_case.md", "timeline.svg", "flow.svg", "report_FSA.md", "case_log.jsonl"):
        assert (tmp_path / f).exists(), f
    assert list((tmp_path / "notices").glob("*.txt"))
    assert "اردو" in (tmp_path / "recall_case.md").read_text()
    assert main(["barcode", "(01)09506000134352(10)X1"]) == 0
    assert main(["coldchain", str(EX / "coldchain" / "readings.csv"), str(EX / "coldchain" / "stays.csv"),
                 "--profile", "vaccine", "--out", str(tmp_path / "c")]) == 0
