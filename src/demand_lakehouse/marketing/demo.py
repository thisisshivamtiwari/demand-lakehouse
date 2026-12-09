"""A paced terminal walk-through for the demo video: one clean week, then two broken exports, then the fault suite."""

import json
import shutil
import tempfile
import time
from pathlib import Path

from .. import config as C
from . import faults, report


def say(line: str = "", pause: float = 0.3) -> None:
    print(line, flush=True)
    time.sleep(pause)


def _totals(rep: dict) -> str:
    t = rep["totals"]

    def f(x):
        return "unknown" if x is None else (f"{x:,.2f}" if isinstance(x, float) else f"{x:,}")

    return f"spend {f(t['spend'])}   leads {f(t['leads'])}   revenue {f(t['revenue'])}   ROAS {f(t['roas'])}"


def _statuses(rep: dict) -> str:
    return "   ".join(f"{n.split('_')[0]} {s['status']}" for n, s in rep["sources"].items())


def run(data: Path, week: str, pause: float = 0.3) -> None:
    _, end = report.week_bounds(week)
    say("WEEKLY MARKETING REPORT   made-up businesses, synthetic exports", pause)
    say(f"week {week}: search ads + social ads + CRM -> one report", pause * 3)
    say()
    for biz in ("hotel", "clinic", "shop"):
        rep = report.build(data / biz, week, biz)
        say(f"{biz:<7} {_statuses(rep)}", pause)
        say(f"        {_totals(rep)}", pause * 2)
    say()
    say("now the social export was not refreshed (stale, 3 days short)", pause * 2)
    with tempfile.TemporaryDirectory() as tmp:
        folder = Path(tmp) / "hotel"
        shutil.copytree(data / "hotel", folder)
        faults.apply("stale_social", folder, end)
        rep = report.build(folder, week, "hotel")
        say(f"hotel   {_statuses(rep)}", pause)
        say(f"        {_totals(rep)}", pause)
        say(f"        because: {rep['unknown_because']['social_ads']}", pause * 4)
    say()
    say("now the CRM renamed a column", pause * 2)
    with tempfile.TemporaryDirectory() as tmp:
        folder = Path(tmp) / "hotel"
        shutil.copytree(data / "hotel", folder)
        faults.apply("renamed_crm_column", folder, end)
        rep = report.build(folder, week, "hotel")
        say(f"hotel   {_statuses(rep)}", pause)
        say(f"        {_totals(rep)}", pause)
        say(f"        because: {rep['unknown_because']['crm_leads']}", pause * 4)
    say()
    fl = json.loads((C.RESULTS / "marketing_faults.json").read_text())["summary"]
    say(f"FAULT SUITE  {fl['honest']['scenarios']} scenarios x {len(faults.FIGURES)} figures", pause * 2)
    n, h = fl["naive"], fl["honest"]
    say(
        f"plain pipeline (read, coerce, sum): {n['wrong_figures']} wrong figures shown as true, {n['crashes']} crashes", pause * 3
    )
    say(
        f"status per source:                  {h['wrong_figures']} wrong, {h['unknown_figures']} unknown, {h['crashes']} crashes",
        pause * 5,
    )


def run_forecast(data: Path, week: str, forecaster, pause: float = 0.3) -> None:
    """Next week's leads for the hotel, without and with its plan, then the plan test from the last model run."""
    from . import forecast

    plan = data / "plans" / "hotel.yaml"
    say("NEXT WEEK'S LEADS   made-up hotel, synthetic CRM", pause)
    say(f"model: {forecaster.name}; the media plan goes in as text statements, never through an LLM", pause * 3)
    say()
    base = forecast.build(data / "hotel", week, forecaster, None, "hotel")
    fc = forecast.build(data / "hotel", week, forecaster, plan, "hotel")
    say("plan items:", pause)
    for it in fc["plan_items"]:
        say(f"  {it['source']:<7} {it['what']} ({it['start']} to {it['end']}, {it['size'] or 'no size'})", pause)
        say(f"          -> {it['status']}", pause * 3)
    say()
    say(f"{'source':<13} {'last week':>9} {'no plan':>8} {'with plan':>10}", pause)
    for src, s in fc["sources"].items():
        say(f"{src:<13} {s['last_week_actual']:>9} {base['sources'][src]['week_median']:>8.0f} {s['week_median']:>10.0f}", pause)
    say(
        f"{'all':<13} {fc['totals']['last_week_actual']:>9} {base['totals']['leads']:>8.0f} {fc['totals']['leads']:>10.0f}",
        pause * 5,
    )
    say()
    pt = json.loads((C.RESULTS / "marketing_forecast.json").read_text())["plan_test"]
    say(f"PLAN TEST   3 businesses, week of {pt['forecast_week']}, scored on the event days", pause * 2)
    for ev, e in pt["events"].items():
        c = e["conditions"]
        say(f"{e['source']} {ev} ({e['size']}), truth {c['no_plan']['truth_total']:.0f} leads", pause)
        for cond in ("no_plan", "sized", "unsized"):
            x = c[cond]
            say(
                f"  {cond:<8} forecast {x['median_total']:>3.0f}   error/day {x['mae_per_day']:>4}   "
                f"band held {x['band_coverage']:.0%}",
                pause * 2,
            )
        say(pause=pause * 3)
    p, q = (pt["events"][e]["conditions"] for e in ("pause", "promo"))
    say(
        f"sized pause: error/day {p['no_plan']['mae_per_day']} -> {p['sized']['mae_per_day']}.  "
        f"sized promo: {q['no_plan']['mae_per_day']} -> {q['sized']['mae_per_day']}, the model over-moves.",
        pause * 5,
    )
