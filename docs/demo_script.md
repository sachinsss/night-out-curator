# Demo script (about 6 minutes)

Setup before the demo: `source .venv/bin/activate`, `.env` has the model and Google keys, `python3 run_ui.py`,
open the printed localhost address. Pick a start time in the future and set the data mode to live.

1. **The problem (30 s).** Planning a night out means checking diet, budget, opening hours and travel at once, and
   most tools state those things without checking them.
2. **A normal request (90 s).** Enter: "Plan a night out for 4 friends near ASU Tempe around 7pm, about $40 per
   person, chill and walkable, one of us is vegan. Dinner plus one spot afterwards." Run it. Point out the stops,
   arrival times that include travel, and the quoted vegan evidence.
3. **Honest uncertainty (60 s).** Show the flagged items on a tentative plan, for example "Exact price per person
   is not verified". Say: the system never presents an unverified claim as fact.
4. **Mismatch check (45 s).** Type "dinner and drinks" but leave the after-stop on dessert. The form warns before
   running. Confirm to continue.
5. **Impossible request (45 s).** Set the budget to $8. The system explains why no plan is possible and what to
   change, instead of inventing one.
6. **Retry limit (30 s).** Show the planning-attempts dropdown and the attempts counter.
7. **The comparison (90 s).** Show `artifacts/compare_live_summary.md`: full system versus one-call, tool-agent and
   listing-only baselines, with hard-constraint score, valid-plan rate, unflagged diet violations, evidenced-claim
   rate, latency and cost against the targets.
8. **Limits (30 s).** Say plainly: exact prices are rarely published, so live plans are often tentative; party
   capacity is not verified; hours and routes come from Google at planning time.

Fallback if the network or model is down: run in fixture mode (`--mock`) and say that it is a deterministic
integration check, not a model result.
