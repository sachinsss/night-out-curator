# Human rating protocol (mood fit and usefulness, target at least 4.0 / 5)

Purpose: measure whether the plans feel right and are worth following. Automatic checks cannot judge atmosphere
or taste, so people do.

## Setup
1. Run the comparison (`python3 eval/compare_live.py`). It writes `artifacts/private/plans.jsonl`.
2. Build the blinded sheet: `python3 scripts/make_rating_sheet.py`.
   - `artifacts/private/rating_sheet.csv` goes to raters. It has no system names and the plans are shuffled.
   - `artifacts/private/rating_key.csv` stays with the team. Identical plans from several systems appear once.
3. The files contain venue names from Google Maps. Keep them local: do not commit, post or share them.

## Raters
- At least 3 people who did not build the system, ideally people who go out in the Tempe area.
- Each rater fills the sheet alone, without discussing and without knowing which system made a plan.
- Give each rater the request text only (the sheet has it) and nothing about how plans were made.

## What to rate (1 to 5, whole numbers)
- **mood_fit_1to5**: does the plan fit the mood and setting the request asked for (chill, lively, special occasion,
  walkable)? 1 = clearly wrong vibe, 3 = acceptable, 5 = exactly right.
- **usefulness_1to5**: would this plan save you effort planning the night? 1 = useless or unsafe to follow,
  3 = a starting point, 5 = you would use it as is.
- **would_follow_yes_no**: would you actually go? Answer `yes` or `no`.
- **notes**: optional, one line on anything wrong (closed venue, wrong food, too far).
Rate from the plan and your own knowledge of the places. If you know a stop is closed or unsuitable, say so in
notes and score accordingly.

## Scoring
`python3 scripts/score_ratings.py rater1.csv rater2.csv rater3.csv` prints, per system, the mean mood fit, mean
usefulness and would-follow rate, and how closely raters agree (mean absolute difference and the share of pairs
within one point). A system meets the target when both means are at least 4.0.

## Reporting rules
- Report the number of raters, items and the agreement figures next to every mean.
- Report plans the system declined to give (no plan) separately; they are not rated.
- With few raters or items the means are indicative only. Say so.

# Factual accuracy audit (target at least 95%)

1. `python3 scripts/make_factcheck_sheet.py --size 40` draws a random sample of evidenced claims (vegan options,
   per-person price, opening hours) from the full system and the baselines.
2. For each row, open `where_to_check`, compare it with the claim and the quoted evidence, and enter `correct`,
   `incorrect` or `unclear` (the page changed or cannot be read).
3. `python3 scripts/score_factcheck.py artifacts/private/factcheck_sheet.csv` gives the accuracy over judged claims.
Report the sample size and the number of unclear and unchecked rows.
