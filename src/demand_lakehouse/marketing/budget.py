"""Spend against plan for one week, per platform. A platform whose export is not verified has unknown spend, and
unknown is never read as on plan.

A plan file (YAML, one per business, in data/marketing/budgets/):

    currency: "£"
    over_tolerance: 10%       # spend above plan x 1.10 is over
    under_tolerance: 25%      # spend below plan x 0.75 is under (ads not delivering)
    platforms:
      search:
        - {from: 2026-06-01, per_day: 105}           # a later period with a new per_day replaces this from its date
        - {from: 2026-12-01, to: 2026-12-24, per_day: 140}
    move_rule: {platform: social, min_leads: 10, max_shift: 20%}
    changes:
      - {week: 2026-11-16, what: "free text, shown on that week's page"}
"""

from pathlib import Path

import pandas as pd
import yaml

from . import report
from . import sources as S

UNKNOWN, NO_PLAN, OVER, UNDER, ON_PLAN = "unknown", "no_plan", "over", "under", "on_plan"
PLATFORMS = {"search": "search_ads", "social": "social_ads"}


def pct(v, default: float) -> float:
    """'10%' -> 0.10; a bare number is a fraction already."""
    if v is None:
        return default
    s = str(v).strip()
    return float(s[:-1]) / 100 if s.endswith("%") else float(s)


def load(path: Path) -> dict:
    plan = yaml.safe_load(path.read_text()) or {}
    if not isinstance(plan, dict) or not isinstance(plan.get("platforms", {}), dict):
        raise ValueError(f"{path.name}: a plan has a 'platforms' mapping")
    return plan


def per_day(periods: list[dict], day: pd.Timestamp) -> float:
    """Budget for one day: the last period that covers it, 0 if none does."""
    value = 0.0
    for p in periods:
        start = pd.Timestamp(p["from"])
        end = pd.Timestamp(p["to"]) if p.get("to") else None
        if start <= day and (end is None or day <= end):
            value = float(p["per_day"])
    return value


def planned(periods: list[dict], start: pd.Timestamp) -> float:
    return round(sum(per_day(periods, start + pd.Timedelta(days=i)) for i in range(7)), 2)


def status(spent: float | None, plan: float, over_tol: float, under_tol: float) -> str:
    if spent is None:
        return UNKNOWN
    if plan <= 0:
        return NO_PLAN if spent > 0 else ON_PLAN
    if spent > plan * (1 + over_tol):
        return OVER
    if spent < plan * (1 - under_tol):
        return UNDER
    return ON_PLAN


def check(folder: Path, week_start, plan: dict) -> dict:
    start, end = report.week_bounds(week_start)
    over_tol, under_tol = pct(plan.get("over_tolerance"), 0.10), pct(plan.get("under_tolerance"), 0.25)
    src = report.load_all(folder, week_start)
    rows = []
    for platform, name in PLATFORMS.items():
        s = src[name]
        periods = plan.get("platforms", {}).get(platform) or []
        plan_wk = planned(periods, start)
        if s.usable:
            wk = s.frame[(s.frame["date"] >= start) & (s.frame["date"] <= end)]
            spent, reason = round(float(wk["spend"].sum()), 2), ""
        else:
            spent, reason = None, f"{platform} export {s.status}: {s.reason}"
        if spent is None and plan_wk == 0 and s.status == S.MISSING:
            continue  # a platform with no plan and no export is not part of this business
        st = status(spent, plan_wk, over_tol, under_tol)
        rows.append(
            {
                "platform": platform,
                "planned": plan_wk,
                "spent": spent,
                "diff": None if spent is None else round(spent - plan_wk, 2),
                "diff_pct": None if spent is None or plan_wk <= 0 else round(100 * (spent - plan_wk) / plan_wk, 1),
                "status": st,
                "reason": reason,
            }
        )
    known = all(r["spent"] is not None for r in rows)
    total_plan = round(sum(r["planned"] for r in rows), 2)
    total_spent = round(sum(r["spent"] for r in rows), 2) if known else None
    return {
        "week": {"start": str(start.date()), "end": str(end.date())},
        "currency": plan.get("currency", ""),
        "over_tolerance": over_tol,
        "under_tolerance": under_tol,
        "platforms": rows,
        "total": {
            "planned": total_plan,
            "spent": total_spent,
            "diff": None if total_spent is None else round(total_spent - total_plan, 2),
            "diff_pct": None
            if total_spent is None or total_plan <= 0
            else round(100 * (total_spent - total_plan) / total_plan, 1),
            "status": status(total_spent, total_plan, over_tol, under_tol),
        },
        "flags": [r["platform"] for r in rows if r["status"] != ON_PLAN],
    }
