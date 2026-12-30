import math
from datetime import datetime, timedelta
from pathlib import Path

import pytest

from teftis import coldchain, trace
from teftis.cli import main

EX = Path(__file__).resolve().parents[1] / "examples"


@pytest.fixture(scope="module")
def moves():
    return trace.load_moves(EX / "recall" / "moves.csv")


def test_forward_and_backward_lots(moves):
    assert trace.affected_lots(moves, "FLOUR-0412") == {"FLOUR-0412", "BREAD-2207", "BUNS-2208"}
    assert trace.affected_lots(moves, "WHEAT-77") == {"WHEAT-77", "FLOUR-0412", "BREAD-2207", "BUNS-2208"}
    assert trace.source_lots(moves, "BREAD-2207") == {"FLOUR-0412", "WHEAT-77"}


def test_mass_balance_per_site(moves):
    rows = {r["site"]: r for r in trace.notice_rows(trace.trace(moves, "FLOUR-0412"), {"Bakery"})}
    assert set(rows) == {"Depot North", "Depot South", "Shop 1", "Shop 2", "Shop 3"}  # unrelated lot excluded
    assert rows["Shop 3"]["may_remain"] == 220 and rows["Depot North"]["may_remain"] == 130
    assert rows["Depot South"]["may_remain"] == -20 and rows["Depot South"]["check"] != "OK"
    assert list(rows)[0] == "Depot South"  # problems first


def test_bad_row_is_reported(tmp_path):
    f = tmp_path / "m.csv"
    f.write_text("lot,from,to,qty,date\nA,x,y,ten,2026-01-01\n")
    with pytest.raises(ValueError, match="line 2"):
        trace.load_moves(f)


def test_mkt_matches_reference_values():
    assert coldchain.mkt([5.0] * 10) == pytest.approx(5.0, abs=1e-9)
    # MKT lies above the arithmetic mean when temperatures vary (Arrhenius weighting)
    temps = [2.0, 8.0, 25.0]
    assert coldchain.mkt(temps) > sum(temps) / 3
    k = [t + 273.15 for t in temps]
    ref = 10000 / -math.log(sum(math.exp(-10000 / x) for x in k) / 3) - 273.15
    assert coldchain.mkt(temps) == pytest.approx(ref)


def r(loc, minutes, temp):
    return coldchain.Reading("L", loc, datetime(2026, 1, 1) + timedelta(minutes=minutes), temp)


def test_excursions_split_by_side_and_count_to_next_reading():
    rule = coldchain.Rule()
    rs = [r("F", 0, 5), r("F", 15, 9), r("F", 30, 10), r("F", 45, 1.5), r("F", 60, 5)]
    ex = coldchain.excursions(rs, rule)
    assert [(e.side, e.minutes, e.peak) for e in ex] == [("high", 30, 10), ("low", 15, 1.5)]


def test_review_example():
    rule = coldchain.Rule()
    rd = coldchain.load_readings(EX / "coldchain" / "readings.csv")
    rv = {x.lot: x for x in coldchain.review(coldchain.load_stays(EX / "coldchain" / "stays.csv"), rd, rule)}
    assert rv["INS-5521"].minutes_out == 105 and "allowance" in rv["INS-5521"].reasons[0]
    assert rv["VAC-1180"].proposal == "within allowance"  # arrived after the excursion
    assert any("no readings" in x for x in rv["EPO-3307"].reasons)  # a gap is missing evidence


def test_freezing_and_hard_limit():
    rule = coldchain.Rule()
    rs = [r("F", i * 15, t) for i, t in enumerate([5, 5, -0.5, 5, 26, 5])]
    st = [coldchain.Stay("X", "F", rs[0].t, rs[-1].t)]
    reasons = " ".join(coldchain.review(st, rs, rule)[0].reasons)
    assert "freezing" in reasons and "hard limit" in reasons


def test_cli(tmp_path):
    assert main(["recall", str(EX / "recall" / "moves.csv"), "--lot", "FLOUR-0412", "--out", str(tmp_path)]) == 0
    assert "490 units" in (tmp_path / "recall_case.md").read_text()
    assert (
        main(
            [
                "coldchain",
                str(EX / "coldchain" / "readings.csv"),
                str(EX / "coldchain" / "stays.csv"),
                "--out",
                str(tmp_path),
            ]
        )
        == 0
    )
    assert "INS-5521" in (tmp_path / "coldchain_case.md").read_text()
    with pytest.raises(SystemExit):
        main(["recall", str(EX / "recall" / "moves.csv"), "--lot", "NOPE", "--out", str(tmp_path)])
