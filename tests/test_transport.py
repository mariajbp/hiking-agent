from datetime import datetime

import httpx
import respx

from hiking_planner.clients.transport import (
    BASE_URL,
    get_connections,
    nearest_stations,
)
from hiking_planner.config import ZURICH

STATION = {
    "id": "8577736",
    "name": "Villars-sous-Mont, gare",
    "coordinate": {"type": "WGS84", "x": 46.54, "y": 7.07},
    "distance": 924,
}


def _section(origin, dep, dest, arr, journey):
    return {
        "departure": {"station": {"name": origin}, "departure": dep},
        "arrival": {"station": {"name": dest}, "arrival": arr},
        "journey": journey,
    }


CONNECTIONS = {
    "connections": [
        {
            "from": {"departure": "2026-10-18T08:34:00+0200"},
            "to": {"arrival": "2026-10-18T09:44:00+0200"},
            "transfers": 1,
            "sections": [
                _section(
                    "Fribourg",
                    "2026-10-18T08:34:00+0200",
                    "Bulle",
                    "2026-10-18T09:10:00+0200",
                    {"category": "RE", "number": "2"},
                ),
                _section(
                    "Bulle",
                    "2026-10-18T09:10:00+0200",
                    "Bulle, gare routière",
                    "2026-10-18T09:13:00+0200",
                    None,
                ),
                _section(
                    "Bulle, gare routière",
                    "2026-10-18T09:18:00+0200",
                    "Moléson",
                    "2026-10-18T09:44:00+0200",
                    {"category": "B", "number": "263"},
                ),
            ],
        }
    ]
}


@respx.mock
async def test_nearest_stations_maps_x_y_to_lat_lon():
    route = respx.get(f"{BASE_URL}/locations").mock(
        return_value=httpx.Response(200, json={"stations": [STATION]})
    )

    async with httpx.AsyncClient() as client:
        [station] = await nearest_stations(client, 46.5464, 7.0612)

    params = route.calls.last.request.url.params
    assert (params["x"], params["y"]) == ("46.5464", "7.0612")
    assert (station.latitude, station.longitude, station.distance_m) == (46.54, 7.07, 924)


@respx.mock
async def test_get_connections_drops_walks_and_sets_arrive_by():
    route = respx.get(f"{BASE_URL}/connections").mock(
        return_value=httpx.Response(200, json=CONNECTIONS)
    )

    async with httpx.AsyncClient() as client:
        [conn] = await get_connections(
            client,
            "Fribourg",
            "Moléson",
            datetime(2026, 10, 18, 20, 0, tzinfo=ZURICH),
            arrive_by=True,
        )

    params = route.calls.last.request.url.params
    assert (params["date"], params["time"], params["isArrivalTime"]) == ("2026-10-18", "20:00", "1")
    assert [leg.line for leg in conn.legs] == ["RE 2", "B 263"]
    assert conn.transfers == 1
    assert conn.arrival.utcoffset() is not None
