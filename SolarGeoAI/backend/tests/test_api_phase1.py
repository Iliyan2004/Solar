"""API integration tests against the real PostGIS database. The acquisition test also reads real
VIDA data over the network (marked `network`)."""

import time

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import text

from backend.app.core.db import get_engine
from backend.app.main import app

F11 = {"type": "Polygon", "coordinates": [[[72.980, 33.675], [72.990, 33.675], [72.990, 33.685], [72.980, 33.685], [72.980, 33.675]]]}


@pytest.fixture(scope="module")
def client():
    with TestClient(app) as c:
        yield c


def test_health(client):
    r = client.get("/api/health").json()
    assert r["status"] == "ok" and r["postgis"].startswith("3.")


def test_regions_islamabad(client):
    f = client.get("/api/regions").json()["features"][0]
    assert f["properties"]["key"] == "islamabad" and f["geometry"]["type"] in ("Polygon", "MultiPolygon")


def test_invalid_aoi_returns_422_with_reason(client):
    r = client.post("/api/aoi", json={"geometry": {"type": "Point", "coordinates": [1, 1]}})
    assert r.status_code == 422 and "Polygon" in r.json()["detail"]


def test_aoi_outside_supported_region_rejected(client):
    lahore = {"type": "Polygon", "coordinates": [[[74.30, 31.55], [74.31, 31.55], [74.31, 31.56], [74.30, 31.56], [74.30, 31.55]]]}
    r = client.post("/api/aoi", json={"geometry": lahore})
    assert r.status_code == 422 and "supported region" in r.json()["detail"]


def test_unknown_resources_404(client):
    assert client.get("/api/aoi/999999").status_code == 404
    assert client.get("/api/data/status/00000000-0000-0000-0000-000000000000").status_code == 404
    assert client.get("/api/buildings/nope").status_code == 404


def test_stats_before_acquisition_is_409_and_summary_says_not_available(client):
    aoi = client.post("/api/aoi", json={"name": "t", "geometry": F11}).json()
    # Use a tile-free copy: remove any stored tiles so the area is genuinely un-acquired.
    with get_engine().begin() as c:
        c.execute(text("DELETE FROM acquisition_tiles"))
    assert client.get(f"/api/aoi/{aoi['id']}/buildings/stats").status_code == 409
    cards = {c["label"]: c for c in client.get(f"/api/dashboard/summary/{aoi['id']}").json()["cards"]}
    assert cards["Total Buildings"]["status"] == "not_available"
    assert cards["Existing Solar Capacity"]["value"] is None
    assert cards["Existing Solar Capacity"]["message"] == "Analysis not available — processing required."
    assert cards["Selected Area"]["status"] == "computed"


@pytest.mark.network
def test_acquire_then_stats_match_stored_geometries(client):
    aoi = client.post("/api/aoi", json={"name": "F-11 acceptance", "geometry": F11}).json()
    job = client.post("/api/data/acquire", json={"aoi_id": aoi["id"]}).json()
    for _ in range(240):
        j = client.get(f"/api/data/status/{job['id']}").json()
        if j["status"] in ("succeeded", "failed"):
            break
        time.sleep(2)
    assert j["status"] == "succeeded", j.get("error")

    stats = client.get(f"/api/aoi/{aoi['id']}/buildings/stats").json()
    # Independent recomputation straight from the stored polygons, areas measured in UTM 43N.
    with get_engine().connect() as c:
        n, area = c.execute(text(
            "SELECT count(*), sum(ST_Area(ST_Transform(b.geom, 32643))) FROM buildings b "
            "JOIN study_areas a ON ST_Intersects(b.geom, a.geom) WHERE a.id = :i"), {"i": aoi["id"]}).one()
    assert stats["n_buildings"] == n > 0
    assert abs(stats["total_footprint_area_m2"] - area) / area < 1e-6
    assert sum(stats["size_classes"].values()) == stats["n_buildings"]
    assert sum(stats["by_source"].values()) == stats["n_buildings"]

    # Vector tile endpoint returns real bytes for a tile over the AOI, empty far away.
    import math
    z = 15
    x = int((72.985 + 180) / 360 * 2**z)
    lat = math.radians(33.68)
    y = int((1 - math.log(math.tan(lat) + 1 / math.cos(lat)) / math.pi) / 2 * 2**z)
    t = client.get(f"/api/tiles/aoi/{aoi['id']}/{z}/{x}/{y}.pbf")
    assert t.status_code == 200 and len(t.content) > 1000
    assert len(client.get(f"/api/tiles/aoi/{aoi['id']}/{z}/{x + 50}/{y}.pbf").content) == 0

    bid = c_id = None
    with get_engine().connect() as c:
        bid = c.execute(text("SELECT b.building_id FROM buildings b JOIN study_areas a ON ST_Intersects(b.geom,a.geom) "
                             "WHERE a.id=:i LIMIT 1"), {"i": aoi["id"]}).scalar_one()
    d = client.get(f"/api/buildings/{bid}").json()
    assert d["footprint_area_m2"]["status"] == "computed" and d["pv_detection_probability"]["status"] == "not_available"

    cards = {c["label"]: c for c in client.get(f"/api/dashboard/summary/{aoi['id']}").json()["cards"]}
    assert cards["Total Buildings"]["value"] == n

    assert client.delete(f"/api/aoi/{aoi['id']}").status_code == 204
