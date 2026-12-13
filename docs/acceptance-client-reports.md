# Acceptance check: one weekly report per client (written 13 Dec 2026, before the first run)

The marketing module already builds an honest weekly report for one business from its exports. This step serves that
report to several clients from one service and adds forwarded dashboard screenshots as an input. It ships only if all
three checks below pass on the committed synthetic data. The rules are fixed here first and are not changed after
seeing the results; any change gets a dated note at the end of this file.

Data: the three made-up businesses in `data/marketing/` (hotel, clinic, shop). Note that the hotel and the shop both
have a campaign called `brand`, so a leak cannot be spotted by campaign name alone.

## 1. Every figure reconciles exactly to the exports

- Scope: 3 clients x the last 4 full weeks of the series (weeks starting 26 Oct, 2 Nov, 9 Nov, 16 Nov 2026) = 12
  reports, each fetched through the API with the client's key.
- A second, independent path recomputes every figure from the raw CSV files with the standard `csv` module and
  `Decimal` (no pandas, no shared code with the report): per campaign spend, clicks, impressions, leads, won, revenue;
  week totals; unattributed leads and revenue.
- Pass: every known figure in every report equals the recomputed value to the penny (or exactly, for counts); the
  totals equal the sum of the campaign rows; attributed leads + unattributed leads = every CRM lead created that week.
  0 mismatches.

## 2. No client ever sees another client's rows

- The client is taken from the API key only. The service has no parameter that names a client.
- Requests: each of the 3 keys asks for its report once normally, then tries to name each of the other 2 clients in
  three ways (a `client` query parameter, an `X-Client` header, a `client` field in a screenshot upload body) = 3 + 18
  requests. Plus: no key, an unknown key, and a key with a different letter case (3 requests, all must be 401).
- Pass: every 200 response is byte-identical to the report built directly from the key's own client folder, and every
  stored screenshot lands in the key's own client folder. 0 cross-client responses, 0 cross-client writes, 3/3 bad keys
  refused.
- Also: one client's export broken (search export deleted) leaves the other two clients' reports unchanged.

## 3. A screenshot reading is used only if it passes checks; otherwise the figure is unknown

A forwarded dashboard screenshot is read by a small vision-language model into six fields (week start, spend, clicks,
leads, cost per lead, revenue). The intake normalises the text (currency signs, commas, the string "None", common date
formats) and then runs fixed checks:

- C1 week: the week start read from the screenshot must equal the week the report is for; otherwise every figure from
  that screenshot is unknown.
- C2 cost per lead: spend / leads, rounded to 2 places, must equal the cost per lead read (to within 0.01); otherwise
  spend, leads and cost per lead are unknown.
- C3 revenue: revenue absent or empty is stored as null ("not on the screenshot"); a revenue equal to any other figure
  on the same reading is unknown.
- Clicks have no arithmetic check, so clicks from a screenshot are always reported as unknown ("unchecked"). Revenue
  that passes C3 is shown with the label "single read, no cross-check".

Two sets:
- A. The 48 real model readings from ai-lab's 12 Dec experiment (`ai-lab/2026-12-12-ad-report-numbers`: VisionPsy2-490M
  and VisionPsy2-850M, 24 synthetic screenshots each, with its truth file), copied in unchanged.
- B. Injected readings for the three clients for the week of 16 Nov 2026, built from the true totals: a clean reading,
  a messy-format reading (strings, currency signs, commas, "16 Nov 2026", "None"), and six faults: clicks copied into
  spend; revenue filled with spend when no revenue was shown; the week start written as an ISO date with day and month
  swapped; a leads figure with a digit dropped; a cost per lead from another week; revenue with two digits swapped.

Pass:
- Set A and set B: 0 wrong figures accepted (a figure is accepted when it is not unknown; wrong means it differs from
  the truth by more than 0.005, or is the string "None", or is a number where the truth is null), with one stated
  exception: the revenue digit swap in set B is a known blind spot (nothing on a single screenshot can check it) and is
  reported, not counted in the pass rule.
- Set B: every one of the 5 other faults leaves its bad figure unknown; the clean and messy readings of all 3 clients
  are accepted for spend, leads, cost per lead and revenue (0 false unknowns on set B).
- Set A: the false-unknown rate (right figures turned unknown by a check) is reported, with no target.

Out of scope: running the vision model itself in CI (its readings are committed data); a real ad platform, client,
or business; checking a screenshot figure against an export when both exist.

## Notes after running

- 13 Dec 2026, first run: checks 1, 2 and set B passed; **set A failed with 1 accepted wrong figure**. On
  `report-01-chat.png` (a report with no revenue), VisionPsy2-850M returned spend 3771 (the clicks total) and revenue
  1918.42 (the real spend). C2 made spend, leads and CPL unknown, but C3 only compares revenue with the figures as
  read, so the shifted revenue passed. The first run's summary is kept in `results/client_acceptance_first_run.json`.
  Change: a reading that fails C2 or C3 is not used at all (every figure unknown), which is how the ai-lab experiment
  flagged whole reports. The pass rules are unchanged; the run was repeated with this change.
