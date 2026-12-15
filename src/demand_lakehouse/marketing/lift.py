"""Campaign lift against a holdout (spec: docs/lift-spec.md).

A campaign's leads are not its lift: some of those people would have come anyway. The simulator draws every person
once (common random numbers), so the lift of any week is known exactly, and three readings are scored against it:
last touch, launch week vs the week before, and a switchback holdout (the campaign on and off by week).

`reading()` is the switchback estimate the Monday page uses; `make_fixture()` builds the hotel_holdout exports.
Everything here is synthetic.
"""

import json
import math
import shutil
from pathlib import Path

import numpy as np
import pandas as pd

from . import report

BASE_PER_DAY, CAMPAIGN_PER_DAY = 9.0, 1.6  # sized like the made-up hotel (all leads ~69 a week, summer-video ~11)
SHARES = (0.0, 0.3, 0.6)
WINDOWS = (4, 8, 16, 26)
RUNS = 400
POST_HOC = tuple(f"switchback_paired_{w}" for w in WINDOWS)  # added after the first run (P4 failed); outside the rules
FIXTURE_SHARE, FIXTURE_SEED = 0.3, 2026
# one-sided 0.95 quantiles of Student's t (two-sided 90% interval), df 1-30, then a few anchors
T95 = [6.314, 2.920, 2.353, 2.132, 2.015, 1.943, 1.895, 1.860, 1.833, 1.812, 1.796, 1.782, 1.771, 1.761, 1.753,
       1.746, 1.740, 1.734, 1.729, 1.725, 1.721, 1.717, 1.714, 1.711, 1.708, 1.706, 1.703, 1.701, 1.699, 1.697]  # fmt: skip


def t95(df: float) -> float:
    d = max(1, int(math.floor(df)))  # round the Welch df down: a slightly wider interval, never narrower
    if d <= 30:
        return T95[d - 1]
    return 1.684 if d <= 40 else 1.671 if d <= 60 else 1.658 if d <= 120 else 1.645


def welch(on: np.ndarray, off: np.ndarray) -> tuple[float, float, float]:
    """Difference in means and its 90% Welch interval."""
    d = float(on.mean() - off.mean())
    va, vb = on.var(ddof=1) / len(on), off.var(ddof=1) / len(off)
    se = math.sqrt(va + vb)
    if se == 0:
        return d, d, d
    df = (va + vb) ** 2 / (va**2 / (len(on) - 1) + vb**2 / (len(off) - 1))
    h = t95(df) * se
    return d, d - h, d + h


def paired(on: np.ndarray, off: np.ndarray) -> tuple[float, float, float]:
    """Mean of (on-week minus the off-week after it) and its 90% t interval: each pair shares most of the season."""
    d = on - off
    m = float(d.mean())
    h = t95(len(d) - 1) * float(d.std(ddof=1)) / math.sqrt(len(d)) if len(d) > 1 else float("inf")
    return m, m - h, m + h


def simulate(rng: np.random.Generator, share: float, weeks: int) -> dict[str, np.ndarray]:
    """Weekly sums for one run: week 0 is the week before launch, weeks 1..weeks the window. Same people in both
    worlds: `campaign` leads arrive through the campaign when it runs; `anyway` of them arrive another way when it
    does not; the rest do not arrive."""
    days = (weeks + 1) * 7
    phase = rng.uniform(0, 2 * np.pi)
    season = 1 + 0.25 * np.sin(np.arange(days) / 7 * 2 * np.pi / 6 + phase)
    base = rng.poisson(BASE_PER_DAY * season)
    camp = rng.poisson(CAMPAIGN_PER_DAY * season)
    anyway = rng.binomial(camp, share)
    wk = lambda x: x.reshape(weeks + 1, 7).sum(axis=1)  # noqa: E731
    return {"base": wk(base), "campaign": wk(camp), "anyway": wk(anyway)}


def score(share: float, runs: int = RUNS, seed: int = 0) -> dict:
    rng = np.random.default_rng(seed)
    w_max = max(WINDOWS)
    rows = {"last_touch": [], "launch_vs_week_before": [], **{f"switchback_{w}": [] for w in WINDOWS}}
    rows |= {name: [] for name in POST_HOC}
    for _ in range(runs):
        s = simulate(rng, share, w_max)
        base, camp, anyway = s["base"], s["campaign"], s["anyway"]
        lift = camp - anyway  # true lift per week, campaign on
        win = slice(1, 9)  # the 8-week window the first two readings are judged on
        truth8 = float(lift[win].mean())
        rows["last_touch"].append((float(camp[win].mean()), truth8, None, None))
        launch = float((base[1] + camp[1]) - (base[0] + anyway[0]))
        rows["launch_vs_week_before"].append((launch, truth8, None, None))
        for w in WINDOWS:
            idx = np.arange(1, w + 1)
            on = idx[(idx - 1) % 2 == 0]
            off = idx[(idx - 1) % 2 == 1]
            est, lo, hi = welch(base[on] + camp[on], base[off] + anyway[off])
            rows[f"switchback_{w}"].append((est, float(lift[idx].mean()), lo, hi))
            est, lo, hi = paired(base[on] + camp[on], base[off] + anyway[off])
            rows[f"switchback_paired_{w}"].append((est, float(lift[idx].mean()), lo, hi))
    out = {}
    for name, r in rows.items():
        est, truth = np.array([x[0] for x in r]), np.array([x[1] for x in r])
        mt = float(truth.mean())
        m = {"mean_truth": round(mt, 3), "mean_estimate": round(float(est.mean()), 3),
             "bias_pct": round(100 * float((est - truth).mean()) / mt, 1) if mt else None,
             "rmse_pct": round(100 * float(np.sqrt(((est - truth) ** 2).mean())) / mt, 1) if mt else None}  # fmt: skip
        if r[0][2] is not None:
            lo, hi = np.array([x[2] for x in r]), np.array([x[3] for x in r])
            m["coverage_pct"] = round(100 * float(((lo <= truth) & (truth <= hi)).mean()), 1)
            m["median_half_width_pct"] = round(100 * float(np.median((hi - lo) / 2)) / mt, 1) if mt else None
            m["interval_excludes_zero_pct"] = round(100 * float((lo > 0).mean()), 1)
        out[name] = m
    return out


def predictions(res: dict) -> dict:
    p = {}
    lt = {s: res[s]["last_touch"]["bias_pct"] for s in res}
    p["P1_last_touch_bias_is_s_over_1_minus_s"] = all(abs(b - 100 * float(s) / (1 - float(s))) < 5 for s, b in lt.items())
    p["P2_launch_rmse_above_half_the_lift"] = all(res[s]["launch_vs_week_before"]["rmse_pct"] > 50 for s in res)
    p["P3_switchback_unbiased"] = all(
        abs(res[s][f"switchback_{w}"]["bias_pct"]) < 10 for s in res for w in WINDOWS if res[s][f"switchback_{w}"]["mean_truth"]
    )
    p["P4_switchback_coverage_85_95"] = all(
        85 <= res[s][f"switchback_{w}"]["coverage_pct"] <= 95 for s in res for w in (8, 16, 26)
    )
    p["P5_short_holdouts_too_wide"] = all(res[s][f"switchback_{w}"]["median_half_width_pct"] > 50 for s in res for w in (4, 8))
    return p


def study(runs: int = RUNS) -> dict:
    res = {str(s): score(s, runs, seed=i) for i, s in enumerate(SHARES)}
    return {"config": {"base_per_day": BASE_PER_DAY, "campaign_per_day": CAMPAIGN_PER_DAY, "runs": runs,
                       "windows": list(WINDOWS), "shares": list(SHARES)},
            "by_share": res, "predictions": predictions(res), "post_hoc": list(POST_HOC)}  # fmt: skip


# ---- the page's reading and the fixture ------------------------------------------------------------------------


def _weeks(start, end) -> list[pd.Timestamp]:
    return list(pd.date_range(pd.Timestamp(start), pd.Timestamp(end), freq="7D"))


def reading(folder: Path, week_start, holdout: dict) -> dict:
    """Switchback reading from the exports, for the weeks from holdout.start to the reporting week."""
    platform, camp = holdout["platform"], holdout["campaign"]
    off = {pd.Timestamp(w) for w in holdout.get("off_weeks") or []}
    weeks = _weeks(holdout["start"], report.week_bounds(week_start)[0])
    src = report.load_all(folder, week_start)
    crm, ads = src["crm_leads"], src[f"{platform}_ads"]
    base = {"campaign": f"{platform}/{camp}", "start": str(pd.Timestamp(holdout["start"]).date())}
    if not crm.usable or not ads.usable:
        bad = [s.name for s in (crm, ads) if not s.usable]
        return {**base, "status": "unknown", "why": f"{', '.join(bad)} not verified"}
    on_w, off_w = [w for w in weeks if w not in off], [w for w in weeks if w in off]
    if len(on_w) < 2 or len(off_w) < 2:
        return {**base, "status": "too_few_weeks", "on_weeks": len(on_w), "off_weeks": len(off_w)}

    def week_rows(df, w):
        return df[(df["date"] >= w) & (df["date"] <= w + pd.Timedelta(days=6))]

    camp_ads = ads.frame[ads.frame["campaign"] == camp]
    leaked = round(sum(float(week_rows(camp_ads, w)["spend"].sum()) for w in off_w), 2)
    if leaked > 0:
        return {**base, "status": "broken", "why": "the campaign spent money in an off week", "spent_in_off_weeks": leaked}
    totals = {w: len(week_rows(crm.frame, w)) for w in weeks}
    est, lo, hi = welch(np.array([totals[w] for w in on_w], float), np.array([totals[w] for w in off_w], float))
    camp_leads = crm.frame[(crm.frame["source"] == platform) & (crm.frame["campaign"] == camp)]
    mine = [len(week_rows(camp_leads, w)) for w in on_w]
    return {**base, "status": "ok", "on_weeks": len(on_w), "off_weeks": len(off_w), "lift": round(est, 1),
            "low": round(lo, 1), "high": round(hi, 1), "last_touch": round(float(np.mean(mine)), 1),
            "this_week_off": report.week_bounds(week_start)[0] in off}  # fmt: skip


def make_fixture(src: Path, dst: Path, holdout: dict, share: float = FIXTURE_SHARE, seed: int = FIXTURE_SEED) -> dict:
    """Copy the exports and switch the campaign off in the off weeks: its spend rows go, and each of its leads in
    those weeks either arrives anyway as an organic lead (chance `share`, drawn once per lead) or does not arrive.
    Returns the true average weekly lift over the holdout weeks (had the campaign run every week)."""
    if dst.exists():
        shutil.rmtree(dst)
    shutil.copytree(src, dst)
    platform, camp = holdout["platform"], holdout["campaign"]
    off = {pd.Timestamp(w) for w in holdout["off_weeks"]}
    weeks = _weeks(holdout["start"], max(off))
    rng = np.random.default_rng(seed)
    crm = pd.read_csv(dst / "crm_leads.csv", dtype=str, keep_default_na=False)
    day = pd.to_datetime(crm["created_at"]).dt.normalize()
    week = day - pd.to_timedelta(day.dt.dayofweek, unit="D")
    is_camp = (crm["source"] == platform) & (crm["campaign"] == camp)
    anyway = pd.Series(rng.random(len(crm)) < share, index=crm.index)  # drawn for every row: stable under edits
    truth = [int((is_camp & (week == w) & ~anyway).sum()) for w in weeks]
    in_off = week.isin(off) & is_camp
    crm.loc[in_off & anyway, ["source", "campaign"]] = ["organic", ""]
    crm[~(in_off & ~anyway)].to_csv(dst / "crm_leads.csv", index=False)
    name, dcol, fmt, ccol = (("social_ads.csv", "day", "%d/%m/%Y", "campaign_name") if platform == "social"
                             else ("search_ads.csv", "date", "%Y-%m-%d", "campaign"))  # fmt: skip
    ads = pd.read_csv(dst / name, dtype=str, keep_default_na=False)
    d = pd.to_datetime(ads[dcol], format=fmt)
    aw = d - pd.to_timedelta(d.dt.dayofweek, unit="D")
    ads[~(aw.isin(off) & (ads[ccol] == camp))].to_csv(dst / name, index=False)
    return {"true_lift_per_week": round(float(np.mean(truth)), 2), "weeks": len(weeks), "share": share, "seed": seed}


def write_results(results: Path, data: Path, runs: int = RUNS) -> dict:
    out = study(runs)
    plan = __import__("yaml").safe_load((data / "budgets" / "hotel_holdout.yaml").read_text())
    truth = json.loads((data / "hotel_holdout" / "TRUTH.json").read_text())
    out["fixture"] = {"truth": truth, "reading": reading(data / "hotel_holdout", plan["holdout"]["end"], plan["holdout"])}
    results.mkdir(parents=True, exist_ok=True)
    (results / "lift.json").write_text(json.dumps(out, indent=1, default=str) + "\n")
    return out
