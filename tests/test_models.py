import json
from datetime import date, datetime

import pytest
from pydantic import ValidationError

from hiking_planner.clients.transport import Connection
from hiking_planner.clients.weather import DayForecast, HourlyWeather
from hiking_planner.config import ZURICH
from hiking_planner.models import (
    HikePlan,
    PlannedTrail,
    WeatherSummary,
    estimate_difficulty,
    summarize_weather,
    walking_hours,
)


def at(hour: int, minute: int = 0) -> datetime:
    return datetime(2026, 10, 24, hour, minute, tzinfo=ZURICH)


def connection(dep: datetime, arr: datetime) -> Connection:
    return Connection(departure=dep, arrival=arr, transfers=0, legs=[])


TRAIL = PlannedTrail(
    id="81.01",
    title="Route 81 (Gruyères - Bulle)",
    start="Gruyères",
    end="Bulle",
    distance_km=8.0,
    ascent_m=150,
    descent_m=250,
    highest_m=808,
    steepest_pct=21,
    alpine=False,
    start_latitude=46.58,
    start_longitude=7.08,
    end_latitude=46.62,
    end_longitude=7.06,
)  # 2 h horizontal, 1 h vertical -> 2.5 h

GOOD_WEATHER = WeatherSummary(
    min_temp_c=8,
    max_temp_c=14,
    max_precip_probability=10,
    max_wind_kmh=12,
    thunderstorm=False,
    sunset=at(18, 30),
)


def plan(**overrides) -> HikePlan:
    fields = {
        "out_of_scope": False,
        "trail": TRAIL,
        "outbound": connection(at(9), at(9, 30)),  # hike 09:30-12:00
        "return_trip": connection(at(12, 15), at(12, 45)),
        "weather": GOOD_WEATHER,
        "verdict": "go",
        "verdict_reason": "Dry and mild.",
    }
    return HikePlan(**(fields | overrides))


@pytest.mark.parametrize(
    ("distance_km", "ascent_m", "descent_m", "expected"),
    [
        (8, 0, 0, 2.0),  # flat: horizontal time only
        (8, 150, 250, 2.5),  # 2 h + 1 h / 2
        (4, 900, 0, 3.5),  # steep: 3 h vertical + 1 h / 2
    ],
)
def test_walking_hours(distance_km, ascent_m, descent_m, expected):
    assert walking_hours(distance_km, ascent_m, descent_m) == expected


@pytest.mark.parametrize(
    ("highest_m", "steepest_pct", "expected"),
    [  # routes measured in notebooks/03_explore_trails.ipynb
        (808, 21, "T1"),  # 81.01 Gruyères - Bulle, T1
        (1518, 23, "T2"),  # 3.22 Gruyères - Les Paccots, T1-T2
        (1205, 28, "T1"),  # 81.02 Bulle - Fribourg, T1
        (2002, 31, "T2"),  # 270 Moléson crest, T2-T3
        (2383, 40, "T2"),  # 1.14 Kandersteg - Adelboden, T2-T3
        (2793, 70, "T3"),  # 1.13 Griesalp - Kandersteg, T3
    ],
)
def test_estimate_difficulty_on_measured_routes(highest_m, steepest_pct, expected):
    assert estimate_difficulty(highest_m, steepest_pct, alpine=False) == expected


def test_alpine_flag_wins():
    assert estimate_difficulty(900, 10, alpine=True) == "T4+"


def test_summarize_weather_keeps_only_hiking_window():
    def hour(h, temp, precip, code=0):
        return HourlyWeather(
            time=at(h),
            temperature_c=temp,
            precipitation_probability=precip,
            wind_speed_kmh=10,
            weather_code=code,
        )

    forecast = DayForecast(
        date=date(2026, 10, 24),
        sunrise=at(7, 40),
        sunset=at(18, 30),
        hours=[hour(8, 5, 0), hour(9, 7, 10), hour(11, 12, 20), hour(13, 15, 90, code=95)],
    )
    summary = summarize_weather(forecast, at(9, 30), at(12))  # includes the 09:00 hour
    assert (summary.min_temp_c, summary.max_temp_c) == (7, 12)
    assert summary.max_precip_probability == 20
    assert summary.thunderstorm is False


def test_times_are_computed():
    p = plan()
    assert p.date == date(2026, 10, 24)
    assert p.hike_start == at(9, 30)
    assert p.hike_end == at(12)
    assert p.trail.difficulty == "T1"


def test_computed_fields_are_not_in_llm_schema():
    schema = json.dumps(HikePlan.model_json_schema())
    for name in ("walking_hours", "difficulty", "hike_end", "hike_start"):
        assert name not in schema


@pytest.mark.parametrize(
    "weather",
    [
        GOOD_WEATHER.model_copy(update={"thunderstorm": True}),
        GOOD_WEATHER.model_copy(update={"max_precip_probability": 85}),
    ],
)
def test_no_go_verdict_in_bad_weather(weather):
    with pytest.raises(ValidationError, match="cannot be 'go'"):
        plan(weather=weather)
    assert plan(weather=weather, verdict="caution").verdict == "caution"


def test_return_before_hike_end_is_rejected():
    with pytest.raises(ValidationError, match="before the hike ends"):
        plan(return_trip=connection(at(11, 30), at(12)))


def test_alpine_trail_is_rejected():
    with pytest.raises(ValidationError, match="alpine"):
        plan(trail=TRAIL.model_copy(update={"alpine": True}))


def test_verdict_needs_full_plan():
    with pytest.raises(ValidationError, match="needs: return_trip"):
        plan(return_trip=None)


def test_missing_start_location_plan_is_valid():
    p = HikePlan(out_of_scope=False, warnings=["Please give a start location."])
    assert p.verdict is None and p.date is None


def test_out_of_scope_needs_reason():
    with pytest.raises(ValidationError, match="out_of_scope_reason"):
        HikePlan(out_of_scope=True)
    assert HikePlan(out_of_scope=True, out_of_scope_reason="Multi-day trek.").out_of_scope
