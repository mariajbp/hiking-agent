"""Deterministic planning rules. No I/O, no LLM: everything here is plain calculation."""

from datetime import date, datetime, time, timedelta

from hiking_planner.clients.transport import Connection
from hiking_planner.clients.weather import DayForecast
from hiking_planner.models import (
    Difficulty,
    TrailCandidate,
    TrailCheck,
    Verdict,
    WeatherSummary,
    summarize_weather,
)

DIFFICULTY_ORDER: list[Difficulty] = ["T1", "T2", "T3", "T4+"]
SNOW_MONTHS = {10, 11, 12, 1, 2, 3, 4, 5}  # October to May
SNOW_ALTITUDE_M = 2000


def default_date(now: datetime) -> date:
    """Next Saturday, or today if today is Saturday before 10:00."""
    if now.weekday() == 5 and now.time() < time(10):
        return now.date()
    return now.date() + timedelta(days=(5 - now.weekday() - 1) % 7 + 1)


def next_days(today: date, n: int = 8) -> list[date]:
    """Today and the following days; lets the LLM look up 'Sunday' instead of counting."""
    return [today + timedelta(days=i) for i in range(n)]


def snow_risk(day: date, highest_m: float) -> bool:
    return day.month in SNOW_MONTHS and highest_m > SNOW_ALTITUDE_M


def verdict(weather: WeatherSummary, ends_after_sunset: bool, snow: bool) -> Verdict:
    precip = weather.max_precip_probability or 0
    wind = weather.max_wind_kmh or 0
    if weather.thunderstorm or precip > 80 or wind > 60:
        return "no_go"
    if precip > 40 or wind > 40 or snow or ends_after_sunset:
        return "caution"
    return "go"


def first_departing_after(connections: list[Connection], t: datetime) -> Connection | None:
    later = [c for c in connections if c.departure >= t]
    return min(later, key=lambda c: c.departure, default=None)


def assess(
    trail: TrailCandidate,
    outbound: Connection,
    return_options: list[Connection],
    late_options: list[Connection],
    forecast: DayForecast,
    deadline: datetime,
) -> TrailCheck:
    """Hike times, return connections, weather, flags and verdict for one trail."""
    hike_start = outbound.arrival
    hike_end = hike_start + timedelta(hours=trail.walking_hours)
    return_trip = first_departing_after(return_options, hike_end)
    viable = [c for c in late_options if c.departure >= hike_end and c.arrival <= deadline]
    last_viable = max(viable, key=lambda c: c.departure, default=None)

    problems = []
    if return_trip is None:
        problems.append("No return connection found after the hike ends.")
    elif return_trip.arrival > deadline:
        problems.append(
            f"The first return after the hike arrives at {return_trip.arrival:%H:%M}, "
            f"after the return deadline {deadline:%H:%M}."
        )

    weather = summarize_weather(forecast, hike_start, hike_end)
    snow = snow_risk(hike_start.date(), trail.highest_m)
    after_sunset = hike_end > forecast.sunset
    return TrailCheck(
        trail=trail,
        outbound=outbound,
        hike_start=hike_start,
        hike_end=hike_end,
        return_trip=return_trip,
        last_viable_return=last_viable,
        weather=weather,
        ends_after_sunset=after_sunset,
        snow_risk=snow,
        verdict=verdict(weather, after_sunset, snow),
        problems=problems,
    )
