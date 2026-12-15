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
    parts += forecast_block(results)
    return "\n".join(parts)


def forecast_block(results: Path) -> list[str]:
    """Next-week lead forecast: sample forecasts with the plan, the no-plan backtest and the plan test."""
    path = results / "marketing_forecast.json"
    if not path.exists():
        return []
    fc = json.loads(path.read_text())
    bt, pt = fc["backtest"], fc["plan_test"]
    parts = [
        "",
        f"**Next week's leads with the plan as input** ({fc['model']} on CPU, {fc['sample_forecast_seconds']} s for the "
        f"three businesses' nine series; reporting week {fc['reporting_week']}, forecast week "
        f"{next(iter(fc['samples'].values()))['forecast_week']['start']} on):",
        "",
        "| Business | Last week's leads | Forecast (median) | 10-90% band (approx.) | Plan items: sized / unsized / other |",
        "|---|---|---|---|---|",
    ]
    for b, s in fc["samples"].items():
        q10 = sum(x["week_q10"] for x in s["sources"].values())
        q90 = sum(x["week_q90"] for x in s["sources"].values())
        st = [i["status"] for i in s["plan_items"]]
        counts = f"{st.count('sized')} / {st.count('unsized')} / {len(st) - st.count('sized') - st.count('unsized')}"
        parts.append(
            f"| {b} | {s['totals']['last_week_actual']} | {s['totals']['leads']:.0f} | {q10:.0f} to {q90:.0f} | {counts} |"
        )
    parts += ["", "Plan items in the sample plans (`data/marketing/plans/`):", ""]
    for b, s in fc["samples"].items():
        for i in s["plan_items"]:
            parts.append(
                f"- {b}, {i['source']}: {i['what']} ({i['start']} to {i['end']}, {i['size'] or 'no size'}): **{i['status']}**"
            )
    parts += [
        "",
        f"**No-plan backtest** ({bt['windows']} windows: 3 businesses x 3 sources x {len(bt['origins'])} weekly origins, "
        "7 days ahead; daily leads are small counts, so the week total is the figure the report uses):",
        "",
        "| Method | WAPE, daily | WAPE, week total | Bias | 10-90% band held (days) | search | social | unattributed |",
        "|---|---|---|---|---|---|---|---|",
    ]
    for m, d in bt["by_method"].items():
        cov = _pct(d["band_coverage"]) if "band_coverage" in d else "-"
        srcs = " | ".join(_pct(bt["by_source"][s][m]) for s in ("search", "social", "unattributed"))
        parts.append(f"| {m} | {_pct(d['wape'])} | {_pct(d['wape_week_total'])} | {_pct(d['bias'])} | {cov} | {srcs} |")
    if not pt.get("events"):
        parts += [
            "",
            f"**Plan test**: not run yet ({pt.get('reason', 'no model run')}); the rule is tested without the model in CI.",
        ]
        return parts
    parts += [
        "",
        f"**Plan test** (forecast week {pt['forecast_week']}; the truth is the actual leads on the event days times the "
        "factor, because the synthetic exports contain no real pauses or promotions; 3 businesses, scored on the "
        "event days only):",
        "",
        "| Event | Condition | Mean abs. error per day | 10-90% band held | Band width | Forecast total | Truth total |",
        "|---|---|---|---|---|---|---|",
    ]
    label = {"no_plan": "no plan", "sized": "plan item with a size", "unsized": "plan item without a size (flagged)"}
    for ev, e in pt["events"].items():
        name = f"{e['source']} {ev} {e['start'][5:]} to {e['end'][5:]} ({e['size']})"
        for cond in ("no_plan", "sized", "unsized"):
            c = e["conditions"][cond]
            parts.append(
                f"| {name if cond == 'no_plan' else ''} | {label[cond]} | {c['mae_per_day']} | {_pct(c['band_coverage'])} | "
                f"{c['band_width']} | {c['median_total']:.0f} | {c['truth_total']:.0f} |"
            )
    flagged = ", ".join(f"{ev}: {e['unsized_flagged']}/{e['businesses']}" for ev, e in pt["events"].items())
    moved = max(e["unsized_max_median_change"] for e in pt["events"].values())
    parts.append("")
    parts.append(f"Unsized items flagged ({flagged}); largest change they made to any day's median: {moved}.")
    if all("other_sources_max_median_change" in e for e in pt["events"].values()):
        other = max(e["other_sources_max_median_change"] for e in pt["events"].values())
        parts[-1] += f" Largest change a sized item made to another source's daily median: {other}."
    return parts


def write(results: Path, readme: Path) -> None:
    text = readme.read_text()
    body = f"{START}\n{render(results)}\n{END}"
    readme.write_text(re.sub(re.escape(START) + ".*?" + re.escape(END), lambda _: body, text, flags=re.S))
    write_clients(results, readme)
    write_monday(results, readme)
    write_lift(results, readme)


CSTART, CEND = "<!-- clients:start -->", "<!-- clients:end -->"
READING = {
    "clean": "clean reading",
    "messy_format": "messy format (strings, £, commas, '16 Nov 2026', revenue 'None')",
    "clicks_into_spend": "clicks copied into spend",
    "revenue_filled_with_spend": "revenue filled with spend (no revenue shown)",
    "week_iso_day_month_swapped": "week start as ISO with day and month swapped",
    "leads_digit_dropped": "leads with a digit dropped",
    "cpl_from_another_week": "cost per lead from another week",
    "revenue_digits_swapped": "revenue with two digits swapped (known blind spot)",
}


def _yes(x: bool) -> str:
    return "yes" if x else "no"


def render_clients(results: Path) -> str:
    acc = json.loads((results / "client_acceptance.json").read_text())
    rec, iso = acc["reconcile"], acc["isolation"]
    a, b = acc["screenshots"]["set_a"], acc["screenshots"]["set_b"]
    parts = [
        f"**Acceptance check: {'passed' if acc['passed'] else 'FAILED'}** "
        f"({', '.join(f'{k} {"ok" if v else "FAILED"}' for k, v in acc['checks'].items())}).",
        "",
        "| Check | Result |",
        "|---|---|",
        f"| Reports fetched through the API (3 clients x 4 weeks) | {rec['reports']} |",
        f"| Figures recomputed from the raw CSVs with `csv` + `Decimal` | {rec['figures_checked']} |",
        f"| Figures that differ by a penny or more | {rec['mismatches']} |",
        f"| Requests with a good key / naming another client | {iso['requests']} / {iso['naming_another_client']} |",
        f"| Responses or uploads that reached another client | {iso['cross_client_responses_or_writes']} |",
        f"| Bad keys refused (none, unknown, wrong case) | {iso['bad_keys_refused']}/{iso['bad_keys']} |",
        f"| Hotel search export deleted: clinic and shop unchanged | {_yes(iso['broken_export_other_clients_unchanged'])} |",
        "",
        f"**Screenshot readings, set A**: the {a['readings']} real answers from the AI Lab run (24 synthetic screenshots "
        "per model). A figure is *used* when the checks let it into the report; clicks are never used (no check covers "
        "them), so they are counted separately.",
        "",
        "| Model | Used, right | Used, wrong | Wrong, held back | Right, held back (excl. clicks) | Clicks held back |",
        "|---|---|---|---|---|---|",
    ]
    for m in sorted(a["by_model"]):
        rows = [r for r in a["rows"] if r["model"] == m]
        out = [o for r in rows for o in r["outcome"].values()]
        clicks = sum(r["outcome"]["clicks"] == "unknown_right" for r in rows)
        held = sum(o == "unknown_right" for o in out) - clicks
        parts.append(
            f"| {m} | {out.count('accepted_right')} | {out.count('accepted_wrong')} | {out.count('unknown_wrong')} | "
            f"{held} | {clicks} |"
        )
    weeks = sum(r["checks"].get("week") is False for r in a["rows"])
    c2 = sum(r["checks"].get("week") and r["checks"].get("cpl") is False for r in a["rows"])
    c3 = sum(
        r["checks"].get("week") and r["checks"].get("cpl") is not False and r["checks"].get("revenue") is False for r in a["rows"]
    )
    used = sum(all(r["checks"].get(k) is not False for k in ("week", "cpl", "revenue")) for r in a["rows"])
    parts += [
        "",
        f"Readings voided: {weeks} by C1 (week read wrong; every figure on them counts as wrong, since it would land in "
        f"the wrong week), {c2} by C2, {c3} more by C3; {used} of {a['readings']} readings used.",
    ]
    parts += [
        "",
        f"**Screenshot readings, set B**: {b['readings']} injected readings for the three clients' week of "
        "16 Nov 2026, built from their true totals.",
        "",
        "| Reading | Clients where a wrong figure was used | Bad figure held back |",
        "|---|---|---|",
    ]
    for name, label in READING.items():
        rows = [r for r in b["rows"] if r["reading"] == name]
        used_wrong = sum("accepted_wrong" in r["outcome"].values() for r in rows)
        caught = sum("unknown_wrong" in r["outcome"].values() for r in rows)
        held = "n/a (nothing wrong)" if name in ("clean", "messy_format") else f"{caught}/{len(rows)}"
        parts.append(f"| {label} | {used_wrong}/{len(rows)} | {held} |")
    parts.append("")
    parts.append(
        f"Faults caught {b['faults_caught']}/{b['faults']}; false unknowns on the clean and messy readings (spend, "
        f"leads, CPL, revenue): {b['good_false_unknowns']}."
    )
    return "\n".join(parts)


def write_clients(results: Path, readme: Path) -> None:
    if not (results / "client_acceptance.json").exists():
        return
    text = readme.read_text()
    body = f"{CSTART}\n{render_clients(results)}\n{CEND}"
    readme.write_text(re.sub(re.escape(CSTART) + ".*?" + re.escape(CEND), lambda _: body, text, flags=re.S))


MSTART, MEND = "<!-- monday:start -->", "<!-- monday:end -->"


def render_monday(results: Path) -> str:
    res = json.loads((results / "monday_acceptance.json").read_text())
    rec, inj, unk, mv, num = res["reconcile"], res["inject"], res["unknown"], res["move"], res["numbers"]
    statuses = {}
    for r in rec["rows"]:
        statuses[r["status"]] = statuses.get(r["status"], 0) + 1
    parts = [
        f"**Acceptance check: {'passed' if res['passed'] else 'FAILED'}** "
        f"({', '.join(f'{k} {"ok" if v else "FAILED"}' for k, v in res['checks'].items())}).",
        "",
        "| Check | Result |",
        "|---|---|",
        f"| 1. Plan and spend rows recomputed with `csv` + `Decimal` (3 businesses x 4 weeks x 2 platforms) | "
        f"{rec['n']}, {len(rec['mismatches'])} differ |",
        f"| Statuses on the unchanged synthetic exports | {', '.join(f'{k} {v}' for k, v in sorted(statuses.items()))} |",
        f"| 2. One platform scaled to plan x k (6 values of k, 3 businesses x 2 platforms) | {inj['n']} cases, "
        f"{len(inj['wrong'])} wrong |",
        f"| 3. Export faults (8 kinds x 3 businesses): cases with unknown spend | {unk['with_unknown_spend']} of {unk['n']}; "
        f"read as on plan or used for a move: {len(unk['errors'])}; crashes: {len(unk['crashes'])} |",
        f"| 4. Pages where the move rule's condition holds / where the page suggests a move | "
        f"{sum(r['condition'] for r in mv['rows'])} / {mv['moves']} of {mv['n']}; errors: {len(mv['errors'])} |",
        f"| 5. Numbers printed on the 12 pages / not traced to the computed data | {num['numbers']} / {len(num['untraced'])} |",
        "",
        "Statuses by k (all 3 businesses and both platforms; status from the spend written after rounding):",
        "",
        "| k (spend = plan x k) | Expected | Right |",
        "|---|---|---|",
    ]
    for k in sorted({c["k"] for c in inj["cases"]}, key=float):
        cs = [c for c in inj["cases"] if c["k"] == k]
        want = sorted({c["want"] for c in cs})
        ok = sum(c["got"] == c["want"] and c["other_unchanged"] and c["page_flags_over"] for c in cs)
        parts.append(f"| {k} | {', '.join(want)} | {ok}/{len(cs)} |")
    return "\n".join(parts)


def write_monday(results: Path, readme: Path) -> None:
    if not (results / "monday_acceptance.json").exists():
        return
    text = readme.read_text()
    body = f"{MSTART}\n{render_monday(results)}\n{MEND}"
    readme.write_text(re.sub(re.escape(MSTART) + ".*?" + re.escape(MEND), lambda _: body, text, flags=re.S))


LSTART, LEND = "<!-- lift:start -->", "<!-- lift:end -->"
LIFT_LABEL = {"last_touch": "last touch (the campaign's own leads, 8 weeks)",
              "launch_vs_week_before": "launch week minus the week before"}  # fmt: skip


def render_lift(results: Path) -> str:
    res = json.loads((results / "lift.json").read_text())
    cfg, by = res["config"], res["by_share"]
    shares = list(by)
    parts = [
        f"**Simulator** ({cfg['runs']} runs per setting; base about {cfg['base_per_day']:g} leads a day, the campaign "
        f"about {cfg['campaign_per_day']:g}; s = share of the campaign's leads who would have come anyway).",
        "",
        "Bias and error as a % of the true weekly lift:",
        "",
        "| Reading | " + " | ".join(f"s = {s}: bias / RMSE" for s in shares) + " |",
        "|---|" + "---|" * len(shares),
    ]
    names = list(LIFT_LABEL) + [f"switchback_{w}" for w in cfg["windows"]]
    for n in names:
        label = LIFT_LABEL.get(n) or f"switchback holdout, {n.split('_')[-1]} weeks"
        cells = [f"{by[s][n]['bias_pct']:+.1f}% / {by[s][n]['rmse_pct']:.1f}%" for s in shares]
        parts.append(f"| {label} | " + " | ".join(cells) + " |")
    parts += [
        "",
        "Switchback holdout, 90% interval: how often it covers the true lift, its median half-width (% of the lift), "
        "and how often it is above zero (Welch as specified; paired added after the first run):",
        "",
        "| Weeks | "
        + " | ".join(f"s = {s}: Welch" for s in shares)
        + " | "
        + " | ".join(f"s = {s}: paired" for s in shares)
        + " |",
        "|---|" + "---|" * (2 * len(shares)),
    ]
    for w in cfg["windows"]:
        cells = []
        for kind in (f"switchback_{w}", f"switchback_paired_{w}"):
            for s in shares:
                m = by[s][kind]
                cells.append(
                    f"{m['coverage_pct']:.0f}% / {m['median_half_width_pct']:.0f}% / {m['interval_excludes_zero_pct']:.0f}%"
                )
        parts.append(f"| {w} | " + " | ".join(cells) + " |")
    pred = res["predictions"]
    parts += ["", "Predictions fixed before the run: " + "; ".join(
        f"{k.split('_')[0]} {'held' if v else '**failed**'}" for k, v in pred.items()) + "."]  # fmt: skip
    fx = res["fixture"]
    r, t = fx["reading"], fx["truth"]
    if r.get("status") == "ok":
        parts += [
            "",
            f"**Fixture** (`data/marketing/hotel_holdout/`, the hotel's exports with {r['campaign']} off in alternate "
            f"weeks, s = {t['share']}): true lift {t['true_lift_per_week']} leads a week; the page reads "
            f"{r['lift']} (90% interval {r['low']} to {r['high']}, {r['on_weeks']} weeks on, {r['off_weeks']} off); "
            f"last touch says {r['last_touch']}.",
        ]
    return "\n".join(parts)


def write_lift(results: Path, readme: Path) -> None:
    if not (results / "lift.json").exists():
        return
    text = readme.read_text()
    body = f"{LSTART}\n{render_lift(results)}\n{LEND}"
    readme.write_text(re.sub(re.escape(LSTART) + ".*?" + re.escape(LEND), lambda _: body, text, flags=re.S))
