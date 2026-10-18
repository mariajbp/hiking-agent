import asyncio
from dataclasses import dataclass, field
from datetime import date, datetime, time, timedelta
from typing import Literal

import httpx
from pydantic import ValidationError
from pydantic_ai import Agent, ModelRetry, RunContext, ToolOutput

from hiking_planner.clients.trails import find_routes, get_trail
from hiking_planner.clients.transport import (
    Station,
    find_stations,
    get_connections,
    nearest_stations,
)
from hiking_planner.clients.weather import get_forecast
from hiking_planner.config import ZURICH, settings
from hiking_planner.models import HikePlan, PlannedTrail, TrailCandidate, TrailCheck
from hiking_planner.planning import (
    DIFFICULTY_ORDER,
    assess,
    default_date,
    first_departing_after,
    next_days,
)

MAX_ROUTES = 20  # route stages fetched in detail per search (3 geo.admin calls each)
MAX_CANDIDATES = 5
MAX_WALK_TO_STOP_M = 1000  # trails whose start or end is farther from a stop are rejected


@dataclass
class Deps:
    http: httpx.AsyncClient
    now: datetime  # injected so tests can freeze "today"
    origin: str | None = None  # station resolved by the last search_trails call
    candidates: dict[str, TrailCandidate] = field(default_factory=dict)
    checked: dict[str, TrailCheck] = field(default_factory=dict)


INSTRUCTIONS = """\
You plan day hikes in Switzerland by public transport. You choose and explain; the tools do
all calculations (walking time, difficulty, connections, weather, verdict). Never invent
numbers, times or trails.

Workflow:
1. search_trails from the user's start location, with duration and difficulty from the request.
2. Pick the candidate that best matches the preferences (lake, views, ...) and check_trail it.
3. If the check lists problems, try another candidate (or search again with other filters).
4. Call final_plan.

Defaults when the request does not say (record each one you apply in `assumptions`):
- date: the default date below
- duration 3-4 h, difficulty up to T2
- earliest departure 08:00, return by 20:00
- with young children: difficulty T1 and at most 2.5 h

Scope:
- Out of scope (final_plan with out_of_scope=true, a reason and a Swiss day-hike alternative):
  multi-day hikes or huts, hikes outside Switzerland, alpine routes (T4+), via ferrata,
  climbing, winter or snowshoe routes, booking tickets (point to sbb.ch).
- Car or parking requests: plan by public transport anyway and say so in `assumptions`.
- No start location: do not invent one. Call final_plan with out_of_scope=false, no route_id,
  and a warning asking for a start location.
- Never ask the user questions: this is a single reply.

Warnings: add one for each check flag (thunderstorm, rain, wind, snow_risk, ends_after_sunset)
and always one generic warning to check local notices for trail closures.

Language: write all free text (reasons, assumptions, warnings) in the language of the request.
Never translate station or trail names.
"""


async def final_plan(
    ctx: RunContext[Deps],
    out_of_scope: bool,
    assumptions: list[str],
    warnings: list[str],
    route_id: str | None = None,
    verdict_reason: str | None = None,
    out_of_scope_reason: str | None = None,
    alternative: str | None = None,
) -> HikePlan:
    """Return the final answer. Trail, connections, weather and verdict are filled in from
    the check_trail result for route_id.

    Args:
        out_of_scope: True if the request is outside what v1 supports.
        assumptions: Defaults applied for missing inputs, in the request's language.
        warnings: Warnings for the user, in the request's language.
        route_id: The checked trail to plan. Omit when out of scope or no start location.
        verdict_reason: One sentence explaining the check's verdict, in the request's language.
        out_of_scope_reason: Why the request is out of scope, in the request's language.
        alternative: A supported alternative to suggest when out of scope.
    """
    plan = {}
    if route_id is not None and not out_of_scope:
        check = ctx.deps.checked.get(route_id)
        if check is None:
            raise ModelRetry(f"Call check_trail for {route_id!r} before final_plan.")
        if check.problems:
            raise ModelRetry(
                f"Route {route_id} cannot be planned: {' '.join(check.problems)} "
                "Check another trail, or omit route_id and explain in a warning."
            )
        if not verdict_reason:
            raise ModelRetry("verdict_reason is required when a route is planned.")
        fields = ("trail", "outbound", "return_trip", "last_viable_return", "weather", "verdict")
        plan = {name: getattr(check, name) for name in fields}
    try:
        return HikePlan(
            **plan,
            out_of_scope=out_of_scope,
            out_of_scope_reason=out_of_scope_reason,
            alternative=alternative,
            verdict_reason=verdict_reason,
            assumptions=assumptions,
            warnings=warnings,
        )
    except ValidationError as e:
        raise ModelRetry(str(e)) from e


agent = Agent(
    settings.llm_model,
    deps_type=Deps,
    output_type=ToolOutput(final_plan, name="final_plan"),
    instructions=INSTRUCTIONS,
    defer_model_check=True,
)


@agent.instructions
def dates(ctx: RunContext[Deps]) -> str:
    today = ctx.deps.now.date()
    calendar = "\n".join(f"- {d:%A} {d.isoformat()}" for d in next_days(today))
    return (
        f"Now: {ctx.deps.now:%A %Y-%m-%d %H:%M} (Europe/Zurich).\n"
        f"Default date: {default_date(ctx.deps.now).isoformat()}.\n"
        f"Upcoming days:\n{calendar}"
    )


@agent.tool
async def search_trails(
    ctx: RunContext[Deps],
    location: str,
    min_hours: float,
    max_hours: float,
    max_difficulty: Literal["T1", "T2", "T3"],
    radius_km: float = 15,
) -> list[TrailCandidate]:
    """Find signposted trails near a start location that fit the duration and difficulty.

    Args:
        location: Start town or station, as named by the user (e.g. "Bulle").
        min_hours: Minimum walking time in hours.
        max_hours: Maximum walking time in hours.
        max_difficulty: Hardest SAC grade allowed.
        radius_km: Search radius around the start location.
    """
    http = ctx.deps.http
    stations = await find_stations(http, location)
    if not stations:
        raise ModelRetry(f"No station found for {location!r}. Try the nearest town name.")
    origin = stations[0]
    ctx.deps.origin = origin.name

    routes = await find_routes(http, origin.latitude, origin.longitude, radius_km)
    # shortcut: only the first MAX_ROUTES stages are fetched; raise it or prefilter by
    # straight-line distance if good trails get missed in dense areas.
    trails = await asyncio.gather(*(get_trail(http, r.id) for r in routes[:MAX_ROUTES]))

    allowed = DIFFICULTY_ORDER[: DIFFICULTY_ORDER.index(max_difficulty) + 1]
    target = (min_hours + max_hours) / 2
    # shortcut: stages are walked in their listed direction only; reversing would swap
    # ascent and descent and double the options.
    fitting = sorted(
        (
            p
            for p in (PlannedTrail(**t.model_dump()) for t in trails)
            if p.difficulty in allowed and min_hours <= p.walking_hours <= max_hours
        ),
        key=lambda p: abs(p.walking_hours - target),
    )

    candidates = []
    for trail in fitting[: MAX_CANDIDATES * 2]:
        starts, ends = await asyncio.gather(
            nearest_stations(http, trail.start_latitude, trail.start_longitude),
            nearest_stations(http, trail.end_latitude, trail.end_longitude),
        )
        if _near(starts) and _near(ends):
            candidates.append(
                TrailCandidate(**trail.model_dump(), start_station=starts[0], end_station=ends[0])
            )
        if len(candidates) == MAX_CANDIDATES:
            break
    ctx.deps.candidates |= {c.id: c for c in candidates}
    return candidates


@agent.tool
async def check_trail(
    ctx: RunContext[Deps],
    route_id: str,
    day: date,
    earliest_departure: time = time(8),
    latest_return: time = time(20),
) -> TrailCheck:
    """Plan transport, hike times, weather and verdict for one trail from search_trails.

    Args:
        route_id: The trail's id from search_trails.
        day: Hike date.
        earliest_departure: Earliest departure from the start location.
        latest_return: Latest arrival back at the start location.
    """
    trail = ctx.deps.candidates.get(route_id)
    if trail is None or ctx.deps.origin is None:
        raise ModelRetry(f"Unknown route_id {route_id!r}. Use an id returned by search_trails.")
    http, origin = ctx.deps.http, ctx.deps.origin
    earliest = datetime.combine(day, earliest_departure, ZURICH)
    deadline = datetime.combine(day, latest_return, ZURICH)

    outbound_options, forecast = await asyncio.gather(
        get_connections(http, origin, trail.start_station.name, earliest),
        get_forecast(
            http,
            (trail.start_latitude + trail.end_latitude) / 2,
            (trail.start_longitude + trail.end_longitude) / 2,
            day,
        ),
    )
    outbound = first_departing_after(outbound_options, earliest)
    if outbound is None:
        check = TrailCheck(
            trail=trail, problems=[f"No connection to the trailhead after {earliest:%H:%M}."]
        )
    else:
        hike_end = outbound.arrival + timedelta(hours=trail.walking_hours)
        return_options, late_options = await asyncio.gather(
            get_connections(http, trail.end_station.name, origin, hike_end),
            get_connections(http, trail.end_station.name, origin, deadline, arrive_by=True),
        )
        check = assess(trail, outbound, return_options, late_options, forecast, deadline)
    ctx.deps.checked[route_id] = check
    return check


def _near(stations: list[Station]) -> bool:
    distance = stations[0].distance_m if stations else None
    return distance is not None and distance <= MAX_WALK_TO_STOP_M


async def plan_hike(query: str, now: datetime | None = None) -> HikePlan:
    """Run the agent once for a natural-language request."""
    async with httpx.AsyncClient(timeout=30) as http:
        deps = Deps(http=http, now=now or datetime.now(ZURICH))
        result = await agent.run(query, deps=deps)
    return result.output
