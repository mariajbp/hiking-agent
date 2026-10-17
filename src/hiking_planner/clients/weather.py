from datetime import date, datetime

import httpx
from pydantic import BaseModel, computed_field

from hiking_planner.config import ZURICH

FORECAST_URL = "https://api.open-meteo.com/v1/forecast"
THUNDERSTORM_CODES = {95, 96, 99}  # WMO weather codes
HOURLY_VARS = "temperature_2m,precipitation_probability,wind_speed_10m,weather_code"


class HourlyWeather(BaseModel):
    time: datetime  # Europe/Zurich, timezone-aware
    temperature_c: float | None
    precipitation_probability: float | None
    wind_speed_kmh: float | None
    weather_code: int | None

    @computed_field
    @property
    def thunderstorm(self) -> bool:
        return self.weather_code in THUNDERSTORM_CODES


class DayForecast(BaseModel):
    date: date
    sunrise: datetime
    sunset: datetime
    hours: list[HourlyWeather]


async def get_forecast(
    client: httpx.AsyncClient, latitude: float, longitude: float, day: date
) -> DayForecast:
    """Hourly weather plus sunrise/sunset for one day at one location."""
    response = await client.get(
        FORECAST_URL,
        params={
            "latitude": latitude,
            "longitude": longitude,
            "hourly": HOURLY_VARS,
            "daily": "sunrise,sunset",
            "timezone": "Europe/Zurich",
            "start_date": day.isoformat(),
            "end_date": day.isoformat(),
        },
    )
    response.raise_for_status()
    data = response.json()

    h = data["hourly"]
    hours = [
        HourlyWeather(
            time=_local(t),
            temperature_c=temp,
            precipitation_probability=precip,
            wind_speed_kmh=wind,
            weather_code=code,
        )
        for t, temp, precip, wind, code in zip(
            h["time"],
            h["temperature_2m"],
            h["precipitation_probability"],
            h["wind_speed_10m"],
            h["weather_code"],
            strict=True,
        )
    ]
    return DayForecast(
        date=day,
        sunrise=_local(data["daily"]["sunrise"][0]),
        sunset=_local(data["daily"]["sunset"][0]),
        hours=hours,
    )


def _local(timestamp: str) -> datetime:
    # Open-Meteo returns naive local times; attach the zone so DST is handled and
    # they compare with transport times (which carry an offset).
    return datetime.fromisoformat(timestamp).replace(tzinfo=ZURICH)
