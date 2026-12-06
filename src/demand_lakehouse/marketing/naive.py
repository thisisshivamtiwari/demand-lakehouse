"""The report most teams start with: read what is there, coerce what does not parse, sum it. No status, no unknown.

Kept as the baseline for the fault suite. It is deliberately ordinary, not strawman-bad: it skips a missing file,
renames the columns it knows, and uses errors="coerce" so a bad cell becomes NaN and the sum still comes out.
"""

from pathlib import Path

import pandas as pd

from . import sources as S
from .report import week_bounds


def _read(schema: S.Schema, path: Path) -> pd.DataFrame | None:
    if not path.exists():
        return None
    df = pd.read_csv(path, dtype=str, keep_default_na=False)
    df = df.rename(columns={k: v for k, v in schema.columns.items() if k in df.columns})
    if "date" not in df.columns:
        return None
    df["date"] = (
        pd.to_datetime(df["date"], format=schema.date_format, errors="coerce")
        if schema.date_format
        else pd.to_datetime(df["date"], errors="coerce")
    )
    df["date"] = df["date"].dt.normalize()
    for col in (*schema.numeric, "value"):
        if col in df.columns:
            df[col] = pd.to_numeric(df[col], errors="coerce")
    return df


def build(folder: Path, week_start) -> dict:
    start, end = week_bounds(week_start)
    ads = [d for d in (_read(S.SEARCH, folder / "search_ads.csv"), _read(S.SOCIAL, folder / "social_ads.csv")) if d is not None]
    ads_df = pd.concat(ads) if ads else pd.DataFrame(columns=["date", "spend", "clicks"])
    ads_df = ads_df[(ads_df["date"] >= start) & (ads_df["date"] <= end)]
    crm = _read(S.CRM, folder / "crm_leads.csv")
    totals = {"spend": round(float(ads_df["spend"].sum()), 2), "clicks": int(ads_df["clicks"].sum())}
    if crm is not None:
        wk = crm[(crm["date"] >= start) & (crm["date"] <= end)]
        paid = wk[wk["source"].isin(["search", "social"])]
        totals["leads"] = int(len(paid))
        totals["revenue"] = round(float(paid.loc[paid["status"] == "won", "value"].sum()), 2) if "value" in paid.columns else 0.0
    else:
        totals["leads"], totals["revenue"] = 0, 0.0
    totals["cpl"] = round(totals["spend"] / totals["leads"], 2) if totals["leads"] else 0.0
    totals["roas"] = round(totals["revenue"] / totals["spend"], 2) if totals["spend"] else 0.0
    return {"totals": totals}
