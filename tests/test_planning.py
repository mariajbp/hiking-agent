from datetime import date, datetime

import pytest

from hiking_planner.clients.transport import Station
from hiking_planner.clients.weather import DayForecast, HourlyWeather
from hiking_planner.config import ZURICH
from hiking_planner.models import TrailCandidate
from hiking_planner.planning import assess, default_date, snow_risk, verdict
from tests.test_models import GOOD_WEATHER, TRAIL, at, connection

STATION = Station(id="1", name="Gruyères", latitude=46.58, longitude=7.08, distance_m=200)
CANDIDATE = TrailCandidate(**TRAIL.model_dump(), start_station=STATION, end_station=STATION)
FORECAST = DayForecast(
    date=date(2026, 10, 24),
    sunrise=at(7, 40),
    sunset=at(18, 30),
    hours=[
        HourlyWeather(
            time=at(h),
            temperature_c=10,
            precipitation_probability=10,
            wind_speed_kmh=10,
            weather_code=1,
        )
        for h in range(24)
    ],
)


@pytest.mark.parametrize(
    ("now", "expected"),
    [
        (datetime(2026, 10, 18, 12, tzinfo=ZURICH), date(2026, 10, 24)),  # Sunday
        (datetime(2026, 10, 23, 12, tzinfo=ZURICH), date(2026, 10, 24)),  # Friday
        (datetime(2026, 10, 24, 9, tzinfo=ZURICH), date(2026, 10, 24)),  # Saturday early
        (datetime(2026, 10, 24, 11, tzinfo=ZURICH), date(2026, 10, 31)),  # Saturday late
    ],
)
def test_default_date(now, expected):
    assert default_date(now) == expected


def test_snow_risk_only_high_and_off_season():
    assert snow_risk(date(2026, 10, 24), 2100)
    assert not snow_risk(date(2026, 10, 24), 1900)
    assert not snow_risk(date(2026, 7, 4), 2800)


@pytest.mark.parametrize(
    ("update", "after_sunset", "snow", "expected"),
    [
        ({}, False, False, "go"),
        ({"thunderstorm": True}, False, False, "no_go"),
        ({"max_precip_probability": 85}, False, False, "no_go"),
        ({"max_wind_kmh": 65}, False, False, "no_go"),
        ({"max_precip_probability": 50}, False, False, "caution"),
        ({}, True, False, "caution"),
        ({}, False, True, "caution"),
    ],
)
def test_verdict(update, after_sunset, snow, expected):
    assert verdict(GOOD_WEATHER.model_copy(update=update), after_sunset, snow) == expected


def test_assess_picks_connections_after_hike_end():
    returns = [connection(at(11, 45), at(12, 15)), connection(at(12, 15), at(12, 45))]
    late = [connection(at(11, 30), at(12)), connection(at(19), at(19, 40))]
    check = assess(
        CANDIDATE, connection(at(9), at(9, 30)), returns, late, FORECAST, deadline=at(20)
    )
    assert check.hike_end == at(12)  # 2.5 h walk
    assert check.return_trip.departure == at(12, 15)  # 11:45 leaves before the hike ends
    assert check.last_viable_return.departure == at(19)
    assert check.verdict == "go" and check.problems == []


def test_assess_flags_missed_deadline_and_sunset():
    check = assess(
        CANDIDATE,
        connection(at(16), at(16, 30)),  # hike 16:30-19:00, sunset 18:30
        [connection(at(19, 15), at(19, 45))],
        [],
        FORECAST,
        deadline=at(19, 30),
    )
    assert check.ends_after_sunset and check.verdict == "caution"
    assert "after the return deadline" in check.problems[0]
