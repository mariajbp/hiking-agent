import httpx
import pytest
import respx

from hiking_planner.clients.trails import (
    API,
    ROUTES_LAYER,
    find_routes,
    get_trail,
    lv95_to_wgs84,
    parse_start_end,
    runs_along,
    steepest_gradient,
)

IDENTIFY = f"{API}/api/MapServer/identify"
ROUTE = [[2600000, 1200000], [2600100, 1200000], [2600200, 1200000], [2600300, 1200000]]


@pytest.mark.parametrize(
    ("title", "expected"),
    [
        ("Via Alpina (Kandersteg - Adelboden)", ("Kandersteg", "Adelboden")),
        ("Fribourg en diagonale (Bulle - Fribourg)", ("Bulle", "Fribourg")),
        (
            "Sentier (Moléson-sur-Gruyères, Plan Francey - Le Moléson)",
            ("Moléson-sur-Gruyères, Plan Francey", "Le Moléson"),
        ),
        ("No brackets here", (None, None)),
    ],
)
def test_parse_start_end(title, expected):
    assert parse_start_end(title) == expected


def test_steepest_gradient_finds_steep_stretch():
    dist = [0, 100, 200, 300, 400]
    alts = [1000, 1000, 1000, 1060, 1120]  # flat, then 30% up
    assert steepest_gradient(dist, alts) == pytest.approx(0.6)  # 120 m over 200 m


def test_lv95_to_wgs84_matches_swisstopo_reframe():
    # Bulle station: reframe service gives LV95 2570462, 1163181 for 46.619226, 7.053006
    lat, lon = lv95_to_wgs84(2570462, 1163181)
    assert lat == pytest.approx(46.619226, abs=2e-5)
    assert lon == pytest.approx(7.053006, abs=2e-5)


def test_runs_along_ignores_trail_branching_off_at_junction():
    along = [[2600050, 1200005], [2600150, 1200005], [2600250, 1200005]]
    branch = [[2600300, 1200000], [2600300, 1200200], [2600300, 1200400]]
    assert runs_along(along, ROUTE)
    assert not runs_along(branch, ROUTE)


@respx.mock
async def test_find_routes_parses_titles():
    respx.get(IDENTIFY).mock(
        return_value=httpx.Response(
            200,
            json={
                "results": [
                    {
                        "featureId": "81.02",
                        "attributes": {"chmobil_title": "Fribourg en diagonale (Bulle - Fribourg)"},
                    }
                ]
            },
        )
    )
    async with httpx.AsyncClient() as client:
        [route] = await find_routes(client, 46.62, 7.05, radius_km=5)
    assert (route.id, route.start, route.end) == ("81.02", "Bulle", "Fribourg")


@respx.mock
async def test_get_trail_computes_profile_facts_and_ignores_junction_alpine_trail():
    respx.get(f"{API}/api/MapServer/{ROUTES_LAYER}/9.01").mock(
        return_value=httpx.Response(
            200,
            json={
                "feature": {
                    "properties": {"chmobil_title": "Test (A - B)"},
                    "geometry": {"type": "MultiLineString", "coordinates": [ROUTE]},
                }
            },
        )
    )
    respx.post(f"{API}/profile.json").mock(
        return_value=httpx.Response(
            200,
            json=[
                {"dist": d, "alts": {"COMB": z}}
                for d, z in [(0, 1000), (100, 1050), (200, 1030), (300, 1100)]
            ],
        )
    )
    branch = {
        "type": "LineString",
        "coordinates": [[2600300, 1200000], [2600300, 1200200], [2600300, 1200400]],
    }
    respx.get(IDENTIFY).mock(
        return_value=httpx.Response(
            200,
            json={
                "results": [
                    {
                        "properties": {"hikingtype": None},
                        "geometry": {"type": "LineString", "coordinates": ROUTE},
                    },
                    {"properties": {"hikingtype": "Alpinwanderweg"}, "geometry": branch},
                ]
            },
        )
    )

    async with httpx.AsyncClient() as client:
        trail = await get_trail(client, "9.01")

    assert (trail.start, trail.end) == ("A", "B")
    assert (trail.distance_km, trail.ascent_m, trail.descent_m, trail.highest_m) == (
        0.3,
        120,
        20,
        1100,
    )
    assert trail.alpine is False
    assert trail.start_latitude == pytest.approx(46.95, abs=0.01)  # LV95 origin is Bern
