"""HTTP API (all routes under /api)."""

from __future__ import annotations

import asyncio
import json
import time
from concurrent.futures import ThreadPoolExecutor
from uuid import UUID

import httpx
from fastapi import APIRouter, HTTPException, Query, Response
from sqlalchemy import text

from backend.app.core.config import get_settings
from backend.app.core.db import get_engine
from backend.app.schemas import NOT_AVAILABLE, AcquireRequest, AOICreate, AOIOut, JobOut, Metric, OptimizeRequest, RoofRequest
from backend.app.services import buildings as B
from backend.app.services import answers as ANS
from backend.app.services import existing as E
from backend.app.services import optimize as O
from backend.app.services import roofs as R
from backend.app.services import solar as S
from geospatial.acquisition.regions import REGIONS, region_polygon
from geospatial.utilities.geo import AOIError
from shapely.geometry import mapping

router = APIRouter(prefix="/api")
_pool = ThreadPoolExecutor(max_workers=2, thread_name_prefix="job")


@router.get("/health")
def health() -> dict:
    with get_engine().connect() as conn:
        pg = conn.execute(text("SELECT postgis_version()")).scalar_one()
    return {"status": "ok", "postgis": pg}


@router.get("/regions")
def regions() -> dict:
    s = get_settings()
    feats = []
    for r in REGIONS.values():
        poly = region_polygon(r, s.data_dir, s.user_agent)
        feats.append({"type": "Feature", "properties": {"key": r.key, "name": r.name, "iso3": r.iso3, "utm_epsg": r.utm_epsg,
                                                          "max_aoi_km2": s.max_aoi_km2},
                      "geometry": mapping(poly)})
    return {"type": "FeatureCollection", "features": feats}


# ------------------------------------------------------------------ geocoding

_geo_cache: dict[str, tuple[float, list]] = {}
_geo_lock = asyncio.Lock()
_geo_last = 0.0


@router.get("/geocode")
async def geocode(q: str = Query(min_length=2, max_length=120)) -> list[dict]:
    """Place search through Nominatim (OpenStreetMap). Cached, and limited to 1 request/second as
    the Nominatim usage policy requires. Only the search text is sent."""
    global _geo_last
    key = q.strip().lower()
    hit = _geo_cache.get(key)
    if hit and time.time() - hit[0] < 3600:
        return hit[1]
    async with _geo_lock:
        wait = 1.05 - (time.time() - _geo_last)
        if wait > 0:
            await asyncio.sleep(wait)
        _geo_last = time.time()
        try:
            async with httpx.AsyncClient(timeout=15, headers={"User-Agent": get_settings().user_agent}) as c:
                r = await c.get("https://nominatim.openstreetmap.org/search",
                                params={"q": q, "format": "jsonv2", "limit": 6, "countrycodes": "pk",
                                        "viewbox": "72.78,33.81,73.30,33.49"})
                r.raise_for_status()
        except httpx.HTTPError as exc:
            raise HTTPException(502, f"Location search is unavailable: {exc}") from exc
    out = [{"name": x["display_name"], "lon": float(x["lon"]), "lat": float(x["lat"]),
            "bbox": [float(v) for v in x["boundingbox"]], "attribution": "© OpenStreetMap contributors (ODbL)"}
           for x in r.json()]
    _geo_cache[key] = (time.time(), out)
    return out


# ------------------------------------------------------------------ AOI

def _aoi_out(a: dict) -> AOIOut:
    return AOIOut(**a, buildings_acquired=B.aoi_is_acquired(a["id"]))


@router.post("/aoi", response_model=AOIOut, status_code=201)
def create_aoi(body: AOICreate) -> AOIOut:
    try:
        return _aoi_out(B.create_aoi(body.name, body.geometry))
    except AOIError as exc:
        raise HTTPException(422, str(exc)) from exc


@router.get("/aoi/{aoi_id}", response_model=AOIOut)
def get_aoi(aoi_id: int) -> AOIOut:
    a = B.get_aoi(aoi_id)
    if not a:
        raise HTTPException(404, "AOI not found")
    return _aoi_out(a)


@router.delete("/aoi/{aoi_id}", status_code=204)
def delete_aoi(aoi_id: int) -> Response:
    with get_engine().begin() as conn:
        n = conn.execute(text("DELETE FROM study_areas WHERE id = :i"), {"i": aoi_id}).rowcount
    if not n:
        raise HTTPException(404, "AOI not found")
    return Response(status_code=204)


# ------------------------------------------------------------------ data acquisition jobs

@router.post("/data/acquire", response_model=JobOut, status_code=202)
def acquire(body: AcquireRequest) -> JobOut:
    if not B.get_aoi(body.aoi_id):
        raise HTTPException(404, "AOI not found")
    job_id = B.create_job(body.aoi_id, "acquire_buildings")
    _pool.submit(B.acquire_buildings, job_id, body.aoi_id)
    return JobOut(**B.get_job(job_id))


@router.get("/data/status/{job_id}", response_model=JobOut)
def job_status(job_id: UUID) -> JobOut:
    j = B.get_job(job_id)
    if not j:
        raise HTTPException(404, "Job not found")
    return JobOut(**j)


# ------------------------------------------------------------------ buildings

@router.get("/aoi/{aoi_id}/buildings/stats")
def building_stats(aoi_id: int) -> dict:
    if not B.get_aoi(aoi_id):
        raise HTTPException(404, "AOI not found")
    if not B.aoi_is_acquired(aoi_id):
        raise HTTPException(409, "Buildings have not been retrieved for this area yet. POST /api/data/acquire first.")
    return B.aoi_building_stats(aoi_id)


_MVT_SQL = text(
    """
    WITH env AS (SELECT ST_TileEnvelope(:z, :x, :y) AS e),
    aoi AS (SELECT geom FROM study_areas WHERE id = :i),
    m AS (
      SELECT b.building_id, round(b.area_m2::numeric, 1)::float AS area_m2, b.source,
             rc.suitability, round(rc.usable_area_m2::numeric, 1)::float AS usable_m2,
             round(ge.capacity_kwp_dc::numeric, 2)::float AS pot_kwp,
             ST_AsMVTGeom(ST_Transform(ST_Intersection(b.geom, aoi.geom), 3857), env.e, 4096, 64, true) AS geom
      FROM buildings b CROSS JOIN env CROSS JOIN aoi
      LEFT JOIN LATERAL (SELECT r.suitability, r.usable_area_m2 FROM roof_constraints r JOIN analysis_jobs j ON j.id = r.job_id
                         WHERE r.building_id = b.id AND r.mode = 'screening' ORDER BY j.finished_at DESC LIMIT 1) rc ON TRUE
      LEFT JOIN LATERAL (SELECT g.capacity_kwp_dc FROM generation_estimates g WHERE g.building_id = b.id
                         AND g.scope = 'screening_potential' ORDER BY g.computed_at DESC LIMIT 1) ge ON TRUE
      WHERE b.geom && ST_Transform(env.e, 4326) AND ST_Intersects(b.geom, aoi.geom)
    )
    SELECT ST_AsMVT(m.*, 'buildings', 4096, 'geom') FROM m
    """
)


@router.get("/tiles/aoi/{aoi_id}/{z}/{x}/{y}.pbf")
def building_tile(aoi_id: int, z: int, x: int, y: int) -> Response:
    if not (0 <= z <= 22) or not (0 <= x < 2**z) or not (0 <= y < 2**z):
        raise HTTPException(400, "bad tile coordinates")
    with get_engine().connect() as conn:
        data = conn.execute(_MVT_SQL, {"z": z, "x": x, "y": y, "i": aoi_id}).scalar()
    return Response(content=bytes(data or b""), media_type="application/vnd.mapbox-vector-tile",
                    headers={"Cache-Control": "no-cache"})


@router.get("/buildings/{building_id}")
def building_detail(building_id: str) -> dict:
    with get_engine().connect() as conn:
        r = conn.execute(
            text("SELECT id, building_id, source, area_m2, confidence, provenance, ST_X(centroid) AS lon, ST_Y(centroid) AS lat, "
                 "ST_AsGeoJSON(geom)::json AS geometry FROM buildings WHERE building_id = :b"),
            {"b": building_id},
        ).mappings().first()
        if not r:
            raise HTTPException(404, "Building not found")
        rc = conn.execute(text(
            "SELECT rc.usable_area_m2, rc.suitability, rc.candidate, rc.setback_m, rc.obstacle_fraction, rc.assumptions "
            "FROM roof_constraints rc JOIN analysis_jobs j ON j.id = rc.job_id WHERE rc.building_id = :i AND rc.mode = 'screening' "
            "ORDER BY j.finished_at DESC LIMIT 1"), {"i": r["id"]}).mappings().first()
        ol = conn.execute(text(
            "SELECT l.n_panels, l.capacity_kwp_dc, l.annual_kwh_ac, l.solver_status, l.objective FROM optimized_layouts l JOIN analysis_jobs j ON j.id = l.job_id "
            "WHERE l.building_id = :i AND j.status = 'succeeded' ORDER BY j.finished_at DESC LIMIT 1"), {"i": r["id"]}).mappings().first()
        ge = conn.execute(text(
            "SELECT capacity_kwp_dc, capacity_p05_kwp, capacity_p95_kwp, annual_kwh_ac, p05_kwh, p95_kwh, specific_yield "
            "FROM generation_estimates WHERE building_id = :i AND scope = 'screening_potential' ORDER BY computed_at DESC LIMIT 1"),
            {"i": r["id"]}).mappings().first()
    na = lambda label, unit=None: Metric(label=label, value=None, unit=unit, status="not_available", message=NOT_AVAILABLE).model_dump()  # noqa: E731
    out = {
        "building_id": r["building_id"], "source": r["source"], "location": {"lon": r["lon"], "lat": r["lat"]},
        "footprint_area_m2": {"label": "Building footprint area", "value": r["area_m2"], "unit": "m2", "status": "computed",
                              "kind": "derived_from_stored_data",
                              "message": "Computed from the stored footprint polygon in a projected (UTM) CRS."},
        "source_confidence": r["confidence"], "provenance": r["provenance"], "geometry": r["geometry"],
        "pv_detection_probability": na("PV detection probability"),
        "existing_capacity_kwp": na("Existing capacity estimate", "kWp"),
        "existing_generation_kwh_year": na("Existing generation estimate", "kWh/year"),
        "available_roof_area_m2": na("Available roof area", "m2"),
        "suitability": None,
        "screening_capacity_kwp": na("Screening potential capacity", "kWp"),
        "screening_generation_kwh_year": na("Screening potential generation", "kWh/year"),
        "proposed_panel_count": na("Proposed panel count"),
        "additional_capacity_kwp": na("Additional capacity (optimized)", "kWp"),
        "additional_generation_kwh_year": na("Additional generation (optimized)", "kWh/year"),
        "assumptions": None,
    }
    if rc:
        out["available_roof_area_m2"] = Metric(label="Available roof area (screening)", value=rc["usable_area_m2"], unit="m2", status="computed",
                                               kind="estimate",
                                               message=f"Footprint minus {rc['setback_m']} m setback and {rc['obstacle_fraction']:.0%} obstacle allowance").model_dump()
        out["suitability"] = rc["suitability"]
        out["assumptions"] = rc["assumptions"]
    if ge:
        out["screening_capacity_kwp"] = Metric(label="Screening potential capacity", value=ge["capacity_kwp_dc"], unit="kWp", status="computed",
                                               kind="estimate",
                                               message=f"90% interval {ge['capacity_p05_kwp']:.1f}-{ge['capacity_p95_kwp']:.1f} kWp DC").model_dump()
        out["screening_generation_kwh_year"] = Metric(label="Screening potential generation", value=ge["annual_kwh_ac"], unit="kWh/year",
                                                      status="computed", kind="estimate",
                                                      message=f"90% interval {ge['p05_kwh']:.0f}-{ge['p95_kwh']:.0f} kWh/yr AC").model_dump()
    if ol:
        out["proposed_panel_count"] = Metric(label="Proposed panel count", value=ol["n_panels"], status="computed", kind="estimate",
                                             message=f"Optimized layout ({ol['objective'].replace('_', ' ')}), solver {ol['solver_status'].lower()}. Screening-level, not an engineering design").model_dump()
        out["additional_capacity_kwp"] = Metric(label="Additional capacity (optimized)", value=ol["capacity_kwp_dc"], unit="kWp", status="computed", kind="estimate",
                                                message="Number of modules x rated power (DC)").model_dump()
        out["additional_generation_kwh_year"] = Metric(label="Additional generation (optimized)", value=ol["annual_kwh_ac"], unit="kWh/year", status="computed",
                                                       kind="estimate", message="AC, simulated yield for each module's tilt and azimuth").model_dump()
    return out


# ------------------------------------------------------------------ solar resource and roofs

@router.post("/solar/resource", response_model=JobOut, status_code=202)
def solar_resource(body: AcquireRequest) -> JobOut:
    if not B.get_aoi(body.aoi_id):
        raise HTTPException(404, "AOI not found")
    job_id = B.create_job(body.aoi_id, "solar_resource")
    _pool.submit(S.run_resource_job, job_id, body.aoi_id)
    return JobOut(**B.get_job(job_id))


@router.get("/solar/resource/{aoi_id}")
def get_solar_resource(aoi_id: int) -> dict:
    row = S.latest_resource_row(aoi_id)
    if not row:
        raise HTTPException(404, NOT_AVAILABLE)
    row.pop("hourly_path", None)
    return row


@router.post("/solar/existing", response_model=JobOut, status_code=202)
def solar_existing(body: AcquireRequest) -> JobOut:
    if not B.get_aoi(body.aoi_id):
        raise HTTPException(404, "AOI not found")
    if not S.latest_resource_row(body.aoi_id):
        raise HTTPException(409, "Solar resource has not been retrieved for this area yet.")
    job_id = B.create_job(body.aoi_id, "existing_pv")
    _pool.submit(E.run_existing_job, job_id, body.aoi_id)
    return JobOut(**B.get_job(job_id))


@router.get("/solar/existing/{aoi_id}")
def solar_existing_summary(aoi_id: int) -> dict:
    r = E.existing_summary(aoi_id)
    if not r:
        raise HTTPException(404, NOT_AVAILABLE)
    return r


@router.get("/solar/detections/{aoi_id}")
def solar_detections(aoi_id: int) -> dict:
    """GeoJSON of hand-mapped PV in the area. Each feature carries its verification status and a geometry note."""
    with get_engine().connect() as conn:
        rows = conn.execute(text(
            "SELECT d.id, d.branch, d.verification_status, d.area_m2, d.geometry_note, d.source_dataset, d.attributes, ST_AsGeoJSON(ST_Intersection(d.geom, a.geom))::json AS g "
            "FROM solar_detections d JOIN study_areas a ON ST_Intersects(d.geom, a.geom) WHERE a.id = :a ORDER BY d.id"), {"a": aoi_id}).mappings().all()
    return {"type": "FeatureCollection", "features": [
        {"type": "Feature", "geometry": r["g"], "properties": {"id": r["id"], "branch": r["branch"], "verification_status": r["verification_status"],
                                                                "area_m2": r["area_m2"], "note": r["geometry_note"], "source": r["source_dataset"],
                                                                "operator": (r["attributes"] or {}).get("operator")}} for r in rows]}


@router.post("/optimization/run", response_model=JobOut, status_code=202)
def optimization_run(body: OptimizeRequest) -> JobOut:
    if not B.get_aoi(body.aoi_id):
        raise HTTPException(404, "AOI not found")
    params = body.model_dump(exclude={"aoi_id"}, exclude_none=True)
    try:
        O.validate_request(params)
    except (ValueError, TypeError) as exc:
        raise HTTPException(422, str(exc)) from exc
    if not B.aoi_is_acquired(body.aoi_id):
        raise HTTPException(409, "Buildings have not been retrieved for this area yet.")
    if not S.latest_resource_row(body.aoi_id):
        raise HTTPException(409, "Solar resource has not been retrieved for this area yet.")
    job_id = B.create_job(body.aoi_id, "optimization", params)
    _pool.submit(O.run_optimization_job, job_id, body.aoi_id, params)
    return JobOut(**B.get_job(job_id))


@router.get("/optimization/summary/{aoi_id}")
def optimization_summary(aoi_id: int) -> dict:
    """Latest completed run overall and per objective. 404 with the standard message if the optimizer has never run."""
    latest = O.latest_optimization(aoi_id)
    if not latest:
        raise HTTPException(404, NOT_AVAILABLE)
    return {"latest": latest, "max_capacity": O.latest_optimization(aoi_id, "max_capacity"), "max_energy": O.latest_optimization(aoi_id, "max_energy")}


_PANEL_MVT = text(
    """
    WITH env AS (SELECT ST_TileEnvelope(:z, :x, :y) AS e),
    job AS (SELECT id FROM analysis_jobs WHERE study_area_id = :a AND kind = 'optimization' AND status = 'succeeded' ORDER BY finished_at DESC LIMIT 1),
    m AS (
      SELECT b.building_id, p.tilt_degrees AS tilt, p.azimuth_degrees AS az, p.rated_power_wp AS wp,
             round(p.estimated_annual_kwh::numeric, 1)::float AS kwh,
             ST_AsMVTGeom(ST_Transform(p.geom, 3857), env.e, 4096, 64, true) AS geom
      FROM candidate_panels p JOIN optimized_layouts l ON l.layout_id = p.layout_id JOIN job ON l.job_id = job.id
           JOIN buildings b ON b.id = p.building_id CROSS JOIN env
      WHERE p.geom && ST_Transform(env.e, 4326)
    )
    SELECT ST_AsMVT(m.*, 'panels', 4096, 'geom') FROM m
    """
)


@router.get("/tiles/panels/{aoi_id}/{z}/{x}/{y}.pbf")
def panel_tile(aoi_id: int, z: int, x: int, y: int) -> Response:
    """Optimized panel polygons of the latest successful optimization run. Empty until the optimizer has run."""
    if not (0 <= z <= 22) or not (0 <= x < 2**z) or not (0 <= y < 2**z):
        raise HTTPException(400, "bad tile coordinates")
    with get_engine().connect() as conn:
        data = conn.execute(_PANEL_MVT, {"z": z, "x": x, "y": y, "a": aoi_id}).scalar()
    return Response(content=bytes(data or b""), media_type="application/vnd.mapbox-vector-tile", headers={"Cache-Control": "no-cache"})


@router.get("/answers/region")
def answers_region() -> dict:
    """The seven key questions for all hand-mapped PV in Islamabad."""
    return ANS.answers(None)


@router.get("/answers/aoi/{aoi_id}")
def answers_aoi(aoi_id: int) -> dict:
    if not B.get_aoi(aoi_id):
        raise HTTPException(404, "AOI not found")
    return ANS.answers(aoi_id)


_PV_MVT = text(
    """
    WITH env AS (SELECT ST_TileEnvelope(:z, :x, :y) AS e),
    m AS (
      SELECT d.id, round(d.area_m2::numeric, 0)::float AS area_m2, COALESCE(d.attributes->>'placement', 'unclassified') AS placement,
             ST_AsMVTGeom(ST_Transform(CASE WHEN CAST(:a AS bigint) IS NULL THEN d.geom ELSE ST_Intersection(d.geom, (SELECT geom FROM study_areas WHERE id = CAST(:a AS bigint))) END, 3857),
                          env.e, 4096, 32, true) AS geom
      FROM solar_detections d CROSS JOIN env WHERE d.branch = 'osm_mapped' AND d.geom && ST_Transform(env.e, 4326)
        AND (CAST(:a AS bigint) IS NULL OR ST_Intersects(d.geom, (SELECT geom FROM study_areas WHERE id = CAST(:a AS bigint))))
    )
    SELECT ST_AsMVT(m.*, 'pv', 4096, 'geom') FROM m
    """
)


@router.get("/tiles/pv/{z}/{x}/{y}.pbf")
def pv_tile(z: int, x: int, y: int, aoi: int | None = None) -> Response:
    """Hand-mapped PV (observed); clipped to the drawn area when `aoi` is given."""
    if not (0 <= z <= 22) or not (0 <= x < 2**z) or not (0 <= y < 2**z):
        raise HTTPException(400, "bad tile coordinates")
    with get_engine().connect() as conn:
        data = conn.execute(_PV_MVT, {"z": z, "x": x, "y": y, "a": aoi}).scalar()
    return Response(content=bytes(data or b""), media_type="application/vnd.mapbox-vector-tile", headers={"Cache-Control": "public, max-age=600"})


@router.post("/roofs/analyze", response_model=JobOut, status_code=202)
def roofs_analyze(body: RoofRequest) -> JobOut:
    if not B.get_aoi(body.aoi_id):
        raise HTTPException(404, "AOI not found")
    params = body.model_dump(exclude={"aoi_id"}, exclude_none=True)
    try:
        R.validate_params(R.params_from_request(params))
    except (ValueError, TypeError) as exc:
        raise HTTPException(422, str(exc)) from exc
    if not B.aoi_is_acquired(body.aoi_id):
        raise HTTPException(409, "Buildings have not been retrieved for this area yet.")
    if not S.latest_resource_row(body.aoi_id):
        raise HTTPException(409, "Solar resource has not been retrieved for this area yet.")
    job_id = B.create_job(body.aoi_id, "roof_screening", params)
    _pool.submit(R.run_roof_job, job_id, body.aoi_id, params)
    return JobOut(**B.get_job(job_id))


@router.get("/roofs/{aoi_id}")
def roofs_summary(aoi_id: int) -> dict:
    r = R.roof_summary(aoi_id)
    if not r:
        raise HTTPException(404, NOT_AVAILABLE)
    return r


@router.get("/dashboard/summary/{aoi_id}")
def dashboard_summary(aoi_id: int) -> dict:
    """KPI cards. Every analysis that has not run reports `not_available`, never a placeholder."""
    a = B.get_aoi(aoi_id)
    if not a:
        raise HTTPException(404, "AOI not found")
    na = lambda label, unit=None: Metric(label=label, value=None, unit=unit, status="not_available", message=NOT_AVAILABLE)  # noqa: E731
    cards: list[Metric] = [Metric(label="Selected Area", value=round(a["area_km2"], 4), unit="km2", status="computed",
                                  kind="derived_from_stored_data")]
    if B.aoi_is_acquired(aoi_id):
        st = B.aoi_building_stats(aoi_id)
        cards += [Metric(label="Total Buildings", value=st["n_buildings"], status="computed", kind="derived_from_stored_data",
                         message="VIDA Open Buildings footprints intersecting the area (model-derived, not a survey)."),
                  Metric(label="Total Building Footprint Area", value=round(st["total_footprint_area_m2"], 1), unit="m2",
                         status="computed", kind="derived_from_stored_data")]
    else:
        cards += [na("Total Buildings"), na("Total Building Footprint Area", "m2")]
    det = _detection_counts(aoi_id)
    if det:
        cards += [Metric(label="Buildings with Probable PV", value=det["n_flagged"], status="computed", kind="estimate",
                         message=f"Model-flagged from Sentinel-2 spectra (10 m), not verified. Of {det['n_flagged_unmapped']} flagged, no PV is mapped in OSM. Validation: see Detection tab.")]
    else:
        cards += [na("Buildings with Probable PV")]
    ex = E.existing_summary(aoi_id)
    if ex:
        cq, eq = ex["capacity_kwp_dc_q05_q50_q95"], ex["annual_kwh_ac_q05_q50_q95"]
        cards += [Metric(label="Verified Existing Installations", value=ex["n_mapped_installations"], status="computed", kind="observed",
                         message="Hand-mapped in OpenStreetMap (human-traced). A floor: unmapped PV is not counted."),
                  Metric(label="Existing Solar Capacity", value=round(cq[1] / 1000, 3), unit="MWp", status="computed", kind="estimate",
                         message=f"Mapped installations only (a floor). 90% interval {cq[0] / 1000:.2f}-{cq[2] / 1000:.2f} MWp DC"),
                  Metric(label="Existing Annual Generation", value=round(eq[1] / 1000, 1), unit="MWh/year", status="computed", kind="estimate",
                         message=f"Mapped installations only (a floor). 90% interval {eq[0] / 1000:,.0f}-{eq[2] / 1000:,.0f} MWh/yr AC")]
    else:
        cards += [na("Verified Existing Installations"), na("Existing Solar Capacity", "MWp"), na("Existing Annual Generation", "MWh")]
    roof = R.roof_summary(aoi_id)
    if roof:
        cq, eq = roof["aggregate_capacity_kwp_q05_q50_q95"], roof["aggregate_energy_kwh_q05_q50_q95"]
        cards += [Metric(label="Candidate Rooftop Area", value=round(roof["candidate_roof_footprint_area_m2"], 0), unit="m2", status="computed",
                         kind="estimate", message="Footprint area of roofs classed suitable or marginal in screening"),
                  Metric(label="Estimated Usable Rooftop Area", value=round(roof["estimated_usable_area_m2"], 0), unit="m2", status="computed",
                         kind="estimate", message="After setback and obstacle allowance (screening assumptions)"),
                  Metric(label="Screening Potential Capacity", value=round(cq[1] / 1000, 3), unit="MWp", status="computed", kind="estimate",
                         message=f"90% interval {cq[0] / 1000:.2f}-{cq[2] / 1000:.2f} MWp DC. Screening, not an optimized layout"),
                  Metric(label="Screening Potential Generation", value=round(eq[1] / 1000, 1), unit="MWh/year", status="computed", kind="estimate",
                         message=f"90% interval {eq[0] / 1000:,.0f}-{eq[2] / 1000:,.0f} MWh/yr AC")]
    else:
        cards += [na("Candidate Rooftop Area", "m2"), na("Estimated Usable Rooftop Area", "m2"), na("Screening Potential Capacity", "MWp"),
                  na("Screening Potential Generation", "MWh/year")]
    opt = O.latest_optimization(aoi_id)
    if opt:
        eq = opt["energy_kwh_ac_q05_q50_q95"]
        lab = f"{opt['objective'].replace('_', ' ')}, {opt['orientation_mode'].replace('_', ' ')}"
        cards += [Metric(label="Additional Panels", value=opt["n_panels"], status="computed", kind="estimate", message=f"Optimized layout ({lab}) on {opt['n_roofs_with_panels']} roofs"),
                  Metric(label="Additional Capacity", value=round(opt["capacity_kwp_dc"] / 1000, 3), unit="MWp", status="computed", kind="estimate",
                         message="Modules x rated power (DC). Optimal over generated candidate placements"),
                  Metric(label="Additional Generation", value=round(eq[1] / 1000, 1), unit="MWh/year", status="computed", kind="estimate",
                         message=f"AC. 90% interval {eq[0] / 1000:,.0f}-{eq[2] / 1000:,.0f} MWh/yr (weather-year and model-structure uncertainty only)")]
        ex = opt.get("existing")
        if ex:
            tc = ex["capacity_kwp_q"][1] + opt["capacity_kwp_dc"]
            te = [ex["energy_kwh_q"][i] + eq[i] for i in range(3)]
            cards += [Metric(label="Total Potential Capacity", value=round(tc / 1000, 3), unit="MWp", status="computed", kind="estimate",
                             message="Mapped existing (a floor) + additional. Existing PV on roofs with mapped PV is excluded from the additional layout"),
                      Metric(label="Total Potential Generation", value=round(te[1] / 1000, 1), unit="MWh/year", status="computed", kind="estimate",
                             message=f"Interval {te[0] / 1000:,.0f}-{te[2] / 1000:,.0f} MWh/yr assumes the components' uncertainties move together"),
                      Metric(label="Estimated Energy Increase", value=round(100 * eq[1] / ex["energy_kwh_q"][1], 0), unit="%", status="computed", kind="estimate",
                             message="Additional / mapped existing. Existing is a floor, so this is an upper-leaning ratio")]
        else:
            cards += [na("Total Potential Capacity", "MWp"), na("Total Potential Generation", "MWh/year"), na("Estimated Energy Increase", "%")]
    else:
        cards += [na("Additional Panels"), na("Additional Capacity", "MWp"), na("Additional Generation", "MWh/year"),
                  na("Total Potential Capacity", "MWp"), na("Total Potential Generation", "MWh/year"), na("Estimated Energy Increase", "%")]
    return {"aoi_id": aoi_id, "cards": [c.model_dump() for c in cards]}


# ------------------------------------------------------------------ sun, weather, planner, 3D scene

from backend.app.schemas import PlanRequest  # noqa: E402
from backend.app.services import cycles as CY  # noqa: E402
from backend.app.services import planner as PL  # noqa: E402
from backend.app.services import weather as WX  # noqa: E402


@router.get("/solar/cycles/{aoi_id}")
def solar_cycles(aoi_id: int, tilt: float = Query(25, ge=0, le=60), azimuth: float = Query(180, ge=0, le=360)) -> dict:
    row = S.latest_resource_row(aoi_id)
    if not row:
        raise HTTPException(404, NOT_AVAILABLE)
    return CY.cycles(aoi_id, row["id"], tilt, azimuth)


@router.get("/weather/forecast")
def weather_forecast(lat: float = Query(ge=-90, le=90), lon: float = Query(ge=-180, le=180), tilt: float = Query(25, ge=0, le=60),
                     azimuth: float = Query(180, ge=0, le=360)) -> dict:
    try:
        return WX.forecast(lat, lon, tilt, azimuth)
    except Exception as exc:  # noqa: BLE001 - the live source being unreachable is reported, never replaced by invented data
        raise HTTPException(502, f"Weather forecast unavailable ({type(exc).__name__}: {exc}). No substitute data is shown.") from exc


@router.get("/planner/presets")
def planner_presets() -> dict:
    return {"appliances": PL.presets(), "note": "Typical nameplate figures offered as editable starting points; they are assumptions, not measurements of your devices."}


def _plan(body: PlanRequest) -> dict:
    if not B.get_aoi(body.aoi_id):
        raise HTTPException(404, "AOI not found")
    if not S.latest_resource_row(body.aoi_id):
        raise HTTPException(409, "Solar resource has not been retrieved for this area yet. Run the Solar resource step first.")
    apps = [a.model_dump() for a in body.appliances]
    try:
        return PL.simulate_plan(body.aoi_id, apps, body.n_consumers, body.tilt_deg, body.azimuth_deg, tuple(sorted({0.5, 0.7, 0.9, body.target_solar_fraction})), body.battery_kwh)
    except ValueError as exc:
        raise HTTPException(422, str(exc)) from exc


@router.post("/planner/simulate")
def planner_simulate(body: PlanRequest) -> dict:
    return _plan(body)


@router.post("/planner/recommend")
def planner_recommend(body: PlanRequest) -> dict:
    plan = _plan(body)
    pick = next((s for s in plan["sizing_for_solar_fraction"] if abs(s["target_solar_fraction"] - body.target_solar_fraction) < 1e-9), None)
    if body.sizing_basis == "target_fraction":
        if not pick or not pick.get("reachable"):
            raise HTTPException(422, (pick or {}).get("message", "Target not reachable") + " Choose a lower target, add a battery, or use the balanced size.")
        req_kwp, basis = pick["capacity_kwp"], f"size that meets {body.target_solar_fraction:.0%} of consumption directly from PV"
    elif body.sizing_basis == "net_zero":
        req_kwp, basis = plan["net_zero"]["capacity_kwp"], "annual energy balance (generation = consumption)"
    else:
        req_kwp, basis = plan["balanced"]["capacity_kwp"], "balanced: largest PV whose output is at least 70% used on site"
    return {"plan": plan, "sizing_basis": body.sizing_basis, "sizing_basis_text": basis, "required_kwp": req_kwp,
            "where": PL.recommend_roofs(body.aoi_id, req_kwp, body.strategy, body.n_consumers)}


@router.get("/aoi/{aoi_id}/scene3d")
def scene3d(aoi_id: int, panels: bool = True, max_buildings: int = Query(20000, ge=100, le=60000), max_panels: int = Query(80000, ge=0, le=200000)) -> dict:
    """Buildings with a height (OSM tag if present, otherwise an explicitly assumed height) and optimized panels with tilt and azimuth."""
    if not B.get_aoi(aoi_id):
        raise HTTPException(404, "AOI not found")
    if not B.aoi_is_acquired(aoi_id):
        raise HTTPException(409, "Buildings have not been retrieved for this area yet.")
    assumed = 6.0
    with get_engine().connect() as c:
        rows = c.execute(text(
            "SELECT b.building_id, ST_AsGeoJSON(b.geom, 7)::json AS g, b.attributes AS at, b.area_m2, rc.usable_area_m2 AS usable, ge.capacity_kwp_dc AS pot "
            "FROM buildings b JOIN study_areas a ON ST_Intersects(b.geom, a.geom) "
            "LEFT JOIN LATERAL (SELECT r.usable_area_m2 FROM roof_constraints r JOIN analysis_jobs j ON j.id = r.job_id WHERE r.building_id = b.id AND r.mode = 'screening' "
            "ORDER BY j.finished_at DESC LIMIT 1) rc ON TRUE "
            "LEFT JOIN LATERAL (SELECT g.capacity_kwp_dc FROM generation_estimates g WHERE g.building_id = b.id AND g.scope = 'screening_potential' "
            "ORDER BY g.computed_at DESC LIMIT 1) ge ON TRUE "
            "WHERE a.id = :a ORDER BY b.area_m2 DESC LIMIT :m"), {"a": aoi_id, "m": max_buildings}).mappings().all()
        feats = []
        for r in rows:
            at, hsrc = r["at"] or {}, "assumed"
            h = assumed
            if at.get("height_m"):
                h, hsrc = float(at["height_m"]), "osm_height"
            elif at.get("levels"):
                h, hsrc = float(at["levels"]) * 3.2, "osm_levels_x_3.2m"
            props = {"id": r["building_id"], "h": round(h, 1), "hsrc": hsrc, "area_m2": round(float(r["area_m2"]), 1)}
            if r["usable"] is not None:                       # same property names as the 2D tiles, so one colour ramp serves both views
                props["usable_m2"] = round(float(r["usable"]), 1)
            if r["pot"] is not None:
                props["pot_kwp"] = round(float(r["pot"]), 2)
            feats.append({"type": "Feature", "geometry": r["g"], "properties": props})
        pf, n_total_panels = [], 0
        if panels:
            n_total_panels = c.execute(text(
                "SELECT count(*) FROM candidate_panels p JOIN optimized_layouts l ON l.layout_id = p.layout_id WHERE l.job_id = (SELECT id FROM analysis_jobs WHERE study_area_id=:a "
                "AND kind='optimization' AND status='succeeded' ORDER BY finished_at DESC LIMIT 1)"), {"a": aoi_id}).scalar_one()
            if n_total_panels:
                pr = c.execute(text(
                    "SELECT p.building_id AS bid, b.building_id AS bkey, ST_AsGeoJSON(p.geom, 7)::json AS g, p.tilt_degrees AS t, p.azimuth_degrees AS az, p.panel_length_m AS len "
                    "FROM candidate_panels p JOIN optimized_layouts l ON l.layout_id = p.layout_id JOIN buildings b ON b.id = p.building_id "
                    "WHERE l.job_id = (SELECT id FROM analysis_jobs WHERE study_area_id=:a AND kind='optimization' AND status='succeeded' ORDER BY finished_at DESC LIMIT 1) LIMIT :m"),
                    {"a": aoi_id, "m": max_panels}).mappings().all()
                pf = [{"type": "Feature", "geometry": r["g"], "properties": {"b": r["bkey"], "t": r["t"], "az": r["az"], "len": r["len"]}} for r in pr]
        pvf = []
        for r in c.execute(text("SELECT d.id, ST_AsGeoJSON(d.geom, 7)::json AS g FROM solar_detections d JOIN study_areas a ON ST_Intersects(d.geom, a.geom) "
                                "WHERE a.id=:a AND d.branch='osm_mapped' LIMIT 20000"), {"a": aoi_id}).mappings():
            pvf.append({"type": "Feature", "geometry": r["g"], "properties": {"id": r["id"]}})
    return {"buildings": {"type": "FeatureCollection", "features": feats}, "panels": {"type": "FeatureCollection", "features": pf},
            "existing_pv": {"type": "FeatureCollection", "features": pvf}, "n_panels_total": n_total_panels, "panels_truncated": bool(n_total_panels > len(pf)),
            "height_note": f"Heights come from OSM height or building:levels x 3.2 m where tagged; every other building uses an assumed {assumed} m. Heights are not measured here and drive only the 3D view and shadows, never the energy estimates.",
            "height_sources": {k: sum(1 for f in feats if f["properties"]["hsrc"] == k) for k in {f["properties"]["hsrc"] for f in feats}}}


@router.get("/export/{aoi_id}/{kind}")
def export_aoi(aoi_id: int, kind: str) -> Response:
    """Download stored results for an area: csv (per building), geojson (buildings, mapped PV, optimized panels) or gpkg."""
    from backend.app.services import export as EX
    if kind not in ("csv", "geojson", "gpkg"):
        raise HTTPException(404, "Unknown export. Use csv, geojson or gpkg.")
    if not B.get_aoi(aoi_id):
        raise HTTPException(404, "AOI not found")
    if not B.aoi_is_acquired(aoi_id):
        raise HTTPException(409, "Buildings have not been retrieved for this area yet.")
    data, mime, name = EX.export_bytes(aoi_id, kind)
    return Response(content=data, media_type=mime, headers={"Content-Disposition": f'attachment; filename="{name}"'})


def _detection_counts(aoi_id: int) -> dict | None:
    with get_engine().connect() as c:
        r = c.execute(text(
            "SELECT count(*) FILTER (WHERE p.predicted_class='pv_like') AS flagged, "
            "count(*) FILTER (WHERE p.predicted_class='pv_like' AND NOT (p.confidence_info->>'labelled_osm_positive')::bool) AS flagged_unmapped, count(*) AS scored "
            "FROM rooftop_predictions p JOIN buildings b ON b.id = p.building_id JOIN study_areas a ON ST_Intersects(b.geom, a.geom) "
            "JOIN model_versions m ON m.id = p.model_version_id WHERE a.id = :a AND m.name = 's2_building_xgb_pu_v1'"), {"a": aoi_id}).one()
    return {"n_flagged": r[0], "n_flagged_unmapped": r[1], "n_scored": r[2]} if r[2] else None


@router.get("/detection/summary/{aoi_id}")
def detection_summary(aoi_id: int) -> dict:
    """Sentinel-2 building classifier: counts in the area and the validation metrics stored when it was trained."""
    det = _detection_counts(aoi_id)
    with get_engine().connect() as c:
        m = c.execute(text("SELECT payload FROM regional_summaries WHERE key='building_pv_classifier'")).scalar()
    if not det or not m:
        raise HTTPException(404, NOT_AVAILABLE)
    return {"counts": det, "validation": m, "status": "estimate",
            "caveat": "PU labels: OSM-mapped = positive, everything else unlabelled. Flags are candidates for checking, not confirmed PV. 10 m pixels cannot resolve small rooftop modules."}


@router.get("/tiles/flagged/{aoi_id}/{z}/{x}/{y}.pbf")
def flagged_tile(aoi_id: int, z: int, x: int, y: int) -> Response:
    if not (0 <= z <= 22) or not (0 <= x < 2**z) or not (0 <= y < 2**z):
        raise HTTPException(400, "bad tile coordinates")
    sql = text("""
      WITH env AS (SELECT ST_TileEnvelope(:z,:x,:y) AS e),
      m AS (SELECT b.building_id, round(p.pv_probability::numeric,3)::float AS score, (p.confidence_info->>'labelled_osm_positive')::bool AS osm_mapped,
                   ST_AsMVTGeom(ST_Transform(ST_Intersection(b.geom,a.geom),3857), env.e, 4096, 64, true) AS geom
            FROM rooftop_predictions p JOIN model_versions mv ON mv.id=p.model_version_id AND mv.name='s2_building_xgb_pu_v1'
            JOIN buildings b ON b.id=p.building_id CROSS JOIN env JOIN study_areas a ON a.id=:a AND ST_Intersects(b.geom,a.geom)
            WHERE p.predicted_class='pv_like' AND b.geom && ST_Transform(env.e,4326))
      SELECT ST_AsMVT(m.*,'flagged',4096,'geom') FROM m""")
    with get_engine().connect() as c:
        data = c.execute(sql, {"z": z, "x": x, "y": y, "a": aoi_id}).scalar()
    return Response(content=bytes(data or b""), media_type="application/vnd.mapbox-vector-tile", headers={"Cache-Control": "no-cache"})
