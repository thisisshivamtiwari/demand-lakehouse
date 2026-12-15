"""The one page a client reads on Monday: spend against plan, results, what changed, what we try next.

Built only from the weekly report (this week and the week before), the spend-against-plan check and the plan file.
Every number on the page is one of theirs; the page adds words, not figures. When a platform's spend is unknown the
page says so and suggests no budget move.
"""

from pathlib import Path

import pandas as pd

from . import budget, lift, report

STATUS_WORDS = {
    budget.ON_PLAN: "on plan",
    budget.OVER: "over",
    budget.UNDER: "under",
    budget.UNKNOWN: "unknown",
    budget.NO_PLAN: "no plan",
}


def _change(now, before):
    if now is None or before is None or not before:
        return None
    return round(100 * (now - before) / before, 1)


def week_on_week(rep: dict, prev: dict) -> dict:
    out = {}
    for k in ("spend", "leads", "revenue", "cpl"):
        now, before = rep["totals"].get(k), prev["totals"].get(k)
        out[k] = {"now": now, "before": before, "change_pct": _change(now, before)}
    return out


def move_rule(rep: dict, plan: dict) -> dict:
    """The plan's weekly move: shift up to max_shift of next week's budget on one platform to the campaign with the
    lowest cost per lead, only if every campaign there has min_leads or more leads and every cost per lead is known."""
    rule = plan.get("move_rule")
    if not rule:
        return {"status": "no_rule"}
    platform, min_leads = rule["platform"], int(rule.get("min_leads", 10))
    max_shift = budget.pct(rule.get("max_shift"), 0.20)
    camps = [c for c in rep["campaigns"] if c["platform"] == platform]
    base = {"platform": platform, "min_leads": min_leads, "max_shift": max_shift,
            "leads": {c["campaign"]: c["leads"] for c in camps}}  # fmt: skip
    if len(camps) < 2:
        return {**base, "status": "held", "why": "fewer than two campaigns"}
    if any(c["leads"] is None or c["cpl"] is None for c in camps):
        return {**base, "status": "unknown", "why": "leads or cost per lead unknown"}
    if any(c["leads"] < min_leads for c in camps):
        return {**base, "status": "held", "why": "too few leads"}
    lo, hi = min(camps, key=lambda c: c["cpl"]), max(camps, key=lambda c: c["cpl"])
    if lo["cpl"] == hi["cpl"]:
        return {**base, "status": "held", "why": "same cost per lead"}
    return {**base, "status": "move", "to": lo["campaign"], "from": hi["campaign"], "to_cpl": lo["cpl"], "from_cpl": hi["cpl"]}


def build(folder: Path, week_start, plan_path: Path, business: str = "") -> dict:
    plan = budget.load(plan_path)
    start, _ = report.week_bounds(week_start)
    rep = report.build(folder, start, business)
    prev = report.build(folder, start - pd.Timedelta(days=7), business)
    chk = budget.check(folder, start, plan)
    changes = [str(c["what"]) for c in plan.get("changes") or [] if pd.Timestamp(c["week"]) == start]
    holdout = lift.reading(folder, start, plan["holdout"]) if plan.get("holdout") else None
    return {
        "business": business,
        "week": rep["week"],
        "report": rep,
        "previous_totals": prev["totals"],
        "budget": chk,
        "week_on_week": week_on_week(rep, prev),
        "move": move_rule(rep, plan),
        "changes": changes,
        "lift": holdout,
    }


def next_steps(page: dict) -> list[str]:
    chk, mv, cur = page["budget"], page["move"], page["budget"]["currency"]
    out = []
    for r in chk["platforms"]:
        if r["status"] == budget.OVER:
            out.append(f"**{r['platform']} spent {_m(r['diff'], cur)} over plan (+{r['diff_pct']}%).** "
                       f"Check its daily caps and bids before anything else.")  # fmt: skip
        elif r["status"] == budget.UNDER:
            out.append(f"{r['platform']} spent {abs(r['diff_pct'])}% under plan: check its ads are running "
                       f"(paused, disapproved, payment) before adding anything.")  # fmt: skip
        elif r["status"] == budget.NO_PLAN:
            out.append(f"{r['platform']} spent {_m(r['spent'], cur)} with no plan: add it to the plan or stop it.")
        elif r["status"] == budget.UNKNOWN:
            out.append(f"{r['platform']} spend is unknown ({r['reason']}): get a fresh export before changing any budget.")
    unknown_spend = any(r["status"] == budget.UNKNOWN for r in chk["platforms"])
    p = mv.get("platform")
    if mv["status"] == "move" and not unknown_spend:
        out.append(f"Move up to {round(100 * mv['max_shift'])}% of next week's {p} budget from {mv['from']} to "
                   f"{mv['to']} (cost per lead {_m(mv['from_cpl'], cur)} against {_m(mv['to_cpl'], cur)}).")  # fmt: skip
    elif mv["status"] in ("move", "unknown"):
        out.append(f"No budget move on {p}: spend, leads or cost per lead unknown this week.")
    elif mv["status"] == "held" and mv["why"] == "fewer than two campaigns":
        out.append(f"No budget move on {p}: fewer than two campaigns ran there this week.")
    elif mv["status"] == "held":
        leads = ", ".join(f"{k} {v}" for k, v in mv["leads"].items())
        out.append(f"No budget move on {p}: the rule needs {mv['min_leads']}+ leads on every campaign; this week {leads}.")
    out.append("Any change to the offer or the budget needs the client's approval first.")
    return out


def lift_lines(r: dict, cur: str) -> list[str]:
    name = r["campaign"]
    if r["status"] == "unknown":
        return [f"{name}: lift unknown this week ({r['why']})."]
    if r["status"] == "broken":
        return [f"{name}: holdout broken, the campaign spent {_m(r['spent_in_off_weeks'], cur)} in off weeks; no lift reading."]
    if r["status"] == "too_few_weeks":
        return [f"{name}: holdout running since {r['start']} ({r['on_weeks']} weeks on, {r['off_weeks']} off); "
                "a reading needs 2 of each."]  # fmt: skip
    off = " (off this week)" if r["this_week_off"] else ""
    out = [
        f"{name} runs on and off by week since {r['start']}: {r['on_weeks']} weeks on, {r['off_weeks']} off{off}. "
        f"Lift: about {r['lift']} extra leads a week (90% interval {r['low']} to {r['high']}). Last touch credits it "
        f"with {r['last_touch']} leads a week when on, including people who would have come anyway."
    ]
    if r["low"] > 0:
        out.append("The interval is above zero: the campaign brings leads the business would not otherwise have had.")
    else:
        out.append("The interval includes zero: not enough weeks yet to say the campaign brings any extra leads.")
    return out


def _m(x, cur: str = "") -> str:
    if x is None:
        return "unknown"
    sign = "-" if x < 0 else ""
    return f"{sign}{cur}{abs(x):,.2f}"


def _n(x) -> str:
    return "unknown" if x is None else f"{x:,}"


def _pct(x) -> str:
    return "" if x is None else f" ({x:+.1f}%)"


def to_markdown(page: dict) -> str:
    rep, chk, wow, cur = page["report"], page["budget"], page["week_on_week"], page["budget"]["currency"]
    t = rep["totals"]
    lines = [f"# Monday report: {page['business']}, {page['week']['start']} to {page['week']['end']}", ""]
    if not rep["verified"]:
        lines += ["**Some figures are unknown this week:** " + "; ".join(rep["unknown_because"].values()) + ".", ""]
    lines += ["## Spend against plan", "", "| Platform | Plan | Spent | Difference | Status |", "|---|---|---|---|---|"]
    for r in chk["platforms"] + [{"platform": "total", **chk["total"]}]:
        diff = "unknown" if r["diff"] is None else ("+" if r["diff"] >= 0 else "") + _m(r["diff"], cur) + _pct(r["diff_pct"])
        cells = [r["platform"], _m(r["planned"], cur), _m(r["spent"], cur), diff, STATUS_WORDS[r["status"]]]
        lines.append("| " + " | ".join(cells) + " |")
    lines += [
        "",
        f"Over means more than {round(100 * chk['over_tolerance'])}% above plan; under means more than "
        f"{round(100 * chk['under_tolerance'])}% below.",
        "",
        "## Results",
        f"- {_n(t['leads'])} leads from ads; won leads worth {_m(t['revenue'], cur)} (CRM, last touch). "
        f"{_m(t['unattributed_revenue'], cur)} more came with no ad: shown, not credited to ads.",
        f"- Revenue per {cur}1 of ad spend: {_n(t['roas'])}. Cost per lead: {_m(t['cpl'], cur)}.",
        "",
        "| Campaign | Spend | Leads | Won | Revenue (won) | Cost per lead | Per " + cur + "1 |",
        "|---|---|---|---|---|---|---|",
    ]
    for c in rep["campaigns"]:
        cells = [f"{c['platform']}/{c['campaign']}", _m(c["spend"], cur), _n(c["leads"]), _n(c["won"])]
        cells += [_m(c["revenue"], cur), _m(c["cpl"], cur), _n(c["roas"])]
        lines.append("| " + " | ".join(cells) + " |")
    lines += ["", "## What changed"]
    lines += [f"- Logged: {c}" for c in page["changes"]] or ["- Nothing logged for this week."]
    s, ld, cpl = wow["spend"], wow["leads"], wow["cpl"]
    lines.append(
        f"- Against the week before: spend {_m(s['now'], cur)} from {_m(s['before'], cur)}{_pct(s['change_pct'])}, "
        f"leads {_n(ld['now'])} from {_n(ld['before'])}{_pct(ld['change_pct'])}, cost per lead {_m(cpl['now'], cur)} "
        f"from {_m(cpl['before'], cur)}{_pct(cpl['change_pct'])}."
    )
    if page.get("lift"):
        lines += ["", "## Lift from the holdout"] + [f"- {x}" for x in lift_lines(page["lift"], cur)]
    lines += ["", "## What we try next"] + [f"- {x}" for x in next_steps(page)]
    lines += ["", "Synthetic data. Revenue is the value of won leads in the CRM export, not money received."]
    return "\n".join(lines) + "\n"
