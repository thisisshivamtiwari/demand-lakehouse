# STUDY: demand-lakehouse

Read this before an interview where this project might come up. All numbers are from `results/*.json` (runs on
15 Nov 2026 on an Apple M2 Mac with 8 cores and 8 GB, Spark 4.2.0 and Delta Lake 4.4.1 in local mode, Java 21; NYC TLC
yellow-taxi records Oct 2025 to Sep 2026).

## 1. The problem in one paragraph
Pricing and supply teams in travel and mobility forecast demand for thousands of location-day series. The model is
the small part. The large part is the pipeline: monthly raw files whose schema drifts, bad rows that must not reach
the model, a hierarchy (zone, borough, city) whose forecasts should agree, and a backtest that never uses the future.
A forecast built on a broken month or a leaky backtest looks good in a notebook and fails in production, and the
price or fleet plan built on it fails with it.

## 2. Design choices (and why)
- **Public taxi data as the stand-in.** 46.5 million real trips, a natural hierarchy (263 zones in 6 boroughs), real
  data problems, and a known strong baseline (weekly seasonality). It is a proxy for travel demand, not bookings.
- **Medallion layers on Delta Lake.** Bronze keeps raw rows in a canonical schema; silver is what passed the rules;
  gold is the modelling table. Each layer can be rebuilt from the one before. Delta gives ACID writes and
  `replaceWhere`, so re-running one month replaces exactly that month.
- **Read each monthly file on its own.** The files disagree on types (integers arriving as bigint) and columns
  (`request_source` appears from June 2026). Reading them together fails or silently widens types; reading each and
  mapping it to a canonical schema makes the drift visible and logged.
- **Expectations with three actions.** Drop (quarantine the row), fail (stop the run if a month's failure rate is
  above the threshold) and warn (count only). Thresholds apply per month so one broken file cannot hide in a year
  of good ones. Thresholds were written before the first run.
- **Zero-fill gold.** A zone with no pickups has demand 0. Without zero-fill, "lag 7 rows" is not "7 days ago".
- **Rolling-origin backtest, features only from the past.** A row is (series, origin, horizon). Same-weekday lags
  are taken at or before the origin (for horizons 8 to 14 that means two weeks back). A unit test builds a series
  where y equals the day number, so every feature names the day it came from.
- **Four methods, from trivial to global.** Seasonal-naive and a 4-week seasonal mean (baselines a forecaster must
  beat), a per-zone ridge regression trained with `applyInPandas` (the many-models pattern used for thousands of
  series on Databricks), and one global MLlib GBT for all zones (shares strength across series).
- **A level-relative target for the global model.** Trees cannot extrapolate. With a plain log target a single model
  has to learn every zone's level; with log(demand / 28-day level) it learns shape, which transfers across zones.
- **Validation chooses, test scores once.** The GBT target (plain log vs relative) was chosen on a validation window
  (origins 1 Apr to 17 Jun 2026) whose actuals stop where the test window starts (origins 1 Jul to 16 Sep 2026).
- **WAPE and MASE.** WAPE is total absolute error over total demand, so big zones dominate, which matches money.
  MASE scales each series by its own naive error, so small zones count equally. Reporting both shows who a model
  helps.
- **Deterministic Spark ML for the CI gate.** MLlib samples rows to pick tree split candidates, and the sample depends
  on partitioning. Training data is hash-partitioned into a fixed 8 partitions and sorted, so a 2-core GitHub runner
  reproduces the numbers from an 8-core laptop.
- **A Databricks-shaped job file.** `jobs.yaml` uses task_key, depends_on and max_retries, and a 60-line runner
  executes it with retries and a run log. It shows the orchestration idea without pretending to be Airflow.

## 3. Results
See the README tables (generated from `results/*.json`). The points to remember:
- Silver gate: the first amounts rule stopped Oct and Nov 2025 (Nov: 9.4% of rows had a negative fare). Card, cash,
  no-charge and dispute negatives were mostly exact mirrors of a positive trip (reversals: dropped). Flex-fare
  (payment type 0) negatives had no mirror (0 of 346,979 in Nov) and a median trip of 2.8 miles (real trips with a
  bad amount: kept and counted). Dropping them would have removed 8.3% of November's trips.
- Validation, zone level: GBT relative 11.4% WAPE vs plain log 14.6%; the 4-week seasonal mean was best (10.9%).
- Test, zone level: GBT relative 14.4% WAPE vs seasonal-naive 14.6%; MASE 0.81 vs 0.91.
- Borough and city: a direct GBT is worse than summing zone GBT forecasts (borough 13.7% vs 11.9% WAPE); the per-series
  ridge is best at the top levels (city 10.7% direct, 10.4% bottom-up).
- Full job run on the laptop (`results/run.json`): bronze about 112 s for 46.5M rows, silver about 106 s, gold 6 s, backtest about 2.3 min.

## 4. What I learned
1. **The data-quality gate earned its place on the first real run.** A rule I thought was obvious ("amounts are not
   negative") was wrong for one payment type, and only failing the run made me look.
2. **A strong seasonal baseline is hard to beat on volume.** Weekly seasonality explains most of taxi demand. The
   model's value showed up on MASE (small zones), not WAPE.
3. **Rankings move between windows.** The seasonal mean won validation; the GBT won test. With a gap of about one point,
   the honest claim is "comparable, with better small-zone accuracy", not "the model is better".
4. **Global tree models need scale-free targets.** Switching to a relative target cut validation WAPE from 14.6% to 11.4%.
5. **Bottom-up beats direct for tree models at the top of a hierarchy**, because a model of 1 or 6 series has almost
   nothing to learn from.

## 5. Failure modes I saw
- A month-level anomaly (flex-fare negative amounts) that a year-level rate would have hidden (1.3% over the year,
  8.3% in Nov 2025).
- Silent drift: a new column (`request_source`) from June 2026; integer columns stored as bigint.
- Trees under-forecast when the test level is outside the training range (direct city GBT with a plain log target).
- Holiday weeks: same-weekday lags carry a holiday into the following week's forecast.
- Spark ML results that change with core count, until partitioning was fixed.
- No speed-up from more cores on the laptop: silver and gold on 3 months took 46.6 s on 1 core and 57.1 s on 8.
  Cause not isolated (writes, not the rule checks; memory pressure is the first suspect).
- Spark at module import: building a `Column` needs a live session, so the rules are built in a function.

## 6. What I would do next
Refit at every origin; add weather and event features; MinT reconciliation; quantile or conformal intervals for
pricing risk; MLflow tracking of each run; and the same job on a multi-node cluster to measure shuffle cost.

## 7. Interview questions and answers
1. **Why Spark for 96k gold rows, and why no speed-up from more cores?** It isn't needed for gold. It is needed for bronze and silver (46.5M rows, schema
   mapping, rule checks, a zone-day aggregation), and the forecasting uses the patterns that scale (a global MLlib
   model, `applyInPandas` per series) so the same code runs on a cluster with 100k series. On one 8 GB laptop,
   8 cores were not faster than 1 for silver and gold; I would measure scaling on a real cluster, where executors
   have their own memory and disks, before claiming anything about it.
2. **How do you stop the backtest from leaking the future?** Every feature is computed at the origin, lags are chosen
   so the day used is at or before the origin, the GBT is trained only on labels up to the first test origin, and a
   unit test proves it on a series where each value is its own day number.
3. **Why did you change the data-quality rule after it failed? Isn't that moving the goalposts?** The rule's purpose
   was to remove reversals, which double count. The investigation showed the flex-fare negatives are not reversals:
   0 of 346,979 had a mirror trip. So the rule was wrong about the world. The new rule still drops reversals with the
   same threshold, and the flex-fare rows are still counted as a warning, so the anomaly stays visible.
4. **WAPE or MASE?** WAPE when the cost of error scales with volume (fleet, revenue); MASE to compare across series of
   different sizes. I report both because they disagree here: GBT barely beats naive on WAPE but clearly on MASE.
5. **Why did the global GBT do badly at city level?** One series: about 3,350 training rows, but each date appears once per forecast horizon
   (1 to 14 days), so they overlap heavily (corrected 18 Dec 2026: an earlier version said "a few hundred rows"). And trees cannot
   extrapolate beyond the training range. Summing zone forecasts is better; the per-series ridge is best there.
6. **How did you choose the model variant without overfitting to the test?** On a separate validation window whose
   actuals end where the test window starts. The choice and the rule are in `results/model_selection.json`.
7. **How does this map to Databricks?** Delta tables become Unity Catalog tables; the silver rules become Delta Live
   Tables expectations; `jobs.yaml` becomes a Databricks job; MLlib and `applyInPandas` run unchanged; MLflow would
   track the runs. None of it ran on Databricks; it ran on Spark and Delta locally.
8. **How is the pipeline idempotent?** Bronze writes each month with `replaceWhere`, silver and gold overwrite, and a
   test runs bronze twice and checks the row counts are unchanged.
9. **What makes CI reproduce the numbers?** The gold snapshot is committed; CI replays the backtest on Spark with fixed
   hash partitioning and seed, compares every metric with `results/backtest.json` within 0.002, and fails if the
   model stops beating seasonal-naive on zone MASE.
10. **What would you add for a pricing team?** Prediction intervals (pricing reacts to risk, not just the mean), event
    and weather features, a refit schedule with drift monitoring on the silver rule rates, and a dashboard of forecast
    error by zone so planners know where not to trust it.

## 8. Addendum (6 Dec 2026): the marketing reporting module

**Problem.** A marketing team gets a search-ads export, a social-ads export and a CRM export every Monday and turns
them into one report: spend, leads, won revenue, cost per lead, return on ad spend. The exports break in boring ways:
one was not refreshed, a column got renamed, a week was exported twice, a refund shows as a negative cost. A pipeline
that reads, coerces and sums never crashes on any of these; it prints a wrong number with the same confidence as a
right one. The client then makes a budget decision on it.

**Design choices.**
- A declared schema per source (raw column -> canonical name, date format, numeric columns) and a status per
  source (verified / stale / failed / missing) decided *before* anything is summed. This is the silver layer's
  expectations idea with one difference: a failing source does not stop the run, it makes the figures that depend
  on it unknown while the rest of the report still shows.
- Dependencies are explicit: spend needs both ad exports, leads and revenue need the CRM, CPL and ROAS need both.
  A total over a partly known set is unknown, never the sum of what happened to load.
- Unattributed revenue is a column, not a leak: CRM leads without a paid campaign are real money that ads do not
  explain, shown as such.
- Pandas, not Spark. The files are thousands of rows; the lakehouse earns its keep on tens of millions. Using the
  same repo makes the point that the discipline carries across sizes, the engine does not.
- Three businesses (hotel, dental clinic, bike shop) run through identical code, so nothing is hotel-specific.

**Results** (`results/marketing_faults.json`, `results/marketing_backtest.json`): 27 scenarios, 162 headline
figures. The plain pipeline prints 84 wrong figures in 24 scenarios and never crashes; the module prints 0 wrong, 96
unknown, 0 crashes. Backtest of attributed revenue one week ahead: 4-week ROAS x spend 16.1% pooled WAPE vs 28.9%
for last week's revenue; expected on synthetic data where leads come from clicks.

**Failure modes I saw.**
- The first draft counted leads from a CRM whose `value` column was renamed, because leads do not need `value`.
  I kept the whole source failed: a renamed column is a sign the export changed, and a person should look before
  any of it is trusted.
- A stale export is only detectable from its last date. An export refreshed on time but missing the last day of
  one campaign looks verified. The week-level check cannot see that; a per-campaign coverage check could.
- "Unknown" 96 times out of 162 reads badly in a demo. It is the right answer; the fix for the reader is the
  reason column, not fewer unknowns.

**Interview questions.**
1. *Why not fill a stale export with last week's numbers?* Because the report would then be a forecast dressed as
   an actual. If a forecast is wanted, it should be labelled as one, with the backtest's error next to it.
2. *Why does a renamed column fail the whole source rather than just the figures that use it?* A schema change is a
   signal the export changed in ways I did not check; the safe default is to trust none of it until someone looks.
3. *Where would Spark earn its place in this module?* Nowhere at this size. It would when the exports become
   click-level logs across hundreds of accounts, and then bronze/silver/gold and the same expectations apply.
4. *How is attribution done and what is wrong with it?* Last touch by the campaign on the CRM lead, at lead date.
   It ignores view-through, multi-touch, and the lag between lead and sale; the README says so.
5. *What would you add first for a real client?* Per-campaign coverage (days present in the week), a sale-date
   view of revenue beside the lead-date one, and a diff against last week's report so changes are explained.

## 9. Addendum (8 Dec 2026): next week's leads with the plan as input

**Problem.** The weekly report should say what to expect next week, and the plan changes that: ads paused for three
days, a promotion at the weekend. A forecast that ignores the plan is wrong on exactly the days the client cares
about; a forecast that takes a vague sentence and invents a size is wrong and looks confident.

**Design choices.**
- `amazon/chronos-3-small` on CPU, 7 days ahead per source, from the verified CRM only. If the CRM export is stale,
  failed or missing, the forecast is unknown like every other CRM figure; no series, no number.
- The plan is data, not prose: source, dates, size. A sized item is turned into a Chronos-3 `Statement` by
  `plan.statement`, using the sentence grammar the model's own reply reader parses ("a temporary negative level
  shift, occurring at 2 steps into the forecast window, returning to the previous baseline 5 steps into the forecast
  window, with a height about 65% of its recent level") and the same referents (`last`, `recent` = median of the
  last max(8, n/8) days). No LLM in the loop: the AI Lab experiment of 7 Dec showed the translator fills in a
  height when the text has none, so the only place a height can come from here is the plan.
- An item without a size is `unsized`: listed with the forecast, with the fix in the reason, and left out. The
  gate replays this rule in CI without the model: every unsized item has no statement, and in the plan test the
  unsized condition changed no day's median.
- Model optional (`uv sync --group forecast`), so CI stays torch-free; the fallback forecaster says in its method
  line that it has no band and did not use the plan, rather than silently dropping both.

**Results** (`results/marketing_forecast.json`; README tables):
- No-plan backtest, 45 windows, every call with the four options text turns off (see failure modes): week-total
  WAPE 23.4% for Chronos-3 vs 26.4% for the mean of the last four same weekdays; the 10-90% band held on 89.5% of
  days. The library's defaults (sources forecast jointly, symmetric averaging, upsampling, trend differencing)
  scored 20.8%, but a forecast with a plan cannot have them.
- Plan test, search pause (-65%, 3 days x 3 businesses): mean absolute error per day 3.56 with no plan, 1.33 with
  the sized item; band held 55.6% -> 100%. Forecast total 54 -> 12 against a truth of 22.
- Plan test, social promotion (+80%): the sized item made it worse, 3.33 -> 4.22 per day, band held 77.8% -> 33.3%.
  Forecast total 36 -> 80 against a truth of 62.
- In both events the model moved the median further than it was told: -78% for a -65% pause (54 -> 12) and +122%
  for a +80% promotion (36 -> 80). The no-plan promotion baseline was close (36 against an unscaled 34), so the
  error there is the statement's; the pause gained only because the no-plan forecast was far off.
- A sized item on one source changed no other source's daily median (largest change 0.0).
- Unsized items: flagged 6/6, largest change to any day's median 0.0.

**Failure modes I saw.**
- The first run of the statement builder put the value hint at `recent x factor`; the library reads a percentage
  statement as `last + change x recent`. The two differ when the last day is far from the recent median. Matched
  the library's reading and tested it.
- A size of `0%` parsed as "no size" because the regex demanded a sign; it is now a sized no-op with no statement.
- The seasonal-mean fallback's same-weekday indexing was off by one week in the first draft; a Monday-10/other-1
  fixture caught it.
- The truth in the plan test is made by scaling the actuals, so the sized condition is partly scored against the
  factor it was given. Even so, the statement does not move the forecast by what it was told: it moved the right
  days, but by 1.2 times the size for the pause and 1.5 times for the promotion. A report that applies a plan item should show the
  no-plan figure next to it until this is calibrated (e.g. scale the statement height by the backtested ratio).
- The first plan-test run compared unlike forecasts. `predict_df` defaults to `cross_learning=True` (a business's
  three sources forecast jointly) and ignores it for items with text, so adding a statement to search took search
  out of the joint forecast: the no-plan condition was joint, the sized one solo, and the hotel's social and
  unattributed forecasts also dropped (35 -> 28, 14 -> 7 for the week) with no statement on them. The 9 Dec fix
  (`cross_learning=False` in every call) was not enough: one social day still moved by one lead. The cause
  (10 Dec): passing text also turns off `symmetric_averaging`, `context_upsampling` and `trend_differencing` for
  every item in the call, against the docs' "for items with text". A two-series repro showed it and it is filed as
  [chronos #561](https://github.com/amazon-science/chronos-forecasting/issues/561). Now every call runs with all
  four off, so the conditions differ only by the statement: no other source moves (0.0), and the fair no-plan
  promotion baseline is 36, not 33, which makes the over-move 1.5x, not 1.8x.
- The plan test could not run on the first night: the 1.2 GB text encoder would not download (~20 KB/s). The
  forecast said "plan NOT applied" in its method line instead of quietly forecasting without the plan.

**Interview questions.**
1. *Why not let an LLM translate the plan text?* It did in the lab: with a size it was right, without one it
   invented a height and the band did not widen. A report cannot carry a number nobody gave it.
2. *Why a statement per item instead of a future covariate like planned spend?* Spend is a fine covariate when the
   plan is a budget; a pause or a promotion is an event with a size in leads, which is what the client knows. Both
   could be used; the statement path needed no retraining and no spend-to-leads model.
3. *What does the band mean for the week total?* Not much: daily quantiles were summed. A proper week band needs
   samples or the model's aggregation mode, which does not support text.
4. *What happens if two items hit the same source in the same week?* Two statements go in; I have not measured how
   the model combines them. It is in the limitations, and the test plans avoid it.
5. *Is Chronos-3 better than the naive forecaster here?* On synthetic series with a weekly pattern and mild
   seasonality, yes, narrowly: week-total WAPE 23.4% vs 26.4% (20.8% with the library's defaults, which a forecast
   with a plan cannot use). The plan test is mixed: the sized pause cut the error per day from 3.56 to 1.33, the
   sized promotion raised it from 3.33 to 4.22, because the model over-moves (1.2x and 1.5x the size). The naive forecaster cannot take a plan at
   all, so the fair claim is "it can use a plan, and needs calibrating before the number is trusted".

## 10. Addendum (13 Dec 2026): one weekly report per client, and forwarded screenshots

**What changed.** The weekly report is served to three made-up clients from one FastAPI service (`api.py`), the
client taken only from the API key, and a forwarded dashboard screenshot can be added as an input once a small vision
model has read it into JSON (`screenshots.py`). The acceptance check (`docs/acceptance-client-reports.md`) was written
and committed before the first run; `acceptance.py` runs it and the CI gate replays it.

**Design choices.**
- No parameter names a client, anywhere. The usual bug is a convenience field (`?client=`, a body field) that someone
  later trusts. If the service has nowhere to put a client name, there is nothing to forget to check. Extra body
  fields are ignored, not rejected, so a test can send one and see it has no effect.
- Reconciliation uses a second code path (`csv` + `Decimal`, no pandas, no shared helpers). Recomputing with the same
  code would only prove the code agrees with itself.
- Screenshot checks are arithmetic, not a second model: spend / leads = CPL, revenue must not equal another figure,
  the week must match. They cost nothing and need no network. Clicks have no check, so they are never used; that is
  stated in the report, not hidden.
- One failed check voids the whole reading. This came from the first run, below.

**Results** (README tables, from `results/client_acceptance.json`): 12 reports, 432 figures recomputed, 0 differ by a
penny; 21 requests with good keys (18 naming another client), 0 reached another client; 3/3 bad keys refused; a deleted
hotel export left the clinic and shop reports unchanged. Screenshots: 0 wrong figures used across 48 real model readings
and 21 injected ones (the blind-spot readings are counted separately); 15/15 injected faults held back; 0 false unknowns on
the clean and messy readings. VisionPsy2-490M: 96 of its figures used, all right; 850M: 56 used, all right, 31 wrong ones
held back, 14 right ones lost with voided readings.

**Failure modes I saw.**
- The first run failed the acceptance check. The 850M shifted every figure one place on one report (clicks into
  spend, the real spend into a revenue field the report did not have). C2 held back spend, leads and CPL, but C3
  compared revenue only with the figures as read, and the real spend was no longer among them. A figure-level rule
  assumed the errors were independent; they were not. Fix: a failed check voids the reading.
- The tests then found a second gap: an unreadable spend ("lots") made C2 "not checkable" rather than failed, so the
  revenue still passed. Unreadable now counts as failed.
- The blind spot stays: a single consistent misread (revenue with two digits swapped) passes, 3/3. Only another
  source (the CRM export, a second read) can catch that.

**Interview questions.**
1. *How do you stop one client seeing another's data in a reporting API?* Take the tenant from the credential and give
   the API nowhere else to take it from; then test it by trying every other way to name a tenant (query, header, body)
   and comparing each response with the report built straight from that tenant's own folder.
2. *Why reconcile with a second implementation?* A bug in a shared helper passes any test that reuses it. `Decimal`
   also rules out float rounding as the reason two numbers agree.
3. *Why not let a bigger model check the small model's reading?* It would cost money and latency and still not be
   ground truth. Arithmetic identities on the same screenshot caught every wrong figure here except a consistent
   single misread, and their misses can be listed in advance.
4. *Why void the whole reading when one check fails?* Because the errors are correlated: a model that misplaces one
   figure has often misplaced its neighbours. The run showed that directly, at the cost of 14 right figures held back.
