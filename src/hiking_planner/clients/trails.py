import asyncio
import json
import math

import httpx
from pydantic import BaseModel

API = "https://api3.geo.admin.ch/rest/services"
ROUTES_LAYER = "ch.astra.wanderland"  # SwitzerlandMobility signposted routes
TRAILS_LAYER = "ch.swisstopo.swisstlm3d-wanderwege"  # trail network with hikingtype


class RouteSummary(BaseModel):
    id: str  # e.g. "270.00" or "81.02" (route 81, stage 2)
    title: str
    start: str | None
    end: str | None


class Trail(RouteSummary):
    distance_km: float
    ascent_m: int
    descent_m: int
    highest_m: int
    steepest_pct: int  # steepest ~200 m stretch; a difficulty hint, not a T-grade
    alpine: bool  # touches an Alpinwanderweg (T4+)
    start_latitude: float
    start_longitude: float
    end_latitude: float
    end_longitude: float


async def find_routes(
    client: httpx.AsyncClient, latitude: float, longitude: float, radius_km: float = 10
) -> list[RouteSummary]:
    """Signposted hiking route stages within a box of +-radius_km around a point."""
    dlat = radius_km / 111.32
    dlon = radius_km / (111.32 * math.cos(math.radians(latitude)))
    box = f"{longitude - dlon},{latitude - dlat},{longitude + dlon},{latitude + dlat}"
    data = await _get(
        client,
        f"{API}/api/MapServer/identify",
        {
            "geometryType": "esriGeometryEnvelope",
            "geometry": box,
            "sr": 4326,
            "layers": f"all:{ROUTES_LAYER}",
            "tolerance": 0,
            "mapExtent": box,
            "imageDisplay": "1000,1000,96",
            "returnGeometry": "false",
        },
    )
    return [_summary(r["featureId"], r["attributes"]["chmobil_title"]) for r in data["results"]]


async def get_trail(client: httpx.AsyncClient, route_id: str) -> Trail:
    """Distance, elevation, steepness and alpine flag for one route stage."""
    data = await _get(
        client,
        f"{API}/api/MapServer/{ROUTES_LAYER}/{route_id}",
        {"geometryFormat": "geojson", "sr": 2056},
    )
    feature = data["feature"]
    points = _points(feature["geometry"])

    profile, alpine = await asyncio.gather(
        _profile(client, points), _touches_alpine_trail(client, points)
    )
    dist = [p["dist"] for p in profile]
    alts = [p["alts"]["COMB"] for p in profile]
    steps = [b - a for a, b in zip(alts, alts[1:], strict=False)]
    start_lat, start_lon = lv95_to_wgs84(*points[0])
    end_lat, end_lon = lv95_to_wgs84(*points[-1])

    return Trail(
        **_summary(route_id, feature["properties"]["chmobil_title"]).model_dump(),
        distance_km=round(dist[-1] / 1000, 1),
        ascent_m=round(sum(s for s in steps if s > 0)),
        descent_m=round(-sum(s for s in steps if s < 0)),
        highest_m=round(max(alts)),
        steepest_pct=round(steepest_gradient(dist, alts) * 100),
        alpine=alpine,
        start_latitude=start_lat,
        start_longitude=start_lon,
        end_latitude=end_lat,
        end_longitude=end_lon,
    )


def parse_start_end(title: str) -> tuple[str | None, str | None]:
    """'Via Alpina (Kandersteg - Adelboden)' -> ('Kandersteg', 'Adelboden')."""
    if not title.endswith(")"):
        return None, None
    start, sep, end = title.rpartition(" (")[2].removesuffix(")").partition(" - ")
    return (start, end) if sep else (None, None)


def steepest_gradient(dist: list[float], alts: list[float], window_m: float = 200) -> float:
    """Largest |rise| / run over any stretch of at least window_m metres."""
    worst, j = 0.0, 0
    for i in range(len(dist)):
        while j < len(dist) and dist[j] - dist[i] < window_m:
            j += 1
        if j == len(dist):
            break
        worst = max(worst, abs(alts[j] - alts[i]) / (dist[j] - dist[i]))
    return worst


def lv95_to_wgs84(easting: float, northing: float) -> tuple[float, float]:
    """Swiss LV95 -> (latitude, longitude). swisstopo approximate formula, ~1 m accuracy."""
    y = (easting - 2_600_000) / 1_000_000
    x = (northing - 1_200_000) / 1_000_000
    lon = 2.6779094 + 4.728982 * y + 0.791484 * y * x + 0.1306 * y * x**2 - 0.0436 * y**3
    lat = (
        16.9023892
        + 3.238272 * x
        - 0.270978 * y**2
        - 0.002528 * x**2
        - 0.0447 * y**2 * x
        - 0.0140 * x**3
    )
    return lat * 100 / 36, lon * 100 / 36


def _points(geometry: dict) -> list[list[float]]:
    """(Multi)LineString GeoJSON -> flat list of [x, y]."""
    parts = geometry["coordinates"]
    if geometry["type"] == "LineString":
        parts = [parts]
    # shortcut: parts are joined end to end; fine while stages are contiguous lines.
    return [p[:2] for part in parts for p in part]


def _summary(route_id: str, title: str) -> RouteSummary:
    start, end = parse_start_end(title)
    return RouteSummary(id=route_id, title=title, start=start, end=end)


async def _profile(client: httpx.AsyncClient, points: list[list[float]]) -> list[dict]:
    # profile.json only accepts LV95 (2056) or LV03, not WGS84.
    line = json.dumps({"type": "LineString", "coordinates": points})
    response = await client.post(f"{API}/profile.json", data={"geom": line, "sr": 2056})
    response.raise_for_status()
    return response.json()


async def _touches_alpine_trail(client: httpx.AsyncClient, points: list[list[float]]) -> bool:
    # shortcut: ~60 sampled points keep the GET URL short; a very short alpine
    # section between samples could be missed. Upgrade to POST if that happens.
    path = points[:: max(1, len(points) // 60)] + [points[-1]]
    xs, ys = [p[0] for p in points], [p[1] for p in points]
    data = await _get(
        client,
        f"{API}/api/MapServer/identify",
        {
            "geometryType": "esriGeometryPolyline",
            "geometry": json.dumps({"paths": [path]}),
            "sr": 2056,
            "layers": f"all:{TRAILS_LAYER}",
            "tolerance": 3,
            "mapExtent": f"{min(xs)},{min(ys)},{max(xs)},{max(ys)}",
            "imageDisplay": "1000,1000,96",
            "returnGeometry": "true",
            "geometryFormat": "geojson",
        },
    )
    # The query also returns trails that merely cross or branch off the route at a
    # junction, so an alpine segment only counts if it mostly runs along the route.
    return any(
        r["properties"]["hikingtype"] == "Alpinwanderweg"
        and runs_along(_points(r["geometry"]), points)
        for r in data["results"]
    )


def runs_along(segment: list[list[float]], route: list[list[float]], max_gap_m=15) -> bool:
    """True if at least half of the segment's points lie within max_gap_m of the route."""
    near = sum(1 for p in segment if _distance_to_line(p, route) <= max_gap_m)
    return near >= len(segment) / 2


def _distance_to_line(p: list[float], line: list[list[float]]) -> float:
    """Shortest distance from point p to a polyline (to its segments, not just vertices)."""
    best = math.inf
    for a, b in zip(line, line[1:], strict=False):
        dx, dy = b[0] - a[0], b[1] - a[1]
        length_sq = dx * dx + dy * dy
        t = 0.0 if length_sq == 0 else ((p[0] - a[0]) * dx + (p[1] - a[1]) * dy) / length_sq
        t = max(0.0, min(1.0, t))  # clamp the projection onto the segment
        best = min(best, math.dist(p, (a[0] + t * dx, a[1] + t * dy)))
    return best


async def _get(client: httpx.AsyncClient, url: str, params: dict) -> dict:
    response = await client.get(url, params=params)
    response.raise_for_status()
    return response.json()
