# Hiking Planner — project context for Claude Code

## What this is

A Pydantic-AI agent that turns natural-language hiking requests into a structured day-hike
plan for Switzerland, using live weather, Swiss public transport and trail REST APIs, with
retries and fallbacks for reliability. Portfolio/CV project.

Full scope, inputs, outputs and success criteria: `SCOPE.md`.
Evaluation cases (16, property-based checks): `evals/cases.yaml`.

## How to work with me

- I'm learning to build LLM agents. My background is traditional ML (object detection with
  YOLOv7/v8, NLP feature engineering, clustering, recommendation systems) and software
  engineering. Explain each step in detail and relate new concepts to traditional ML where
  it helps (e.g. tools ≈ data loaders, output schema ≈ label space, evals ≈ validation set).
- Go one roadmap step at a time. Explain what and why before running commands, and stop
  at the end of each step so I can review.
- Ask before installing anything system-wide.

## Environment

- macOS (Intel), zsh. Homebrew available.
- Anaconda is installed: make sure no conda env is active (`conda deactivate`) when working
  here; uv manages Python and the venv.
- uv installed in `~/.local/bin`.
- GitHub repo `mariajbp/hiking-agent` (remote over SSH). Commits use the GitHub no-reply
  email (repo-local git config) so the personal email stays private.
- Timezone Europe/Zurich.

## Stack and decisions so far

- Python 3.12, uv, src layout: `src/hiking_planner/` with `config.py`, `models.py`,
  `agent.py`, `api.py`, `clients/{weather,transport,trails}.py`; tests in `tests/`.
- Runtime deps: `pydantic-ai-slim[<provider>]`, httpx, pydantic-settings, python-dotenv,
  pyyaml. Dev: pytest, pytest-asyncio, respx, ruff, pre-commit, ipykernel. Add FastAPI,
  tenacity, Langfuse, Sentry only in the steps that need them.
- Config via pydantic-settings, env prefix `HP_`; field `llm_model` (not `model`, which
  clashes with Pydantic's `model_` namespace). `load_dotenv()` so Pydantic AI finds the
  provider API key. Model ID string like `anthropic:<model>`.
- Agent uses `defer_model_check=True`; tests set `models.ALLOW_MODEL_REQUESTS = False` and
  use `TestModel` / `FunctionModel`.
- v1 is **single-turn**: missing inputs get defaults recorded in `assumptions`; no
  clarifying questions (v2).
- Output `HikePlan` (built in step 4): out_of_scope, trail, outbound, return,
  last_viable_return, weather, verdict (`go`/`caution`/`no_go`), assumptions, warnings.
- Multilingual (EN/FR/DE): prompts and docstrings in English; free-text fields in the
  request's language; enums stay English; never translate station/trail names; inject
  today's date (Europe/Zurich) in the system prompt. Language check in evals with
  `lingua-language-detector`.
- Data sources: Open-Meteo (weather, incl. sunrise/sunset), transport.opendata.ch
  (`/v1/locations`, `/v1/connections`), trails via geo.admin.ch: SwitzerlandMobility
  layer `ch.astra.wanderland` (route stages titled "Name (Start - End)") plus the
  `profile.json` elevation service (distance, ascent, highest point). Verify current
  endpoints before coding.
- Decided 2026-10-17: **not** OSM Overpass. The public endpoints were all down (502/500/504)
  and overpass-api.de asks automated users to self-host.
- Difficulty: swisstopo `ch.swisstopo.swisstlm3d-wanderwege.hikingtype` is only set for
  `Alpinwanderweg`, so it gives a reliable T4+ flag (`Trail.alpine`) but cannot separate
  T1 from T2–T3. That split is an estimate from highest point and steepest 200 m stretch
  (step 4), stated in `assumptions`. Measurements in `notebooks/03_explore_trails.ipynb`.
- Gotchas: transport.opendata.ch coordinates use x = latitude, y = longitude. geo.admin
  queries work in LV95 (`sr=2056`). All datetimes are timezone-aware (`config.ZURICH`).
- Reliability: `ModelRetry` for model-correctable errors; HTTP retries with backoff
  (Pydantic AI's tenacity transport or tenacity directly); `FallbackModel` for LLM provider
  outages; degraded results + warnings when a data API is down.
- Clients return small Pydantic models, never raw JSON.

## Roadmap

1. ✅ Define MVP and eval cases (`SCOPE.md`, `evals/cases.yaml`)
2. ✅ Project setup: uv, deps, config, ruff/pytest/pre-commit, smoke tests, push to
   GitHub. Real-LLM smoke test (`pytest -m llm`) skips until `ANTHROPIC_API_KEY` is in `.env`.
3. ✅ API clients (notebooks in `notebooks/`, async functions + respx tests)
4. ✅ Pydantic models (`models.py`): LLM chooses, code computes (walking time, difficulty,
   hike times, weather window); validators enforce safety rules and trigger LLM retries
5. ✅ Agent (`agent.py`, `planning.py`): tools `search_trails`, `check_trail`; output function
   `final_plan` builds `HikePlan` from stored tool results, so the LLM only chooses and writes
   text. Verdict computed in code. No real-LLM key yet: runs use `FunctionModel`
6. ⏳ **Reliability: retries and fallbacks** — next
7. Tests with respx + TestModel, incl. mocked weather scenarios (`mock_weather` in cases)
8. Observability: Langfuse (OpenTelemetry) + Sentry
9. FastAPI `POST /plan`
10. Docker (multi-stage, uv) + GitHub Actions (lint → test → build)
11. Evals: hard-check functions for the vocabulary in `evals/cases.yaml`, 3 runs per case,
    Langfuse dataset, iterate on prompt/tools

## Possible addition

Add one standard German case to `evals/cases.yaml`, e.g.
"Leichte Wanderung von Fribourg aus am Sonntag, ca. 2 Stunden."
