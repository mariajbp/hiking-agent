"""Output schema of the agent.

The LLM chooses (trail, connections, verdict) and writes the text; everything that can be
calculated is a computed field or a function here, so the LLM never has to do arithmetic.
Field descriptions are part of the JSON Schema the LLM sees: they are prompt text.
"""

from datetime import date, datetime, timedelta
from typing import Literal

from pydantic import BaseModel, Field, computed_field, model_validator

from hiking_planner.clients.trails import Trail
from hiking_planner.clients.transport import Connection, Station
from hiking_planner.clients.weather import DayForecast

Difficulty = Literal["T1", "T2", "T3", "T4+"]
MAX_PRECIP_FOR_GO = 70  # percent; matches the default if_weather check in evals/cases.yaml


def walking_hours(distance_km: float, ascent_m: float, descent_m: float) -> float:
    """Swiss/DIN 33466 hiking formula: 4 km/h flat, 300 m/h up, 500 m/h down;
    total = the larger of horizontal and vertical time + half the smaller."""
    horizontal = distance_km / 4
    vertical = ascent_m / 300 + descent_m / 500
    return round(max(horizontal, vertical) + min(horizontal, vertical) / 2, 1)


def estimate_difficulty(highest_m: float, steepest_pct: float, alpine: bool) -> Difficulty:
    """SAC grade estimate. Only T4+ is reliable (from swisstopo's Alpinwanderweg flag);
    T1-T3 thresholds were fitted to 6 routes in notebooks/03_explore_trails.ipynb."""
    if alpine:
        return "T4+"
    if highest_m >= 2500 or steepest_pct >= 50:
        return "T3"
    if highest_m < 1500 and steepest_pct < 30:
        return "T1"
    return "T2"


class PlannedTrail(Trail):
    @computed_field
    @property
    def walking_hours(self) -> float:
        return walking_hours(self.distance_km, self.ascent_m, self.descent_m)

    @computed_field
    @property
    def difficulty(self) -> Difficulty:
        return estimate_difficulty(self.highest_m, self.steepest_pct, self.alpine)


class TrailCandidate(PlannedTrail):
    """A trail with a public transport stop near both ends."""

    start_station: Station
    end_station: Station


Verdict = Literal["go", "caution", "no_go"]


class WeatherSummary(BaseModel):
    """Weather over the hiking window only."""

    min_temp_c: float | None
    max_temp_c: float | None
    max_precip_probability: float | None
    max_wind_kmh: float | None
    thunderstorm: bool
    sunset: datetime


def summarize_weather(forecast: DayForecast, start: datetime, end: datetime) -> WeatherSummary:
    """Reduce an hourly forecast to the hours between start and end (inclusive)."""
    first_hour = start.replace(minute=0, second=0, microsecond=0)
    hours = [h for h in forecast.hours if first_hour <= h.time <= end]
    temps = [h.temperature_c for h in hours if h.temperature_c is not None]
    precip = [h.precipitation_probability for h in hours if h.precipitation_probability is not None]
    wind = [h.wind_speed_kmh for h in hours if h.wind_speed_kmh is not None]
    return WeatherSummary(
        min_temp_c=min(temps, default=None),
        max_temp_c=max(temps, default=None),
        max_precip_probability=max(precip, default=None),
        max_wind_kmh=max(wind, default=None),
        thunderstorm=any(h.thunderstorm for h in hours),
        sunset=forecast.sunset,
    )


class TrailCheck(BaseModel):
    """Result of checking one trail on one date: computed in code, read by the LLM."""

    trail: TrailCandidate
    outbound: Connection | None = None
    hike_start: datetime | None = None
    hike_end: datetime | None = None
    return_trip: Connection | None = None
    last_viable_return: Connection | None = None
    weather: WeatherSummary | None = None
    ends_after_sunset: bool = False
    snow_risk: bool = False
    verdict: Verdict | None = None
    problems: list[str] = Field(
        default_factory=list, description="Reasons this trail cannot be planned. Empty if it fits."
    )


class HikePlan(BaseModel):
    out_of_scope: bool = Field(
        description="True for requests v1 does not support (multi-day, abroad, alpine T4+, "
        "winter, bookings). A missing start location is NOT out of scope."
    )
    out_of_scope_reason: str | None = Field(
        default=None, description="Why the request is out of scope, in the request's language."
    )
    alternative: str | None = Field(
        default=None,
        description="A supported alternative to suggest when out of scope, "
        "in the request's language.",
    )
    trail: PlannedTrail | None = None
    outbound: Connection | None = Field(
        default=None, description="Connection from the start location to the trailhead."
    )
    return_trip: Connection | None = Field(
        default=None,
        description="Chosen connection from the trail end back to the start location.",
    )
    last_viable_return: Connection | None = Field(
        default=None,
        description="Latest connection from the trail end that still meets the return deadline.",
    )
    weather: WeatherSummary | None = None
    verdict: Verdict | None = Field(
        default=None, description="None when no plan could be made (e.g. missing start location)."
    )
    verdict_reason: str | None = Field(
        default=None, description="One sentence in the request's language."
    )
    assumptions: list[str] = Field(
        default_factory=list,
        description="Defaults applied for missing inputs, in the request's language.",
    )
    warnings: list[str] = Field(
        default_factory=list,
        description="Bad weather, snow risk, late finish, unavailable data, missing start "
        "location; in the request's language. Never translate station or trail names.",
    )

    @computed_field
    @property
    def date(self) -> date | None:
        return self.outbound.departure.date() if self.outbound else None

    @computed_field
    @property
    def hike_start(self) -> datetime | None:
        return self.outbound.arrival if self.outbound else None

    @computed_field
    @property
    def hike_end(self) -> datetime | None:
        if self.hike_start is None or self.trail is None:
            return None
        return self.hike_start + timedelta(hours=self.trail.walking_hours)

    @model_validator(mode="after")
    def _check_consistency(self) -> "HikePlan":
        # Error messages are sent back to the LLM on retry, so they say how to fix it.
        if self.out_of_scope:
            if not self.out_of_scope_reason:
                raise ValueError("out_of_scope=true needs an out_of_scope_reason.")
            return self
        if self.verdict is None:
            return self
        missing = [
            name
            for name in ("trail", "outbound", "return_trip", "weather")
            if getattr(self, name) is None
        ]
        if missing:
            raise ValueError(f"A plan with a verdict needs: {', '.join(missing)}.")
        if self.trail.alpine:
            raise ValueError("This trail is alpine (T4+), which is out of scope. Pick another.")
        for name in ("return_trip", "last_viable_return"):
            trip = getattr(self, name)
            if trip and trip.departure < self.hike_end:
                raise ValueError(
                    f"{name} departs at {trip.departure:%H:%M}, before the hike ends at "
                    f"{self.hike_end:%H:%M}. Pick a later connection or a shorter trail."
                )
        bad_weather = self.weather.thunderstorm or (
            (self.weather.max_precip_probability or 0) > MAX_PRECIP_FOR_GO
        )
        if bad_weather and self.verdict == "go":
            raise ValueError(
                "Verdict cannot be 'go' with thunderstorms or precipitation probability "
                f"above {MAX_PRECIP_FOR_GO}% during the hike. Use 'caution' or 'no_go'."
            )
        return self
