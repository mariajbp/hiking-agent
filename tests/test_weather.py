from datetime import date

import httpx
import pytest
import respx

from hiking_planner.clients.weather import FORECAST_URL, get_forecast

DAY = date(2026, 10, 18)
PAYLOAD = {
    "hourly": {
        "time": ["2026-10-18T13:00", "2026-10-18T14:00"],
        "temperature_2m": [14.2, 12.0],
        "precipitation_probability": [20, None],
        "wind_speed_10m": [8.5, 25.0],
        "weather_code": [3, 95],
    },
    "daily": {"sunrise": ["2026-10-18T07:53"], "sunset": ["2026-10-18T18:39"]},
}


@respx.mock
async def test_get_forecast_parses_hours():
    route = respx.get(FORECAST_URL).mock(return_value=httpx.Response(200, json=PAYLOAD))

    async with httpx.AsyncClient() as client:
        forecast = await get_forecast(client, 46.6, 7.05, DAY)

    params = route.calls.last.request.url.params
    assert params["start_date"] == params["end_date"] == "2026-10-18"
    assert params["timezone"] == "Europe/Zurich"
    assert forecast.sunset.hour == 18
    assert forecast.sunset.utcoffset() is not None  # aware, comparable with transport times
    assert [h.thunderstorm for h in forecast.hours] == [False, True]
    assert forecast.hours[1].precipitation_probability is None


@respx.mock
async def test_get_forecast_raises_on_http_error():
    respx.get(FORECAST_URL).mock(
        return_value=httpx.Response(400, json={"error": True, "reason": "out of range"})
    )

    async with httpx.AsyncClient() as client:
        with pytest.raises(httpx.HTTPStatusError):
            await get_forecast(client, 46.6, 7.05, DAY)


@respx.mock
async def test_get_forecast_handles_dst_switch():
    payload = {
        "hourly": {
            "time": ["2026-10-25T01:00", "2026-10-25T04:00"],
            "temperature_2m": [5.0, 4.0],
            "precipitation_probability": [0, 0],
            "wind_speed_10m": [3.0, 3.0],
            "weather_code": [0, 0],
        },
        "daily": {"sunrise": ["2026-10-25T07:00"], "sunset": ["2026-10-25T17:20"]},
    }
    respx.get(FORECAST_URL).mock(return_value=httpx.Response(200, json=payload))

    async with httpx.AsyncClient() as client:
        forecast = await get_forecast(client, 46.6, 7.05, date(2026, 10, 25))

    offsets = [h.time.utcoffset().total_seconds() / 3600 for h in forecast.hours]
    assert offsets == [2, 1]  # summer time ends at 03:00 that night
