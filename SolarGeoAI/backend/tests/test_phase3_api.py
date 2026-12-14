"""Phase 3 and Key-questions integration tests on real data. Geometry is re-verified in PostGIS, independently of the solver."""

import math
import time

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import text

from backend.app.core.db import get_engine
from backend.app.main import app

AREA = {"type": "Polygon", "coordinates": [[[72.9815, 33.6765], [72.9885, 33.6765], [72.9885, 33.6835], [72.9815, 33.6835], [72.9815, 33.6765]]]}


def wait(client, job, tries=400):
    for _ in range(tries):
        j = client.get(f"/api/data/status/{job['id']}").json()
        if j["status"] in ("succeeded", "failed"):
            return j
        time.sleep(2)
    raise TimeoutError(job)


@pytest.fixture(scope="module")
def client():
    with TestClient(app) as c:
        yield c


@pytest.fixture(scope="module")
def aoi(client):
    a = client.post("/api/aoi", json={"name": "phase3 test", "geometry": AREA}).json()
    yield a
    client.delete(f"/api/aoi/{a['id']}")


def test_optimizer_needs_prerequisites_and_validates_input(client, aoi):
    aid = aoi["id"]
    assert client.get(f"/api/optimization/summary/{aid}").status_code == 404
    assert client.post("/api/optimization/run", json={"aoi_id": aid}).status_code in (409,)      # buildings or resource missing
    for bad in ({"objective": "profit"}, {"orientation_mode": "diagonal"}, {"tilt_deg": 80}, {"obstacle_fraction": 0.99}, {"module": {"power_wp": 10}}, {"azimuth_deg": 10}):
        assert client.post("/api/optimization/run", json={"aoi_id": aid, **bad}).status_code == 422, bad
    assert client.post("/api/optimization/run", json={"aoi_id": 9999999}).status_code == 404


@pytest.mark.network
def test_optimizer_results_are_geometrically_valid(client, aoi):
    aid = aoi["id"]
    assert wait(client, client.post("/api/data/acquire", json={"aoi_id": aid}).json())["status"] == "succeeded"
    assert wait(client, client.post("/api/solar/resource", json={"aoi_id": aid}).json())["status"] == "succeeded"
    assert wait(client, client.post("/api/solar/existing", json={"aoi_id": aid}).json())["status"] == "succeeded"

    runs = {}
    for obj in ("max_capacity", "max_energy"):
        j = wait(client, client.post("/api/optimization/run", json={"aoi_id": aid, "objective": obj, "orientation_mode": "tilted_south", "setback_m": 0.8, "time_limit_s": 1.0}).json())
        assert j["status"] == "succeeded", j.get("error")
        runs[obj] = j["result"]
    r = runs["max_energy"]
    assert r["n_panels"] > 0 and r["capacity_kwp_dc"] > 0 and r["scenario_id"]
    assert abs(r["capacity_kwp_dc"] - r["n_panels"] * 0.55) < 1e-6                         # modules x rated power
    assert 1300 < r["energy_kwh_ac"] / r["capacity_kwp_dc"] < 1900                          # kWh/kWp for a tilted south array in Islamabad
    q = r["energy_kwh_ac_q05_q50_q95"]
    assert q[0] <= q[1] <= q[2]
    # Same orientation for every panel, so the two objectives place the same number of kWp up to solver time limits.
    assert abs(runs["max_capacity"]["capacity_kwp_dc"] - r["capacity_kwp_dc"]) / r["capacity_kwp_dc"] < 0.05

    jid = client.get(f"/api/optimization/summary/{aid}").json()["latest"]["job_id"]
    with get_engine().connect() as c:
        # every panel lies inside its own building footprint
        outside = c.execute(text(
            "SELECT count(*) FROM candidate_panels p JOIN optimized_layouts l ON l.layout_id = p.layout_id JOIN buildings b ON b.id = p.building_id "
            "WHERE l.job_id = :j AND NOT ST_Covers(b.geom, p.geom)"), {"j": jid}).scalar_one()
        assert outside == 0
        # setback respected, measured in metres in UTM
        near = c.execute(text(
            "SELECT count(*) FROM candidate_panels p JOIN optimized_layouts l ON l.layout_id = p.layout_id JOIN buildings b ON b.id = p.building_id "
            "WHERE l.job_id = :j AND ST_Distance(ST_Transform(p.geom, 32643), ST_Boundary(ST_Transform(b.geom, 32643))) < 0.8 - 0.02"), {"j": jid}).scalar_one()
        assert near == 0
        # no overlapping panels within a layout (overlap area above 1 cm2 in UTM)
        overlap = c.execute(text(
            "SELECT count(*) FROM candidate_panels a JOIN candidate_panels b ON a.layout_id = b.layout_id AND a.id < b.id "
            "JOIN optimized_layouts l ON l.layout_id = a.layout_id WHERE l.job_id = :j AND ST_Area(ST_Intersection(ST_Transform(a.geom, 32643), ST_Transform(b.geom, 32643))) > 0.001"),
            {"j": jid}).scalar_one()
        assert overlap == 0
        # panels keep clear of hand-mapped existing PV
        on_pv = c.execute(text(
            "SELECT count(*) FROM candidate_panels p JOIN optimized_layouts l ON l.layout_id = p.layout_id JOIN solar_detections d ON ST_Intersects(p.geom, d.geom) "
            "WHERE l.job_id = :j AND d.branch = 'osm_mapped'"), {"j": jid}).scalar_one()
        assert on_pv == 0
        # stored layout totals equal the sum of stored panels
        tot = c.execute(text("SELECT sum(l.n_panels), sum(l.capacity_kwp_dc) FROM optimized_layouts l WHERE l.job_id = :j"), {"j": jid}).one()
        n_p, wp = c.execute(text("SELECT count(*), sum(rated_power_wp) FROM candidate_panels p JOIN optimized_layouts l ON l.layout_id = p.layout_id WHERE l.job_id = :j"), {"j": jid}).one()
        assert tot[0] == n_p and abs(tot[1] * 1000 - wp) < 1e-3

    # Panel vector tile is served, the KPI cards are computed and consistent with the stored run, and building detail shows the layout.
    z = 18
    x = int((72.985 + 180) / 360 * 2**z)
    y = int((1 - math.log(math.tan(math.radians(33.68)) + 1 / math.cos(math.radians(33.68))) / math.pi) / 2 * 2**z)
    assert len(client.get(f"/api/tiles/panels/{aid}/{z}/{x}/{y}.pbf").content) > 200
    cards = {c["label"]: c for c in client.get(f"/api/dashboard/summary/{aid}").json()["cards"]}
    assert cards["Additional Panels"]["value"] == r["n_panels"] and cards["Additional Capacity"]["status"] == "computed"
    ex = client.get(f"/api/solar/existing/{aid}").json()["capacity_kwp_dc_q05_q50_q95"][1]
    assert abs(cards["Total Potential Capacity"]["value"] - (ex + r["capacity_kwp_dc"]) / 1000) < 0.002
    assert cards["Buildings with Probable PV"]["status"] in ("not_available", "computed")   # computed only where the classifier scored the buildings
    with get_engine().connect() as c:
        bid = c.execute(text("SELECT b.building_id FROM optimized_layouts l JOIN buildings b ON b.id = l.building_id WHERE l.job_id = :j LIMIT 1"), {"j": jid}).scalar_one()
    d = client.get(f"/api/buildings/{bid}").json()
    assert d["proposed_panel_count"]["status"] == "computed" and d["proposed_panel_count"]["value"] > 0

    # East-west packs at least as much capacity as tilted rows, with a lower specific yield (denser, lower tilt).
    ew = wait(client, client.post("/api/optimization/run", json={"aoi_id": aid, "objective": "max_capacity", "orientation_mode": "east_west", "time_limit_s": 1.0}).json())["result"]
    assert ew["capacity_kwp_dc"] >= runs["max_capacity"]["capacity_kwp_dc"] * 0.98
    assert ew["energy_kwh_ac"] / ew["capacity_kwp_dc"] < runs["max_capacity"]["energy_kwh_ac"] / runs["max_capacity"]["capacity_kwp_dc"]


def test_key_question_answers_are_consistent_with_stored_data(client):
    a = client.get("/api/answers/region").json()
    assert a["scope"] == "region" and all(k in a for k in ("q1", "q2", "q3", "q4", "q5", "q6", "q7"))
    n = a["q1"]["n_installations"]
    assert n > 1000 and a["q1"]["is_floor"] is True
    lo, mid, hi = a["q1"]["capacity_mwp_q05_q50_q95"]
    assert 0 < lo < mid < hi
    assert sum(v["n"] for v in a["q3"]["placement"].values()) == n                      # rooftop + ground + uncertain + unclassified = all
    assert abs(sum(v["share_of_area"] for v in a["q3"]["placement"].values()) - 1.0) < 1e-6
    rows = a["q4"]["rows"]
    assert [r["capacity_mwp_median"] for r in rows] == sorted((r["capacity_mwp_median"] for r in rows), reverse=True)
    assert sum(c["n"] for c in a["q6"]["size_classes"]) == n
    assert sum(a["q6"]["axis_bearing_hist"]["counts"]) <= n
    wi = a["q5"]["what_if_recall"]
    assert wi[-1]["assumed_osm_recall"] == 1.0 and wi[-1]["implied_missing_installations"] == pytest.approx(0)
    assert all(b["implied_total_installations"] <= a_["implied_total_installations"] for a_, b in zip(wi, wi[1:]))   # higher recall, fewer missing
    assert a["q5"]["measured"]["ai_detection_of_unmapped_pv"]["status"] in ("not_available", "estimate") and a["q5"]["status"] == "scenario"
    assert "NOT the module tilt" in a["q6"]["orientation_note"]
    assert len(a["q7"]["items"]) >= 8 and any(i["status"] == "not_available" for i in a["q7"]["items"])


def test_answers_for_an_area_use_only_that_area(client, aoi):
    a = client.get(f"/api/answers/aoi/{aoi['id']}").json()
    region = client.get("/api/answers/region").json()
    assert a["scope"] == "aoi" and a["q1"]["n_installations"] < region["q1"]["n_installations"]
    assert client.get("/api/answers/aoi/9999999").status_code == 404
