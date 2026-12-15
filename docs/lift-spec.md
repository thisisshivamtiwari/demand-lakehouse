# Spec: campaign lift against a holdout week (written 15 Dec 2026, before the first run)

The Monday page shows each campaign's leads (last touch) and the change against the week before. Neither is the
campaign's lift: the leads it brought that would not have come anyway. This step measures how wrong each reading is,
in a simulator where the truth is known, and adds a holdout reading to the page when a plan defines one.

## Simulator (`marketing/lift.py`)

One business sized like the made-up hotel: a base of leads from everything else (Poisson, about 9 a day, the same
slow 6-week seasonality as the synthetic exports) and one test campaign (about 1.6 leads a day from its clicks).
Each campaign lead is drawn once with a fixed chance `s` of being someone who would have come anyway (through brand
search, the website or a referral). Common random numbers: the same people exist in both worlds; with the campaign
off, the anyway-leads arrive through another source and the rest do not arrive. So the true lift for any week is
known exactly: campaign leads minus anyway-leads.

`s` is an assumption, not a finding, so the study runs s = 0, 0.3 and 0.6. 400 simulated runs per setting.

Three readings of "what did the campaign bring", each against the true average weekly lift:
- **last touch**: the campaign's own leads per week (the campaign row on the page);
- **launch week vs the week before**: total leads in the first week the campaign runs minus the week before (the
  page's week-on-week line, read as lift);
- **switchback holdout**: the campaign alternates on and off by week for W weeks (W = 4, 8, 16, 26); lift = mean
  weekly total leads in on-weeks minus off-weeks, with a 90% Welch interval.

## Predictions (fixed before the run; each is reported as held or not)

- P1: last touch is unbiased at s = 0 (|bias| < 5% of the true lift) and overstates by about s / (1 - s) otherwise
  (within 5 percentage points: +43% at s = 0.3, +150% at s = 0.6).
- P2: launch week vs the week before has an error (RMSE) larger than half the true lift at every s.
- P3: the switchback estimate is unbiased (|bias| < 10% of the true lift) at every s and W.
- P4: the switchback 90% interval covers the true lift in 85-95% of runs at W = 8, 16 and 26.
- P5: at W = 4 and W = 8 the interval's median half-width is larger than half the true lift (too wide to act on).

## The page

A plan file may name a holdout: `holdout: {campaign: social/summer-video, off_weeks: [...]}`. When it does and the
exports are verified for at least 2 on-weeks and 2 off-weeks up to the reporting week, the page adds the switchback
reading with its interval and the last-touch figure beside it, and says which one is lift. Otherwise it adds nothing.
A fixture (`data/marketing/hotel_holdout/`) is the hotel's exports with the summer-video campaign switched off in
alternate weeks by the same common-random-numbers rule (s = 0.3), so its true lift is known; it is checked in CI.

## Notes added after the first run

- 15 Dec 2026, first run: P1, P2, P3 and P5 held; **P4 failed**. The Welch interval covered the true lift in 98.8-100%
  of runs, not 85-95%: it is too wide, not too narrow. Likely cause: the on-weeks and the off-weeks each span the
  6-week season, which inflates the within-group variance, while alternating weeks cancel most of the season in the
  difference. The rule is not changed and P4 stays failed. Added after the run, outside the pass/fail rules: a paired
  reading (each on-week minus the off-week after it, t interval on the differences); same point estimate, narrower
  interval. The page keeps the Welch interval (the one specified; wide is the safe direction).
