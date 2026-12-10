"""Plan-driven lead forecast: sized items become statements, unsized items are flagged and ignored, no peeking."""

import shutil
from pathlib import Path

import pandas as pd
import pytest

from demand_lakehouse.marketing import forecast as F
from demand_lakehouse.marketing import plan as P
from demand_lakehouse.marketing import synth

WEEK = "2026-11-16"
FSTART = pd.Timestamp("2026-11-23")
LEVELS = {"search": {"last": 6.0, "recent": 7.0}, "social": {"last": 3.0, "recent": 3.0}}


@pytest.fixture(scope="module")
def data(tmp_path_factory) -> Path:
    root = tmp_path_factory.mktemp("marketing")
    synth.write(root, seed=3)
    return root


class Recording:
    """A forecaster that records the statements it was given and returns the last value as the median."""

    name, has_band, uses_text = "recording", False, True

    def __init__(self):
        self.statements = None

    def predict(self, series, statements, horizon):
        self.statements = statements
        rows = []
        for item, g in series.groupby("item_id"):
            last, v = g["timestamp"].iloc[-1], float(g["target"].iloc[-1])
            for h in range(1, horizon + 1):
                rows.append({"item_id": item, "timestamp": last + pd.Timedelta(h, "D"), "q10": v, "median": v, "q90": v})
        return pd.DataFrame(rows)


@pytest.mark.parametrize(
    "size,factor", [("-65%", 0.35), ("+80%", 1.8), ("x0.35", 0.35), ("0%", 1.0), ("-100%", 0.0), ("big", None), (None, None)]
)
def test_parse_size(size, factor):
    got = P.parse_size(size)
    assert got == pytest.approx(factor) if factor is not None else got is None


def test_sized_item_becomes_a_statement_on_the_right_steps():
    items = P.resolve(
        [{"source": "search", "what": "pause", "start": "2026-11-25", "end": "2026-11-27", "size": "-65%"}], FSTART, 7, LEVELS
    )
    it = items[0]
    assert it.status == P.SIZED and it.steps == (2, 4) and it.factor == pytest.approx(0.35)
    s = it.statement
    assert s["type"] == "level_shift" and s["episodes"] == [[2, 4]]
    assert "temporary negative level shift" in s["sentence"] and "65% of its recent level" in s["sentence"]
    assert "occurring at 2 steps" in s["sentence"] and "baseline 5 steps" in s["sentence"]
    assert s["value_hints"] == [pytest.approx(6.0 - 0.65 * 7.0)]  # last + change, as the translator reads it


def test_item_to_the_end_of_the_week_is_lasting_and_clipped():
    items = P.resolve(
        [{"source": "social", "what": "promo", "start": "2026-11-28", "end": "2026-12-05", "size": "+80%"}], FSTART, 7, LEVELS
    )
    it = items[0]
    assert it.status == P.SIZED and it.steps == (5, 6) and "clipped" in it.reason
    assert it.statement["sentence"].startswith("a lasting positive level shift, occurring at 5 steps")


def test_unsized_item_is_flagged_and_has_no_statement():
    items = P.resolve([{"source": "social", "what": "big push", "start": "2026-11-28", "end": "2026-11-29"}], FSTART, 7, LEVELS)
    it = items[0]
    assert it.status == P.UNSIZED and it.statement is None and "size" in it.reason


def test_bad_and_outside_items():
    raw = [
        {"source": "email", "what": "x", "start": "2026-11-25", "end": "2026-11-26", "size": "-10%"},
        {"source": "search", "what": "x", "start": "2026-12-20", "end": "2026-12-27", "size": "-100%"},
        {"source": "search", "what": "x", "start": "2026-11-27", "end": "2026-11-25", "size": "-10%"},
        {"source": "search", "what": "x", "start": "2026-11-25", "end": "2026-11-26", "size": "lots"},
    ]
    got = [it.status for it in P.resolve(raw, FSTART, 7, LEVELS)]
    assert got == [P.BAD, P.OUTSIDE, P.BAD, P.BAD]


def test_daily_leads_never_passes_the_week_end(data):
    from demand_lakehouse.marketing import sources as S

    crm = S.load(S.CRM, data / "hotel" / "crm_leads.csv", pd.Timestamp("1900-01-01")).frame
    end = pd.Timestamp("2026-11-22")
    series = F.daily_leads(crm, end)
    assert series["timestamp"].max() == end
    assert set(series["item_id"]) == set(P.SOURCES)
    assert (series.groupby("item_id").size() == series.groupby("item_id").size().iloc[0]).all()  # zero-filled, same length
    assert series["target"].sum() == len(crm[crm["date"] <= end])


def test_statements_reach_the_forecaster_only_for_sized_items(data, tmp_path):
    plan = tmp_path / "plan.yaml"
    plan.write_text(
        "- {source: search, what: pause, start: 2026-11-25, end: 2026-11-27, size: -65%}\n"
        "- {source: social, what: push, start: 2026-11-28, end: 2026-11-29}\n"
    )
    rec = Recording()
    fc = F.build(data / "hotel", WEEK, rec, plan, "hotel")
    assert len(rec.statements["search"]) == 1 and rec.statements["social"] == []
    assert fc["sources"]["search"]["plan_statements"] == 1 and fc["sources"]["social"]["unsized_items"] == 1
    assert fc["totals"]["unsized_items"] == 1 and [i["status"] for i in fc["plan_items"]] == [P.SIZED, P.UNSIZED]
    assert fc["forecast_week"] == {"start": "2026-11-23", "end": "2026-11-29"}
    assert "unsized" in F.to_markdown(fc)


def test_fallback_forecaster_says_it_ignores_the_plan(data, tmp_path):
    plan = tmp_path / "plan.yaml"
    plan.write_text("- {source: search, what: pause, start: 2026-11-25, end: 2026-11-27, size: -65%}\n")
    fc = F.build(data / "hotel", WEEK, F.SeasonalMean(), plan, "hotel")
    assert "NOT applied" in fc["plan_items"][0]["reason"] and fc["band"] is None and not fc["plan_applied"]
    assert fc["sources"]["search"]["week_q10"] is None and fc["sources"]["search"]["week_median"] > 0


def test_seasonal_mean_uses_the_same_weekday():
    days = pd.date_range("2026-01-05", periods=35, freq="D")  # Mondays are 10, other days 1
    target = [10.0 if d.dayofweek == 0 else 1.0 for d in days]
    series = pd.DataFrame({"item_id": "search", "timestamp": days, "target": target})
    pred = F.SeasonalMean().predict(series, {}, 7)
    nxt = pred.set_index("timestamp")["median"]
    assert nxt[pd.Timestamp("2026-02-09")] == 10.0 and nxt[pd.Timestamp("2026-02-10")] == 1.0  # Mon 9 Feb, Tue 10 Feb


def test_broken_crm_makes_the_forecast_unknown(data, tmp_path):
    shutil.copytree(data / "hotel", tmp_path / "hotel")
    (tmp_path / "hotel" / "crm_leads.csv").unlink()
    fc = F.build(tmp_path / "hotel", WEEK, Recording(), None, "hotel")
    assert fc["totals"] == {"leads": None} and "crm_leads" in fc["unknown_because"]
    assert "unknown" in F.to_markdown(fc)


def test_chronos_texts_carry_the_cutoff_and_statement():
    pytest.importorskip("chronos")
    days = pd.date_range("2026-10-01", periods=40, freq="D")
    series = pd.DataFrame({"item_id": "search", "timestamp": days, "target": 5.0})
    st = P.statement(0.35, 2, 4, 7, {"last": 5.0, "recent": 5.0})
    texts = F.Chronos3.texts(F.Chronos3.__new__(F.Chronos3), series, {"search": [st], "social": []}, 7)
    assert list(texts.items) == ["search"] and texts.items["search"].cutoff == days[-1]
    assert texts.items["search"].statements[0].episodes == ((2, 4),) and texts.prediction_length == 7


def test_chronos_runs_every_call_with_the_options_text_turns_off():
    # passing text turns four options off for every item in the call (chronos #561), so a no-plan call with the
    # defaults and a plan call differed by more than the statement
    pytest.importorskip("chronos")
    seen = {}

    class Pipe:
        def predict_df(self, df, **kw):
            seen.update(kw)
            out = df.groupby("item_id").tail(kw["prediction_length"])[["item_id", "timestamp"]].copy()
            return out.assign(**{"0.1": 0.0, "0.5": 1.0, "0.9": 2.0})

    model = F.Chronos3.__new__(F.Chronos3)
    model.pipe, model.uses_text = Pipe(), False
    days = pd.date_range("2026-10-01", periods=40, freq="D")
    series = pd.DataFrame({"item_id": "search", "timestamp": days, "target": 5.0})
    model.predict(series, {}, 7)
    assert all(seen[k] is False for k in F.AS_WITH_TEXT) and seen["text"] is None
    seen.clear()
    model.library_defaults = True
    model.predict(series, {}, 7)
    assert not set(F.AS_WITH_TEXT) & set(seen)
    st = P.statement(0.35, 2, 4, 7, {"last": 5.0, "recent": 5.0})
    with pytest.raises(ValueError):
        model.predict(series, {"search": [st]}, 7)
