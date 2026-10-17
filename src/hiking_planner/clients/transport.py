from datetime import datetime

import httpx
from pydantic import BaseModel

BASE_URL = "https://transport.opendata.ch/v1"


class Station(BaseModel):
    id: str
    name: str
    latitude: float
    longitude: float
    distance_m: int | None = None  # only set for coordinate searches


class Leg(BaseModel):
    line: str  # e.g. "RE 2", "B 263"
    from_station: str
    departure: datetime
    to_station: str
    arrival: datetime


class Connection(BaseModel):
    departure: datetime
    arrival: datetime
    transfers: int
    legs: list[Leg]  # vehicle legs only; walking transfers are dropped


async def find_stations(client: httpx.AsyncClient, query: str) -> list[Station]:
    """Stations matching a name, best match first."""
    return await _locations(client, {"query": query, "type": "station"})


async def nearest_stations(
    client: httpx.AsyncClient, latitude: float, longitude: float
) -> list[Station]:
    """Stations closest to a coordinate, nearest first, with distance in metres."""
    # The API names latitude x and longitude y.
    return await _locations(client, {"x": latitude, "y": longitude, "type": "station"})


async def get_connections(
    client: httpx.AsyncClient,
    origin: str,
    destination: str,
    when: datetime,
    arrive_by: bool = False,
    limit: int = 4,
) -> list[Connection]:
    """Connections departing after `when`, or arriving before it if `arrive_by`."""
    response = await client.get(
        f"{BASE_URL}/connections",
        params={
            "from": origin,
            "to": destination,
            "date": when.date().isoformat(),
            "time": when.strftime("%H:%M"),
            "isArrivalTime": int(arrive_by),
            "limit": limit,
        },
    )
    response.raise_for_status()
    return [
        Connection(
            departure=c["from"]["departure"],
            arrival=c["to"]["arrival"],
            transfers=c["transfers"],
            legs=[
                Leg(
                    line=f"{s['journey']['category']} {s['journey']['number']}",
                    from_station=s["departure"]["station"]["name"],
                    departure=s["departure"]["departure"],
                    to_station=s["arrival"]["station"]["name"],
                    arrival=s["arrival"]["arrival"],
                )
                for s in c["sections"]
                if s["journey"]
            ],
        )
        for c in response.json()["connections"]
    ]


async def _locations(client: httpx.AsyncClient, params: dict) -> list[Station]:
    response = await client.get(f"{BASE_URL}/locations", params=params)
    response.raise_for_status()
    return [
        Station(
            id=s["id"],
            name=s["name"],
            latitude=s["coordinate"]["x"],
            longitude=s["coordinate"]["y"],
            distance_m=s.get("distance"),
        )
        for s in response.json()["stations"]
    ]
