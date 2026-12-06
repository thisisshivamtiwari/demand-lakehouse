"""Load one export with a declared schema and return it with a status, never a partial number.

Statuses:
- verified: the file was read, every required column is there, rows passed the expectations, and the export covers
  the reporting week.
- stale: the file is fine but its last date is before the end of the reporting week (the platform export was not
  refreshed). Its numbers are not used for that week.
- failed: the file exists but cannot be used (a required column missing or renamed, unparseable values, a
  negative spend). The reason names the column.
- missing: no file.
"""

from dataclasses import dataclass, field
from pathlib import Path

import pandas as pd

VERIFIED, STALE, FAILED, MISSING = "verified", "stale", "failed", "missing"


@dataclass(frozen=True)
class Schema:
    name: str
    date_col: str
    date_format: str | None  # None = ISO; otherwise a strptime format
    columns: dict[str, str]  # raw column -> canonical name
    numeric: tuple[str, ...]  # canonical numeric columns that must be >= 0
    campaign_col: str | None = "campaign"


SEARCH = Schema(
    "search_ads",
    "date",
    None,
    {"date": "date", "campaign": "campaign", "impressions": "impressions", "clicks": "clicks", "cost": "spend"},
    ("impressions", "clicks", "spend"),
)
SOCIAL = Schema(
    "social_ads",
    "day",
    "%d/%m/%Y",
    {"day": "date", "campaign_name": "campaign", "reach": "impressions", "link_clicks": "clicks", "amount_spent": "spend"},
    ("impressions", "clicks", "spend"),
)
CRM = Schema(
    "crm_leads",
    "created_at",
    None,
    {
        "lead_id": "lead_id",
        "created_at": "date",
        "source": "source",
        "campaign": "campaign",
        "status": "status",
        "value": "value",
    },
    (),
)
SCHEMAS = {s.name: s for s in (SEARCH, SOCIAL, CRM)}


@dataclass
class Source:
    name: str
    status: str
    reason: str = ""
    rows: int = 0
    last_date: str | None = None
    frame: pd.DataFrame | None = field(default=None, repr=False)

    @property
    def usable(self) -> bool:
        return self.status == VERIFIED


def load(schema: Schema, path: Path, week_end: pd.Timestamp) -> Source:
    if not path.exists():
        return Source(schema.name, MISSING, f"no file at {path.name}")
    try:
        raw = pd.read_csv(path, dtype=str, keep_default_na=False)
    except Exception as e:  # noqa: BLE001 - any read error is a failed source, reported, not raised
        return Source(schema.name, FAILED, f"could not read {path.name}: {type(e).__name__}")
    missing = [c for c in schema.columns if c not in raw.columns]
    if missing:
        extra = [c for c in raw.columns if c not in schema.columns]
        hint = f"; unexpected column(s) {extra}" if extra else ""
        return Source(schema.name, FAILED, f"required column(s) missing: {missing}{hint}")
    df = raw[list(schema.columns)].rename(columns=schema.columns)
    try:
        df["date"] = (
            pd.to_datetime(df["date"], format=schema.date_format).dt.normalize()
            if schema.date_format
            else pd.to_datetime(df["date"]).dt.normalize()
        )
    except (ValueError, TypeError) as e:
        return Source(schema.name, FAILED, f"column '{schema.date_col}' has unparseable dates: {str(e)[:80]}")
    for col in schema.numeric:
        num = pd.to_numeric(df[col], errors="coerce")
        if num.isna().any():
            return Source(schema.name, FAILED, f"column '{col}' has {int(num.isna().sum())} non-numeric value(s)")
        if (num < 0).any():
            return Source(schema.name, FAILED, f"column '{col}' has {int((num < 0).sum())} negative value(s)")
        df[col] = num
    if "value" in df.columns:
        df["value"] = pd.to_numeric(df["value"].replace("", None), errors="coerce")
    if df.empty:
        return Source(schema.name, FAILED, "file has a header and no rows")
    dup_keys = [c for c in ("date", "campaign") if c in df.columns] if schema.name != "crm_leads" else ["lead_id"]
    dups = int(df.duplicated(dup_keys).sum())
    if dups:
        return Source(schema.name, FAILED, f"{dups} duplicate row(s) on {dup_keys} (a double export?)")
    last = df["date"].max()
    if last < week_end:
        return Source(
            schema.name, STALE, f"export ends {last.date()}, before the week end {week_end.date()}", len(df), str(last.date()), df
        )
    return Source(schema.name, VERIFIED, "", len(df), str(last.date()), df)
