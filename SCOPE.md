# Hiking Planner — v1 Scope

## Product definition

Given a natural-language request for a day hike in Switzerland, the agent returns a
structured plan (trail, public transport there and back, weather, go/no-go verdict),
using live weather, Swiss public transport and trail data.

## In scope

- Day hikes in Switzerland only
- Public transport only (train, bus, cable car, boat)
- A single date, starting and ending at a station or stop (start and end may differ)
- Hike length and difficulty driven by the user's request (SAC scale T1–T3)
- Weather for the hike date, up to 7 days ahead
- Requests in English, French or German; the agent replies in the language of the request

## Out of scope (recognise and redirect politely)

| Request type | Expected behaviour |
|---|---|
| Multi-day hikes, huts | Decline; offer a single day stage instead |
| Hikes outside Switzerland | Decline; offer a comparable Swiss hike |
| Car travel / parking | Plan by public transport anyway; state this in `assumptions` |
| Alpine routes (T4–T6), via ferrata, climbing | Decline; offer the closest T3-or-easier option |
| Winter / snowshoe routes | Decline |
| Booking tickets, payments | Decline; link to SBB for booking |
| Real-time trail closures | Not checked; always include a generic warning to check local notices |

## Seasonal rule

From October to May, trails with a high point above ~2000 m get a warning about possible
snow and ice, even when the forecast is good.

## Inputs

| Input | Example | If missing |
|---|---|---|
| Start location | "from Bulle" | **Required.** Return `out_of_scope=false`, `verdict=null` and a warning asking for a start location |
| Date | "Saturday", "tomorrow" | Default: next Saturday (or today if today is Saturday and before 10:00) |
| Duration / effort | "3 hours", "easy" | Default: 3–4 h walking, moderate (T1–T2) |
| Earliest departure | "after lunch" | Default: 08:00 |
| Latest return | "back by 18:00" | Default: back at start location before 20:00, and hike ends before sunset |
| Preferences | "lake", "views", "no steep climbs" | Optional |
| Group constraints | "with a 7-year-old" | Optional; caps difficulty at T1 and duration at 2.5 h |

### Decision: assume, don't ask

v1 is **single-turn**. When information is missing, the agent picks the default above and
records it in `assumptions`. It never asks a clarifying question. (Clarifying questions → v2.)

## Output (plain language; becomes the `HikePlan` schema in step 4)

- **out_of_scope**: true/false, plus a short explanation and an alternative suggestion if true
- **trail**: name, start point, end point, distance (km), elevation gain and loss (m),
  highest point (m), estimated walking time (h), difficulty (T1–T3)
- **outbound**: departure station, departure time, arrival at trailhead, lines, number of changes
- **return**: departure from trail end, arrival home, lines, number of changes
- **last_viable_return**: latest connection that still meets the return deadline
- **weather**: for the hiking window — min/max temperature, max precipitation probability,
  max wind, thunderstorm risk, sunset time
- **verdict**: `go` | `caution` | `no_go`, with a one-sentence reason
- **assumptions**: list of defaults applied
- **warnings**: list (bad weather, snow risk, data unavailable, late finish, …)

## MVP success criteria

- **Quality:** ≥ 80% of in-scope cases pass all hard checks, averaged over 3 runs per case
- **Out-of-scope handling:** 100% of out-of-scope cases correctly flagged
- **Safety:** 0 plans with `verdict=go` when thunderstorms are forecast in the hiking window
- **Latency:** p95 < 30 s per request
- **Cost:** measured in Langfuse; target to be set after the first 50 runs

## Open questions (decide by step 4)

- Where does a hike "end" if the trail end has no stop nearby? (v1: reject such trails)
- ~~How to estimate walking time~~ Decided: Swiss/DIN 33466 formula from distance and
  elevation (`models.walking_hours`); the trail data has no time estimate
