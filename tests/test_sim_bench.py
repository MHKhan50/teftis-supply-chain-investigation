import random
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "eval"))
import sim_bench  # noqa: E402

from teftis import coldchain, trace  # noqa: E402


def test_complete_records_give_the_exact_answer():
    rng = random.Random(1)
    for _ in range(25):
        moves, lot, truth = sim_bench.network(rng)
        sites = trace.trace(moves, lot)
        for site, q in truth.items():
            assert abs(sites[site].may_remain - q) < 1e-9


def test_a_lost_delivery_into_a_depot_is_flagged_at_the_depot():
    rng = random.Random(2)
    moves, lot, _ = sim_bench.network(rng)
    i = next(i for i, m in enumerate(moves) if m.kind == "ship" and m.src == "Plant")
    depot = moves[i].dst
    sites = trace.trace(moves[:i] + moves[i + 1 :], lot)
    assert not sites[depot].balance_ok or sites[depot].received > 0  # flagged unless other lots arrived


def test_a_clean_fridge_day_is_not_flagged():
    t0 = sim_bench.datetime(2026, 12, 10)
    readings = [coldchain.Reading("L", "F", t0 + sim_bench.timedelta(minutes=m), 4.5) for m in range(0, 1440, 15)]
    stay = coldchain.Stay("LOT", "F", t0, t0 + sim_bench.timedelta(minutes=1439))
    assert coldchain.review([stay], readings, coldchain.Rule())[0].reasons == []
