# demand-lakehouse

Demand forecasting for hundreds of location-day series on a local **Spark + Delta Lake** lakehouse: a medallion
pipeline (bronze, silver, gold) over 46.5 million public NYC taxi trips, data-quality expectations that can stop a
run, and a rolling-origin backtest of four forecasting methods across a zone, borough and city hierarchy.

A personal portfolio project. Built with Claude Code as a pair programmer.

## Problem

Pricing and supply teams in travel and mobility forecast demand for thousands of location-day series: zones,
properties, routes. One series in a notebook is easy. The hard parts are around the model: monthly raw files whose
schema drifts, bad rows that must not reach the model, a hierarchy whose forecasts should add up, and a backtest that
never peeks at the future. Get those wrong and the forecast is confidently wrong, and the price or the fleet plan built
on it is too.

## Approach

```mermaid
flowchart LR
  raw[12 monthly TLC parquet files] --> bronze[bronze: canonical schema, drift log, replaceWhere per month]
  bronze --> silver[silver: expectations, quarantine, fail the run per month]
  silver --> gold[gold: zone x day pickups, zero-filled]
  gold --> bt[backtest on Spark: naive, seasonal mean, per-zone ridge via applyInPandas, global GBT]
  bt --> res[results/*.json] --> readme[README tables]
```

- **Data**: NYC TLC yellow-taxi trip records, Oct 2025 to Sep 2026 (public), and the TLC taxi-zone lookup.
  Demand = pickups per zone per day: 263 zones, 6 boroughs, 1 city, 365 days.
- **Bronze** (`bronze.py`): each monthly file is mapped to a canonical schema on its own; casts, renamed columns and
  new columns are logged as drift. A month is written with Delta `replaceWhere`, so a rerun replaces it, never
  duplicates it.
- **Silver** (`silver.py`): rules describe a good row. Drop rules send failing rows to a quarantine table; if any
  month's failure rate passes the rule's threshold, the run stops. Warn rules only count. The same idea as Delta Live
  Tables' `expect`, `expect_or_drop` and `expect_or_fail`.
- **Gold** (`gold.py`): pickups per zone per day, zero-filled, so a quiet day is a 0, not a missing row.
- **Forecasting** (`forecast.py`), all on Spark. A row is (series, origin, horizon); features come only from days up
  to the origin (tested in `tests/test_forecast.py`).
  - `seasonal_naive`: the last value on the same weekday. `seasonal_mean4`: the mean of the last four.
  - `ridge_per_series`: one small ridge regression per series, trained in parallel with `groupBy().applyInPandas()`
    (the "many models" pattern).
  - `gbt_global`: one Spark MLlib gradient-boosted tree model for every series at a level. Its target is the log
    ratio of demand to the series' 28-day level, chosen over a plain log target on a separate validation window
    (`results/model_selection.json`) before the test window was scored.
  - Hierarchy: zone forecasts summed to borough and city (bottom-up) against direct forecasts at those levels.
- **Orchestration**: `jobs.yaml` is the task graph (field names follow a Databricks job definition) and
  `runner.py` runs it in dependency order with retries and a run log (`results/run.json`).
- **Eval gate in CI**: the backtest is replayed on Spark from the committed gold snapshot
  (`data/gold/zone_day.parquet`, 96k rows); it must reproduce `results/backtest.json` and keep beating
  seasonal-naive on zone-level MASE.

## Results

Every number below is generated from `results/*.json` by `python -m demand_lakehouse report`.

<!-- results:start -->
**Backtest**: 12 weekly origins from 2026-07-01 to 2026-09-16, forecasting days 1-14 after each origin. WAPE = total absolute error / total demand.

| Level | Method | WAPE | MASE | Bias | Series |
|---|---|---|---|---|---|
| zone | seasonal_naive | 14.6% | 0.911 | -2.6% | 263 |
| zone | seasonal_mean4 | 14.7% | 0.818 | -2.2% | 263 |
| zone | ridge_per_series | 15.0% | 0.843 | 3.3% | 263 |
| zone | gbt_global | 14.4% | 0.811 | -3.6% | 263 |
| borough | seasonal_naive | 11.9% | 0.786 | -2.6% | 6 |
| borough | seasonal_mean4 | 12.3% | 0.729 | -2.2% | 6 |
| borough | ridge_per_series | 11.3% | 0.752 | 3.5% | 6 |
| borough | gbt_global | 13.7% | 0.866 | -2.4% | 6 |
| borough | gbt_global, zones summed (bottom-up) | 11.9% | 0.747 | -3.6% | 6 |
| borough | ridge_per_series, zones summed (bottom-up) | 11.6% | 0.772 | 3.3% | 6 |
| city | seasonal_naive | 10.9% | 0.905 | -2.6% | 1 |
| city | seasonal_mean4 | 11.4% | 0.946 | -2.2% | 1 |
| city | ridge_per_series | 10.7% | 0.887 | 4.4% | 1 |
| city | gbt_global | 14.5% | 1.201 | 4.1% | 1 |
| city | gbt_global, zones summed (bottom-up) | 11.0% | 0.912 | -3.6% | 1 |
| city | ridge_per_series, zones summed (bottom-up) | 10.4% | 0.859 | 3.3% | 1 |

**Error by horizon (zone level)**

| Method | Zone WAPE, days 1-7 | Zone WAPE, days 8-14 |
|---|---|---|
| seasonal_naive | 13.9% | 15.3% |
| seasonal_mean4 | 14.7% | 14.6% |
| ridge_per_series | 15.2% | 14.7% |
| gbt_global | 13.6% | 15.1% |

**Data-quality expectations (silver)**

| Rule | Rows failing | Rate | Worst month | Run fails if a month is above |
|---|---|---|---|---|
| pickup_in_file_month | 214 | 0.00% | 0.00% (2026-07) | 0.5% |
| dropoff_after_pickup | 607,994 | 1.31% | 1.53% (2025-10) | 2.0% |
| duration_1min_to_4h | 1,110,475 | 2.39% | 2.71% (2025-10) | 5.0% |
| distance_0_to_100mi | 1,489,061 | 3.20% | 3.80% (2026-09) | 5.0% |
| not_a_reversal | 342,289 | 0.74% | 1.55% (2025-10) | 5.0% |
| flex_fare_amount_non_negative | 600,571 | 1.29% | 8.30% (2025-11) | warn only (kept) |
| known_pickup_zone | 79,147 | 0.17% | 0.22% (2026-08) | 5.0% |

46,494,548 bronze rows; 43,896,078 reached silver and 2,598,470 went to quarantine.

**Schema drift found in bronze**

- `passenger_count` arrives as bigint, cast to int (12 of 12 files)
- `payment_type` arrives as bigint, cast to int (12 of 12 files)
- 2026-06: new column(s) `request_source` (kept in the raw file, not used)

**Last full run (jobs.yaml)**

| Task | Status | Seconds |
|---|---|---|
| bronze | ok | 111.7 |
| silver | ok | 106.3 |
| gold | ok | 5.9 |
| backtest | ok | 138.1 |
| report | ok | 0.0 |

**Scaling (silver + gold stages)**

| Cores | Shuffle partitions | Silver (s) | Gold (s) | Speed-up vs 1 core |
|---|---|---|---|---|
| 1 | 16 | 43.7 | 2.9 | 1.0x |
| 2 | 16 | 44.9 | 4.1 | 0.95x |
| 4 | 16 | 47.1 | 4.8 | 0.9x |
| 8 | 16 | 52.7 | 4.4 | 0.82x |
| 8 | 4 | 46.9 | 3.7 | 0.92x |
| 8 | 200 | 52.8 | 5.4 | 0.8x |

Input: 12,915,149 bronze rows (the first 3 months). one laptop (Apple M2, 8 cores, 8 GB); local mode; times include Delta writes.
<!-- results:end -->

### What the numbers say

- **The data-quality gate caught a real problem.** The first version of the amounts rule ("fare and total are not
  negative") stopped the run: in Nov 2025, 9.4% of rows had a negative fare. `python -m demand_lakehouse investigate`
  (`results/negative_fares.json`) showed two different things. Negative rows paid by card, cash, no-charge or dispute
  are mostly exact mirrors of a positive trip in the same file: reversals, rightly dropped. Negative rows with payment
  type 0 (flex fare) had no mirror at all (0 of 346,979 in Nov 2025) and a normal median distance: real pickups with
  a bad amount. Dropping them would have cut 8.3% of November's trips. The rule now drops reversals and only counts the
  flex-fare rows.
- **Seasonal-naive is a strong baseline for taxi demand, and no method wins everywhere.** On the summer test window
  the global GBT is best at zone level, but only just on volume-weighted error (WAPE), and by more on per-zone scaled
  error (MASE): it helps the small, noisy zones more than the big ones. On the validation window
  (`results/model_selection.json`) the 4-week seasonal mean was best at zone level instead. Differences of about a
  point between methods are within window-to-window variation; a team should keep the baselines running beside the model.
- **More cores did not help on a laptop.** Silver and gold on 3 months (12.9M rows) took 46.6 s on 1 core and
  57.1 s on 8. Parallelism is not free on one 8 GB machine. The times include the Delta writes and were not split by
  phase, so the cause is not isolated (corrected 18 Dec 2026: an earlier version said the writes set the pace).
- **A plain log target does not work for one global tree model.** Trees cannot extrapolate levels; a model that
  predicts demand relative to each series' recent level can serve a 3-trip zone and the whole city.
- **At the top of the hierarchy, summing zone forecasts beats a direct tree model.** A borough or city model has 6
  or 1 series to learn from; the zone model learns from 263.

## Marketing reporting module (6 Dec 2026)

The same discipline as silver, applied to the exports a marketing team gets every Monday: two ad platforms and a CRM,
each with its own column names and date format, into one weekly report of spend, leads, won revenue, CPL and ROAS
per campaign. Pandas only (`src/demand_lakehouse/marketing/`): these files are thousands of rows, not millions.

The rule that matters: **a figure is a number only when every source it needs is verified; otherwise it is
`unknown`, with the reason next to it.** Each export gets a status before anything is summed:

| Status | Meaning |
|---|---|
| verified | read, every required column present, numbers non-negative and numeric, no duplicate rows, export covers the week |
| stale | fine, but the last date is before the week end (nobody refreshed the export); not used for that week |
| failed | present but unusable: a renamed column (named in the reason), unparseable dates, a negative or text cost, a double export, an empty file |
| missing | no file |

Leads with no paid campaign (walk-ins, referrals, organic) are shown as **unattributed** revenue, not dropped and not
credited to ads. Three made-up businesses (a hotel, a dental clinic, a bike shop) share the code: nothing in it is
hotel-specific. Exports are synthetic (`synth.py`, 26 weeks each); no real business, platform account or client data.

```mermaid
flowchart LR
  a[search_ads.csv] --> l[load with declared schema -> status]
  b[social_ads.csv] --> l
  c[crm_leads.csv] --> l
  l --> r[weekly report: number or unknown + reason]
  l --> f[fault suite: 9 export states x 3 businesses vs a plain read-coerce-sum pipeline]
  l --> k[backtest: attributed revenue vs spend, rolling origin]
  f --> res2[results/marketing_*.json] --> readme2[README tables]
  k --> res2
```

Generated from `results/marketing_*.json` by `python -m demand_lakehouse.marketing readme`.

<!-- marketing:start -->
**Fault suite** (27 scenarios: 3 businesses x 9 export states, 6 headline figures each; week 2026-11-16).

| Report | Figures shown | Right | Wrong (a number that differs from the truth) | Unknown | Crashes |
|---|---|---|---|---|---|
| plain pipeline (read, coerce, sum) | 162 | 78 | **84** in 24 scenarios | 0 | 0 |
| this module (status per source) | 162 | 66 | **0** | 96 | 0 |

Per export state (hotel; the clinic and shop rows are the same pattern, see `results/marketing_faults.json`):

| Export state | Source status | Plain pipeline shows wrong | This module shows unknown |
|---|---|---|---|
| clean exports | all verified | - | - |
| social export 3 days stale | social stale | spend, clicks, cpl, roas | spend, clicks, cpl, roas |
| CRM renamed `value` to `deal_value` | crm failed | revenue, roas | leads, revenue, cpl, roas |
| search export missing | search missing | spend, clicks, cpl, roas | spend, clicks, cpl, roas |
| social week exported twice | social failed | spend, clicks, cpl, roas | spend, clicks, cpl, roas |
| a refund row (negative cost) in search | search failed | spend, cpl, roas | spend, clicks, cpl, roas |
| CRM export has a header and no rows | crm failed | leads, revenue, cpl, roas | leads, revenue, cpl, roas |
| social switched to ISO dates | social failed | spend, clicks, cpl, roas | spend, clicks, cpl, roas |
| a cost cell with a currency sign | search failed | spend, cpl, roas | spend, clicks, cpl, roas |

**Sample week** (clean exports, all three sources verified):

| Business | Spend | Leads | Revenue (won, last-touch) | ROAS | Unattributed revenue |
|---|---|---|---|---|---|
| hotel | 1,225.40 | 69 | 6,765.14 | 5.52 | 1,228.89 |
| clinic | 941.39 | 69 | 8,798.79 | 9.35 | 900.96 |
| shop | 1,074.73 | 72 | 4,895.05 | 4.55 | 1,178.54 |

**Backtest** (attributed revenue one week ahead, 22 rolling origins per business, WAPE):

| Method | hotel | clinic | shop | Pooled |
|---|---|---|---|---|
| last week's revenue | 28.9% | 32.0% | 21.5% | 28.9% |
| mean of the last 4 weeks | 27.7% | 28.7% | 24.8% | 27.6% |
| last week's ROAS x this week's spend | 22.9% | 24.0% | 17.1% | 22.4% |
| 4-week ROAS x this week's spend | 16.3% | 15.8% | 16.3% | 16.1% |

**Next week's leads with the plan as input** (amazon/chronos-3-small on CPU, 7.2 s for the three businesses' nine series; reporting week 2026-11-16, forecast week 2026-11-23 on):

| Business | Last week's leads | Forecast (median) | 10-90% band (approx.) | Plan items: sized / unsized / other |
|---|---|---|---|---|
| hotel | 79 | 58 | 13 to 124 | 1 / 1 / 0 |
| clinic | 83 | 118 | 53 to 194 | 1 / 1 / 0 |
| shop | 95 | 84 | 35 to 158 | 0 / 1 / 1 |

Plan items in the sample plans (`data/marketing/plans/`):

- hotel, search: search ads paused while the landing pages are rebuilt (2026-11-25 to 2026-11-27, -65%): **sized**
- hotel, social: weekend video push (2026-11-28 to 2026-11-29, no size): **unsized**
- clinic, search: invisalign budget up for the open evening (2026-11-23 to 2026-11-29, +40%): **sized**
- clinic, unattributed: referral cards handed out at the open evening (2026-11-26 to 2026-11-26, no size): **unsized**
- shop, social: Black Friday push, big (2026-11-27 to 2026-11-29, no size): **unsized**
- shop, search: brand campaign off over the holiday (2026-12-20 to 2026-12-27, -100%): **outside_window**

**No-plan backtest** (45 windows: 3 businesses x 3 sources x 5 weekly origins, 7 days ahead; daily leads are small counts, so the week total is the figure the report uses):

| Method | WAPE, daily | WAPE, week total | Bias | 10-90% band held (days) | search | social | unattributed |
|---|---|---|---|---|---|---|---|
| chronos3 | 45.3% | 23.4% | -3.3% | 89.5% | 36.8% | 50.9% | 60.9% |
| chronos3_library_defaults | 45.6% | 20.8% | -1.1% | 88.6% | 36.0% | 52.9% | 60.9% |
| seasonal_mean4 | 51.2% | 26.4% | 7.9% | - | 42.1% | 58.6% | 65.4% |

**Plan test** (forecast week 2026-11-23; the truth is the actual leads on the event days times the factor, because the synthetic exports contain no real pauses or promotions; 3 businesses, scored on the event days only):

| Event | Condition | Mean abs. error per day | 10-90% band held | Band width | Forecast total | Truth total |
|---|---|---|---|---|---|---|
| search pause 11-25 to 11-27 (-65%) | no plan | 3.56 | 55.6% | 7.67 | 54 | 22 |
|  | plan item with a size | 1.33 | 100.0% | 5.89 | 12 | 22 |
|  | plan item without a size (flagged) | 3.56 | 55.6% | 7.67 | 54 | 22 |
| social promo 11-27 to 11-29 (+80%) | no plan | 3.33 | 77.8% | 6.56 | 36 | 62 |
|  | plan item with a size | 4.22 | 33.3% | 8.89 | 80 | 62 |
|  | plan item without a size (flagged) | 3.33 | 77.8% | 6.56 | 36 | 62 |

Unsized items flagged (pause: 3/3, promo: 3/3); largest change they made to any day's median: 0.0. Largest change a sized item made to another source's daily median: 0.0.
<!-- marketing:end -->

What the fault suite says: a plain pipeline (read what is there, coerce what does not parse, sum) never crashes
either, which is the problem. On a stale or missing export it prints a lower spend and a higher ROAS as if they were
true; on a renamed CRM column it prints revenue 0 and ROAS 0; on a double export it doubles the social spend. The
module's answer in each case is "unknown, because": the leads total still shows when only an ad export is broken, and
the spend total still shows when only the CRM is broken. The honest report is unknown more often than a reader would
like (96 of 162 figures across the suite), by design: an unknown gets a phone call on Monday morning, a wrong
number gets a decision.

The backtest is on synthetic data where leads are drawn from clicks, so spend-aware methods were expected to win and
they do; the point of the backtest is the harness (no peeking past the origin, tested), not the ranking.


### Next week's leads, with the media plan as input (8 Dec 2026)

Every Monday report ends with a question the numbers cannot answer alone: what do we expect next week, given what we
have planned? `forecast.py` forecasts leads per source (search, social, unattributed) 7 days ahead from the verified
CRM export with `amazon/chronos-3-small` on CPU, and takes the plan as input. A plan is a YAML list of items
(`data/marketing/plans/`): a source, what happens, start and end dates, and a **size** (the change in that source's
leads while it runs, e.g. `-65%`). A sized item becomes a Chronos-3 text statement built here, deterministically
(`plan.py`): the steps it covers and its height as a percentage of the recent level, in the sentence form the model
reads. No LLM translator, no API call, no guessed height.

The rule comes from the AI Lab experiment of 7 Dec 2026
([ai-lab/2026-12-07-chronos3-text-steering](https://github.com/thisisshivamtiwari/ai-lab/tree/main/2026-12-07-chronos3-text-steering)):
a sentence with a size in it ("ads paused, about two thirds of enquiries") moved the forecast to within a few
enquiries of the truth, but a sentence without one ("well above normal") made the LLM translator invent a height,
about a third of the real lift, with the same narrow band and nothing in the output saying so. So here **a plan item
without a size is reported as `unsized` and left out of the forecast**, next to the forecast, where the person who
wrote the plan can see it and add the number. Items outside the forecast week or with an unknown source are listed
too. Without the model installed (`uv sync --group forecast`), the seasonal-mean fallback forecasts with no band and
says in its method line that the plan was not used.

Sample reports for all three businesses: [docs/marketing-reports.md](docs/marketing-reports.md).

### One weekly report per client, from one service (13 Dec 2026)

The module above builds one business's report. Serving it to several clients adds two ways to get it wrong: a client
sees another client's rows, and a figure arrives some other way than an export, here a forwarded dashboard screenshot
read by a small vision model. `api.py` (FastAPI) serves `GET /report`, `GET /report.md` and `POST /screenshots`. The
client comes **only from the API key**: no route, query parameter, header or body field names a client, and extra
fields such as `client` are ignored. `clients.py` keeps only the SHA-256 of each key (the three keys are demo values
for the made-up businesses).

A screenshot reading goes through `screenshots.py`: normalise the model's text (currency signs, commas, the string
"None", common date formats), then three fixed checks. **C1**: the week on the screenshot must be the report's week.
**C2**: spend / leads must equal the cost per lead read. **C3**: a revenue equal to another figure on the reading is
suspect; an empty revenue is stored as null, not as the word "None". A reading that fails any check is not used at
all. Clicks have no check, so they are never used; revenue that passes is labelled "single read, no cross-check".
The checks and the 48 real model readings come from the AI Lab experiment of 12 Dec 2026
([ai-lab/2026-12-12-ad-report-numbers](https://github.com/thisisshivamtiwari/ai-lab/tree/main/2026-12-12-ad-report-numbers):
VisionPsy2-490M and 850M on 24 synthetic ad-report screenshots); the models are not run here.

The [acceptance check](docs/acceptance-client-reports.md) was written and committed before the first run: every figure
reconciles to the penny with an independent recomputation from the raw CSVs, no request reaches another client, and no
wrong screenshot figure is used. **The first run failed it**: on one chat-forwarded report VisionPsy2-850M shifted every
figure one place (clicks into spend, the real spend into revenue, on a report that showed no revenue). C2 held back the
spend, but C3 only compares revenue with the figures as read, so 1,918.42 went into the report as revenue. The fix
(any failed check voids the whole reading) is recorded with a date in the acceptance file, and the first run's summary
is kept in `results/client_acceptance_first_run.json`. Generated from `results/client_acceptance.json`:

<!-- clients:start -->
**Acceptance check: passed** (reconcile ok, isolation ok, screenshots_a ok, screenshots_b ok).

| Check | Result |
|---|---|
| Reports fetched through the API (3 clients x 4 weeks) | 12 |
| Figures recomputed from the raw CSVs with `csv` + `Decimal` | 432 |
| Figures that differ by a penny or more | 0 |
| Requests with a good key / naming another client | 21 / 18 |
| Responses or uploads that reached another client | 0 |
| Bad keys refused (none, unknown, wrong case) | 3/3 |
| Hotel search export deleted: clinic and shop unchanged | yes |

**Screenshot readings, set A**: the 48 real answers from the AI Lab run (24 synthetic screenshots per model). A figure is *used* when the checks let it into the report; clicks are never used (no check covers them), so they are counted separately.

| Model | Used, right | Used, wrong | Wrong, held back | Right, held back (excl. clicks) | Clicks held back |
|---|---|---|---|---|---|
| VisionPsy2-490M | 96 | 0 | 0 | 0 | 24 |
| VisionPsy2-850M | 56 | 0 | 31 | 14 | 19 |

Readings voided: 5 by C1 (week read wrong; every figure on them counts as wrong, since it would land in the wrong week), 3 by C2, 2 more by C3; 38 of 48 readings used.

**Screenshot readings, set B**: 24 injected readings for the three clients' week of 16 Nov 2026, built from their true totals.

| Reading | Clients where a wrong figure was used | Bad figure held back |
|---|---|---|
| clean reading | 0/3 | n/a (nothing wrong) |
| messy format (strings, £, commas, '16 Nov 2026', revenue 'None') | 0/3 | n/a (nothing wrong) |
| clicks copied into spend | 0/3 | 3/3 |
| revenue filled with spend (no revenue shown) | 0/3 | 3/3 |
| week start as ISO with day and month swapped | 0/3 | 3/3 |
| leads with a digit dropped | 0/3 | 3/3 |
| cost per lead from another week | 0/3 | 3/3 |
| revenue with two digits swapped (known blind spot) | 3/3 | 0/3 |

Faults caught 15/15; false unknowns on the clean and messy readings (spend, leads, CPL, revenue): 0.
<!-- clients:end -->

What this does not show: the checks catch figures that disagree with each other, not a single misread that stays
consistent. A revenue with two digits swapped passes on all three clients (the known blind spot, listed before the
run). The 850M's right figures are held back more often (whole readings voided) than the 490M's, which read every figure
right once normalised. All of it is synthetic: three made-up businesses, made-up screenshots, no real ad account.

### Spend against plan, and the Monday page (15 Dec 2026)

The weekly report gives figures per source and per campaign, but never says whether the money spent matches the money
planned. In an offline rehearsal (one made-up hotel, made-up exports) the week ran 80% over its plan and nothing in
the module said so; only a page written by hand on top of it did. Two pieces close that:

- `budget.py`: a plan file per business (`data/marketing/budgets/`: daily budget per platform with date ranges,
  tolerances, the weekly move rule, a log of changes) and a check per platform for the week: `on_plan`, `over`,
  `under`, `no_plan` (money spent with no plan) or `unknown`. A platform whose export is not verified has unknown
  spend, and **unknown is never read as on plan**; the total is unknown with it.
- `monday.py` and `python -m demand_lakehouse.marketing monday <business> <week-start>`: the one page a client reads
  on Monday. Spend against plan, results by campaign, what changed (the logged changes plus the week before), and what
  we try next: check the daily caps on a platform that is over, check the ads are running on one that is under, get a
  fresh export where spend is unknown, and the move rule (shift up to 20% to the campaign with the lower cost per
  lead, only if every campaign on that platform has 10+ leads). The page adds words, not figures.

The [acceptance check](docs/acceptance-monday.md) was written before the first run. The plans are made up from the
synthetic exports by a fixed rule (each platform's average daily spend over the 4 weeks before the check window,
rounded to 5), not tuned to produce any status. It passed on the first run. Sample pages for the three businesses:
[docs/monday-reports.md](docs/monday-reports.md). Generated from `results/monday_acceptance.json`:

<!-- monday:start -->
**Acceptance check: passed** (reconcile ok, inject ok, unknown ok, move ok, numbers ok).

| Check | Result |
|---|---|
| 1. Plan and spend rows recomputed with `csv` + `Decimal` (3 businesses x 4 weeks x 2 platforms) | 24, 0 differ |
| Statuses on the unchanged synthetic exports | on_plan 18, under 6 |
| 2. One platform scaled to plan x k (6 values of k, 3 businesses x 2 platforms) | 36 cases, 0 wrong |
| 3. Export faults (8 kinds x 3 businesses): cases with unknown spend | 18 of 24; read as on plan or used for a move: 0; crashes: 0 |
| 4. Pages where the move rule's condition holds / where the page suggests a move | 4 / 4 of 12; errors: 0 |
| 5. Numbers printed on the 12 pages / not traced to the computed data | 738 / 0 |

Statuses by k (all 3 businesses and both platforms; status from the spend written after rounding):

| k (spend = plan x k) | Expected | Right |
|---|---|---|
| 0.5 | under | 6/6 |
| 0.9 | on_plan | 6/6 |
| 1.0 | on_plan | 6/6 |
| 1.08 | on_plan | 6/6 |
| 1.12 | over | 6/6 |
| 1.8 | over | 6/6 |
<!-- monday:end -->

What this does not show: the check is per week and per platform, so a platform that overspends on Monday and
underspends on Friday reads as on plan; daily caps are named in the advice, not checked. The move rule is the one
from the rehearsal; whether 20% is the right step is not tested here. All of it is synthetic.

### Campaign lift against a holdout (15 Dec 2026)

The page's campaign rows are last-touch leads, and its week-on-week line is a change, not a cause. Neither is a
campaign's **lift**: the leads it brought that would not have come anyway. `lift.py` measures how wrong each reading
is in a simulator where the truth is known, using common random numbers (the method of the override study in
[agent-observatory](https://github.com/thisisshivamtiwari/agent-observatory)): every person is drawn once, and a
fixed share `s` of the campaign's leads would have arrived another way with the campaign off. `s` is an assumption,
so it runs at 0, 0.3 and 0.6. The [spec and predictions](docs/lift-spec.md) were written before the first run.

A plan file can name a holdout (`holdout:` in `data/marketing/budgets/hotel_holdout.yaml`: a campaign on and off by
week). The Monday page then adds the switchback reading with its interval, the last-touch figure beside it, and
whether the interval is above zero. It refuses a reading when an export is not verified, when there are fewer than 2
weeks on and 2 off, or when the campaign spent money in an off week. Generated from `results/lift.json` by
`python -m demand_lakehouse.marketing lift`:

<!-- lift:start -->
**Simulator** (400 runs per setting; base about 9 leads a day, the campaign about 1.6; s = share of the campaign's leads who would have come anyway).

Bias and error as a % of the true weekly lift:

| Reading | s = 0.0: bias / RMSE | s = 0.3: bias / RMSE | s = 0.6: bias / RMSE |
|---|---|---|---|
| last touch (the campaign's own leads, 8 weeks) | +0.0% / 0.0% | +43.3% / 44.3% | +149.6% / 151.2% |
| launch week minus the week before | +6.0% / 141.1% | +9.3% / 220.7% | +23.0% / 357.4% |
| switchback holdout, 4 weeks | +4.1% / 85.8% | +4.1% / 133.6% | +0.5% / 223.1% |
| switchback holdout, 8 weeks | -1.8% / 55.3% | +3.2% / 83.2% | +5.1% / 145.1% |
| switchback holdout, 16 weeks | +2.4% / 38.5% | +2.2% / 55.7% | +1.8% / 102.5% |
| switchback holdout, 26 weeks | +0.3% / 30.4% | -0.5% / 41.2% | -1.0% / 76.9% |

Switchback holdout, 90% interval: how often it covers the true lift, its median half-width (% of the lift), and how often it is above zero (Welch as specified; paired added after the first run):

| Weeks | s = 0.0: Welch | s = 0.3: Welch | s = 0.6: Welch | s = 0.0: paired | s = 0.3: paired | s = 0.6: paired |
|---|---|---|---|---|---|---|
| 4 | 100% / 832% / 0% | 99% / 1239% / 0% | 100% / 2137% / 0% | 92% / 531% / 12% | 92% / 768% / 8% | 94% / 1409% / 5% |
| 8 | 100% / 193% / 7% | 100% / 293% / 3% | 99% / 506% / 2% | 98% / 164% / 19% | 97% / 261% / 8% | 97% / 435% / 8% |
| 16 | 100% / 116% / 40% | 99% / 172% / 11% | 99% / 302% / 4% | 97% / 98% / 56% | 98% / 150% / 22% | 96% / 252% / 10% |
| 26 | 99% / 87% / 66% | 100% / 129% / 25% | 100% / 226% / 5% | 97% / 73% / 80% | 99% / 109% / 42% | 98% / 187% / 14% |

Predictions fixed before the run: P1 held; P2 held; P3 held; P4 **failed**; P5 held.

**Fixture** (`data/marketing/hotel_holdout/`, the hotel's exports with social/summer-video off in alternate weeks, s = 0.3): true lift 8.75 leads a week; the page reads 6.8 (90% interval -19.5 to 33.0, 4 weeks on, 4 off); last touch says 12.5.
<!-- lift:end -->

What it says: last touch overstates lift by s / (1 - s), exactly as the arithmetic predicts. The launch week against
the week before shows no clear bias over 400 runs, but in a typical week it is off by more than the lift itself. A
weekly switchback holdout is unbiased, but for a campaign this size (about one lead in seven) its interval is wide for
months: at s = 0.3 it is above zero in only a minority of runs even after 26 weeks (table above). **P4 failed**: the Welch interval covered the truth almost every time, so it is too cautious,
not too bold; the paired reading added after the run is narrower with the same estimate. The practical reading: a
small campaign's lift cannot be read from weekly totals in one business in a quarter; it needs a bigger split (more
weeks, or areas instead of weeks) or a narrower outcome. All synthetic; the simulator's shape is mine, not measured.

## Run it

```bash
# Java 17+ (Spark 4): e.g. brew install openjdk@21 && export JAVA_HOME=/opt/homebrew/opt/openjdk@21
uv sync
uv run python -m demand_lakehouse download        # 12 files, ~780 MB, into data/raw/
uv run python -m demand_lakehouse run             # bronze -> silver -> gold -> backtest -> report (about 6 min on an M2)
uv run python -m demand_lakehouse select          # GBT target choice on the validation window
uv run python -m demand_lakehouse investigate     # the negative-fare investigation
uv run python -m demand_lakehouse scaling         # stage times by cores and shuffle partitions
uv run python -m demand_lakehouse ci              # the eval gate: replay from the gold snapshot (no download)
uv run python -m demand_lakehouse demo            # paced walk-through of the recorded results (used for the video)
uv run python -m demand_lakehouse.marketing synth    # synthetic exports for the hotel, clinic and shop (data/marketing/)
uv run python -m demand_lakehouse.marketing report hotel 2026-11-16   # one weekly report, printed as markdown
uv run python -m demand_lakehouse.marketing all      # fault suite + backtest + sample reports -> results/, README, docs/
uv run python -m demand_lakehouse.marketing monday hotel 2026-11-16   # the Monday page: spend against data/marketing/budgets/hotel.yaml, results, what changed, what next
uv run python -m demand_lakehouse.marketing monday-acceptance        # spend-against-plan acceptance check -> results/monday_acceptance.json, README, docs/monday-reports.md
uv run python -m demand_lakehouse.marketing lift      # lift study + hotel_holdout fixture -> results/lift.json, README
uv run python -m demand_lakehouse.marketing acceptance   # per-client acceptance check -> results/client_acceptance.json, README
uv run python -m demand_lakehouse.marketing ci       # gate: 0 wrong figures, 0 crashes, results reproduce, plan rules hold, both acceptance checks pass (no Spark, no model)
uv run uvicorn demand_lakehouse.marketing.api:app    # per-client service; curl -H "Authorization: Bearer dl-demo-hotel" "localhost:8000/report.md?week=2026-11-16"
uv sync --group forecast                             # + chronos-forecasting[text] (torch; weights download on first use, ~1.5 GB)
uv run python -m demand_lakehouse.marketing forecast hotel 2026-11-16   # next week's leads per source with data/marketing/plans/hotel.yaml
uv run python -m demand_lakehouse.marketing forecast-eval               # no-plan backtest + plan test -> results/marketing_forecast.json, README
uv run pytest -q
```

## Mapping to Databricks

Nothing here ran on Databricks; this is how the pieces would map. The bronze, silver and gold tables are Delta tables,
so they become Unity Catalog tables. The silver rules become Delta Live Tables expectations (`expect_or_drop`, with
`expect_or_fail` for the monthly thresholds). `jobs.yaml` becomes a Databricks job with one task per key. The
`applyInPandas` many-models step and the MLlib model run unchanged on a cluster; MLflow would track the GBT runs
and the chosen target variant.

## Limitations

- One laptop in local mode, not a cluster. More cores did not make silver and gold faster here (see the scaling
  table). The times include the Delta writes and were not split by phase, so I have not isolated why the job does
  not scale on an 8 GB machine (memory pressure from 8 concurrent writer tasks in a 3 GB driver is my first suspect). A laptop is the wrong
  place to measure Spark scaling; the value here is the pattern. Gold is small (96k rows); Spark earns its keep in
  bronze and silver (46.5M rows).
- Taxi pickups are a proxy for travel demand, not bookings or prices; there is no price signal to optimise.
- One test window (12 weekly origins, Jul to Sep 2026) and one validation window (Apr to Jul 2026). Summer and the
  4 July holiday are in the test window; results on a winter window could differ.
- The GBT is trained once at the first test origin, not refit at every origin.
- The holiday list is hard-coded US federal holidays plus a few days around Thanksgiving and Christmas; no events,
  weather or airport schedules.
- The validation window chose the GBT target; GBT hyperparameters were not tuned.
- Marketing module: synthetic exports only, last-touch attribution by lead date (no view-through, no multi-touch, no
  lag between lead and sale), one week at a time, and a stale export is judged only by its last date. The honest
  report cannot tell a renamed column from a removed one; both are "failed", and a person decides.
- Lead forecast: one model size, CPU, synthetic series with no real pauses or promotions, so the plan test's truth is
  the actuals scaled by the item's factor. A sized item is a single level shift per source; a plan with two items on
  the same source in the same week gets two statements and I have not tested how the model combines them. In the
  plan test the model moved the median further than the item's size (-78% for -65%, +122% for +80%), which helped
  the pause and hurt the promotion; the statement height is not calibrated yet. Every call runs with the four
  options that text turns off (`cross_learning`, `symmetric_averaging`, `context_upsampling`, `trend_differencing`
  all `False`): passing text turns them off for every item in the call, not only the items with text
  ([chronos #561](https://github.com/amazon-science/chronos-forecasting/issues/561)), so with the defaults a plan on
  one source moved the others and the no-plan comparison was not like for like. The library's defaults are better
  without a plan (week-total WAPE 20.8% vs 23.4%); that is the price of a forecast that can take a plan. The week
  band adds daily quantiles, which overstates it. The size still has to come from a person: the module checks that
  it is there, not that it is right.

## Next steps

- Refit at each origin and add weather and event features (the obvious source of the remaining error).
- Reconcile the hierarchy properly (MinT) instead of bottom-up only.
- Prediction intervals (quantile GBT or conformal) so a pricing team sees the risk, not just the point.
- Run the same job on a multi-node cluster and measure shuffle cost as zones x days grows.
- Lead forecast: calibrate the plan statement's height against the plan test (the model over-moved by 1.2x and 1.5x)
  and show the no-plan figure beside every forecast that applies a plan.

## Data and licence

NYC TLC trip records are published by the NYC Taxi and Limousine Commission. Code: MIT.
