"""Does the lead forecast earn its place in the report? Two checks, both on the synthetic exports, run locally with
the model (``python -m demand_lakehouse.marketing forecast-eval``); results/marketing_forecast.json feeds the README.

A. **No-plan backtest.** For each business and each of the last 5 reporting weeks, forecast the next 7 days of leads
   per source (search, social, unattributed) from the CRM up to that week's end. Chronos-3-small (median) against the
   mean of the last four same weekdays. ``chronos3`` runs with the four options a plan statement turns off (chronos
   #561), so it is the forecast the report uses; ``chronos3_library_defaults`` keeps the library's options and shows
   what that costs when there is no plan. WAPE per day and on the week's total, pooled; and how often the model's
   10-90% band held (daily).

B. **Plan test** at the last origin (reporting week 2026-11-16, forecast 23-29 Nov, actuals exist). The synthetic
   series contain no pauses or promotions, so the truth for a planned change is made from the actuals: a 3-day search
   pause (25-27 Nov) multiplies those days' search leads by 0.35; a 3-day social promotion (27-29 Nov) multiplies
   those days' social leads by 1.8. Three conditions per event: no plan; the item with its size (-65%, +80%) as a
   text statement; the same item without a size, which must be flagged and leave the forecast unchanged.
   Scored on the affected days: mean absolute error of the median and 10-90% coverage against the made truth.
"""

import copy
import time
from pathlib import Path

import numpy as np
import pandas as pd

from . import forecast as F
from . import plan as P
from . import sources as S
from .report import week_bounds

ORIGINS = ["2026-10-19", "2026-10-26", "2026-11-02", "2026-11-09", "2026-11-16"]
EVENTS = {
    "pause": {"source": "search", "start": "2026-11-25", "end": "2026-11-27", "size": "-65%", "factor": 0.35},
    "promo": {"source": "social", "start": "2026-11-27", "end": "2026-11-29", "size": "+80%", "factor": 1.8},
}


def _crm(folder: Path) -> pd.DataFrame:
    src = S.load(S.CRM, folder / "crm_leads.csv", pd.Timestamp("1900-01-01"))
    assert src.usable, src.reason
    return src.frame


def _actual(crm: pd.DataFrame, fstart: pd.Timestamp) -> pd.DataFrame:
    full = F.daily_leads(crm, fstart + pd.Timedelta(F.HORIZON - 1, "D"))
    return full[full["timestamp"] >= fstart].reset_index(drop=True)


def backtest(data: Path, businesses: list[str], model: F.Chronos3) -> dict:
    rows = []
    naive = F.SeasonalMean()
    defaults = copy.copy(model)
    defaults.library_defaults = True
    methods = (("chronos3", model), ("chronos3_library_defaults", defaults), ("seasonal_mean4", naive))
    t0 = time.time()
    for biz in businesses:
        crm = _crm(data / biz)
        for origin in ORIGINS:
            _, end = week_bounds(origin)
            series = F.daily_leads(crm, end)
            actual = _actual(crm, end + pd.Timedelta(1, "D"))
            for name, fc in methods:
                pred = fc.predict(series, {}, F.HORIZON).merge(actual, on=["item_id", "timestamp"])
                for src, g in pred.groupby("item_id"):
                    row = {
                        "business": biz,
                        "origin": origin,
                        "source": src,
                        "method": name,
                        "abs_err": float((g["median"] - g["target"]).abs().sum()),
                        "actual": float(g["target"].sum()),
                        "err": float((g["median"] - g["target"]).sum()),
                    }
                    if fc.has_band:
                        row["in_band"] = int(((g["target"] >= g["q10"]) & (g["target"] <= g["q90"])).sum())
                        row["days"] = int(len(g))
                    rows.append(row)
    df = pd.DataFrame(rows)
    out = {
        "windows": int(len(df) / len(methods)),
        "origins": ORIGINS,
        "seconds": round(time.time() - t0, 1),
        "by_method": {},
        "by_source": {},
    }
    for m, g in df.groupby("method"):
        d = {
            "wape": round(float(g["abs_err"].sum() / g["actual"].sum()), 4),
            "wape_week_total": round(float(g["err"].abs().sum() / g["actual"].sum()), 4),
            "bias": round(float(g["err"].sum() / g["actual"].sum()), 4),
        }
        if "in_band" in g and g["in_band"].notna().any():
            d["band_coverage"] = round(float(g["in_band"].sum() / g["days"].sum()), 3)
        out["by_method"][m] = d
    for (m, s), g in df.groupby(["method", "source"]):
        out["by_source"].setdefault(s, {})[m] = round(float(g["abs_err"].sum() / g["actual"].sum()), 4)
    return out


def plan_test(data: Path, businesses: list[str], model: F.Chronos3) -> dict:
    origin = ORIGINS[-1]
    _, end = week_bounds(origin)
    fstart = end + pd.Timedelta(1, "D")
    out = {"origin": origin, "forecast_week": str(fstart.date()), "events": {}, "note": ""}
    for ev, spec in EVENTS.items():
        src = spec["source"]
        days = pd.date_range(spec["start"], spec["end"])
        rows = []
        unsized_flags, moved, others = 0, [], []
        for biz in businesses:
            crm = _crm(data / biz)
            series = F.daily_leads(crm, end)
            actual = _actual(crm, fstart)
            truth = actual[actual["item_id"] == src].set_index("timestamp")["target"].copy()
            truth.loc[days] = np.round(truth.loc[days] * spec["factor"])
            preds = {}
            for cond in ("no_plan", "sized", "unsized"):
                item = {"source": src, "what": ev, "start": spec["start"], "end": spec["end"]}
                if cond == "sized":
                    item["size"] = spec["size"]
                items = [] if cond == "no_plan" else P.resolve([item], fstart, F.HORIZON, F.levels(series))
                if cond == "unsized":
                    unsized_flags += int(items[0].status == P.UNSIZED and items[0].statement is None)
                statements = {src: [it.statement for it in items if it.statement]}
                full = model.predict(series, statements, F.HORIZON).set_index(["item_id", "timestamp"])
                preds[cond + "_all"] = full[full.index.get_level_values("item_id") != src]
                pred = full.loc[src]
                preds[cond] = pred
                p = pred.loc[days]
                t = truth.loc[days]
                rows.append(
                    {
                        "business": biz,
                        "condition": cond,
                        "abs_err": float((p["median"] - t).abs().sum()),
                        "in_band": int(((t >= p["q10"]) & (t <= p["q90"])).sum()),
                        "days": int(len(days)),
                        "truth": float(t.sum()),
                        "median": float(p["median"].sum()),
                        "band_width": float((p["q90"] - p["q10"]).mean()),
                    }
                )
            moved.append(float((preds["unsized"]["median"] - preds["no_plan"]["median"]).abs().max()))
            others.append(float((preds["sized_all"]["median"] - preds["no_plan_all"]["median"]).abs().max()))
        df = pd.DataFrame(rows)
        res = {}
        for cond, g in df.groupby("condition"):
            res[cond] = {
                "mae_per_day": round(float(g["abs_err"].sum() / g["days"].sum()), 2),
                "band_coverage": round(float(g["in_band"].sum() / g["days"].sum()), 3),
                "band_width": round(float(g["band_width"].mean()), 2),
                "median_total": round(float(g["median"].sum()), 1),
                "truth_total": round(float(g["truth"].sum()), 1),
            }
        out["events"][ev] = {
            **spec,
            "days": int(len(days)),
            "businesses": len(businesses),
            "conditions": res,
            "unsized_flagged": unsized_flags,
            "unsized_max_median_change": round(max(moved), 3),
            "other_sources_max_median_change": round(max(others), 3),
        }
    out["note"] = (
        "The truth for each event is the actual synthetic leads on the event days multiplied by the factor and rounded; "
        "the synthetic exports contain no real pauses or promotions. Statements are built from the plan item's size, "
        "never by an LLM."
    )
    return out


def run(data: Path, businesses: list[str], week: str) -> dict:
    t0 = time.time()
    model = F.Chronos3()
    load_s = round(time.time() - t0, 1)
    samples = {}
    t1 = time.time()
    for biz in businesses:
        samples[biz] = F.build(data / biz, week, model, data / "plans" / f"{biz}.yaml", biz)
    sample_s = round(time.time() - t1, 1)
    return {
        "model": F.MODEL,
        "load_seconds": load_s,
        "sample_forecast_seconds": sample_s,
        "reporting_week": week,
        "samples": samples,
        "backtest": backtest(data, businesses, model),
        "plan_test": plan_test(data, businesses, model)
        if model.uses_text
        else {"status": "not run", "reason": model.text_error, "events": {}},
    }
