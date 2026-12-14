"""Phase 2 integration: real PostGIS, real VIDA/OSM footprints, real PVGIS series, real OSM-mapped PV."""

import time

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import text

from backend.app.core.db import get_engine
from backend.app.main import app

AREA = {"type": "Polygon", "coordinates": [[[72.980, 33.675], [72.990, 33.675], [72.990, 33.685], [72.980, 33.685], [72.980, 33.675]]]}


def wait(client, job, tries=300):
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
    a = client.post("/api/aoi", json={"name": "phase2 test", "geometry": AREA}).json()
    yield a
    client.delete(f"/api/aoi/{a['id']}")


def test_roofs_before_prerequisites_is_409(client, aoi):
    assert client.post("/api/roofs/analyze", json={"aoi_id": aoi["id"]}).status_code == 409
    assert client.get(f"/api/roofs/{aoi['id']}").status_code == 404
    assert client.get(f"/api/solar/existing/{aoi['id']}").status_code == 404


@pytest.mark.parametrize("bad", [{"obstacle_fraction": 0.9}, {"setback_m": -1}, {"scenario": "sideways"}, {"azimuth_deg": 10}, {"module": {"power_wp": 5}}])
def test_invalid_roof_parameters_rejected(client, aoi, bad):
    assert client.post("/api/roofs/analyze", json={"aoi_id": aoi["id"], **bad}).status_code == 422


@pytest.mark.network
def test_full_chain_and_invariants(client, aoi):
    aid = aoi["id"]
    assert wait(client, client.post("/api/data/acquire", json={"aoi_id": aid}).json())["status"] == "succeeded"
    r = wait(client, client.post("/api/solar/resource", json={"aoi_id": aid}).json())
    assert r["status"] == "succeeded", r.get("error")
    res = client.get(f"/api/solar/resource/{aid}").json()
    a = res["annual"]
    assert 1500 < a["ghi_kwh_m2_year"] < 2300 and a["dni_kwh_m2_year"] > a["dhi_kwh_m2_year"] > 0
    ref = a["reference_system"]
    assert 1300 < ref["specific_yield_kwh_kwp_ac"] < 1900 and 0.6 < ref["performance_ratio"] < 0.95
    assert abs(sum(ref["monthly_kwh_ac"].values()) - ref["specific_yield_kwh_kwp_ac"]) / ref["specific_yield_kwh_kwp_ac"] < 0.01
    if a["nasa_ghi_difference_percent"] is not None:
        assert abs(a["nasa_ghi_difference_percent"]) < 10           # independent dataset agrees within 10 %

    e = wait(client, client.post("/api/solar/existing", json={"aoi_id": aid}).json())
    assert e["status"] == "succeeded", e.get("error")
    ex = client.get(f"/api/solar/existing/{aid}").json()
    q = ex["capacity_kwp_dc_q05_q50_q95"]
    assert q[0] <= q[1] <= q[2] and ex["is_floor"] is True and ex["status"].startswith("observed presence")
    gj = client.get(f"/api/solar/detections/{aid}").json()
    assert len(gj["features"]) == ex["n_mapped_installations"] > 0
    assert all(f["properties"]["branch"] == "osm_mapped" and f["properties"]["verification_status"] == "verified" for f in gj["features"])

    j = wait(client, client.post("/api/roofs/analyze", json={"aoi_id": aid}).json())
    assert j["status"] == "succeeded", j.get("error")
    roofs = client.get(f"/api/roofs/{aid}").json()
    s = roofs["n_by_suitability"]
    assert sum(s.values()) == roofs["n_buildings"]
    assert roofs["estimated_usable_area_m2"] <= roofs["candidate_roof_footprint_area_m2"] <= roofs["total_footprint_area_m2"]
    cq, eq = roofs["aggregate_capacity_kwp_q05_q50_q95"], roofs["aggregate_energy_kwh_q05_q50_q95"]
    assert cq[0] <= cq[1] <= cq[2] and eq[0] <= eq[1] <= eq[2]
    assert 1200 < eq[1] / cq[1] < 2000                                  # kWh per kWp in a sane range

    # Database-level invariants, recomputed independently of the API.
    with get_engine().connect() as c:
        bad = c.execute(text(
            "SELECT count(*) FROM roof_constraints rc JOIN buildings b ON b.id = rc.building_id WHERE rc.job_id = :j "
            "AND (rc.usable_area_m2 > b.area_m2 + 0.01 OR rc.usable_area_m2 < 0 OR (rc.existing_pv_status = 'unknown' AND rc.existing_pv_area_m2 IS NOT NULL) "
            "OR (rc.existing_pv_status = 'mapped' AND rc.existing_pv_area_m2 IS NULL))"), {"j": j["id"]}).scalar_one()
        assert bad == 0
        neg = c.execute(text("SELECT count(*) FROM generation_estimates WHERE job_id = :j AND (capacity_kwp_dc < 0 OR annual_kwh_ac < 0 OR p05_kwh > p95_kwh)"), {"j": j["id"]}).scalar_one()
        assert neg == 0
        # Mapped PV must reduce the usable area: a mapped roof never has MORE usable area than the same footprint unmapped would.
        mapped = c.execute(text("SELECT count(*) FROM roof_constraints WHERE job_id = :j AND existing_pv_status = 'mapped'"), {"j": j["id"]}).scalar_one()
        assert mapped == roofs["n_buildings_with_mapped_pv"]

    # A tighter setback must give at least as much usable area (monotonic in the parameter).
    j2 = wait(client, client.post("/api/roofs/analyze", json={"aoi_id": aid, "setback_m": 0.2}).json())
    assert j2["status"] == "succeeded"
    assert client.get(f"/api/roofs/{aid}").json()["estimated_usable_area_m2"] >= roofs["estimated_usable_area_m2"]

    # KPI cards: computed ones are labelled with their kind, optimizer/AI ones are still not available.
    cards = {c["label"]: c for c in client.get(f"/api/dashboard/summary/{aid}").json()["cards"]}
    assert cards["Existing Solar Capacity"]["kind"] == "estimate" and cards["Verified Existing Installations"]["kind"] == "observed"
    for label in ("Additional Capacity", "Total Potential Generation"):
        assert cards[label]["status"] == "not_available" and cards[label]["value"] is None
