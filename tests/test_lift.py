"""Lift: last touch counts people who would have come anyway; the holdout reading refuses bad inputs."""

import csv
import shutil
from datetime import date, timedelta
from pathlib import Path

import numpy as np
import pytest
import yaml

from demand_lakehouse import config as C
from demand_lakehouse.marketing import lift, monday

DATA = C.ROOT / "data" / "marketing"
PLAN = DATA / "budgets" / "hotel_holdout.yaml"
HOLDOUT = yaml.safe_load(PLAN.read_text())["holdout"]


def test_common_random_numbers_make_the_truth_exact():
    s = lift.simulate(np.random.default_rng(1), 0.3, 8)
    assert (s["anyway"] <= s["campaign"]).all()
    zero = lift.simulate(np.random.default_rng(1), 0.0, 8)
    assert (zero["anyway"] == 0).all()


def test_last_touch_overstates_by_the_anyway_share():
    res = lift.score(0.5, runs=200, seed=3)
    assert res["last_touch"]["bias_pct"] == pytest.approx(100.0, abs=8)
    assert abs(res["switchback_16"]["bias_pct"]) < 15


def test_fixture_reading_matches_an_independent_count():
    """Weekly CRM totals with the csv module: mean on-weeks minus mean off-weeks equals the page's reading."""
    off = {date.fromisoformat(str(w)) for w in HOLDOUT["off_weeks"]}
    start = date.fromisoformat(str(HOLDOUT["start"]))
    weeks = [start + timedelta(days=7 * i) for i in range(8)]
    totals = dict.fromkeys(weeks, 0)
    with (DATA / "hotel_holdout" / "crm_leads.csv").open() as f:
        for r in csv.DictReader(f):
            d = date.fromisoformat(r["created_at"][:10])
            wk = d - timedelta(days=d.weekday())
            if wk in totals:
                totals[wk] += 1
    on_m = np.mean([totals[w] for w in weeks if w not in off])
    off_m = np.mean([totals[w] for w in weeks if w in off])
    r = lift.reading(DATA / "hotel_holdout", HOLDOUT["end"], HOLDOUT)
    assert r["status"] == "ok" and r["lift"] == pytest.approx(on_m - off_m, abs=0.05)
    assert r["low"] < r["lift"] < r["high"]


def test_spend_in_an_off_week_breaks_the_holdout(tmp_path):
    folder = tmp_path / "hotel_holdout"
    shutil.copytree(DATA / "hotel_holdout", folder)
    with (folder / "social_ads.csv").open("a") as f:
        f.write("17/11/2026,summer-video,4000,60,30.20\n")
    r = lift.reading(folder, HOLDOUT["end"], HOLDOUT)
    assert r["status"] == "broken" and r["spent_in_off_weeks"] == pytest.approx(30.2)
    assert "holdout broken" in monday.to_markdown(monday.build(folder, HOLDOUT["end"], PLAN, "hotel"))


def test_too_few_weeks_and_unverified_exports_give_no_reading(tmp_path):
    assert lift.reading(DATA / "hotel_holdout", "2026-10-05", HOLDOUT)["status"] == "too_few_weeks"
    folder = tmp_path / "hotel_holdout"
    shutil.copytree(DATA / "hotel_holdout", folder)
    (folder / "crm_leads.csv").unlink()
    r = lift.reading(folder, HOLDOUT["end"], HOLDOUT)
    assert r["status"] == "unknown" and "lift" not in r


def test_pages_without_a_holdout_have_no_lift_section():
    page = monday.build(DATA / "hotel", "2026-11-16", DATA / "budgets" / "hotel.yaml", "hotel")
    assert page["lift"] is None and "Lift from the holdout" not in monday.to_markdown(page)


def test_welch_interval_widens_with_fewer_weeks():
    rng = np.random.default_rng(0)
    a, b = rng.normal(70, 8, 13), rng.normal(62, 8, 13)
    _, lo, hi = lift.welch(a, b)
    _, lo4, hi4 = lift.welch(a[:2], b[:2])
    assert hi4 - lo4 > hi - lo
    assert lift.t95(1) == pytest.approx(6.314) and lift.t95(500) == pytest.approx(1.645)


def test_fixture_truth_is_recorded():
    import json

    t = json.loads((DATA / "hotel_holdout" / "TRUTH.json").read_text())
    assert t["share"] == lift.FIXTURE_SHARE and t["weeks"] == 8 and t["true_lift_per_week"] > 0
    assert Path(DATA / "hotel_holdout" / "search_ads.csv").read_bytes() == (DATA / "hotel" / "search_ads.csv").read_bytes()
