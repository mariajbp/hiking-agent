"""Agent runs with FunctionModel playing the LLM and the API clients faked.

FunctionModel lets a test script the model's moves (which tool, which arguments), so these
tests cover the tool wiring and output assembly, not the LLM's judgement.
"""

from datetime import date, datetime

import httpx
import pytest
from pydantic_ai.messages import ModelResponse, RetryPromptPart, ToolCallPart
from pydantic_ai.models.function import AgentInfo, FunctionModel

import hiking_planner.agent as agent_module
from hiking_planner.agent import Deps, agent
from hiking_planner.clients.trails import RouteSummary, Trail
from hiking_planner.clients.transport import Station
from hiking_planner.config import ZURICH
from tests.test_models import TRAIL, at, connection
from tests.test_planning import FORECAST

NOW = datetime(2026, 10, 18, 10, tzinfo=ZURICH)  # Sunday; default date is Saturday 24th


@pytest.fixture(autouse=True)
def fake_clients(monkeypatch):
    async def find_stations(http, query):
        return [Station(id="1", name="Bulle", latitude=46.62, longitude=7.06)]

    async def find_routes(http, latitude, longitude, radius_km):
        return [RouteSummary(id="81.01", title=TRAIL.title, start="Gruyères", end="Bulle")]

    async def get_trail(http, route_id):
        return Trail(**TRAIL.model_dump())

    async def nearest_stations(http, latitude, longitude):
        return [
            Station(id="2", name="Gruyères", latitude=latitude, longitude=longitude, distance_m=300)
        ]

    async def get_connections(http, origin, destination, when, arrive_by=False, limit=4):
        if origin == "Bulle":
            return [connection(at(8, 30), at(9))]  # outbound; hike 09:00-11:30
        if arrive_by:
            return [connection(at(17), at(17, 30)), connection(at(19), at(19, 40))]
        return [connection(at(11, 45), at(12, 15))]

    async def get_forecast(http, latitude, longitude, day):
        return FORECAST

    for fake in (
        find_stations,
        find_routes,
        get_trail,
        nearest_stations,
        get_connections,
        get_forecast,
    ):
        monkeypatch.setattr(agent_module, fake.__name__, fake)


def scripted(*steps):
    """A FunctionModel that makes the given (tool, args) calls, one per model turn."""
    seen: list[AgentInfo] = []

    def model(messages, info: AgentInfo) -> ModelResponse:
        seen.append(info)
        tool, args = steps[len(seen) - 1]
        return ModelResponse(parts=[ToolCallPart(tool, args)])

    return FunctionModel(model), seen


async def run(model, query="Easy hike from Bulle"):
    async with httpx.AsyncClient() as http:
        with agent.override(model=model):
            return await agent.run(query, deps=Deps(http=http, now=NOW))


FINAL = {
    "out_of_scope": False,
    "route_id": "81.01",
    "verdict_reason": "Dry and mild.",
    "assumptions": ["Saturday"],
    "warnings": ["Check local notices for closures."],
}


async def test_full_plan_is_assembled_from_tool_results():
    model, seen = scripted(
        (
            "search_trails",
            {"location": "Bulle", "min_hours": 2, "max_hours": 3, "max_difficulty": "T2"},
        ),
        ("check_trail", {"route_id": "81.01", "day": "2026-10-24"}),
        ("final_plan", FINAL),
    )
    plan = (await run(model)).output

    assert "Default date: 2026-10-24" in seen[0].instructions
    assert plan.date == date(2026, 10, 24)
    assert plan.trail.walking_hours == 2.5 and plan.trail.difficulty == "T1"
    assert plan.hike_end == at(11, 30)
    assert plan.return_trip.departure == at(11, 45)
    assert plan.last_viable_return.departure == at(19)
    assert plan.verdict == "go"  # computed in code, not chosen by the model


async def test_unchecked_route_makes_the_model_retry():
    model, _ = scripted(
        ("final_plan", FINAL),  # skips check_trail
        ("final_plan", FINAL | {"route_id": None, "verdict_reason": None}),
    )
    result = await run(model)

    retries = [p for m in result.all_messages() for p in m.parts if isinstance(p, RetryPromptPart)]
    assert "Call check_trail" in str(retries[0].content)
    assert result.output.verdict is None


async def test_missing_start_location_gives_warning_without_plan():
    model, _ = scripted(
        (
            "final_plan",
            {
                "out_of_scope": False,
                "assumptions": [],
                "warnings": ["Please give a start location."],
            },
        ),
    )
    plan = (await run(model, "Plan me a 3-hour hike for tomorrow.")).output
    assert plan.trail is None and plan.verdict is None
    assert plan.warnings == ["Please give a start location."]
