"""Marketing report: statuses per source, unknown instead of a partial sum, no peeking in the backtest. No Spark."""

import shutil
from pathlib import Path

import pandas as pd
import pytest

from demand_lakehouse.marketing import backtest, faults, naive, report, synth
from demand_lakehouse.marketing import sources as S

WEEK = "2026-11-16"


@pytest.fixture(scope="module")
def data(tmp_path_factory) -> Path:
    root = tmp_path_factory.mktemp("marketing")
    synth.write(root, seed=1)
    return root


def _copy(data: Path, tmp_path: Path, biz: str = "hotel") -> Path:
    shutil.copytree(data / biz, tmp_path / biz)
    return tmp_path / biz


def test_clean_report_is_fully_verified(data):
    rep = report.build(data / "hotel", WEEK, "hotel")
    assert rep["verified"] and rep["unknown_because"] == {}
    assert all(v is not None for v in rep["totals"].values())
    assert rep["totals"]["spend"] == pytest.approx(sum(c["spend"] for c in rep["campaigns"]), abs=0.05)
    assert rep["totals"]["roas"] == pytest.approx(rep["totals"]["revenue"] / rep["totals"]["spend"], abs=0.01)


def test_missing_file_is_missing_not_zero(data, tmp_path):
    folder = _copy(data, tmp_path)
    (folder / "search_ads.csv").unlink()
    rep = report.build(folder, WEEK, "hotel")
    assert rep["sources"]["search_ads"]["status"] == S.MISSING
    assert rep["totals"]["spend"] is None and rep["totals"]["roas"] is None
    assert rep["totals"]["leads"] is not None  # the CRM is fine, so leads are known
    assert "search_ads" in rep["unknown_because"]
    assert naive.build(folder, WEEK)["totals"]["spend"] > 0  # the baseline quietly reports the social spend as the total


def test_renamed_column_fails_with_the_column_named(data, tmp_path):
    folder = _copy(data, tmp_path)
    df = pd.read_csv(folder / "crm_leads.csv", dtype=str, keep_default_na=False)
    df.rename(columns={"value": "deal_value"}).to_csv(folder / "crm_leads.csv", index=False)
    rep = report.build(folder, WEEK, "hotel")
    s = rep["sources"]["crm_leads"]
    assert s["status"] == S.FAILED and "value" in s["reason"] and "deal_value" in s["reason"]
    assert rep["totals"]["revenue"] is None


def test_stale_export_is_not_used_for_the_week(data, tmp_path):
    folder = _copy(data, tmp_path)
    faults.apply("stale_social", folder, pd.Timestamp("2026-11-22"))
    rep = report.build(folder, WEEK, "hotel")
    assert rep["sources"]["social_ads"]["status"] == S.STALE
    assert rep["totals"]["spend"] is None
    # the campaign rows for the stale platform still appear (from the CRM) with spend unknown
    social = [c for c in rep["campaigns"] if c["platform"] == "social"]
    assert social and all(c["spend"] is None and c["leads"] is not None for c in social)
    # an earlier week that the export does cover is still verified
    earlier = report.build(folder, "2026-11-02", "hotel")
    assert earlier["sources"]["social_ads"]["status"] == S.VERIFIED


@pytest.mark.parametrize("fault", ["double_social_export", "refund_row_search", "empty_crm", "iso_dates_social", "text_in_cost"])
def test_each_fault_is_failed_with_a_reason(data, tmp_path, fault):
    folder = _copy(data, tmp_path)
    faults.apply(fault, folder, pd.Timestamp("2026-11-22"))
    rep = report.build(folder, WEEK, "hotel")
    failed = [n for n, s in rep["sources"].items() if s["status"] == S.FAILED]
    assert len(failed) == 1 and rep["sources"][failed[0]]["reason"]


def test_fault_suite_honest_never_wrong_never_crashes(data):
    res = faults.run(data, ["hotel"], WEEK)
    h, n = res["summary"]["honest"], res["summary"]["naive"]
    assert h["wrong_figures"] == 0 and h["crashes"] == 0
    assert n["wrong_figures"] > 0  # the baseline really does print wrong numbers on these faults


def test_markdown_prints_unknown_not_zero(data, tmp_path):
    folder = _copy(data, tmp_path)
    (folder / "crm_leads.csv").unlink()
    md = report.to_markdown(report.build(folder, WEEK, "hotel"))
    assert "| unknown |" in md and "Unknown because:" in md


def test_backtest_never_looks_past_its_origin(data):
    w = backtest.weekly(data / "hotel")
    _, df = backtest.backtest(w)
    # change every week >= t and the prediction for week t must not move
    t = 10
    w2 = w.copy()
    w2.loc[w2["week"] >= t, "revenue"] *= 5
    _, df2 = backtest.backtest(w2)
    a = df[df["week"] == t].set_index("method")["pred"]
    b = df2[df2["week"] == t].set_index("method")["pred"]
    pd.testing.assert_series_equal(a, b)
    assert set(df["method"]) == {"last_week_revenue", "mean4_revenue", "roas_last_week_x_spend", "roas_mean4_x_spend"}
