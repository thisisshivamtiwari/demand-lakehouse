"""Next week's media plan as input to the forecast: a list of items, each one a change to one lead source.

The rule (from the AI Lab experiment of 7 Dec 2026, ai-lab/2026-12-07-chronos3-text-steering): a plan item is used
only when it carries a size. "Ads paused 25-27 Nov, -65%" becomes a Chronos-3 text statement with that height.
"Big push at the weekend" has no size, so the forecast ignores it and reports the item as **unsized**: when the
experiment let an LLM translate a sentence with no size, it invented a height (a third of the real lift, with the
same narrow band), and nothing in the output said so. Here the number comes from the plan or there is no number.

A plan file (YAML) is a list of items:

    - source: search          # search | social | unattributed
      what: ads paused        # free text, shown in the report
      start: 2026-11-25
      end: 2026-11-27
      size: -65%              # change in this source's daily leads while it runs; "+80%", "x0.35" also work
"""

import re
from dataclasses import dataclass, field
from pathlib import Path

import numpy as np
import pandas as pd
import yaml

SOURCES = ("search", "social", "unattributed")
SIZED, UNSIZED, OUTSIDE, BAD = "sized", "unsized", "outside_window", "invalid"
SIZE_RE = re.compile(r"^\s*(?:(?P<pct>[+-]?\d+(?:\.\d+)?)\s*%|x\s*(?P<mult>\d+(?:\.\d+)?))\s*$")


@dataclass
class PlanItem:
    source: str
    what: str
    start: pd.Timestamp | None
    end: pd.Timestamp | None
    size: str | None
    status: str = ""
    reason: str = ""
    factor: float | None = None  # new level / old level while the item runs
    steps: tuple[int, int] | None = None  # (first, last) forecast steps, inclusive
    statement: dict | None = field(default=None, repr=False)

    def summary(self) -> dict:
        return {
            "source": self.source,
            "what": self.what,
            "start": str(self.start.date()) if self.start is not None else None,
            "end": str(self.end.date()) if self.end is not None else None,
            "size": self.size,
            "status": self.status,
            "reason": self.reason,
            "factor": self.factor,
            "steps": list(self.steps) if self.steps else None,
            "statement": self.statement["sentence"] if self.statement else None,
        }


def parse_size(size) -> float | None:
    """'-65%' -> 0.35, '+80%' -> 1.8, 'x0.35' -> 0.35. None or anything else -> None."""
    if size is None or (isinstance(size, float) and np.isnan(size)):
        return None
    m = SIZE_RE.match(str(size))
    if not m:
        return None
    if m["pct"] is not None:
        f = 1 + float(m["pct"]) / 100
    else:
        f = float(m["mult"])
    return f if f >= 0 else None


def load(path: Path) -> list[dict]:
    if not path.exists():
        return []
    items = yaml.safe_load(path.read_text()) or []
    if not isinstance(items, list):
        raise ValueError(f"{path.name}: a plan is a list of items")
    return items


def _date(v) -> pd.Timestamp | None:
    try:
        return pd.Timestamp(v).normalize() if v not in (None, "") else None
    except (ValueError, TypeError):
        return None


def resolve(items: list[dict], forecast_start: pd.Timestamp, horizon: int, levels: dict[str, dict[str, float]]) -> list[PlanItem]:
    """Validate every item against the forecast window and build a text statement for each sized one.

    ``levels`` gives, per source, the series' ``last`` value and ``recent`` level (median of the last 8+ days), the
    referents the Chronos-3 translator uses when it reads "N% of its recent level"; the value hint is last + change,
    as in ``chronos.chronos3.text._reply._value_hints``.
    """
    out = []
    window_end = forecast_start + pd.Timedelta(days=horizon - 1)
    for raw in items:
        raw = raw or {}
        it = PlanItem(
            source=str(raw.get("source", "")),
            what=str(raw.get("what", "")),
            start=_date(raw.get("start")),
            end=_date(raw.get("end")),
            size=None if raw.get("size") in (None, "") else str(raw.get("size")),
        )
        if it.source not in SOURCES:
            it.status, it.reason = BAD, f"source {it.source!r} is not one of {SOURCES}"
        elif it.start is None or it.end is None or it.end < it.start:
            it.status, it.reason = BAD, "start and end must be dates with end on or after start"
        elif it.end < forecast_start or it.start > window_end:
            it.status, it.reason = OUTSIDE, f"not in the forecast week {forecast_start.date()} to {window_end.date()}; ignored"
        elif it.size is None:
            it.status = UNSIZED
            it.reason = (
                "no size given, so the forecast ignores this item. Give the change in this source's leads while it "
                "runs, e.g. size: -65% or +80%, and it will be used."
            )
        elif (f := parse_size(it.size)) is None:
            it.status, it.reason = BAD, f"size {it.size!r} not understood: use '-65%', '+80%' or 'x0.35'"
        else:
            it.factor = f
            first = max(0, int((it.start - forecast_start).days))
            last = min(horizon - 1, int((it.end - forecast_start).days))
            it.steps = (first, last)
            it.status = SIZED
            clipped = it.start < forecast_start or it.end > window_end
            it.reason = "used as a text statement" + ("; clipped to the forecast week" if clipped else "")
            if abs(f - 1) < 1e-9:
                it.reason = "size is 0%: no change, nothing to tell the model"
            else:
                it.statement = statement(f, first, last, horizon, levels.get(it.source, {}))
        out.append(it)
    return out


def statement(factor: float, first: int, last: int, horizon: int, level: dict[str, float]) -> dict:
    """A Chronos-3 ``Statement`` as a plain dict (the forecaster turns it into the dataclass): a temporary level shift
    over the steps the item runs, sized as a percentage of the recent level, in the sentence form the model was trained
    on and that its reply reader parses."""
    pct = round(abs(factor - 1) * 100)
    direction = "negative" if factor < 1 else "positive"
    if last >= horizon - 1:
        sentence = (
            f"a lasting {direction} level shift, occurring at {first} steps into the forecast window, "
            f"with a height about {pct}% of its recent level."
        )
    else:
        sentence = (
            f"a temporary {direction} level shift, occurring at {first} steps into the forecast window, returning to the "
            f"previous baseline {last + 1} steps into the forecast window, with a height about {pct}% of its recent level."
        )
    hints = []
    if level and level.get("recent", 0) > 0:
        hints = [round(float(level["last"] + (factor - 1) * level["recent"]), 2)]
    return {
        "sentence": sentence,
        "type": "level_shift",
        "variate": "target",
        "episodes": [[first, last]],
        "period_steps": None,
        "lows": [],
        "value_hints": hints,
        "floor": None,
        "ceiling": None,
    }
