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
