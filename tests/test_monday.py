"""Spend against plan and the Monday page: unknown spend is never on plan, overspend is flagged, the move rule holds."""

import shutil
from decimal import Decimal
from pathlib import Path

import pandas as pd
import pytest

from demand_lakehouse import config as C
from demand_lakehouse.marketing import budget, faults, monday, monday_acceptance, report

DATA = C.ROOT / "data" / "marketing"
WEEK = "2026-11-16"


def _copy(tmp_path: Path, biz: str = "hotel") -> Path:
    shutil.copytree(DATA / biz, tmp_path / biz)
    return tmp_path / biz


def _plan(biz: str = "hotel") -> Path:
    return DATA / "budgets" / f"{biz}.yaml"


def test_later_period_replaces_earlier_and_ends_on_its_date():
    periods = [{"from": "2026-06-01", "per_day": 100}, {"from": "2026-11-18", "to": "2026-11-19", "per_day": 40}]
    start = pd.Timestamp(WEEK)
    assert budget.planned(periods, start) == 100 * 5 + 40 * 2
    assert budget.per_day(periods, pd.Timestamp("2026-05-31")) == 0


def test_status_edges():
    assert budget.status(None, 100, 0.1, 0.25) == budget.UNKNOWN
    assert budget.status(110, 100, 0.1, 0.25) == budget.ON_PLAN  # exactly at the tolerance is not over
    assert budget.status(110.01, 100, 0.1, 0.25) == budget.OVER
    assert budget.status(74.99, 100, 0.1, 0.25) == budget.UNDER
    assert budget.status(5, 0, 0.1, 0.25) == budget.NO_PLAN


def test_overspend_is_flagged_on_the_page(tmp_path):
    folder = _copy(tmp_path)
    plan = budget.load(_plan())
    target = Decimal(str(budget.planned(plan["platforms"]["social"], pd.Timestamp(WEEK)))) * Decimal("1.8")
    monday_acceptance._scale(folder, "social", WEEK, target)
    page = monday.build(folder, WEEK, _plan(), "hotel")
    rows = {r["platform"]: r for r in page["budget"]["platforms"]}
    assert rows["social"]["status"] == budget.OVER and rows["social"]["diff_pct"] == pytest.approx(80.0, abs=0.1)
    assert rows["search"]["status"] == budget.ON_PLAN
    assert "**social spent" in monday.to_markdown(page)


def test_missing_export_is_unknown_not_on_plan_and_blocks_the_move(tmp_path):
    folder = _copy(tmp_path, "clinic")
    faults.apply("missing_search", folder, report.week_bounds(WEEK)[1])
    page = monday.build(folder, "2026-11-09", _plan("clinic"), "clinic")
    rows = {r["platform"]: r for r in page["budget"]["platforms"]}
    assert rows["search"]["status"] == budget.UNKNOWN and rows["search"]["spent"] is None
    assert page["budget"]["total"]["status"] == budget.UNKNOWN
    md = monday.to_markdown(page)
    assert "Move up to" not in md and "get a fresh export" in md


def test_move_rule_goes_to_the_lower_cost_per_lead():
    rep = {"campaigns": [
        {"platform": "social", "campaign": "a", "leads": 12, "cpl": 20.0},
        {"platform": "social", "campaign": "b", "leads": 15, "cpl": 9.5},
        {"platform": "search", "campaign": "c", "leads": 1, "cpl": 99.0},
    ]}  # fmt: skip
    mv = monday.move_rule(rep, {"move_rule": {"platform": "social", "min_leads": 10, "max_shift": "20%"}})
    assert mv["status"] == "move" and mv["from"] == "a" and mv["to"] == "b" and mv["max_shift"] == pytest.approx(0.2)
    rep["campaigns"][1]["leads"] = 9
    assert monday.move_rule(rep, {"move_rule": {"platform": "social", "min_leads": 10}})["status"] == "held"


def test_committed_plans_follow_the_stated_rule():
    """Each made-up daily budget is the platform's mean daily spend over 28 Sep to 25 Oct 2026, rounded to 5."""
    days = 28
    for biz in ("hotel", "clinic", "shop"):
        plan = budget.load(_plan(biz))
        for platform in ("search", "social"):
            spent = sum(
                monday_acceptance.ind_spend(DATA / biz, platform, ws)
                for ws in ("2026-09-28", "2026-10-05", "2026-10-12", "2026-10-19")
            )
            want = 5 * round(float(spent) / days / 5)
            assert plan["platforms"][platform][0]["per_day"] == want, (biz, platform)
