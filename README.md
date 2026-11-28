# Hiking Agent 🥾🇨🇭

An LLM agent that turns a plain-language request like *"an easy 3-hour hike from Bulle on
Saturday, back by 18:00"* into a structured day-hike plan for Switzerland. It picks the trail,
the train and bus there and back, the weather for the hours you'll actually be walking, and
gives a **go / caution / no_go** verdict.

It uses live data from Swiss public APIs and answers in English, French or German, matching the
request.

> **Status:** work in progress (portfolio project). The agent, its tools and the output schema
> work and are tested offline. Reliability, observability, an HTTP API, Docker/CI and evals
> are next. See the [roadmap](#roadmap).

## What you get

You ask:

```text
Leichte Wanderung von Fribourg aus am Sonntag, ca. 2 Stunden.
```

The agent returns a validated `HikePlan`. This shows its shape; the values are illustrative,
not from a real run:

```jsonc
{
  "out_of_scope": false,
  "trail":   { "title": "…", "distance_km": 8.1, "ascent_m": 312, "walking_hours": 2.2,
               "difficulty": "T1", "highest_m": 1205, "start_station": {…}, "end_station": {…} },
  "outbound":           { "departure": "…T08:34+01:00", "arrival": "…", "transfers": 1, "legs": [ … ] },
  "return_trip":        { … },
  "last_viable_return": { … },          // latest connection that still gets you home in time
  "weather": { "min_temp_c": 4.1, "max_temp_c": 9.8, "max_precip_probability": 20,
               "max_wind_kmh": 12, "thunderstorm": false, "sunset": "…T16:52+01:00" },
  "verdict": "go",
  "verdict_reason": "…",                // in the language of the request
  "assumptions": [ "…" ],               // defaults applied for anything you didn't say
  "warnings": [ "…" ]                   // weather, snow risk, late finish, check local notices
}
```

## How it works

The core design rule: **the LLM chooses and writes; code computes.** The model never does
arithmetic and never makes up times or numbers. It decides *which* trail fits the request and
writes the explanations. Everything measurable comes from APIs and plain Python.

```mermaid
flowchart LR
    U[Request<br/>EN / FR / DE] --> A[Pydantic AI agent]
    A -- "search_trails(location, hours, max difficulty)" --> S[Trail search]
    A -- "check_trail(route, date, times)" --> C[Trail check]
    A -- "final_plan(choice + text)" --> P[HikePlan]
    S --> T1[geo.admin.ch<br/>Wanderland routes<br/>+ elevation profile]
    S --> T2[transport.opendata.ch<br/>nearest stops]
    C --> T3[transport.opendata.ch<br/>connections]
    C --> W[Open-Meteo<br/>hourly forecast]
    C --> R[planning.py<br/>verdict, flags]
    P --> V{Validators}
    V -- "rule broken → retry with reason" --> A
```

1. **`search_trails`** finds signposted route stages near the start station. For each one it
   computes walking time and difficulty, and keeps only stages with a public transport stop
   within 1 km of both ends.
2. **`check_trail`** plans one trail on one date: the outbound connection, the hike window, the
   first return after the hike, the last return that still meets your deadline, the weather
   during the hike, snow and sunset flags, and the verdict.
3. **`final_plan`** is the output function. The LLM passes only its choice (`route_id`) and its
   text (reason, assumptions, warnings). The plan itself is assembled from the stored
   `check_trail` result, so the LLM can't change a time or a temperature on the way out.
4. **Validators on `HikePlan`** enforce the safety rules. A rule violation, such as a `go`
   verdict with thunderstorms forecast during the hike, raises an error. Pydantic AI sends that
   error back to the model as a retry, with a message saying how to fix it.

### Computed in code, not by the LLM

| What | How |
|---|---|
| Walking time | Swiss/DIN 33466 hiking formula from distance, ascent and descent |
| Difficulty (SAC T-scale) | T4+ from swisstopo's *Alpinwanderweg* flag. T1–T3 estimated from highest point and steepest 200 m stretch (see [limitations](#limitations)) |
| Weather | Hourly forecast reduced to the hiking window only, not the whole day |
| Verdict | `no_go` for thunderstorms, rain probability above 80% or wind above 60 km/h. `caution` for rain above 40%, wind above 40 km/h, snow risk or finishing after sunset. Otherwise `go` |
| Snow risk | October to May, highest point above 2000 m |
| Default date | Next Saturday (or today, if it's Saturday before 10:00) |

## Data sources

All free, no API keys:

| Data | Source |
|---|---|
| Hiking routes | [SwitzerlandMobility *Wanderland*](https://schweizmobil.ch) via [geo.admin.ch](https://api3.geo.admin.ch) (`ch.astra.wanderland`) |
| Elevation profile | [geo.admin.ch profile service](https://api3.geo.admin.ch) (swisstopo terrain model) |
| Alpine-trail flag | swisstopo swissTLM3D hiking trails (`ch.swisstopo.swisstlm3d-wanderwege`) |
| Public transport | [transport.opendata.ch](https://transport.opendata.ch) (stations, nearest stops, connections) |
| Weather, sunrise/sunset | [Open-Meteo](https://open-meteo.com) |

## Quickstart

Requires [uv](https://docs.astral.sh/uv/). uv installs Python 3.12 and every dependency.

```bash
git clone git@github.com:mariajbp/hiking-agent.git
cd hiking-agent
uv sync
```

Run the offline test suite (no API key, no network, no cost):

```bash
uv run pytest
```

To plan a real hike, add an Anthropic API key:

```bash
cp .env.example .env   # then set ANTHROPIC_API_KEY in .env
```

```bash
uv run python -c "import asyncio; from hiking_planner.agent import plan_hike; print(asyncio.run(plan_hike('Easy 3-hour hike from Bulle on Saturday')).model_dump_json(indent=2))"
```

The model is configurable via `HP_LLM_MODEL` in `.env` (default: `anthropic:claude-opus-5-5`).
Any model [Pydantic AI](https://ai.pydantic.dev) supports should work, once you install that
provider's extra.

## Testing

- **51 offline tests** run in under a second. HTTP calls are mocked with
  [respx](https://lundberg.github.io/respx/), and the LLM is replaced by Pydantic AI's
  `TestModel` / `FunctionModel`. A global `ALLOW_MODEL_REQUESTS = False` makes any accidental
  real LLM call fail instead of costing money.
- `uv run pytest -m llm` runs the opt-in real-LLM smoke test (needs a key).
- [`evals/cases.yaml`](evals/cases.yaml) holds 16 evaluation cases: in-scope, out-of-scope,
  multilingual and edge cases. They are written as checkable *properties* rather than exact
  answers, because timetables and forecasts change. The eval runner is step 11 of the roadmap.
- `ruff` (lint + format) runs on every commit via pre-commit.

## Project structure

```text
src/hiking_planner/
├── agent.py        # agent, instructions, tools (search_trails, check_trail), final_plan
├── planning.py     # pure planning rules: verdict, snow risk, dates, connection choice
├── models.py       # HikePlan output schema, walking time, difficulty, weather summary
├── config.py       # settings (HP_ env vars), Europe/Zurich timezone
└── clients/        # async API clients that return small Pydantic models, never raw JSON
    ├── trails.py   #   geo.admin.ch routes, elevation profile, alpine flag
    ├── transport.py#   transport.opendata.ch
    └── weather.py  #   Open-Meteo
notebooks/          # API exploration that informed the clients
evals/cases.yaml    # evaluation cases
SCOPE.md            # product scope, inputs, outputs, success criteria
```

## Design decisions worth knowing

- **geo.admin.ch instead of OpenStreetMap Overpass.** The plan was OSM. During development,
  every public Overpass instance returned 502/500/504, and the main instance asks automated
  users to run their own server. The official Swiss data turned out to be a better fit anyway:
  route stages are named *"Route (Start – End)"*, often ending at a station.
- **Honest difficulty.** The official data only reliably marks alpine (T4+) trails. The
  T1/T2/T3 split is an estimate, with thresholds fitted to measured routes and documented in
  the code and the exploration notebook. It isn't presented as official data.
- **A real false positive, caught and fixed.** The first alpine check flagged the Via Alpina
  Kandersteg–Adelboden stage because an alpine path *branched off* at a junction. An alpine
  segment now only counts if at least half of it runs along the route. A unit test covers the
  junction case.
- **Timezone-aware everywhere.** Weather times arrive without an offset, transport times with
  one. Both are normalised to `Europe/Zurich`, so comparisons like *"arrives before sunset"*
  work, including across the October DST switch (tested).
- **Single-turn by design (v1).** Missing inputs get sensible defaults, listed in
  `assumptions`. The agent never asks clarifying questions.

## Scope

**In scope:** day hikes in Switzerland, by public transport, one date, SAC T1–T3, weather up to
7 days ahead, requests in EN/FR/DE.

**Recognised and redirected:** multi-day hikes, hikes abroad, alpine routes (T4+), via
ferrata, winter or snowshoe routes, and ticket booking (points to sbb.ch). Car requests are
planned by public transport, with a note saying so.

Full details in [SCOPE.md](SCOPE.md).

## Roadmap

- [x] 1. Scope and eval cases
- [x] 2. Project setup (uv, ruff, pytest, pre-commit)
- [x] 3. API clients for trails, transport and weather
- [x] 4. Output schema with computed fields and safety validators
- [x] 5. Agent: tools, instructions, output function
- [ ] 6. Reliability: HTTP retries with backoff, LLM fallback model, degraded results when an API is down
- [ ] 7. Mocked weather scenarios from the eval cases
- [ ] 8. Observability: Langfuse (OpenTelemetry) + Sentry
- [ ] 9. FastAPI `POST /plan`
- [ ] 10. Docker + GitHub Actions (lint → test → build)
- [ ] 11. Evals: hard checks, 3 runs per case, Langfuse dataset

## Limitations

- **T1 vs T2–T3 is an estimate.** It's based on highest point and steepness, with thresholds
  fitted to six routes. Only T4+ comes from official data. The plan doesn't yet tell the user
  that the grade is estimated.
- **Stages are walked in their listed direction only.** Reversing a stage would swap ascent and
  descent.
- **Live data changes.** Timetables and forecasts differ from day to day, so the same request
  can give a different plan tomorrow.
- **Trail closures are not checked yet.** Every plan includes a reminder to check local
  notices. geo.admin.ch publishes a closures layer that could be added later.

## Built with

[Pydantic AI](https://ai.pydantic.dev) · [Pydantic](https://docs.pydantic.dev) ·
[httpx](https://www.python-httpx.org) · [uv](https://docs.astral.sh/uv/) ·
[ruff](https://docs.astral.sh/ruff/) · [pytest](https://pytest.org) + respx ·
Claude (Anthropic) as the default model.

## License

[MIT](LICENSE) for the code. The data comes from the services listed under
[Data sources](#data-sources) and is subject to their own terms.
