"""One weekly report from the three sources. Every figure is either a number from verified sources or unknown, with the
reason next to it. Nothing is summed over a source that is stale, failed or missing.
"""

from pathlib import Path

import pandas as pd

from . import sources as S

UNKNOWN = None


def week_bounds(week_start: str | pd.Timestamp) -> tuple[pd.Timestamp, pd.Timestamp]:
    start = pd.Timestamp(week_start).normalize()
    return start, start + pd.Timedelta(days=6)


def load_all(folder: Path, week_start) -> dict[str, S.Source]:
    _, end = week_bounds(week_start)
    return {name: S.load(schema, folder / f"{name}.csv", end) for name, schema in S.SCHEMAS.items()}


def _in_week(df: pd.DataFrame, start, end) -> pd.DataFrame:
    return df[(df["date"] >= start) & (df["date"] <= end)]


def _ratio(num, den):
    if num is UNKNOWN or den is UNKNOWN:
        return UNKNOWN
    return round(num / den, 2) if den else UNKNOWN


def build(folder: Path, week_start, business: str = "") -> dict:
    start, end = week_bounds(week_start)
    src = load_all(folder, week_start)
    status = {n: {"status": s.status, "reason": s.reason, "rows": s.rows, "last_date": s.last_date} for n, s in src.items()}

    ads = {"search": src["search_ads"], "social": src["social_ads"]}
    crm = src["crm_leads"]
    crm_week = _in_week(crm.frame, start, end) if crm.usable else None

    campaigns: list[dict] = []
    for platform, s in ads.items():
        if s.usable:
            wk = _in_week(s.frame, start, end).groupby("campaign", as_index=False)[["impressions", "clicks", "spend"]].sum()
            names = list(wk["campaign"])
        else:
            wk, names = None, []
            # campaigns we can still see in the CRM for this platform
            if crm_week is not None:
                names = sorted(crm_week.loc[crm_week["source"] == platform, "campaign"].unique())
        for camp in names:
            row = {"platform": platform, "campaign": camp}
            if wk is not None:
                r = wk[wk["campaign"] == camp].iloc[0]
                row.update(spend=round(float(r["spend"]), 2), clicks=int(r["clicks"]), impressions=int(r["impressions"]))
            else:
                row.update(
                    spend=UNKNOWN, clicks=UNKNOWN, impressions=UNKNOWN, spend_reason=f"{platform} export {s.status}: {s.reason}"
                )
            if crm_week is not None:
                mine = crm_week[(crm_week["source"] == platform) & (crm_week["campaign"] == camp)]
                won = mine[mine["status"] == "won"]
                row.update(leads=int(len(mine)), won=int(len(won)), revenue=round(float(won["value"].fillna(0).sum()), 2))
            else:
                row.update(leads=UNKNOWN, won=UNKNOWN, revenue=UNKNOWN, leads_reason=f"crm export {crm.status}: {crm.reason}")
            row["cpl"] = _ratio(row["spend"], row["leads"])
            row["roas"] = _ratio(row["revenue"], row["spend"])
            campaigns.append(row)

    def total(key, needs):
        if any(not ads[p].usable for p in needs if p in ads) or ("crm" in needs and not crm.usable):
            return UNKNOWN
        return round(sum(c[key] for c in campaigns if c[key] is not UNKNOWN), 2)

    totals = {
        "spend": total("spend", ("search", "social")),
        "clicks": total("clicks", ("search", "social")),
        "leads": total("leads", ("crm",)),
        "revenue": total("revenue", ("crm",)),
    }
    if crm_week is not None:
        organic = crm_week[~crm_week["source"].isin(ads)]
        totals["unattributed_leads"] = int(len(organic))
        totals["unattributed_revenue"] = round(float(organic.loc[organic["status"] == "won", "value"].fillna(0).sum()), 2)
    else:
        totals["unattributed_leads"] = totals["unattributed_revenue"] = UNKNOWN
    totals["cpl"] = _ratio(totals["spend"], totals["leads"])
    totals["roas"] = _ratio(totals["revenue"], totals["spend"])
    reasons = {n: f"{n} {s['status']}: {s['reason']}" for n, s in status.items() if s["status"] != S.VERIFIED}
    return {
        "business": business,
        "week": {"start": str(start.date()), "end": str(end.date())},
        "sources": status,
        "campaigns": campaigns,
        "totals": totals,
        "unknown_because": reasons,
        "verified": not reasons,
    }


def to_markdown(rep: dict) -> str:
    def f(x, money=False):
        if x is UNKNOWN:
            return "unknown"
        return f"{x:,.2f}" if money else f"{x:,}"

    lines = [f"## {rep['business']} — week {rep['week']['start']} to {rep['week']['end']}", ""]
    lines += ["| Source | Status | Detail |", "|---|---|---|"]
    for n, s in rep["sources"].items():
        detail = s["reason"] or f"{s['rows']} rows to {s['last_date']}"
        lines.append(f"| {n} | {s['status']} | {detail} |")
    t = rep["totals"]
    lines += [
        "",
        "| Spend | Clicks | Leads | Revenue (won) | CPL | ROAS | Unattributed revenue |",
        "|---|---|---|---|---|---|---|",
    ]
    cells = [f(t["spend"], True), f(t["clicks"]), f(t["leads"]), f(t["revenue"], True), f(t["cpl"], True), f(t["roas"])]
    cells.append(f(t["unattributed_revenue"], True))
    lines.append("| " + " | ".join(cells) + " |")
    lines += [
        "",
        "| Platform | Campaign | Spend | Clicks | Leads | Won | Revenue | CPL | ROAS |",
        "|---|---|---|---|---|---|---|---|---|",
    ]
    for c in rep["campaigns"]:
        cells = [c["platform"], c["campaign"], f(c["spend"], True), f(c["clicks"]), f(c["leads"]), f(c["won"])]
        cells += [f(c["revenue"], True), f(c["cpl"], True), f(c["roas"])]
        lines.append("| " + " | ".join(cells) + " |")
    if rep["unknown_because"]:
        lines += ["", "Unknown because:"] + [f"- {r}" for r in rep["unknown_because"].values()]
    shot = rep.get("screenshot")
    if shot:
        lines += ["", f"Forwarded screenshot, read by {shot['model'] or 'a vision model'} and checked:", ""]
        lines += ["| Figure | Value | Status | Why |", "|---|---|---|---|"]
        for name, fig in shot["figures"].items():
            money = name in ("spend", "cpl", "revenue")
            value = "-" if fig["value"] is None else f(fig["value"] if money else int(fig["value"]), money)
            lines.append(f"| {name} | {value} | {fig['status']} | {fig['reason']} |")
    return "\n".join(lines) + "\n"
