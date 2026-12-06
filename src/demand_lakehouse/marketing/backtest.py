"""Backtest: can last-touch attributed revenue be predicted from spend, week by week, without peeking?

Weekly series per business from the clean exports: spend (both platforms), attributed won revenue (CRM leads whose
campaign is a paid campaign, by lead date). Rolling origin: at week t, only weeks < t are seen. Methods:
- last_week_revenue: next week looks like this one (ignores spend)
- mean4_revenue: mean of the last four weeks (ignores spend)
- roas_last_week x spend: last week's ROAS times the week's actual spend
- roas_mean4 x spend: trailing four-week ROAS (sum revenue / sum spend) times the week's actual spend
Spend is known at forecast time in the sense a media plan is: the budget is set before the week runs.
"""

from pathlib import Path

import pandas as pd

from . import sources as S
from .report import week_bounds


def weekly(folder: Path) -> pd.DataFrame:
    srcs = {n: S.load(s, folder / f"{n}.csv", pd.Timestamp("1900-01-01")) for n, s in S.SCHEMAS.items()}
    assert all(s.usable for s in srcs.values()), {n: s.reason for n, s in srcs.items()}
    ads = pd.concat([srcs["search_ads"].frame, srcs["social_ads"].frame])
    crm = srcs["crm_leads"].frame
    crm = crm[(crm["source"].isin(["search", "social"])) & (crm["status"] == "won")]
    start, _ = week_bounds(ads["date"].min())
    ads["week"] = ((ads["date"] - start).dt.days // 7).astype(int)
    crm = crm.assign(week=((crm["date"] - start).dt.days // 7).astype(int))
    w = ads.groupby("week")["spend"].sum().to_frame()
    w["revenue"] = crm.groupby("week")["value"].sum().reindex(w.index).fillna(0.0)
    return w.reset_index()


def backtest(w: pd.DataFrame, warmup: int = 4) -> tuple[dict, pd.DataFrame]:
    rows = []
    for t in range(warmup, len(w)):
        past = w.iloc[:t]
        spend = float(w.iloc[t]["spend"])
        last4 = past.tail(4)
        preds = {
            "last_week_revenue": float(past.iloc[-1]["revenue"]),
            "mean4_revenue": float(last4["revenue"].mean()),
            "roas_last_week_x_spend": float(past.iloc[-1]["revenue"] / past.iloc[-1]["spend"]) * spend,
            "roas_mean4_x_spend": float(last4["revenue"].sum() / last4["spend"].sum()) * spend,
        }
        for m, p in preds.items():
            rows.append({"week": int(w.iloc[t]["week"]), "method": m, "pred": p, "actual": float(w.iloc[t]["revenue"])})
    df = pd.DataFrame(rows)
    out = {}
    for m, g in df.groupby("method"):
        err = (g["pred"] - g["actual"]).abs()
        out[m] = {
            "wape": round(float(err.sum() / g["actual"].sum()), 4),
            "bias": round(float((g["pred"] - g["actual"]).sum() / g["actual"].sum()), 4),
            "weeks": int(len(g)),
        }
    return out, df


def run(data_root: Path, businesses: list[str]) -> dict:
    res = {"methods": {}, "series": {}}
    for biz in businesses:
        w = weekly(data_root / biz)
        scores, _ = backtest(w)
        res["methods"][biz] = scores
        res["series"][biz] = {
            "weeks": int(len(w)),
            "spend_total": round(float(w["spend"].sum()), 2),
            "revenue_total": round(float(w["revenue"].sum()), 2),
            "roas": round(float(w["revenue"].sum() / w["spend"].sum()), 2),
            "weekly_revenue_cv": round(float(w["revenue"].std() / w["revenue"].mean()), 3),
        }
    # pooled WAPE across businesses, weighting by revenue
    pooled = {}
    for m in next(iter(res["methods"].values())):
        num = sum(res["methods"][b][m]["wape"] * res["series"][b]["revenue_total"] for b in businesses)
        den = sum(res["series"][b]["revenue_total"] for b in businesses)
        pooled[m] = round(num / den, 4)
    res["pooled_wape"] = pooled
    res["note"] = (
        "Synthetic data: leads are generated from clicks, so spend-aware methods are expected to win; the test is "
        "that the backtest never looks past its origin (tests/test_marketing.py) and that the ranking is reported, "
        "not assumed."
    )
    return res
