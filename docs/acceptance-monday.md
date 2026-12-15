# Acceptance check: spend against plan and the Monday one-page report (written 15 Dec 2026, before the first run)

The weekly report gives figures per source and per campaign, but it never says whether the money spent matches the
money planned. In an offline rehearsal (one made-up hotel, made-up exports) the week ran 80% over its plan and nothing
in the module said so; only a page written by hand on top of it did. This step adds a plan file per business, a
spend-against-plan check, and a command that prints the one page a client reads on Monday: spend against plan, results,
what changed, what next. It ships only if all five checks below pass on the committed synthetic data. The rules are
fixed here first and are not changed after seeing the results; any change gets a dated note at the end of this file.

Data: the three made-up businesses in `data/marketing/` (hotel, clinic, shop) and one made-up plan file each in
`data/marketing/budgets/`. Each plan's daily budget per platform is that platform's average daily spend over the
4 weeks before the check window (28 Sep to 25 Oct 2026; the window is the 4 weeks starting 26 Oct), rounded to the
nearest 5. The plans are not tuned to make any week over or under.

Statuses per platform for one week (tolerances from the plan file; defaults 10% over, 25% under):
- `unknown`: the platform's export is not verified for the week, so its spend is unknown. Never read as on plan.
- `no_plan`: money was spent on a platform the plan does not cover.
- `over`: spend > plan x (1 + over tolerance).
- `under`: spend < plan x (1 - under tolerance).
- `on_plan`: otherwise.

## 1. Plan and spend reconcile exactly

- Scope: 3 businesses x the last 4 full weeks (26 Oct, 2 Nov, 9 Nov, 16 Nov 2026) x 2 platforms = 24 rows.
- A second, independent path reads the plan YAML and the raw CSVs with `csv`, `yaml` and `Decimal` (no pandas, no
  shared code with the check) and recomputes planned spend (daily budget x days of the week the plan is active), actual
  spend, the difference, and the status.
- Pass: 24/24 rows equal to the penny, and 24/24 statuses equal.

## 2. Overspend and underspend are caught, and only where they happen

- For each business and platform, a copy of the exports where that platform's reporting-week (16 Nov) rows are scaled
  so the week's spend is the plan x k, for k in 0.5, 0.9, 1.0, 1.08, 1.12, 1.8 (1.8 is the rehearsal's case) = 36 cases.
- The expected status comes from the spend actually written (after rounding to pennies), by the independent path.
- Pass: 36/36 statuses right on the scaled platform, and 0 changes on the other platform's status.

## 3. Unknown spend is never on plan, and never drives a budget move

- Every export fault in the existing fault suite (stale, missing, renamed column, duplicate export, refund row, empty
  CRM, date format change, text in a cost cell) on all 3 businesses, week 16 Nov.
- Pass: whenever a platform's spend is unknown, its status is `unknown`, the total is unknown, the page prints
  "unknown" for it, and the page suggests no budget move. 0 exceptions, 0 crashes.

## 4. The weekly move rule fires only when its condition holds

- The plan's rule (as in the rehearsal): shift up to 20% of next week's budget on one platform to the campaign with the
  lower cost per lead, only if both campaigns there have 10 or more leads that week and both costs per lead are known.
- Scope: 3 businesses x 4 weeks = 12 pages.
- Pass: a move is suggested on exactly the pages where the independent path says the condition holds, always towards
  the lower cost per lead, never above the rule's maximum.

## 5. No number on the page that is not in the computed data

- Every number printed on the 12 pages of check 4 (money, counts, percentages) is matched against the values in the
  report, the plan check and the week-on-week comparison it was built from.
- Pass: 0 numbers on any page that cannot be traced to one of those values (dates and the rule's own constants, 10 and
  20%, are allowed). Text the page quotes rather than computes is removed before scanning: a source's reason string
  from the report, a logged change from the plan file, and the unit label "per £1".

## Notes added after the first run

(none yet)
