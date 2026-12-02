# Night-Out Curator

**Plan a Phoenix or Tempe evening with evidence for the places, prices, diet, hours, and travel between stops.**

A local Python application with a browser UI and a LangGraph planning workflow. Choose 1-4 ordered stops, a maximum budget **per person**, an outing date, cuisine, dietary requirements, and walking/transit limits.

[Setup](#setup) | [Configuration](#configuration) | [Usage](#usage) | [Development](#development) | [Team contributions](#team-contributions)

**Repository:** [github.com/sachinsss/night-out-curator](https://github.com/sachinsss/night-out-curator)

## Setup

You need **Python 3.13 or 3.14** and a modern browser. The current application needs no Node.js, database, or frontend build. One dependency file, `requirements.txt`, covers the UI, CLI, supported model providers, and report scripts.

### Windows PowerShell

```powershell
git clone https://github.com/sachinsss/night-out-curator.git
cd night-out-curator
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
if (-not (Test-Path .env)) { Copy-Item .env.template .env }
.\.venv\Scripts\python.exe run_ui.py
```

### macOS / Linux

```bash
git clone https://github.com/sachinsss/night-out-curator.git
cd night-out-curator
python3 -m venv .venv
.venv/bin/python -m pip install -r requirements.txt
test -f .env || cp .env.template .env
.venv/bin/python run_ui.py
```

Open **http://127.0.0.1:8765**. Keep the terminal running; stop with **Ctrl+C**. These commands use the virtual environment directly, so activation is optional. If you already cloned the repository, start from the virtual-environment step.

**Try it without API keys:** expand **Search and data options**, select **Mock**, and click **Plan evening**. Mock automatically selects **Fixture catalog** and makes no model or live venue requests. The bundled venue evidence is synthetic test data, not current business information. Optional fonts, icons, and map tiles may still use the internet.

## Configuration

For real planning, edit the local `.env` created from [.env.template](.env.template), then restart the server. Configure **one** model provider. Keep `.env` private; the copy commands above preserve an existing file.

The template uses AWS Bedrock:

```dotenv
LLM_PROVIDER=bedrock_converse
LLM_MODEL=us.anthropic.claude-haiku-4-5-20251001-v1:0
AWS_REGION=us-east-2
AWS_BEARER_TOKEN_BEDROCK=your_bedrock_api_key
```

Use a region and model enabled for your AWS account. For IAM credentials, leave the bearer-token field empty and set `AWS_ACCESS_KEY_ID` and `AWS_SECRET_ACCESS_KEY`; temporary credentials also need `AWS_SESSION_TOKEN`.

| Service            | Configuration                                                            | When needed                                                                                |
| ------------------ | ------------------------------------------------------------------------ | ------------------------------------------------------------------------------------------ |
| AWS Bedrock        | `LLM_PROVIDER=bedrock_converse`, `LLM_MODEL`, AWS credentials and region | Real planning with Bedrock                                                                 |
| OpenAI             | `LLM_PROVIDER=openai`, `LLM_MODEL`, `OPENAI_API_KEY`                     | Alternative model provider                                                                 |
| Anthropic          | `LLM_PROVIDER=anthropic`, `LLM_MODEL`, `ANTHROPIC_API_KEY`               | Alternative model provider                                                                 |
| Gemini             | `LLM_PROVIDER=google_genai`, `LLM_MODEL`, `GOOGLE_API_KEY`               | Alternative model provider                                                                 |
| Ollama             | `LLM_PROVIDER=ollama`, `LLM_MODEL`                                       | Local model; requires a running Ollama service and downloaded model                        |
| Google Maps        | `GOOGLE_MAPS_API_KEY`                                                    | Google live venues and walking/transit routes; enable the required Places and Routes APIs  |
| Google map preview | `GOOGLE_MAPS_EMBED_KEY`                                                  | Optional route-map embed; restrict this browser-visible key by API and referrer            |
| Geoapify           | `GEOAPIFY_KEY`                                                           | Alternative live venue discovery; public OpenStreetMap/Overpass is attempted without a key |
| Open-Meteo         | No key                                                                   | Live weather within the supported forecast window                                          |

The Google Maps key and Gemini key are separate settings. A configured Maps key selects Google by default; the UI also lets you choose Geoapify/OpenStreetMap. Browsing venues does not call an LLM, but live data providers can have quotas or charges. Real planning can incur model charges.

For Bedrock, check configuration without sending a model request:

```powershell
.\.venv\Scripts\python.exe scripts/check_bedrock.py
```

Add `--invoke` only to test a real model request. On macOS/Linux, use `.venv/bin/python` in place of the Windows interpreter path.

## Usage

1. Enter the outing request and match the form values to it. **$40 total for two people means $20 per person.**
2. Select the date, start time, ordered stops, cuisine, vegan requirement, and maximum walk per hop.
3. Under **Search and data options**, choose the model/data mode, live provider, search radius, atmosphere, and transit preference.
4. Use **Browse places** to inspect listings, or **Plan evening** to run the planner.
5. Inspect **Itinerary**, **Places**, **Activity**, and **JSON**. Use **Cancel** to stop waiting, or **Plan fresh** to bypass a saved result. Raw Google Maps content is excluded from JSON export.

The workflow is **Discovery > Enrichment > Weather > Planner > Transit > Critic**. The critic checks the proposal and can request a bounded retry. Enrichment and planning use the model; the other stages use tools or rules. Empty or malformed proposals can be recovered from discovered candidates and must still pass verification.

| Result                      | Meaning                                                                                                                                        |
| --------------------------- | ---------------------------------------------------------------------------------------------------------------------------------------------- |
| **Valid**                   | All implemented checks pass against the available evidence. This does not verify reservations or party capacity.                               |
| **Tentative / provisional** | Structure, hours, cuisine, and travel pass, but price or dietary evidence remains uncertain. Confirm the flagged claims.                       |
| **Unresolved**              | The app cannot verify a complete itinerary, encounters a known conflict, or cannot complete the run. See the explanation and Activity details. |

### Limits

- Listing prices and menu-derived estimates are guidance, not an exact bill. Tax, tip, availability, and party capacity are not verified. Vegetarian listings alone do not establish vegan suitability.
- Google-source plans use Google Routes when available. Other walking connections use straight-line estimates; bundled transit samples are unverified. Live provider coverage is bounded and not exhaustive.
- Missing website evidence stays unknown. Non-Google closing-hour extraction alone cannot establish a dated opening schedule. Image-only PDFs may yield no menu text.
- Live weather falls back to a labelled sample when unavailable or outside the forecast window. Sample weather does not change walking limits.
- Planning has a two-minute backend budget and a three-minute browser timeout. Native async calls support cancellation where available; already-submitted remote requests or blocking SDK work may still finish. Shared worker pools bound outstanding work.
- Identical eligible live plans can be reused for 15 minutes. Use **Plan fresh** to bypass the cache. Alternative search is bounded and does not guarantee a global optimum.

## Development

Run these commands with your virtual-environment interpreter (or `python` after activating it).

```bash
# Browser UI; use another port if 8765 is occupied
python run_ui.py --port 8765

# Deterministic CLI demo: no model calls or live venue requests
python run_multi_agent.py --mock --scenario examples/test1.json

# Real-model CLI with live Google discovery/routes (configured keys required)
python run_multi_agent.py --live-discovery --venue-provider google --scenario examples/test1.json

# Original ReAct baseline: calls the configured model, uses fixtures by default
python run_baseline.py --scenario examples/test1.json

# Automated tests
python -m unittest discover -s eval -p "test_*.py"
```

Mock tests exercise integration behavior; they are not measurements of model quality. The independently maintained evaluation suite lives in `eval/`. Runtime verification lives in `src/itinerary.py` and `src/audit.py`.

For model comparisons and reporting:

```bash
# Live comparison: full system and three baselines; incurs provider usage
python eval/compare_live.py

# Generate the results report from measured artifacts
python scripts/make_report.py
```

See [the demo script](docs/demo_script.md), [rating protocol](docs/rating_protocol.md), and [preliminary Milestone 2 draft](reports/milestone2_draft.md). Generated artifacts and historical drafts are evidence of their recorded runs, not proof of current venue conditions or current test results.

| Path                                    | Purpose                                                                             |
| --------------------------------------- | ----------------------------------------------------------------------------------- |
| `run_ui.py`, `ui/`                      | Local HTTP server and browser interface                                             |
| `src/`                                  | Planner, provider adapters, evidence, verification, caching, and execution controls |
| `run_multi_agent.py`, `run_baseline.py` | Current planner and original baseline CLI entry points                              |
| `eval/`                                 | Scenarios, tests, baselines, and evaluation tooling                                 |
| `data/`, `examples/`                    | Bundled fixtures and sample requests                                                |
| `scripts/`, `artifacts/`, `reports/`    | Diagnostics, recorded runs, and report tooling                                      |

### Troubleshooting

| Problem                              | What to check                                                                                                                                                 |
| ------------------------------------ | ------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| Missing module                       | Install `requirements.txt` using the same virtual-environment interpreter used to start the app.                                                              |
| Port already in use                  | Start with `python run_ui.py --port 8766` and open the matching address.                                                                                      |
| Credentials or model access rejected | Check model, region, credentials, enabled APIs, and quota. Restart after editing `.env`; existing process environment variables take precedence.              |
| Live discovery unavailable           | Check the selected provider and key. Public Overpass may be unavailable; fixture mode is the reproducible fallback you select explicitly.                     |
| No verified itinerary                | Read Activity and the explanation. Missing evidence is different from a known constraint violation; the app does not turn unknown facts into verified claims. |

## Team contributions

The table identifies completed work and supporting evidence. Contributions are assessed by **substance, quality, and demonstrated ownership**, not commit counts or lines of code. Pair programming, shared commits, and work outside GitHub should be identified with supporting artifacts where available. Historical prototypes are labelled separately from the current Python application.

| Student name                          | GitHub username                                               | Specific contributions                                                                                                                                                                                                                                                                                                                                                                                                                            | Supporting evidence                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                             |
| ------------------------------------- | ------------------------------------------------------------- | ------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- | ------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| **Sachin Shivanand Shankarikoppa**    | [sachinsss](https://github.com/sachinsss)                     | Built the original baseline and first hybrid multi-agent planner with a localhost UI. Added Google Routes walking/transit selection for ORBIT, light rail, and bus; redesigned the route UI and map embed. Integrated team branches and cleaned up the feature branch.                                                                                                                                                                            | [PR #7](https://github.com/sachinsss/night-out-curator/pull/7); [baseline `d23c0a9`](https://github.com/sachinsss/night-out-curator/commit/d23c0a9), [planner/UI `9282a91`](https://github.com/sachinsss/night-out-curator/commit/9282a91), [transit `046b3cd`](https://github.com/sachinsss/night-out-curator/commit/046b3cd), [UI inputs `6eee17e`](https://github.com/sachinsss/night-out-curator/commit/6eee17e), [cleanup `a448d6a`](https://github.com/sachinsss/night-out-curator/commit/a448d6a). Files: [Google adapter](src/google_maps.py), [UI](ui/app.js), [theme](ui/theme.css), [server](run_ui.py).                                                                                                                                                                                                             |
| **Naga Sai Rama Srikar Vinjanampati** | [srikar06-dev](https://github.com/srikar06-dev)               | Implemented live-run reliability and evidence checks: page/PDF reading, vegan-first screening, tentative plans, bounded retries, and route-adjusted scheduling. Added weather walking limits, metro discovery, evidence panels, menu-price estimates, and saved-result caching. Built the evaluation harness with three baselines, claim auditing, datasets, bootstrap intervals, and report generation; carried out live runs and smoke testing. | [PR #2](https://github.com/sachinsss/night-out-curator/pull/2); [reliability `201edcd`](https://github.com/sachinsss/night-out-curator/commit/201edcd), [scheduling `8308b23`](https://github.com/sachinsss/night-out-curator/commit/8308b23), [PDF evidence `52e145a`](https://github.com/sachinsss/night-out-curator/commit/52e145a), [weather/metro `7a3c1ad`](https://github.com/sachinsss/night-out-curator/commit/7a3c1ad), [cache `8751f4d`](https://github.com/sachinsss/night-out-curator/commit/8751f4d), [evidence UI `04b334b`](https://github.com/sachinsss/night-out-curator/commit/04b334b), [evaluation `0effc5b`](https://github.com/sachinsss/night-out-curator/commit/0effc5b), [report tooling `9cb86e2`](https://github.com/sachinsss/night-out-curator/commit/9cb86e2); [recorded artifacts](artifacts/). |
| **Sri Sai Chetana Reddy J**           | [srisaichetanareddyj](https://github.com/srisaichetanareddyj) | Fixed OpenStreetMap discovery returning prematurely inside the venue loop and returning nothing for empty results; added regression coverage. Added per-person budget tests and corrected pilot request wording to match `budget_pp`. Submitted the fixes through PRs #3-#6.                                                                                                                                                                      | [Merged PR #6: All fixes](https://github.com/sachinsss/night-out-curator/pull/6); [empty-result fix `65d05ac`](https://github.com/sachinsss/night-out-curator/commit/65d05ac), [budget tests `3cd1c3f`](https://github.com/sachinsss/night-out-curator/commit/3cd1c3f), [scenario wording `bdab07b`](https://github.com/sachinsss/night-out-curator/commit/bdab07b). Files: [discovery](src/discovery.py), [discovery tests](eval/test_discovery.py), [itinerary tests](eval/test_itinerary.py), [pilot scenarios](eval/pilot_scenarios.json).                                                                                                                                                                                                                                                                                  |
| **Vivek Vidyadhar Kamath**            | `vivek`                                                       | Designed and produced poster layouts, graphics, and UI screenshots. Wrote project documentation and report drafts, and performed manual system testing outside the codebase. This ownership is team-reported; poster assets were preserved in shared repository history before cleanup.                                                                                                                                                           | [Historical poster sources and assets](https://github.com/sachinsss/night-out-curator/tree/21b04c517ff13f0c1e42d072fddcd4765d004e52/poster), [24x36 poster export](https://github.com/sachinsss/night-out-curator/blob/21b04c517ff13f0c1e42d072fddcd4765d004e52/poster/Poster%2024x36%20in%402x.png), [report draft](reports/milestone2_draft.md). Final poster PDFs, `CSE598_Milestone2_Group15_Report.pdf`, and the capstone proposal are separately submitted artifacts.                                                                                                                                                                                                                                                                                                                                                     |
| **Sushanth Urubailu Vasudeva**        | [SushanthOO7](https://github.com/SushanthOO7)                 | Built the earlier workflow and TypeScript/React prototype, including Google service integrations, caching, UI, and tests (historical PR #1). Merged the team's transit/UI branch into main. Improved the current Python app's planner recovery, failure explanations, evidence verification, async execution, bounded workers, cancellation, timeouts, caching, and UI rendering.                                                                 | [Earlier workflow PR #1](https://github.com/sachinsss/night-out-curator/pull/1), [prototype `9c38a96`](https://github.com/sachinsss/night-out-curator/commit/9c38a965fb8b59df13a5270d98aaf81ada6fc643), [PR #7 merge `a70e5c2`](https://github.com/SushanthOO7/night-out-curator/commit/a70e5c2067877cd3687d0cf66547dfd164fb5ad3), [reliability PR #8](https://github.com/sachinsss/night-out-curator/pull/8), [implementation `51160a2`](https://github.com/sachinsss/night-out-curator/commit/51160a202ffa36ad7c4bcc3a20103c388dec37af). Files: [execution controls](src/runtime.py), [planner](src/multi_agent.py), [verification](src/itinerary.py), [failure explanations](src/explain.py), [server](run_ui.py), [UI](ui/app.js).                                                                                          |

## Data attribution

Venue listings: Google Maps or OpenStreetMap contributors / Geoapify, depending on the selected provider. Google routing: Google Routes. Weather: Open-Meteo. Legacy transit samples: Valley Metro data via Transitland. Provider attribution and export restrictions remain applicable to live results.
