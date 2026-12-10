"""Next week's leads per source, from the verified CRM export and the media plan.

- Series: daily leads per source (search, social, unattributed) from the CRM, zero-filled, up to the end of the
  reporting week. If the CRM export is not verified, the forecast is unknown, like every other CRM figure.
- Model: ``amazon/chronos-3-small`` on CPU (optional dependency group ``forecast``; 0.5 s for 9 series without text).
  Sized plan items go in as Chronos-3 text statements built here, deterministically: no LLM translator, no invented
  height. Without the model, ``SeasonalMean`` (mean of the last four same weekdays) gives a point forecast, no band,
  and the report says so.
- Output: median and 10-90% band per source per day, the week's totals, and every plan item with its status
  (sized / unsized / outside the window / invalid) so an unsized item is visible, not silently ignored.
"""

from pathlib import Path
from typing import Protocol

import numpy as np
import pandas as pd

from . import plan as P
from . import sources as S
from .report import week_bounds

HORIZON = 7
QUANTILES = [0.1, 0.5, 0.9]
MODEL = "amazon/chronos-3-small"
TEXT_VERSION = 1
# Passing text turns these four off for every item in the call, not only the items with text
# (https://github.com/amazon-science/chronos-forecasting/issues/561), so they are off in every call: with and without
# a plan, the forecasts then differ only by the statement.
AS_WITH_TEXT = {"cross_learning": False, "symmetric_averaging": False, "context_upsampling": False, "trend_differencing": False}


def daily_leads(crm: pd.DataFrame, end: pd.Timestamp) -> pd.DataFrame:
    """Long frame (item_id, timestamp, target): leads per source per day up to ``end``, zero-filled."""
    df = crm[crm["date"] <= end].copy()
    df["item_id"] = np.where(df["source"].isin(["search", "social"]), df["source"], "unattributed")
    days = pd.date_range(df["date"].min(), end, freq="D")
    counts = df.groupby(["item_id", "date"]).size()
    rows = []
    for src in P.SOURCES:
        if src in counts.index.get_level_values(0):
            s = counts[src].reindex(days, fill_value=0)
        else:
            s = pd.Series(0, index=days)
        rows.append(pd.DataFrame({"item_id": src, "timestamp": days, "target": s.to_numpy(dtype=float)}))
    return pd.concat(rows, ignore_index=True)


def levels(series: pd.DataFrame) -> dict[str, dict[str, float]]:
    """``last`` and ``recent`` per item, as the Chronos-3 translator defines them (median of the last max(8, n/8))."""
    out = {}
    for item, g in series.groupby("item_id"):
        x = g["target"].to_numpy()
        out[str(item)] = {"last": float(x[-1]), "recent": float(np.median(x[-max(8, x.size // 8) :]))}
    return out


class Forecaster(Protocol):
    name: str
    has_band: bool

    def predict(self, series: pd.DataFrame, statements: dict[str, list[dict]], horizon: int) -> pd.DataFrame:
        """Return (item_id, timestamp, q10, median, q90) with ``horizon`` rows per item. ``statements`` maps item ids
        to Chronos-3 statement dicts (plan.statement); a forecaster without text ignores them and must say so."""
        ...


class SeasonalMean:
    """Mean of the last four same weekdays. No band, no text: the fallback when the model is not installed."""

    name = "seasonal_mean4 (no model installed: mean of the last 4 same weekdays, no band)"
    has_band = False
    uses_text = False
    text_error = "this forecaster takes no text"

    def predict(self, series: pd.DataFrame, statements, horizon: int) -> pd.DataFrame:
        rows = []
        for item, g in series.groupby("item_id"):
            x = g["target"].to_numpy()
            last = g["timestamp"].iloc[-1]
            for h in range(1, horizon + 1):
                same = x[-(29 - h) :: 7][:4] if x.size >= 28 else x[-7 + (h - 1) :: 7]
                m = float(np.mean(same)) if same.size else float("nan")
                ts = last + pd.Timedelta(h, "D")
                rows.append({"item_id": item, "timestamp": ts, "q10": np.nan, "median": m, "q90": np.nan})
        return pd.DataFrame(rows)


class Chronos3:
    """``amazon/chronos-3-small`` on CPU, with text statements from the plan."""

    name = f"{MODEL} (CPU)"
    has_band = True
    uses_text = True
    library_defaults = False  # True: no-plan forecasts with the library's options (backtest only; cannot take a plan)

    def __init__(self, model: str = MODEL):
        import torch
        from chronos import Chronos3Pipeline

        torch.manual_seed(0)
        self.pipe = Chronos3Pipeline.from_pretrained(model, device_map="cpu")
        self.name = f"{model} (CPU)"
        self.text_error: str | None = None
        enc = self.pipe.text_encoder
        if enc is None:
            self.text_error = f"{model} was not trained with text"
        else:
            from huggingface_hub import try_to_load_from_cache

            self.text_version = self.pipe.model.text_config.text_version
            if not isinstance(try_to_load_from_cache(enc.model_id, "model.safetensors"), str):
                self.text_error = f"text encoder {enc.model_id} (1.2 GB) is not downloaded yet; plan statements cannot be read"
        self.uses_text = self.text_error is None

    def texts(self, series: pd.DataFrame, statements: dict[str, list[dict]], horizon: int):
        from chronos.chronos3.text import ForecastTexts, ItemTranslation, Statement

        cutoffs = series.groupby("item_id")["timestamp"].max()
        items = {}
        for item, sts in statements.items():
            if not sts:
                continue
            items[str(item)] = ItemTranslation(
                cutoff=pd.Timestamp(cutoffs[item]),
                statements=tuple(
                    Statement(
                        sentence=s["sentence"],
                        type=s["type"],
                        variate=s["variate"],
                        episodes=tuple((a, b) for a, b in s["episodes"]),
                        value_hints=tuple(s["value_hints"]),
                    )
                    for s in sts
                ),
            )
        version = getattr(self, "text_version", TEXT_VERSION)
        return ForecastTexts(freq="D", prediction_length=horizon, text_version=version, items=items) if items else None

    def predict(self, series: pd.DataFrame, statements, horizon: int) -> pd.DataFrame:
        if self.library_defaults:
            if any((statements or {}).values()):
                raise ValueError("library defaults cannot take a plan")
            opts = {}
        else:
            text = self.texts(series, statements or {}, horizon) if self.uses_text else None
            opts = {"text": text, **AS_WITH_TEXT}
        pred = self.pipe.predict_df(series, prediction_length=horizon, quantile_levels=QUANTILES, **opts)
        pred = pred.rename(columns={"0.1": "q10", "0.5": "median", "0.9": "q90"})
        return pred[["item_id", "timestamp", "q10", "median", "q90"]].reset_index(drop=True)


def build(folder: Path, week_start, forecaster: Forecaster, plan_path: Path | None = None, business: str = "") -> dict:
    """The forecast block of the weekly report for the week after ``week_start``'s week."""
    start, end = week_bounds(week_start)
    fstart = end + pd.Timedelta(1, "D")
    crm = S.load(S.CRM, folder / "crm_leads.csv", end)
    uses_text = getattr(forecaster, "uses_text", False)
    why_not = getattr(forecaster, "text_error", None) or "this forecaster takes no text"
    out = {
        "business": business,
        "forecast_week": {"start": str(fstart.date()), "end": str((fstart + pd.Timedelta(HORIZON - 1, "D")).date())},
        "method": forecaster.name + ("" if uses_text else f"; plan NOT applied: {why_not}"),
        "plan_applied": uses_text,
        "band": "10-90% of the model's daily quantiles; week sums add the daily quantiles, so the week band is approximate"
        if forecaster.has_band
        else None,
        "plan_file": str(plan_path.name) if plan_path else None,
        "plan_items": [],
        "sources": {},
        "totals": {},
        "unknown_because": {},
    }
    if not crm.usable:
        out["unknown_because"]["crm_leads"] = f"crm_leads {crm.status}: {crm.reason}; no series to forecast"
        out["sources"] = {s: {"status": "unknown"} for s in P.SOURCES}
        out["totals"] = {"leads": None}
        return out
    series = daily_leads(crm.frame, end)
    items = P.resolve(P.load(plan_path) if plan_path else [], fstart, HORIZON, levels(series))
    out["plan_items"] = [it.summary() for it in items]
    statements: dict[str, list[dict]] = {s: [] for s in P.SOURCES}
    if uses_text:
        for it in items:
            if it.statement:
                statements[it.source].append(it.statement)
    else:
        for it in items:
            if it.statement:
                it.reason += f"; NOT applied: {why_not}"
        out["plan_items"] = [i.summary() for i in items]
    pred = forecaster.predict(series, statements, HORIZON)
    for src in P.SOURCES:
        g = pred[pred["item_id"] == src].sort_values("timestamp")
        days = [
            {
                "date": str(pd.Timestamp(r.timestamp).date()),
                "median": round(max(0.0, float(r.median)), 1),
                "q10": None if pd.isna(r.q10) else round(max(0.0, float(r.q10)), 1),
                "q90": None if pd.isna(r.q90) else round(max(0.0, float(r.q90)), 1),
            }
            for r in g.itertuples()
        ]
        out["sources"][src] = {
            "status": "forecast",
            "plan_statements": len(statements[src]),
            "unsized_items": sum(1 for it in items if it.source == src and it.status == P.UNSIZED),
            "week_median": round(sum(d["median"] for d in days), 1),
            "week_q10": None if not forecaster.has_band else round(sum(d["q10"] for d in days), 1),
            "week_q90": None if not forecaster.has_band else round(sum(d["q90"] for d in days), 1),
            "last_week_actual": int(series[(series["item_id"] == src) & (series["timestamp"] >= start)]["target"].sum()),
            "days": days,
        }
    out["totals"] = {
        "leads": round(sum(s["week_median"] for s in out["sources"].values()), 1),
        "last_week_actual": int(sum(s["last_week_actual"] for s in out["sources"].values())),
        "unsized_items": sum(1 for it in items if it.status == P.UNSIZED),
        "invalid_items": sum(1 for it in items if it.status == P.BAD),
    }
    return out


def to_markdown(fc: dict) -> str:
    w = fc["forecast_week"]
    lines = [f"### Next week's leads ({w['start']} to {w['end']}), {fc['method']}", ""]
    if fc["unknown_because"]:
        lines += ["Forecast unknown because:"] + [f"- {r}" for r in fc["unknown_because"].values()]
        return "\n".join(lines) + "\n"
    lines += ["| Source | Last week | Forecast (median) | 10-90% band | Plan statements | Unsized items |"]
    lines += ["|---|---|---|---|---|---|"]
    for src, s in fc["sources"].items():
        band = "-" if s["week_q10"] is None else f"{s['week_q10']:.0f} to {s['week_q90']:.0f}"
        cells = [src, str(s["last_week_actual"]), f"{s['week_median']:.0f}", band]
        cells += [str(s["plan_statements"]), str(s["unsized_items"])]
        lines.append("| " + " | ".join(cells) + " |")
    t = fc["totals"]
    lines.append(f"| **all** | {t['last_week_actual']} | {t['leads']:.0f} | | | {t['unsized_items']} |")
    if fc["plan_items"]:
        lines += ["", "Plan items:", ""]
        for it in fc["plan_items"]:
            size = it["size"] or "no size"
            head = f"- {it['source']}: {it['what']} ({it['start']} to {it['end']}, {size})"
            lines.append(f"{head}: **{it['status']}**. {it['reason']}")
    return "\n".join(lines) + "\n"
