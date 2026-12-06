"""Fault suite: break one export at a time and see what each report shows.

For each business and fault, the truth is the honest report on the clean files. A figure is "wrong" when a report
prints a number that differs from the truth by more than 0.5% (or prints one where the truth is unknown-able). The
honest report may answer unknown; the naive one cannot.
"""

import shutil
import tempfile
from pathlib import Path

import pandas as pd

from . import naive, report

FIGURES = ("spend", "clicks", "leads", "revenue", "cpl", "roas")


def _truncate(path: Path, date_col: str, fmt: str | None, before: pd.Timestamp) -> None:
    df = pd.read_csv(path, dtype=str, keep_default_na=False)
    d = pd.to_datetime(df[date_col], format=fmt) if fmt else pd.to_datetime(df[date_col])
    df[d < before].to_csv(path, index=False)


def apply(name: str, folder: Path, week_end: pd.Timestamp) -> None:
    """Mutate the copied export folder in place."""
    search, social, crm = folder / "search_ads.csv", folder / "social_ads.csv", folder / "crm_leads.csv"
    if name == "clean":
        return
    if name == "stale_social":  # the social export was last refreshed three days before the week end
        _truncate(social, "day", "%d/%m/%Y", week_end - pd.Timedelta(days=2))
    elif name == "renamed_crm_column":  # the CRM renamed value -> deal_value
        df = pd.read_csv(crm, dtype=str, keep_default_na=False)
        df.rename(columns={"value": "deal_value"}).to_csv(crm, index=False)
    elif name == "missing_search":
        search.unlink()
    elif name == "double_social_export":  # the week's rows appended twice
        df = pd.read_csv(social, dtype=str, keep_default_na=False)
        d = pd.to_datetime(df["day"], format="%d/%m/%Y")
        wk = df[(d > week_end - pd.Timedelta(days=7)) & (d <= week_end)]
        pd.concat([df, wk]).to_csv(social, index=False)
    elif name == "refund_row_search":  # a credit note exported as a negative cost line
        df = pd.read_csv(search, dtype=str, keep_default_na=False)
        d = pd.to_datetime(df["date"])
        i = df.index[d == week_end][0]
        df.loc[i, "cost"] = "-120.00"
        df.to_csv(search, index=False)
    elif name == "empty_crm":  # header only
        pd.read_csv(crm, dtype=str, nrows=0).to_csv(crm, index=False)
    elif name == "iso_dates_social":  # the platform switched its date format
        df = pd.read_csv(social, dtype=str, keep_default_na=False)
        df["day"] = pd.to_datetime(df["day"], format="%d/%m/%Y").dt.strftime("%Y-%m-%d")
        df.to_csv(social, index=False)
    elif name == "text_in_cost":  # a currency-formatted cell
        df = pd.read_csv(search, dtype=str, keep_default_na=False)
        d = pd.to_datetime(df["date"])
        i = df.index[d == week_end][0]
        df.loc[i, "cost"] = "£" + df.loc[i, "cost"]
        df.to_csv(search, index=False)
    else:
        raise ValueError(name)


FAULTS = [
    "clean",
    "stale_social",
    "renamed_crm_column",
    "missing_search",
    "double_social_export",
    "refund_row_search",
    "empty_crm",
    "iso_dates_social",
    "text_in_cost",
]


def _close(a, b) -> bool:
    if a is None or b is None:
        return a is b
    return abs(a - b) <= 0.005 * max(abs(b), 1e-9) + 1e-9


def _score(shown: dict, truth: dict) -> dict:
    wrong, unknown, right = [], [], []
    for k in FIGURES:
        v = shown.get(k)
        if v is None:
            unknown.append(k)
        elif _close(v, truth[k]):
            right.append(k)
        else:
            wrong.append(k)
    return {"wrong": wrong, "unknown": unknown, "right": right}


def run(data_root: Path, businesses: list[str], week_start: str) -> dict:
    _, end = report.week_bounds(week_start)
    rows = []
    for biz in businesses:
        truth = report.build(data_root / biz, week_start, biz)["totals"]
        assert all(truth[k] is not None for k in FIGURES), f"{biz}: clean data must give a full report"
        for fault in FAULTS:
            with tempfile.TemporaryDirectory() as tmp:
                folder = Path(tmp) / biz
                shutil.copytree(data_root / biz, folder)
                apply(fault, folder, end)
                out = {"business": biz, "fault": fault}
                builders = {
                    "honest": lambda f=folder, b=biz: report.build(f, week_start, b),
                    "naive": lambda f=folder: naive.build(f, week_start),
                }
                for label, fn in builders.items():
                    try:
                        rep = fn()
                        s = _score(rep["totals"], truth)
                        s["crashed"] = False
                        if label == "honest":
                            s["statuses"] = {n: v["status"] for n, v in rep["sources"].items()}
                    except Exception as e:  # noqa: BLE001 - a crash is a result here
                        s = {
                            "wrong": [],
                            "unknown": [],
                            "right": [],
                            "crashed": True,
                            "error": f"{type(e).__name__}: {str(e)[:100]}",
                        }
                    out[label] = s
                rows.append(out)
    summary = {}
    for label in ("honest", "naive"):
        summary[label] = {
            "scenarios": len(rows),
            "figures": len(rows) * len(FIGURES),
            "wrong_figures": sum(len(r[label]["wrong"]) for r in rows),
            "unknown_figures": sum(len(r[label]["unknown"]) for r in rows),
            "right_figures": sum(len(r[label]["right"]) for r in rows),
            "crashes": sum(r[label]["crashed"] for r in rows),
            "scenarios_with_a_wrong_figure": sum(bool(r[label]["wrong"]) for r in rows),
        }
    return {"week_start": week_start, "faults": FAULTS, "figures": list(FIGURES), "rows": rows, "summary": summary}
