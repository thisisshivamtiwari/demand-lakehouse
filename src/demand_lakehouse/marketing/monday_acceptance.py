"""Acceptance check for spend against plan and the Monday page (rules in docs/acceptance-monday.md, written first).

The independent path reads the plan YAML and the raw CSVs with csv, yaml and Decimal; it shares no code with
budget.py, monday.py or report.py.
"""

import csv
import re
import shutil
import tempfile
from datetime import date, datetime, timedelta
from decimal import ROUND_HALF_EVEN, Decimal
from pathlib import Path

import yaml

from . import budget, faults, monday

BIZ = ("hotel", "clinic", "shop")
WEEKS = ("2026-10-26", "2026-11-02", "2026-11-09", "2026-11-16")
INJECT_WEEK = "2026-11-16"
FACTORS = ("0.5", "0.9", "1.0", "1.08", "1.12", "1.8")
FILES = {
    "search": ("search_ads.csv", "date", "%Y-%m-%d", "cost"),
    "social": ("social_ads.csv", "day", "%d/%m/%Y", "amount_spent"),
}
CENT = Decimal("0.01")


# ---- independent path -------------------------------------------------------------------------------------------


def _week(ws: str) -> list[date]:
    d = date.fromisoformat(ws)
    return [d + timedelta(days=i) for i in range(7)]


def _frac(v, default: str) -> Decimal:
    s = default if v is None else str(v).strip()
    return Decimal(s[:-1]) / 100 if s.endswith("%") else Decimal(s)


def ind_plan(plan: dict, platform: str, ws: str) -> Decimal:
    total = Decimal(0)
    for day in _week(ws):
        v = Decimal(0)
        for p in plan["platforms"].get(platform) or []:
            lo = p["from"] if isinstance(p["from"], date) else date.fromisoformat(str(p["from"]))
            hi = p.get("to")
            hi = None if hi is None else hi if isinstance(hi, date) else date.fromisoformat(str(hi))
            if lo <= day and (hi is None or day <= hi):
                v = Decimal(str(p["per_day"]))
        total += v
    return total


def ind_spend(folder: Path, platform: str, ws: str) -> Decimal:
    name, dcol, fmt, cost = FILES[platform]
    days = set(_week(ws))
    with (folder / name).open() as f:
        return sum((Decimal(r[cost]) for r in csv.DictReader(f) if datetime.strptime(r[dcol], fmt).date() in days), Decimal(0))


def ind_status(spent: Decimal, plan: Decimal, over: Decimal, under: Decimal) -> str:
    if plan <= 0:
        return "no_plan" if spent > 0 else "on_plan"
    if spent > plan * (1 + over):
        return "over"
    if spent < plan * (1 - under):
        return "under"
    return "on_plan"


def ind_leads(folder: Path, platform: str, ws: str) -> dict[str, int]:
    days, out = set(_week(ws)), {}
    with (folder / "crm_leads.csv").open() as f:
        for r in csv.DictReader(f):
            if r["source"] == platform and date.fromisoformat(r["created_at"][:10]) in days:
                out[r["campaign"]] = out.get(r["campaign"], 0) + 1
    return out


def ind_campaign_spend(folder: Path, platform: str, ws: str) -> dict[str, Decimal]:
    name, dcol, fmt, cost = FILES[platform]
    ccol = "campaign" if platform == "search" else "campaign_name"
    days, out = set(_week(ws)), {}
    with (folder / name).open() as f:
        for r in csv.DictReader(f):
            if datetime.strptime(r[dcol], fmt).date() in days:
                out[r[ccol]] = out.get(r[ccol], Decimal(0)) + Decimal(r[cost])
    return out


def _q(x: Decimal) -> float:
    return float(x.quantize(CENT, ROUND_HALF_EVEN))


# ---- checks -----------------------------------------------------------------------------------------------------


def check_reconcile(data: Path) -> dict:
    rows, bad = [], []
    for biz in BIZ:
        plan_raw = yaml.safe_load((data / "budgets" / f"{biz}.yaml").read_text())
        plan = budget.load(data / "budgets" / f"{biz}.yaml")
        over, under = _frac(plan_raw.get("over_tolerance"), "10%"), _frac(plan_raw.get("under_tolerance"), "25%")
        for ws in WEEKS:
            got = {r["platform"]: r for r in budget.check(data / biz, ws, plan)["platforms"]}
            for platform in FILES:
                p, s = ind_plan(plan_raw, platform, ws), ind_spend(data / biz, platform, ws)
                want = {"planned": _q(p), "spent": _q(s), "diff": _q(s - p), "status": ind_status(s, p, over, under)}
                g = got.get(platform, {})
                mism = [k for k in want if g.get(k) != want[k]]
                rows.append({"business": biz, "week": ws, "platform": platform, **want, "mismatch": mism})
                if mism:
                    bad.append(f"{biz} {ws} {platform}: {mism}")
    return {"rows": rows, "n": len(rows), "mismatches": bad, "passed": not bad and len(rows) == 24}


def _scale(folder: Path, platform: str, ws: str, target: Decimal) -> None:
    name, dcol, fmt, cost = FILES[platform]
    days = set(_week(ws))
    path = folder / name
    with path.open() as f:
        rd = csv.DictReader(f)
        fields, rows = rd.fieldnames, list(rd)
    wk = [r for r in rows if datetime.strptime(r[dcol], fmt).date() in days]
    now = sum((Decimal(r[cost]) for r in wk), Decimal(0))
    for r in wk:
        r[cost] = str((Decimal(r[cost]) * target / now).quantize(CENT, ROUND_HALF_EVEN))
    with path.open("w", newline="") as f:
        w = csv.DictWriter(f, fieldnames=fields)
        w.writeheader()
        w.writerows(rows)


def check_inject(data: Path) -> dict:
    cases, bad = [], []
    for biz in BIZ:
        plan_raw = yaml.safe_load((data / "budgets" / f"{biz}.yaml").read_text())
        plan = budget.load(data / "budgets" / f"{biz}.yaml")
        over, under = _frac(plan_raw.get("over_tolerance"), "10%"), _frac(plan_raw.get("under_tolerance"), "25%")
        clean = {r["platform"]: r["status"] for r in budget.check(data / biz, INJECT_WEEK, plan)["platforms"]}
        for platform in FILES:
            other = next(p for p in FILES if p != platform)
            p = ind_plan(plan_raw, platform, INJECT_WEEK)
            for k in FACTORS:
                with tempfile.TemporaryDirectory() as tmp:
                    folder = Path(tmp) / biz
                    shutil.copytree(data / biz, folder)
                    _scale(folder, platform, INJECT_WEEK, p * Decimal(k))
                    s = ind_spend(folder, platform, INJECT_WEEK)
                    want = ind_status(s, p, over, under)
                    got = {r["platform"]: r["status"] for r in budget.check(folder, INJECT_WEEK, plan)["platforms"]}
                    page = monday.to_markdown(monday.build(folder, INJECT_WEEK, data / "budgets" / f"{biz}.yaml", biz))
                ok = got[platform] == want and got[other] == clean[other]
                flagged = want != "over" or f"**{platform} spent" in page
                cases.append({"business": biz, "platform": platform, "k": k, "spent": _q(s), "planned": _q(p),
                              "want": want, "got": got[platform], "other_unchanged": got[other] == clean[other],
                              "page_flags_over": flagged})  # fmt: skip
                if not (ok and flagged):
                    bad.append(f"{biz} {platform} x{k}: want {want}, got {got}")
    return {"cases": cases, "n": len(cases), "wrong": bad, "passed": not bad and len(cases) == 36}


def check_unknown(data: Path) -> dict:
    cases, bad, crashes = [], [], []
    end = faults.report.week_bounds(INJECT_WEEK)[1]
    for biz in BIZ:
        for fault in faults.FAULTS[1:]:
            with tempfile.TemporaryDirectory() as tmp:
                folder = Path(tmp) / biz
                shutil.copytree(data / biz, folder)
                faults.apply(fault, folder, end)
                try:
                    page = monday.build(folder, INJECT_WEEK, data / "budgets" / f"{biz}.yaml", biz)
                    md = monday.to_markdown(page)
                except Exception as e:  # noqa: BLE001 - a crash is a result here
                    crashes.append(f"{biz} {fault}: {type(e).__name__}: {e}")
                    continue
            srcs = page["report"]["sources"]
            unknown = [p for p, n in budget.PLATFORMS.items() if srcs[n]["status"] != "verified"]
            rows = {r["platform"]: r for r in page["budget"]["platforms"]}
            errs = []
            for p in unknown:
                r = rows.get(p)
                if r is None or r["status"] != budget.UNKNOWN or r["spent"] is not None:
                    errs.append(f"{p} not unknown")
                line = next((x for x in md.splitlines() if x.startswith(f"| {p} |")), "")
                if line.split("|")[3].strip() != "unknown":
                    errs.append(f"{p} page row not unknown")
            if unknown:
                if page["budget"]["total"]["spent"] is not None or page["budget"]["total"]["status"] != budget.UNKNOWN:
                    errs.append("total not unknown")
                if "Move up to" in md:
                    errs.append("budget move suggested on unknown spend")
            cases.append({"business": biz, "fault": fault, "unknown_platforms": unknown, "errors": errs})
            bad += [f"{biz} {fault}: {e}" for e in errs]
    n_unknown = sum(bool(c["unknown_platforms"]) for c in cases)
    return {"cases": cases, "n": len(cases), "with_unknown_spend": n_unknown, "errors": bad, "crashes": crashes,
            "passed": not bad and not crashes and len(cases) == len(BIZ) * (len(faults.FAULTS) - 1)}  # fmt: skip


def _pages(data: Path):
    for biz in BIZ:
        for ws in WEEKS:
            page = monday.build(data / biz, ws, data / "budgets" / f"{biz}.yaml", biz)
            yield biz, ws, page, monday.to_markdown(page)


def check_move(data: Path) -> dict:
    rows, bad = [], []
    for biz, ws, _page, md in _pages(data):
        rule = yaml.safe_load((data / "budgets" / f"{biz}.yaml").read_text())["move_rule"]
        platform, min_leads = rule["platform"], int(rule["min_leads"])
        leads, spend = ind_leads(data / biz, platform, ws), ind_campaign_spend(data / biz, platform, ws)
        camps = sorted(spend)
        holds = len(camps) >= 2 and all(leads.get(c, 0) >= min_leads for c in camps)
        m = re.search(r"Move up to (\d+)% of next week's \w+ budget from (\S+) to (\S+) ", md)
        row = {"business": biz, "week": ws, "leads": {c: leads.get(c, 0) for c in camps}, "condition": holds,
               "suggested": bool(m)}  # fmt: skip
        if holds:
            cpl = {c: spend[c] / leads[c] for c in camps}
            row["want_from"], row["want_to"] = max(cpl, key=cpl.get), min(cpl, key=cpl.get)
        if m:
            row.update(shift=int(m[1]), got_from=m[2], got_to=m[3])
        errs = []
        if holds != bool(m):
            errs.append("suggested" if m else "missed")
        if m and holds and (m[2] != row["want_from"] or m[3] != row["want_to"]):
            errs.append("wrong direction")
        if m and int(m[1]) > round(100 * float(_frac(rule.get("max_shift"), "20%"))):
            errs.append("shift above the maximum")
        row["errors"] = errs
        rows.append(row)
        bad += [f"{biz} {ws}: {e}" for e in errs]
    return {"rows": rows, "n": len(rows), "moves": sum(r["suggested"] for r in rows), "errors": bad,
            "passed": not bad and len(rows) == 12}  # fmt: skip


NUM = re.compile(r"\d[\d,]*(?:\.\d+)?")
DATE = re.compile(r"\d{4}-\d{2}-\d{2}")


def _values(page: dict) -> list[float]:
    vals = []

    def add(x):
        if isinstance(x, int | float) and not isinstance(x, bool):
            vals.append(abs(float(x)))

    rep, chk = page["report"], page["budget"]
    for v in rep["totals"].values():
        add(v)
    for c in rep["campaigns"]:
        for v in c.values():
            add(v)
    for r in chk["platforms"] + [chk["total"]]:
        for v in r.values():
            add(v)
    add(100 * chk["over_tolerance"])
    add(100 * chk["under_tolerance"])
    for d in page["week_on_week"].values():
        for v in d.values():
            add(v)
    mv = page["move"]
    for k in ("from_cpl", "to_cpl", "min_leads"):
        add(mv.get(k))
    add(100 * mv.get("max_shift", 0))
    for v in (mv.get("leads") or {}).values():
        add(v)
    return vals


def check_numbers(data: Path) -> dict:
    rows, bad = [], []
    for biz, ws, page, md in _pages(data):
        text = md
        quoted = list(page["report"]["unknown_because"].values()) + [r["reason"] for r in page["budget"]["platforms"]]
        quoted += page["changes"] + [f"per {page['budget']['currency']}1", f"Per {page['budget']['currency']}1"]
        for q in sorted(filter(None, quoted), key=len, reverse=True):
            text = text.replace(q, " ")
        text = DATE.sub(" ", text)
        vals = _values(page) + [10.0, 20.0]
        nums = [float(n.replace(",", "")) for n in NUM.findall(text)]
        untraced = [n for n in nums if not any(abs(n - v) <= 0.005 for v in vals)]
        rows.append({"business": biz, "week": ws, "numbers": len(nums), "untraced": untraced})
        bad += [f"{biz} {ws}: {n}" for n in untraced]
    return {"rows": rows, "pages": len(rows), "numbers": sum(r["numbers"] for r in rows), "untraced": bad,
            "passed": not bad and len(rows) == 12}  # fmt: skip


def run(data: Path) -> dict:
    res = {
        "reconcile": check_reconcile(data),
        "inject": check_inject(data),
        "unknown": check_unknown(data),
        "move": check_move(data),
        "numbers": check_numbers(data),
    }
    res["checks"] = {k: v["passed"] for k, v in res.items()}
    res["passed"] = all(res["checks"].values())
    return res


def summary(res: dict) -> dict:
    statuses = {}
    for r in res["reconcile"]["rows"]:
        statuses[r["status"]] = statuses.get(r["status"], 0) + 1
    return {
        "passed": res["passed"],
        "checks": res["checks"],
        "reconcile": {"rows": res["reconcile"]["n"], "mismatches": len(res["reconcile"]["mismatches"]), "statuses": statuses},
        "inject": {"cases": res["inject"]["n"], "wrong": len(res["inject"]["wrong"])},
        "unknown": {k: res["unknown"][k] for k in ("n", "with_unknown_spend")}
        | {"errors": len(res["unknown"]["errors"]), "crashes": len(res["unknown"]["crashes"])},  # fmt: skip
        "move": {"pages": res["move"]["n"], "moves": res["move"]["moves"], "errors": len(res["move"]["errors"])},
        "numbers": {
            "pages": res["numbers"]["pages"],
            "numbers": res["numbers"]["numbers"],
            "untraced": len(res["numbers"]["untraced"]),
        },
    }
