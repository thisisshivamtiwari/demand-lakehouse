"""Synthetic exports for three made-up businesses. Nothing here is real: names, campaigns, prices and leads are generated.

Three sources per business, in the shapes the platforms really use (different column names and date formats):
- search_ads.csv   (a search-ads platform: date, campaign, impressions, clicks, cost)
- social_ads.csv   (a social-ads platform: day, campaign_name, reach, link_clicks, amount_spent)
- crm_leads.csv    (the business's CRM: lead_id, created_at, source, campaign, status, value)

Leads come from clicks with a per-campaign conversion rate; a share of leads is won with a value drawn around the
business's average sale. Some leads carry no campaign (walk-ins, referrals): they are real revenue that no ad export
explains, and the report has to show them as unattributed rather than drop them.
"""

from dataclasses import dataclass
from pathlib import Path

import numpy as np
import pandas as pd

WEEKS = 26
START = pd.Timestamp("2026-06-01")  # a Monday


@dataclass(frozen=True)
class Business:
    key: str
    name: str
    avg_sale: float
    search: dict[str, tuple[float, float]]  # campaign -> (daily spend, conversion rate from click to lead)
    social: dict[str, tuple[float, float]]
    win_rate: float
    organic_leads_per_day: float


BUSINESSES = [
    Business(
        "hotel",
        "Larkspur Bay Hotel (made up)",
        avg_sale=420.0,
        search={"brand": (18.0, 0.12), "weekend-breaks": (55.0, 0.05), "spa-packages": (30.0, 0.04)},
        social={"summer-video": (40.0, 0.02), "retargeting": (22.0, 0.06)},
        win_rate=0.35,
        organic_leads_per_day=1.5,
    ),
    Business(
        "clinic",
        "Elm Row Dental (made up)",
        avg_sale=260.0,
        search={"invisalign": (45.0, 0.07), "emergency-dentist": (35.0, 0.15), "whitening": (15.0, 0.05)},
        social={"before-after": (25.0, 0.03), "new-patient-offer": (20.0, 0.05)},
        win_rate=0.5,
        organic_leads_per_day=2.0,
    ),
    Business(
        "shop",
        "Northgate Cycles (made up)",
        avg_sale=95.0,
        search={"ebikes": (60.0, 0.06), "repairs": (12.0, 0.18), "brand": (8.0, 0.2)},
        social={"spring-sale": (30.0, 0.04), "lookalike": (28.0, 0.025)},
        win_rate=0.6,
        organic_leads_per_day=3.0,
    ),
]


def _days() -> pd.DatetimeIndex:
    return pd.date_range(START, periods=WEEKS * 7, freq="D")


def generate(biz: Business, seed: int = 7) -> dict[str, pd.DataFrame]:
    rng = np.random.default_rng(seed)
    days = _days()
    week_mult = 1 + 0.25 * np.sin(np.arange(len(days)) / 7 * 2 * np.pi / 6)  # slow seasonality over ~6 weeks
    dow = np.where(days.dayofweek >= 5, 0.8, 1.0)  # quieter search at weekends

    search_rows, social_rows, leads = [], [], []
    lead_id = 1000

    def add_leads(day, campaign, source, clicks, conv):
        nonlocal lead_id
        n = rng.poisson(clicks * conv)
        for _ in range(n):
            lead_id += 1
            won = rng.random() < biz.win_rate
            leads.append(
                {
                    "lead_id": f"L{lead_id}",
                    "created_at": day.replace(hour=int(rng.integers(8, 20))).strftime("%Y-%m-%d %H:%M"),
                    "source": source,
                    "campaign": campaign,
                    "status": "won" if won else rng.choice(["lost", "open"], p=[0.7, 0.3]),
                    "value": round(float(rng.lognormal(np.log(biz.avg_sale), 0.35)), 2) if won else "",
                }
            )

    for i, day in enumerate(days):
        for camp, (spend, conv) in biz.search.items():
            cost = max(0.0, rng.normal(spend * week_mult[i] * dow[i], spend * 0.15))
            clicks = int(rng.poisson(cost / rng.uniform(0.8, 1.6)))
            impressions = int(clicks * rng.uniform(12, 30))
            search_rows.append(
                {
                    "date": day.strftime("%Y-%m-%d"),
                    "campaign": camp,
                    "impressions": impressions,
                    "clicks": clicks,
                    "cost": round(cost, 2),
                }
            )
            add_leads(day, camp, "search", clicks, conv)
        for camp, (spend, conv) in biz.social.items():
            cost = max(0.0, rng.normal(spend * week_mult[i], spend * 0.2))
            clicks = int(rng.poisson(cost / rng.uniform(0.3, 0.7)))
            reach = int(clicks * rng.uniform(40, 90))
            social_rows.append(
                {
                    "day": day.strftime("%d/%m/%Y"),
                    "campaign_name": camp,
                    "reach": reach,
                    "link_clicks": clicks,
                    "amount_spent": round(cost, 2),
                }
            )
            add_leads(day, camp, "social", clicks, conv)
        add_leads(day, "", rng.choice(["walk-in", "referral", "organic"]), biz.organic_leads_per_day, 1.0)

    return {
        "search_ads": pd.DataFrame(search_rows),
        "social_ads": pd.DataFrame(social_rows),
        "crm_leads": pd.DataFrame(leads),
    }


def write(root: Path, seed: int = 7) -> list[Path]:
    """Write data/marketing/<business>/<source>.csv for every business. Returns the paths written."""
    out = []
    for i, biz in enumerate(BUSINESSES):
        d = root / biz.key
        d.mkdir(parents=True, exist_ok=True)
        for name, df in generate(biz, seed + i).items():
            p = d / f"{name}.csv"
            df.to_csv(p, index=False)
            out.append(p)
    return out
