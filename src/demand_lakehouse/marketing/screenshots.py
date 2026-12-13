"""A forwarded dashboard screenshot, read by a small vision-language model, turned into figures that are either checked
or unknown. The model's text is normalised first (currency signs, commas, the string "None", common date formats);
then three fixed checks decide what may be used:

- C1 week: the week start on the screenshot must be the week the report is for, or nothing from it is used.
- C2 cost per lead: round(spend / leads, 2) must equal the cost per lead read, or spend, leads and CPL are unknown.
- C3 revenue: empty means "not on the screenshot" (null); a revenue equal to another figure on the reading is unknown.
- A reading that fails C2 or C3 is not used at all. The first acceptance run (13 Dec) showed why: the model shifted
  every figure one place (clicks into spend, spend into revenue); C2 caught the spend, but the revenue it passed on was
  the real spend and matched nothing it read.

Clicks have no check, so they are never used. Revenue that passes C3 is a single read with no cross-check.
"""

import json
import re
from datetime import date, datetime

FIGURES = ("spend", "clicks", "leads", "cpl", "revenue")
RAW = {"spend": "total_spend", "clicks": "total_clicks", "leads": "total_leads", "cpl": "cost_per_lead", "revenue": "revenue"}
EMPTY = {"", "none", "null", "n/a", "na", "not shown", "-"}
DATE_FORMATS = ("%Y-%m-%d", "%d %b %Y", "%d %B %Y", "%d-%b-%Y", "%d/%m/%Y")
CHECKED, SINGLE_READ, NOT_SHOWN, UNKNOWN = "checked", "single_read", "not_shown", "unknown"


class Unreadable(ValueError):
    pass


def parse(text: str) -> dict | None:
    m = re.search(r"\{.*\}", text or "", re.S)
    try:
        out = json.loads(m.group(0)) if m else None
    except json.JSONDecodeError:
        return None
    return out if isinstance(out, dict) else None


def to_num(v) -> float | None:
    """None for an empty answer; Unreadable for something that is there but is not a number."""
    if v is None or (isinstance(v, str) and v.strip().lower() in EMPTY):
        return None
    if isinstance(v, bool):
        raise Unreadable(f"{v!r} is not a number")
    if isinstance(v, int | float):
        return float(v)
    s = re.sub(r"[£$€,\s]", "", str(v))
    try:
        return float(s)
    except ValueError:
        raise Unreadable(f"{v!r} is not a number") from None


def to_date(v) -> date | None:
    if not isinstance(v, str):
        return None
    for fmt in DATE_FORMATS:
        try:
            return datetime.strptime(v.strip(), fmt).date()
        except ValueError:
            pass
    return None


def _unknown(reason: str) -> dict:
    return {"value": None, "status": UNKNOWN, "reason": reason}


def check(text: str, week_start: str) -> dict:
    """Figures from one model reading for the report week starting `week_start` (YYYY-MM-DD)."""
    want = date.fromisoformat(week_start)
    j = parse(text)
    if j is None:
        return {"week_start": None, "checks": {}, "figures": {f: _unknown("the model's answer is not JSON") for f in FIGURES}}
    vals, bad = {}, {}
    for f in FIGURES:
        try:
            vals[f] = to_num(j.get(RAW[f]))
        except Unreadable as e:
            vals[f], bad[f] = None, str(e)
    read_week = to_date(j.get("week_start"))
    checks = {"week": read_week == want}
    if not checks["week"]:
        why = f"week on the screenshot read as {j.get('week_start')!r}, the report is for {week_start}"
        return {"week_start": j.get("week_start"), "checks": checks, "figures": {f: _unknown(why) for f in FIGURES}}

    figures = {"clicks": _unknown(bad.get("clicks", "no check covers clicks on a screenshot"))}
    spend, leads, cpl = vals["spend"], vals["leads"], vals["cpl"]
    if any(f in bad for f in ("spend", "leads", "cpl")) or None in (spend, leads, cpl) or not leads:
        checks["cpl"] = False if any(f in bad for f in ("spend", "leads", "cpl")) else None  # unreadable = failed
        why = "; ".join(bad[f] for f in ("spend", "leads", "cpl") if f in bad) or "spend, leads and CPL all needed to check"
        figures.update({f: _unknown(why) for f in ("spend", "leads", "cpl")})
    else:
        checks["cpl"] = abs(round(spend / leads, 2) - cpl) <= 0.01 + 1e-9
        if checks["cpl"]:
            figures.update({f: {"value": vals[f], "status": CHECKED, "reason": ""} for f in ("spend", "leads", "cpl")})
        else:
            why = f"spend / leads = {spend / leads:.2f} but the CPL read is {cpl:.2f}"
            figures.update({f: _unknown(why) for f in ("spend", "leads", "cpl")})

    rev = vals["revenue"]
    if "revenue" in bad:
        checks["revenue"] = False
        figures["revenue"] = _unknown(bad["revenue"])
    elif rev is None:
        checks["revenue"] = True
        figures["revenue"] = {"value": None, "status": NOT_SHOWN, "reason": "not on the screenshot"}
    else:
        same = [f for f in ("spend", "clicks", "leads", "cpl") if vals[f] is not None and abs(vals[f] - rev) < 0.005]
        checks["revenue"] = not same
        figures["revenue"] = (
            _unknown(f"revenue equals the {same[0]} figure on the same reading")
            if same
            else {"value": rev, "status": SINGLE_READ, "reason": "single read, no cross-check"}
        )
    failed = [name for name in ("cpl", "revenue") if checks[name] is False]
    if failed:
        why = "; ".join(figures[f]["reason"] for f in ("cpl", "revenue") if figures[f]["status"] == UNKNOWN)
        figures = {f: _unknown(f"reading not used, check {'/'.join(failed)} failed: {why}") for f in FIGURES}
    return {"week_start": str(read_week), "checks": checks, "figures": figures}


def used(fig: dict) -> bool:
    return fig["status"] in (CHECKED, SINGLE_READ)
