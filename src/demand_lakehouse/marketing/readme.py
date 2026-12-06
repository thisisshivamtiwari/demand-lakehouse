"""README block for the marketing module, generated from results/marketing_*.json (between the marketing markers)."""

import json
import re
from pathlib import Path

START, END = "<!-- marketing:start -->", "<!-- marketing:end -->"
LABEL = {
    "clean": "clean exports",
    "stale_social": "social export 3 days stale",
    "renamed_crm_column": "CRM renamed `value` to `deal_value`",
    "missing_search": "search export missing",
    "double_social_export": "social week exported twice",
    "refund_row_search": "a refund row (negative cost) in search",
    "empty_crm": "CRM export has a header and no rows",
    "iso_dates_social": "social switched to ISO dates",
    "text_in_cost": "a cost cell with a currency sign",
}
METHOD = {
    "last_week_revenue": "last week's revenue",
    "mean4_revenue": "mean of the last 4 weeks",
    "roas_last_week_x_spend": "last week's ROAS x this week's spend",
    "roas_mean4_x_spend": "4-week ROAS x this week's spend",
}


def _pct(x) -> str:
    return f"{100 * x:.1f}%"


def render(results: Path) -> str:
    fl = json.loads((results / "marketing_faults.json").read_text())
    bt = json.loads((results / "marketing_backtest.json").read_text())
    reps = {b: json.loads((results / f"marketing_report_{b}.json").read_text()) for b in bt["series"]}
    h, n = fl["summary"]["honest"], fl["summary"]["naive"]
    parts = [
        f"**Fault suite** ({fl['summary']['honest']['scenarios']} scenarios: {len(bt['series'])} businesses x "
        f"{len(fl['faults'])} export states, {len(fl['figures'])} headline figures each; week {fl['week_start']}).",
        "",
        "| Report | Figures shown | Right | Wrong (a number that differs from the truth) | Unknown | Crashes |",
        "|---|---|---|---|---|---|",
        f"| plain pipeline (read, coerce, sum) | {n['figures']} | {n['right_figures']} | **{n['wrong_figures']}** in "
        f"{n['scenarios_with_a_wrong_figure']} scenarios | {n['unknown_figures']} | {n['crashes']} |",
        f"| this module (status per source) | {h['figures']} | {h['right_figures']} | **{h['wrong_figures']}** | "
        f"{h['unknown_figures']} | {h['crashes']} |",
        "",
        "Per export state (hotel; the clinic and shop rows are the same pattern, see `results/marketing_faults.json`):",
        "",
        "| Export state | Source status | Plain pipeline shows wrong | This module shows unknown |",
        "|---|---|---|---|",
    ]
    for row in fl["rows"]:
        if row["business"] != "hotel":
            continue
        st = (
            ", ".join(f"{k.split('_')[0]} {v}" for k, v in row["honest"]["statuses"].items() if v != "verified") or "all verified"
        )
        wrong, unknown = ", ".join(row["naive"]["wrong"]) or "-", ", ".join(row["honest"]["unknown"]) or "-"
        parts.append(f"| {LABEL[row['fault']]} | {st} | {wrong} | {unknown} |")
    parts += [
        "",
        "**Sample week** (clean exports, all three sources verified):",
        "",
        "| Business | Spend | Leads | Revenue (won, last-touch) | ROAS | Unattributed revenue |",
        "|---|---|---|---|---|---|",
    ]
    for b, r in reps.items():
        t = r["totals"]
        parts.append(
            f"| {b} | {t['spend']:,.2f} | {t['leads']} | {t['revenue']:,.2f} | {t['roas']} | {t['unattributed_revenue']:,.2f} |"
        )
    parts += [
        "",
        f"**Backtest** (attributed revenue one week ahead, {next(iter(bt['methods'].values()))['last_week_revenue']['weeks']} "
        "rolling origins per business, WAPE):",
        "",
        "| Method | " + " | ".join(bt["series"]) + " | Pooled |",
        "|---|" + "---|" * (len(bt["series"]) + 1),
    ]
    for m, label in METHOD.items():
        cells = [_pct(bt["methods"][b][m]["wape"]) for b in bt["series"]]
        parts.append(f"| {label} | " + " | ".join(cells) + f" | {_pct(bt['pooled_wape'][m])} |")
    return "\n".join(parts)


def write(results: Path, readme: Path) -> None:
    text = readme.read_text()
    body = f"{START}\n{render(results)}\n{END}"
    readme.write_text(re.sub(re.escape(START) + ".*?" + re.escape(END), lambda _: body, text, flags=re.S))
