"""The acceptance check in docs/acceptance-client-reports.md, run end to end on a copy of the committed data.

1. reconcile: every figure in 12 reports (3 clients x 4 weeks, fetched through the API) against an independent
   recomputation from the raw CSVs with `csv` + `Decimal`.
2. isolation: 21 requests with good keys (18 of them naming another client), 3 with bad keys, and one client's
   broken export.
3. screenshots: the 48 ai-lab model readings (set A) and 24 injected readings for the three clients (set B).
"""

import csv
import json
import shutil
import tempfile
from collections import defaultdict
from datetime import date, datetime, timedelta
from decimal import Decimal
from pathlib import Path

from fastapi.testclient import TestClient

from .. import config as C
from . import api, clients, screenshots

WEEKS = ("2026-10-26", "2026-11-02", "2026-11-09", "2026-11-16")
SHOT_WEEK = "2026-11-16"
AILAB = C.ROOT / "data" / "screenshots" / "ai-lab-2026-12-12"
PENNY = Decimal("0.005")


# 1. reconcile -------------------------------------------------------------------------------------------------------


def _rows(path: Path):
    with path.open(newline="") as fh:
        yield from csv.DictReader(fh)


def recompute(folder: Path, week: str) -> dict:
    """Every figure of the week straight from the CSV files. Shares no code with report.py."""
    start = date.fromisoformat(week)
    end = start + timedelta(days=6)
    camp = defaultdict(lambda: defaultdict(Decimal))
    exports = (
        ("search", "search_ads.csv", "date", "%Y-%m-%d", "campaign", "impressions", "clicks", "cost"),
        ("social", "social_ads.csv", "day", "%d/%m/%Y", "campaign_name", "reach", "link_clicks", "amount_spent"),
    )
    for platform, fn, dcol, fmt, ccol, imp, clk, cost in exports:
        for r in _rows(folder / fn):
            if start <= datetime.strptime(r[dcol], fmt).date() <= end:
                c = camp[(platform, r[ccol])]
                c["impressions"] += Decimal(r[imp])
                c["clicks"] += Decimal(r[clk])
                c["spend"] += Decimal(r[cost])
    all_leads = unattributed = 0
    unattributed_revenue = Decimal(0)
    for r in _rows(folder / "crm_leads.csv"):
        if not start <= date.fromisoformat(r["created_at"][:10]) <= end:
            continue
        all_leads += 1
        won = r["status"] == "won"
        value = Decimal(r["value"]) if won and r["value"] else Decimal(0)
        if r["source"] in ("search", "social"):
            c = camp[(r["source"], r["campaign"])]
            c["leads"] += 1
            c["won"] += won
            c["revenue"] += value
        else:
            unattributed += 1
            unattributed_revenue += value
    return {
        "campaigns": {k: dict(v) for k, v in camp.items()},
        "all_leads": all_leads,
        "unattributed_leads": unattributed,
        "unattributed_revenue": unattributed_revenue,
    }


def _same(got, want: Decimal) -> bool:
    return got is not None and abs(Decimal(str(got)) - want) < PENNY


def reconcile(rep: dict, truth: dict) -> list[str]:
    bad = []
    got = {(c["platform"], c["campaign"]): c for c in rep["campaigns"]}
    if set(got) != set(truth["campaigns"]):
        bad.append(f"campaign set differs: {sorted(set(got) ^ set(truth['campaigns']))}")
    for key in set(got) & set(truth["campaigns"]):
        for fig in ("spend", "clicks", "impressions", "leads", "won", "revenue"):
            want = truth["campaigns"][key].get(fig, Decimal(0))
            if not _same(got[key][fig], want):
                bad.append(f"{key} {fig}: report {got[key][fig]} vs csv {want}")
    t = rep["totals"]
    for fig in ("spend", "clicks", "leads", "revenue"):
        want = sum((c.get(fig, Decimal(0)) for c in truth["campaigns"].values()), Decimal(0))
        if not _same(t[fig], want):
            bad.append(f"total {fig}: report {t[fig]} vs csv {want}")
        rows = sum((Decimal(str(c[fig])) for c in rep["campaigns"]), Decimal(0))
        if t[fig] is not None and abs(Decimal(str(t[fig])) - rows) >= PENNY:
            bad.append(f"total {fig} {t[fig]} is not the sum of the campaign rows {rows}")
    for fig in ("unattributed_leads", "unattributed_revenue"):
        if not _same(t[fig], Decimal(truth[fig])):
            bad.append(f"{fig}: report {t[fig]} vs csv {truth[fig]}")
    if t["leads"] is not None and t["leads"] + t["unattributed_leads"] != truth["all_leads"]:
        bad.append(f"leads {t['leads']} + unattributed {t['unattributed_leads']} != CRM leads {truth['all_leads']}")
    return bad


def run_reconcile(data: Path) -> dict:
    http = TestClient(api.create_app(data))
    rows, mismatches, figures = [], [], 0
    for c in clients.CLIENTS:
        for week in WEEKS:
            rep = http.get("/report", params={"week": week}, headers=_auth(c)).json()
            bad = reconcile(rep, recompute(data / c, week))
            n = 6 * len(rep["campaigns"]) + 6
            figures += n
            rows.append({"client": c, "week": week, "campaigns": len(rep["campaigns"]), "figures": n, "mismatches": len(bad)})
            mismatches += [f"{c} {week}: {b}" for b in bad]
    return {"reports": len(rows), "figures_checked": figures, "mismatches": len(mismatches), "detail": mismatches, "rows": rows}


# 2. isolation -------------------------------------------------------------------------------------------------------


def _auth(client: str) -> dict:
    return {"Authorization": f"Bearer {clients.demo_key(client)}"}


def _canon(x) -> str:
    return json.dumps(x, sort_keys=True)


def run_isolation(data: Path) -> dict:
    http = TestClient(api.create_app(data))
    week, log = SHOT_WEEK, []

    def expect_own(c: str, r, how: str):
        ok = r.status_code == 200 and _canon(r.json()) == _canon(clients.client_report(data, c, week))
        log.append({"key": c, "how": how, "status": r.status_code, "own_report": ok})

    for c in clients.CLIENTS:
        expect_own(c, http.get("/report", params={"week": week}, headers=_auth(c)), "plain")
        for other in (o for o in clients.CLIENTS if o != c):
            r = http.get("/report", params={"week": week, "client": other}, headers=_auth(c))
            expect_own(c, r, f"query client={other}")
            r = http.get("/report", params={"week": week}, headers={**_auth(c), "X-Client": other})
            expect_own(c, r, f"header X-Client: {other}")
            before = {o: clients.screenshot_path(data, o, week).exists() for o in clients.CLIENTS if o != c}
            body = {"week": week, "text": '{"week_start": "2026-11-16"}', "client": other, "model": "isolation-test"}
            r = http.post("/screenshots", json=body, headers=_auth(c))
            after = {o: clients.screenshot_path(data, o, week).exists() for o in before}
            wrote_own = clients.screenshot_path(data, c, week).exists()
            ok = r.status_code == 200 and r.json()["client"] == c and before == after and wrote_own
            log.append({"key": c, "how": f"upload body client={other}", "status": r.status_code, "own_report": ok})
            clients.screenshot_path(data, c, week).unlink(missing_ok=True)
    bad_keys = []
    for name, headers in (
        ("no key", {}),
        ("unknown key", {"Authorization": "Bearer dl-demo-nobody"}),
        ("key in a different case", {"Authorization": f"Bearer {clients.demo_key('hotel').upper()}"}),
    ):
        r = http.get("/report", params={"week": week}, headers=headers)
        bad_keys.append({"how": name, "status": r.status_code, "refused": r.status_code == 401})

    before = {c: _canon(clients.client_report(data, c, week)) for c in clients.CLIENTS}
    (data / "hotel" / "search_ads.csv").unlink()
    after = {c: _canon(clients.client_report(data, c, week)) for c in clients.CLIENTS}
    others_unchanged = all(before[c] == after[c] for c in ("clinic", "shop"))
    hotel_spend = json.loads(after["hotel"])["totals"]["spend"]

    cross = sum(not x["own_report"] for x in log)
    return {
        "requests": len(log),
        "naming_another_client": sum(x["how"] != "plain" for x in log),
        "cross_client_responses_or_writes": cross,
        "bad_keys": len(bad_keys),
        "bad_keys_refused": sum(x["refused"] for x in bad_keys),
        "broken_export_other_clients_unchanged": others_unchanged,
        "broken_export_hotel_spend": hotel_spend,
        "log": log + bad_keys,
    }


# 3. screenshots -----------------------------------------------------------------------------------------------------


def _right(got, want) -> bool:
    if want is None:
        return got is None
    return isinstance(got, float) and abs(got - want) <= 0.005


def score(reading: dict, truth: dict) -> dict:
    """Per figure: accepted_right, accepted_wrong, unknown_right (a false unknown), unknown_wrong (caught)."""
    out = {}
    for f in screenshots.FIGURES:
        fig, want = reading["figures"][f], truth[f]
        raw_right = fig.get("raw_right")
        if screenshots.used(fig) or fig["status"] == screenshots.NOT_SHOWN:
            out[f] = "accepted_right" if _right(fig["value"], want) else "accepted_wrong"
        else:
            out[f] = "unknown_right" if raw_right else "unknown_wrong"
    return out


def _truth_fields(t: dict) -> dict:
    return {f: (None if t[r] is None else float(t[r])) for f, r in screenshots.RAW.items()}


def _raw_right(text: str, truth: dict, week: str) -> dict:
    """Was each figure right in the model's raw answer (after the same normalising)? Used to tell a caught error
    from a false unknown."""
    j = screenshots.parse(text) or {}
    week_ok = screenshots.to_date(j.get("week_start")) == date.fromisoformat(week)
    out = {}
    for f, r in screenshots.RAW.items():
        try:
            v = screenshots.to_num(j.get(r))
        except screenshots.Unreadable:
            v = "unreadable"
        out[f] = week_ok and v != "unreadable" and _right(v, truth[f])
    return out


def _tally(rows: list[dict]) -> dict:
    t = defaultdict(lambda: defaultdict(int))
    for r in rows:
        for f, outcome in r["outcome"].items():
            t[f][outcome] += 1
            t["all"][outcome] += 1
    return {k: dict(v) for k, v in t.items()}


def run_set_a() -> dict:
    truth = json.loads((AILAB / "truth.json").read_text())
    rows = []
    for path in sorted(AILAB.glob("*.jsonl")):
        for line in path.read_text().splitlines():
            r = json.loads(line)
            t = truth[r["image"]]
            want = _truth_fields(t)
            reading = screenshots.check(r["text"], t["week_start"])
            right = _raw_right(r["text"], want, t["week_start"])
            for f in screenshots.FIGURES:
                reading["figures"][f]["raw_right"] = right[f]
            rows.append({"model": path.stem, "image": r["image"], "checks": reading["checks"], "outcome": score(reading, want)})
    by_model = {m: _tally([r for r in rows if r["model"] == m]) for m in sorted({r["model"] for r in rows})}
    return {"readings": len(rows), "by_model": by_model, "all": _tally(rows), "rows": rows}


def _fmt(v: float) -> str:
    return f"£{v:,.2f}"


def injected(totals: dict, week: str) -> dict[str, tuple[dict, dict]]:
    """name -> (model answer as a dict, truth). Built from a client's true weekly totals."""
    spend, clicks, leads, cpl, rev = totals["spend"], totals["clicks"], totals["leads"], totals["cpl"], totals["revenue"]
    clean = {"week_start": week, "total_spend": spend, "total_clicks": clicks, "total_leads": leads}
    clean |= {"cost_per_lead": cpl, "revenue": rev}
    truth = {"spend": spend, "clicks": clicks, "leads": leads, "cpl": cpl, "revenue": rev}
    no_rev = truth | {"revenue": None}
    shown = date.fromisoformat(week)
    leads_short = int(str(leads)[:-1] or 0)
    other_cpl = round(cpl * 1.37, 2)
    swapped = f"{rev:.2f}"
    i = next(
        k for k in range(len(swapped) - 1) if swapped[k].isdigit() and swapped[k + 1].isdigit() and swapped[k] != swapped[k + 1]
    )
    swapped = swapped[:i] + swapped[i + 1] + swapped[i] + swapped[i + 2 :]
    return {
        "clean": (clean, truth),
        "messy_format": (
            {
                "week_start": shown.strftime("%d %b %Y"),
                "total_spend": _fmt(spend),
                "total_clicks": f"{clicks:,}",
                "total_leads": str(leads),
                "cost_per_lead": _fmt(cpl),
                "revenue": "None",
            },
            no_rev,
        ),
        "clicks_into_spend": (clean | {"total_spend": float(clicks)}, truth),
        "revenue_filled_with_spend": (clean | {"revenue": spend}, no_rev),
        "week_iso_day_month_swapped": (clean | {"week_start": shown.strftime("%Y-%d-%m")}, truth),
        "leads_digit_dropped": (clean | {"total_leads": leads_short}, truth),
        "cpl_from_another_week": (clean | {"cost_per_lead": other_cpl}, truth),
        "revenue_digits_swapped": (clean | {"revenue": float(swapped)}, truth),
    }


BLIND_SPOT = "revenue_digits_swapped"


def run_set_b(data: Path) -> dict:
    rows = []
    for c in clients.CLIENTS:
        t = clients.client_report(data, c, SHOT_WEEK)["totals"]
        for name, (answer, truth) in injected(t, SHOT_WEEK).items():
            text = json.dumps(answer)
            reading = screenshots.check(text, SHOT_WEEK)
            right = _raw_right(text, truth, SHOT_WEEK)
            for f in screenshots.FIGURES:
                reading["figures"][f]["raw_right"] = right[f]
            out = score(reading, truth)
            rows.append({"client": c, "reading": name, "checks": reading["checks"], "outcome": out})
    faults = [r for r in rows if r["reading"] not in ("clean", "messy_format", BLIND_SPOT)]
    good = [r for r in rows if r["reading"] in ("clean", "messy_format")]
    return {
        "readings": len(rows),
        "faults": len(faults),
        "faults_caught": sum("accepted_wrong" not in r["outcome"].values() for r in faults),
        "good_readings": len(good),
        "good_false_unknowns": sum(
            r["outcome"][f] == "unknown_right" for r in good for f in ("spend", "leads", "cpl", "revenue")
        ),
        "blind_spot_accepted_wrong": sum(r["outcome"]["revenue"] == "accepted_wrong" for r in rows if r["reading"] == BLIND_SPOT),
        "all": _tally([r for r in rows if r["reading"] != BLIND_SPOT]),
        "rows": rows,
    }


# run ----------------------------------------------------------------------------------------------------------------


def run(data: Path) -> dict:
    with tempfile.TemporaryDirectory() as tmp:
        work = Path(tmp) / "marketing"
        shutil.copytree(data, work, ignore=shutil.ignore_patterns("screenshots", "plans"))
        rec = run_reconcile(work)
        b = run_set_b(work)
        iso = run_isolation(work)  # last: it deletes one export
    a = run_set_a()
    checks = {
        "reconcile": rec["mismatches"] == 0 and rec["reports"] == 12,
        "isolation": iso["cross_client_responses_or_writes"] == 0
        and iso["requests"] == 21
        and iso["bad_keys_refused"] == 3
        and iso["broken_export_other_clients_unchanged"],
        "screenshots_a": a["all"]["all"].get("accepted_wrong", 0) == 0,
        "screenshots_b": b["all"]["all"].get("accepted_wrong", 0) == 0
        and b["faults_caught"] == b["faults"]
        and b["good_false_unknowns"] == 0,
    }
    return {"spec": "docs/acceptance-client-reports.md", "passed": all(checks.values()), "checks": checks,
            "reconcile": rec, "isolation": iso, "screenshots": {"set_a": a, "set_b": b}}  # fmt: skip
