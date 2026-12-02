# Night-Out Curator

A localhost browser application for planning Phoenix/Tempe outings with a
tool-using LangGraph workflow. The current hybrid prototype and original Phase-0
baseline are both included; their commands and data modes are different.

## Prerequisites

- Python **3.13**, the tested runtime, with `pip` and virtual environment support.
- A modern browser such as Chrome, Edge or Firefox.
- Internet access for live venue discovery, hosted models, fonts, icons and map tiles.
- For real planning: credentials and model access for a supported LLM provider.
  The current tested setup is **Claude Haiku 4.5 on AWS Bedrock**.
- For reliable live discovery: a **Geoapify API key**. Public OpenStreetMap/Overpass
  is attempted without one, but service availability is not guaranteed.

No database, Node.js frontend build, or cloud deployment is required for the UI.
Credentials stay in the Python server, not in the browser.

## Quick Start: Localhost UI

Run from the repository root. On Windows PowerShell:

```powershell
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements-milestone2.txt
if (-not (Test-Path .env)) { Copy-Item .env.template .env }
```

Edit `.env` in your editor using the configuration below. **Do not overwrite an
existing populated `.env`.** It is ignored by Git; never commit it, put keys in
screenshots, or paste credentials into chat.

For Bedrock Haiku with one Bedrock API key and live venue discovery:

```dotenv
LLM_PROVIDER=bedrock_converse
LLM_MODEL=us.anthropic.claude-haiku-4-5-20251001-v1:0
AWS_REGION=us-east-2
AWS_BEARER_TOKEN_BEDROCK=YOUR_BEDROCK_API_KEY
AWS_ACCESS_KEY_ID=
AWS_SECRET_ACCESS_KEY=
AWS_SESSION_TOKEN=
GEOAPIFY_KEY=YOUR_GEOAPIFY_API_KEY
```

`us-east-2` is the region verified in this workspace. Use the region matching your
credentials and model access; a region mismatch can appear as an invalid-key error.
The template uses the verified region; change it to match your AWS account.

If AWS issued an **access-key pair**, leave `AWS_BEARER_TOKEN_BEDROCK` blank and
fill `AWS_ACCESS_KEY_ID` and `AWS_SECRET_ACCESS_KEY` instead. Temporary credentials
also require `AWS_SESSION_TOKEN`. Bedrock credentials are not an Anthropic API key.
Single quotes, double quotes, and unquoted values are supported by `python-dotenv`;
copy the exact credential without line breaks or a `Bearer ` prefix.

Get a venue-discovery key from [Geoapify MyProjects](https://myprojects.geoapify.com/).
Its free plan has usage quotas; check your account's current allowance. Requests
originate from the Python server, so key restrictions must permit server-side access.

Check configuration without invoking the model, then optionally send one small
real request to verify Bedrock authentication and structured output:

```powershell
.\.venv\Scripts\python.exe scripts/check_bedrock.py
.\.venv\Scripts\python.exe scripts/check_bedrock.py --invoke
```

The check reports key presence rather than values. `--invoke` and Real LLM runs can
incur AWS charges; confirm credit eligibility, expiry, model access and quotas.
Credits do not remove rate limits or guarantee zero out-of-pocket cost.

Start the UI:

```powershell
.\.venv\Scripts\python.exe run_ui.py --port 8765
```

Open **http://127.0.0.1:8765**. Keep the terminal running while using the browser;
stop the server with **Ctrl+C**. If that port is occupied, use `--port 8766` and
open http://127.0.0.1:8766. The server binds only to `127.0.0.1`; no public hosting
or deployment is needed. Restart it after changing `.env`. Existing process
environment variables take precedence over values loaded from `.env`.

These commands use the virtual environment directly, so PowerShell activation
is unnecessary. With an already-configured interpreter, use `python` instead of
`.\.venv\Scripts\python.exe`. Install `requirements-milestone2.txt` for the current
UI; `requirements.txt` preserves older baseline pins and should use a separate
environment if reproducing those exact versions.

On macOS/Linux:

```bash
python3 -m venv .venv
.venv/bin/python -m pip install -r requirements-milestone2.txt
test -f .env || cp .env.template .env
# Edit .env before starting the UI.
.venv/bin/python run_ui.py --port 8765
```

### Browser Test

The **Live provider** selector now supports Google Maps and Geoapify. A configured
`GOOGLE_MAPS_API_KEY` selects Google by default after server restart. Your existing
Maps demo key can be used for its supported test APIs; keep it separate from Gemini.
Select an outing date so Google hours are evaluated at the requested local time.
Google-source plans use Google walking routes; weather uses Open-Meteo when the outing is within its forecast window, with an explicitly labelled sample fallback.

Google price ranges and tiers are guidance, not exact meal quotes. A plan is
**provisional** (shown as a tentative plan) when nothing is contradicted but some
claims are unverified: stops, hours and travel pass, no stop is known to lack vegan
options, and the budget is not known to be exceeded. The result lists every
unverified claim in `uncertain` (for example "vegan options not verified; confirm with
the venue"), the exact-budget and dietary checks stay false, and it still counts as a
hard-constraint miss in metrics. A stop known to be non-vegan, known prices over the
budget, or failed hours/travel make the plan **unresolved**. Vegetarian indicators
never establish vegan suitability.
Page reading: venue pages are read up to 2 MB (many sites inline hundreds of KB of scripts before
any visible text; the old 200 KB cap cut the menu text off). `python3 scripts/check_pages.py` explains,
per venue, why a website yielded no diet or price evidence.

PDF menus: a menu linked as a PDF is read (first 8 pages, up to 8 MB, text only via `pypdf`);
scanned or image-only PDFs give no text and stay unverified.

Retries without extra model calls: when the Critic finds a better untried combination of checked venues,
the system applies it directly (marked `repaired`) instead of asking the planner again, which saves a full
planning call (about 10k tokens). Unverified vegan claims count as worse than unverified prices when
ranking alternatives. The planner prompt carries only decision facts (no URLs, addresses or quote text).

Skipped extraction: with a vegan diet required, a venue whose pages never mention vegan or plant-based dishes
is not sent to the model for extraction (it cannot support a vegan claim); it stays a listing-only candidate
with diet unverified. This roughly halves extraction calls (cost and latency). Enrichment runs 6 workers
by default (`ENRICHMENT_WORKERS`).

Evidence-first screening: when a vegan diet is required, the pages of up to 12 more candidates are fetched
without any model call, and those whose pages mention vegan or plant-based dishes (at most a few) are
added to the venues sent for extraction, so the result does not depend on which venues the shortlist
model happened to choose. Vegan claims still need a quote found in the page text.

Diet-aware discovery: when a vegan diet is required, Google discovery also runs a "vegan friendly"
search per stop type (one extra Places request each), flags those venues `diet_search_hit`, and the
shortlist prefers them, since diet-focused listings are likelier to publish menus we can verify.

Price-aware selection: each venue carries `fits_budget_share` (its exact price or the top of
its price guidance against an even share of the budget), which the shortlist and planner
prompts and the shortlist top-up use to prefer venues likely to fit. If a tentative plan
has a better untried combination among the checked venues, the planner gets another
attempt (within the retry limit) and is told what is still unverified; the best plan found
across attempts is kept, so a retry can never make the result worse. If a model proposes an
itinerary the Critic already rejected, the system swaps in the best untried combination of the
venues already checked (marked `repaired` in diagnostics) instead of trusting the repeat.
Before planning, the browser app compares the request text with the form (stops, vegan,
budget, party size, start time, cuisine) and stops with a plain list of disagreements;
pressing the button again plans with the form values. Every unsuccessful or tentative
run carries an `explanation` (headline, reasons, next steps), for example when no
vegan-verified venue exists for a stop. Both checks are rule based, not model based.
Google results use Google Maps attribution and links, not the OpenStreetMap panel.
Raw Google Places JSON export is disabled; CLI Google output is restricted to metrics
and check outcomes. No user photos or reviews are requested with the demo key.

1. Set the request and form constraints. Budget is a **maximum per person**:
  use $20/person for a $40 total budget for two people. Changing only the text
  does not automatically replace party size, stop count or every other form value.
2. Select dinner cuisine, time, dietary requirements and 1-4 ordered stops.
  Common cuisine names can be inferred from the request; the selector takes precedence.
3. Choose **Live listings**, an area/radius and a result limit. Click **Browse places**
  to inspect venues and sources without LLM calls.
4. Choose **Real LLM** and click **Plan evening**. Watch streamed stage progress;
  inspect Itinerary, Places, Activity and JSON, or download the displayed result.
5. Expand **Search and data options** for provider, mode, radius, atmosphere and transit controls. For deterministic no-LLM testing, choose **Mock**; this selects **Fixture catalog** automatically.

The initial saved result, if present, may use old fixture data and is explicitly
labeled. A high budget is a ceiling, not a premium-dining preference; explicitly
request upscale dining when desired. Missing price, hours or dietary evidence can
produce an **unresolved** plan. The browser has a three-minute planning timeout and a 95-second search timeout. Cancel signals cancellation to streamed planning. Stages and model waits share a two-minute planning deadline; native async calls are cancelled when possible. Already-submitted remote requests and blocking SDK operations may finish, but shared worker limits bound outstanding work.

### Optional Keys and Current Limits

For a small Google Maps demo-key versus Geoapify comparison, add a separate key
to the ignored `.env` (this is not Gemini's `GOOGLE_API_KEY`):

```dotenv
GOOGLE_MAPS_API_KEY=YOUR_GOOGLE_MAPS_DEMO_KEY
```

Then run the same Indian-restaurant requirement through both adapters:

```powershell
python scripts/compare_places.py --area tempe --cuisine indian --radius-m 5000 --limit 10 --party-size 2 --budget-pp 40
```

Use `--budget-pp 20` if $40 is the total budget for two people. This preliminary
comparison makes one search per provider, no LLM calls, and saves only timing and
field-coverage metrics to `artifacts/provider_comparison.json`, not raw Google
Places records. It does not switch the browser's provider or generate a plan.
Google uses text search plus an in-radius filter; Geoapify uses category search,
so rankings and counts are not directly a measure of accuracy. Missing credentials
stop the script before API requests. Demo-key quotas and field availability apply;
prices and vegetarian indicators do not establish an exact bill or vegan suitability.

Only one LLM provider is required. Other supported choices use `OPENAI_API_KEY`
with `LLM_PROVIDER=openai`, `ANTHROPIC_API_KEY` with `anthropic`, or `GOOGLE_API_KEY`
with `google_genai`. Set `LLM_MODEL` to a model currently accessible to your account.
Ollama requires a running local service and downloaded model rather than a hosted key.

`TRANSITLAND_KEY` is optional for the legacy transit tool's live mode; it is not
required for browsing venues or Haiku planning. Verified Valley Metro light-rail
and Tempe Orbit journey planning are not implemented in the browser yet.
Open-Meteo needs no key. Live runs fetch forecasts for supported dates; failures and dates outside the forecast window use a labelled sample that does not alter walking limits.
Walking uses straight-line estimates, not verified walking routes. Current
availability, party capacity, weekday-specific schedules, reservations and payments
are not verified. Live listings are bounded provider results, not an exhaustive
or independently verified business directory.

## Milestone 2 hybrid prototype

### Browser interface

Venue data is now selectable independently of the LLM. Live listings queries
Geoapify when `GEOAPIFY_KEY` is configured, otherwise public OpenStreetMap/Overpass.
Choose Tempe, Downtown Phoenix or the Phoenix/Tempe metro, a 2-30 km radius,
and up to 120 returned venues. Browse places makes no LLM calls and displays
names, addresses, listed hours, source links and retrieval time. Provider coverage
and limits mean this is not an exhaustive list of every business.
Live failures never silently select fixtures. Public endpoints can be unavailable;
configure a Geoapify key in the ignored `.env` and restart the UI server to use it.
Mock planning requires Fixture catalog. Live planning selects up to eight venues
for website enrichment; missing facts remain unknown and may prevent a valid plan.
Use `--live-discovery` with the CLI for the same source mode.

```bash
python run_ui.py --port 8765
```

Open http://127.0.0.1:8765 to edit the request, budget, party size, time,
atmosphere, walking limit and 1-4 ordered stops. Choose Real LLM to use the
configured server-side model, or Mock for a deterministic no-cost integration run.
The initial view displays the saved Bedrock run when available, explicitly labeled
as saved. New results expose itinerary, venue map, constraint checks, node activity
and downloadable JSON. Fixture mode uses offline annotations; live mode retrieves
provider listings and selected website evidence. Walking connections remain estimated;
the UI does not verify current availability or group capacity.

The server binds only to localhost, validates inputs, accepts one run at a time,
rejects foreign browser origins, and never serves `.env` or includes keys in its
configuration endpoint. Icons, fonts, Leaflet and OpenStreetMap tiles need internet
access. Test the UI boundary with `python -m unittest eval.test_ui -v`.

### AWS Bedrock Haiku

The local `.env` is ignored by Git. Set `LLM_PROVIDER=bedrock_converse`,
`LLM_MODEL=us.anthropic.claude-haiku-4-5-20251001-v1:0`, and `AWS_REGION` to
your enabled region (`us-east-2` is verified here; the template defaults to `us-east-1`). Fill either
`AWS_BEARER_TOKEN_BEDROCK` for a Bedrock API key, or `AWS_ACCESS_KEY_ID` and
`AWS_SECRET_ACCESS_KEY` for AWS IAM credentials. Temporary credentials also
require `AWS_SESSION_TOKEN`. Do not put credentials in chat or commit them.

```bash
python scripts/check_bedrock.py
python scripts/check_bedrock.py --invoke
python run_multi_agent.py --scenario examples/test1.json --max-attempts 2 --output artifacts/bedrock_flow.json  # 1-8 attempts, default 3
```

The first command only checks presence; `--invoke` sends one small request.
The graph then makes multiple real LLM calls for enrichment and planning.
Confirm credit eligibility and model access before invoking; credits do not
remove rate limits or guarantee that usage cannot incur charges. Venue data
remains offline unless explicitly enabled; a real LLM is independent of data mode.

The Phase-0 code below remains unchanged. The new prototype is a LangGraph workflow
with Discovery, Enrichment, Weather, Planner, Transit, and deterministic Critic nodes.
Only enrichment and planning invoke an LLM; specialist tool nodes are not independent
LLM agents. The critic can reject a proposal and request a bounded re-plan.

```bash
pip install -r requirements-milestone2.txt
python -m unittest eval.test_itinerary eval.test_multi_agent -v
python run_multi_agent.py --mock --scenario examples/test1.json
python -m eval.evaluate_multi --mock --repeats 3
python scripts/draft_milestone2.py
```

`--mock` performs deterministic integration tests, NOT LLM benchmarking. Without
`--mock`, configure an LLM provider as described below. `--live-web` fetches approved
bundled venue URLs; `--live-discovery` also permits HTTPS public websites linked by
the selected provider. Redirects are blocked; destinations are checked for private IPs,
responses are size-bounded, and requests have timeouts.
The prototype's `web_search` is only an official-URL lookup in the bundled catalog,
not a general search-engine integration. Offline page text is synthetic annotated
fixture content correlated with evaluation labels; it is not an independently captured
website dataset or evidence of current venue availability.

Scenario constraints may include `stop_types`, such as `["dinner", "dessert", "bar"]`.
The current prototype supports 1-4 explicitly requested stops. Legacy scenarios default
to dinner plus one after-stop. The schedule starts at the requested start time; each
next arrival adds the time spent at the previous stop (`dwell_hours`, legacy name
`stop_interval_hours`, default 2) plus the leg's travel time (Google Routes minutes when
verified, otherwise a walking estimate), and opening hours are checked at those arrival
times. If every candidate for a stop is definitely closed in that window, the run stops
early as impossible (`closed_at_requested_time`) instead of retrying; unknown hours never
count as closed. Weekday-specific fixture hours, reservations, party capacity, and
tax/tip are not yet modeled. All stops must satisfy a vegan request.
The pilot uses straight-line walking checks; unverified transit samples or estimates
cannot satisfy the verifier's transit constraint.

Results and node traces are saved in `artifacts/`. The pilot compares the graph with
two deterministic policies in mock mode, or greedy and single-call references in LLM
mode. The actual Phase-0 ReAct comparison remains a separate run. The two pilot datasets
are small authored scenario collections sharing one venue catalog, not public benchmarks.
No personal history is stored; evidence caching is in-memory and scoped to a runner.
Follow-up stakeholder approval, paired real-model evaluations, independent venue annotations,
human ratings, broader transit coverage, and alternative itineraries remain pending.

A tool-using AI agent that plans a two-stop night out (dinner, then one spot after) in the
Tempe / greater Phoenix area from a request in plain English. It respects real rules: budget per
person, dietary needs (vegan), open hours, and walkability.

This repo is the Phase-0 runnable baseline for a CSE 598 (Agentic AI) capstone. It is kept minimal
on purpose (one tool-using agent), so the full multi-agent project can measurably improve over it
(see [Roadmap](#roadmap)).

> Cost and keys: every data source is free and needs no credit card. The only paid part is the LLM,
> and even that has free, no-card options (Gemini Flash free tier, or local Ollama).

## Live comparison, human ratings and the results report

These commands measure the system against the milestone targets. Run them from the repository root inside the
project virtual environment, with the model and Google keys in `.env`. They call live services, so expect real
model and Google costs (a full run of 13 scenarios, 4 systems and 3 repeats is 156 runs; run one scenario first to measure the real cost and time).

```bash
python3 eval/compare_live.py                  # 13 live scenarios x 4 systems x 3 repeats, resumable
python3 eval/compare_live.py --only vegan_dinner_after --repeats 3   # a single scenario, repeated
python3 eval/compare_live.py --summarize-only # rebuild the tables from finished rows
python3 scripts/make_rating_sheet.py          # blinded sheet for human raters
python3 scripts/score_ratings.py rater1.csv rater2.csv rater3.csv
python3 scripts/make_factcheck_sheet.py --size 40
python3 scripts/score_factcheck.py artifacts/private/factcheck_sheet.csv
python3 scripts/make_report.py                # writes reports/results.md from measured numbers only
```

Systems compared (same model, same discovered venues, same referee):
`full` is this system; `single_call` is its planner prompt run once over the same evidence, with no Critic loop,
retries or repairs; `react` is a tool-using agent (list venues, read a venue page, weather) in one free-form pass;
`listing_only` is one model call over the Google listings alone. The scenarios are in `eval/live_scenarios.json`
and form two datasets: **standard** (7 everyday requests: vegan and non-vegan, 1 to 2 stops, Tempe and Mesa) and
**stress** (6 harder requests: three stops, a late hour, a high budget, downtown Phoenix with a vegan diet, and two
impossible requests that should be declined). Each scenario runs 3 times per system (`--repeats`), because model
output varies between runs. Differences between the full system and a baseline are shown with a 95% bootstrap interval
over scenarios (each scenario's repeats are averaged first), and are called "better" or "worse" only when the interval
excludes zero. Every run appends its conditions (model, outing date, scenario count, repeats, git commit) to
`artifacts/compare_live.conditions.json`. All systems run on the same outing date, which is why `--date` should be fixed
when a run is resumed on another day. The outing date defaults to the next Friday (`--date` overrides it).

Metric definitions (feasible scenarios unless stated):
- *hard-constraint satisfaction*: mean share of checks passed per run (structure, budget, dietary, hours, travel,
  cuisine when asked); a run with no plan scores 0.
- *valid-plan rate*: share of runs where every check passes. Unknown never counts as a pass, so the budget check
  needs an exact per-person price. *Valid excluding price evidence* leaves out only that check.
- *unflagged diet violations*: share of vegan runs whose plan has a stop with no vegan evidence that the plan did not
  flag as uncertain. Baselines flag nothing, so any unverified vegan stop counts.
- *claims evidenced or flagged*: every diet, price, hours and travel claim in a presented plan is evidenced (a
  verified fact), flagged (listed as uncertain) or unsupported; the rate is (evidenced + flagged) / all claims.
- *latency and cost*: end to end per request, including discovery and evidence collection. A baseline that
  consumes the full system's evidence is charged for collecting it.
- *infeasible abstention*: share of the impossible scenarios where no plan was presented.
- *mood, usefulness and factual accuracy* come from people (`docs/rating_protocol.md`).

Limits to state with any result: the referee shares its rules with the system's Critic, so the comparison shows what
the loop adds rather than independently auditing the rules; party capacity and live availability are not verified;
few scenarios and live data make small differences unreliable. Raw Google Maps content is never saved in result
files; `artifacts/private/` holds venue names for raters and is ignored by Git.

Demo walkthrough: `docs/demo_script.md`.

## What it does (the agent loop)

```
request -> Agent
             |- search_venues  (Geoapify / bundled)         candidate dinner + after-spots
             |- walk_route      (Geoapify / haversine)       is the hop walkable?
             |- transit         (Valley Metro / Transitland) or one short transit hop?
             |- weather         (Open-Meteo)                 patio vs indoor, conditions
           -> recommends a 2-stop plan -> objective constraint check (score)
```

## APIs used (all free, no credit card)

| Capability | Source | Free? | Card? |
|---|---|---|---|
| Venue discovery + dietary filter + walking routes | [Geoapify](https://www.geoapify.com/) | yes, 3,000/day | none |
| Public transit (bus/rail/streetcar) | [Valley Metro GTFS](https://www.phoenixopendata.com/) + [Transitland](https://www.transit.land/) | yes | none |
| Weather | [Open-Meteo](https://open-meteo.com/) | yes | none |
| LLM (default) | OpenAI | paid | yes |
| LLM (free option) | Google Gemini Flash free tier, or Ollama (local) | yes | none |

The baseline runs fully offline using bundled real Tempe data in `data/`, so no data-API keys are
needed to reproduce it. You only need one LLM provider. The `--live` flag switches the tools to the
real APIs.

### Scope: why Phoenix (for now)
The project is scoped to greater Phoenix because the free, no-card transit data (Valley Metro GTFS)
is regional. The venue and weather sources (Geoapify, Open-Meteo) are global, so the approach can
extend to any city by dropping in that city's GTFS feed, or by using Google Directions/Routes
transit (which covers any city but needs a billing account / credit card).

## Legacy Baseline Setup

For the current browser UI, use the Quick Start above. This section describes
the original Phase-0 baseline; its fixed two-stop prompt, older model examples
and dependency pins should not be confused with the current prototype.

```powershell
python -m venv .venv-baseline
.\.venv-baseline\Scripts\python.exe -m pip install -r requirements.txt
if (-not (Test-Path .env)) { Copy-Item .env.template .env }
```

Set exactly one LLM provider in `.env`:

| Provider | `.env` settings | Notes |
|---|---|---|
| OpenAI (default) | `LLM_PROVIDER=openai`, `LLM_MODEL=gpt-4o-mini`, `OPENAI_API_KEY=...` | paid, best quality |
| Anthropic | `LLM_PROVIDER=anthropic`, `LLM_MODEL=claude-3-5-haiku-latest`, `ANTHROPIC_API_KEY=...` | paid |
| Gemini Flash | `LLM_PROVIDER=google_genai`, `LLM_MODEL=gemini-2.0-flash`, `GOOGLE_API_KEY=...` | free tier, no card ([get key](https://aistudio.google.com/apikey)) |
| Ollama (local) | `LLM_PROVIDER=ollama`, `LLM_MODEL=llama3.1` | free, no card; run `ollama pull llama3.1` first |

Provider selection lives in [`src/llm.py`](src/llm.py) via LangChain's `init_chat_model`, so adding
another supported provider is just an env change.

Data-source keys are only needed for `--live`: set `GEOAPIFY_KEY` and `TRANSITLAND_KEY` (both free,
no card).

## Run

```bash
# Offline (bundled data, recommended for reproducing, no data keys needed):
python run_baseline.py --scenario examples/test1.json

# Live (calls the real free APIs, needs GEOAPIFY_KEY + TRANSITLAND_KEY):
python run_baseline.py --scenario examples/test1.json --live
```

- Input: a scenario JSON in `examples/` (request text + the hard rules). Two are provided:
  `examples/test1.json` and `examples/test2.json`.
- Output: printed to the console and saved to `examples/output_<name>.txt`.

## Evaluation

```bash
python eval/evaluate_batch.py     # runs all scenarios in eval/scenarios.json and prints scores
```

The scorer (`eval/evaluate.py`) checks each plan against ground-truth venue data and reports a 0 to 1
constraint-satisfaction score over budget, vegan, open-at-time, and walkable. This is the objective
metric the full system is meant to improve.

## Test case and expected output

Input (`examples/test1.json`): "Plan a night out for 4 near ASU Tempe Friday ~7pm, ~$40/person,
chill and walkable, one of us is vegan. Dinner + one spot after."

Expected: the agent finds a vegan-friendly, walkable, in-budget plan (for example
Pita Jungle then The Gelato Spot) and prints a constraint check. A valid plan scores 1.0. The exact
saved output is in `examples/output_test1.txt` (and `examples/output_test2.txt` for the second test).

## Regenerate the bundled data (optional)

```bash
TRANSITLAND_KEY=... python scripts/cache_samples.py   # refresh the weather + transit samples
```

## Known limitations

- The offline data in `data/` is a small curated snapshot of Tempe venues, not the whole city.
- `--live` needs the free `GEOAPIFY_KEY` and `TRANSITLAND_KEY` to be set.
- LLM output is not deterministic, so the exact plan can vary between runs.
- The free structured data has no price and lists opening hours only about 20% of the time, so the
  baseline estimates budget and mood rather than verifying them. Recovering these is a Phase-2
  feature (reading venue websites).
- Tested with Python 3.13 and the pinned versions in `requirements.txt`.

## Roadmap (how the full project beats this baseline)

| | Baseline (this repo) | Full project (Phases 2-4) |
|---|---|---|
| Agents | one ReAct agent | multi-agent (Discovery, Enrichment, Transit, Weather, Critic) on LangGraph |
| Price / hours / mood | not in free data, estimated | web-fetch enrichment reads each venue's own page |
| Verification | none | a Critic verifies the plan and asks for a re-plan |
| Metric | lower constraint-satisfaction | higher constraint-satisfaction |

## Attribution
Venue data (c) OpenStreetMap contributors / Geoapify (ODbL). Transit data (c) Valley Metro
(City of Phoenix Open Data) via Transitland. Weather by Open-Meteo. Keys are read from environment
variables and are never committed.

## Reliability and performance

Browsing has its own bounded capacity and stays available from another tab during planning. Stream heartbeats detect disconnected clients and stop downstream planning. HTTP/API clients share deadline-aware waits. Native async model calls are used where supported; blocking SDK calls have bounded shared workers. Failed calls include timing and error-class diagnostics; provider-reported token usage can be unavailable for failed or abandoned requests.

Live page extraction produces grounded menu-price estimates, never an exact verified per-person bill from an unquoted model number. Non-Google closing-hour extraction does not establish a dated opening schedule; those hours remain unverified. Fixture annotations remain available for deterministic evaluation. Alternative search examines at most 10,000 combinations in candidate order and honours cancellation; it may not find the global optimum.

Maps load on demand. Activity details and JSON are formatted when opened, and venue filtering is debounced. Forecast caching expires unused entries and holds at most 128 entries. Runtime verification is in `src/itinerary.py` and `src/audit.py`; `eval/` retains compatibility imports and comparison tools.
