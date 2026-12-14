"""Exports of stored results with provenance. Everything is read from the database; nothing is recomputed or invented."""

from __future__ import annotations

import io
import tempfile
from pathlib import Path

import geopandas as gpd
import pandas as pd
from sqlalchemy import text

from backend.app.core.db import get_engine

LICENSE = "Contains © VIDA / Google / Microsoft Open Buildings (ODbL) and © OpenStreetMap contributors (ODbL); PVGIS © European Union. Estimates, not measurements."

BUILDINGS_SQL = """
SELECT b.building_id, b.source, round(b.area_m2::numeric,1)::float AS footprint_m2,
       rc.suitability, round(rc.usable_area_m2::numeric,1)::float AS usable_roof_m2, rc.existing_pv_status,
       round(ge.capacity_kwp_dc::numeric,2)::float AS screening_potential_kwp, round(ge.annual_kwh_ac::numeric,0)::float AS screening_potential_kwh_yr,
       ol.n_panels AS optimized_panels, round(ol.capacity_kwp_dc::numeric,2)::float AS optimized_kwp, round(ol.annual_kwh_ac::numeric,0)::float AS optimized_kwh_yr,
       b.geom
FROM buildings b JOIN study_areas a ON ST_Intersects(b.geom, a.geom)
LEFT JOIN LATERAL (SELECT r.* FROM roof_constraints r JOIN analysis_jobs j ON j.id = r.job_id WHERE r.building_id = b.id AND r.mode='screening' ORDER BY j.finished_at DESC LIMIT 1) rc ON TRUE
LEFT JOIN LATERAL (SELECT g.* FROM generation_estimates g WHERE g.building_id = b.id AND g.scope='screening_potential' ORDER BY g.computed_at DESC LIMIT 1) ge ON TRUE
LEFT JOIN LATERAL (SELECT l.* FROM optimized_layouts l JOIN analysis_jobs j ON j.id = l.job_id WHERE l.building_id = b.id AND j.status='succeeded' ORDER BY j.finished_at DESC LIMIT 1) ol ON TRUE
WHERE a.id = :a ORDER BY b.building_id
"""
PANELS_SQL = """
SELECT b.building_id, p.tilt_degrees AS tilt_deg, p.azimuth_degrees AS azimuth_deg, p.rated_power_wp, round(p.estimated_annual_kwh::numeric,1)::float AS est_kwh_yr, p.geom
FROM candidate_panels p JOIN optimized_layouts l ON l.layout_id = p.layout_id JOIN buildings b ON b.id = p.building_id
WHERE l.job_id = (SELECT id FROM analysis_jobs WHERE study_area_id=:a AND kind='optimization' AND status='succeeded' ORDER BY finished_at DESC LIMIT 1)
"""
PV_SQL = """
SELECT d.id, d.source_dataset, d.verification_status, round(d.area_m2::numeric,0)::float AS outline_m2, d.attributes->>'placement' AS placement, d.geom
FROM solar_detections d JOIN study_areas a ON ST_Intersects(d.geom, a.geom) WHERE a.id=:a AND d.branch='osm_mapped'
"""


def _gdf(sql: str, aoi_id: int) -> gpd.GeoDataFrame:
    with get_engine().connect() as c:
        return gpd.read_postgis(text(sql), c, geom_col="geom", params={"a": aoi_id}, crs=4326)


def layers(aoi_id: int) -> dict[str, gpd.GeoDataFrame]:
    out = {"buildings": _gdf(BUILDINGS_SQL, aoi_id), "existing_pv_mapped": _gdf(PV_SQL, aoi_id)}
    p = _gdf(PANELS_SQL, aoi_id)
    if len(p):
        out["optimized_panels"] = p
    return out


def export_bytes(aoi_id: int, kind: str) -> tuple[bytes, str, str]:
    L = layers(aoi_id)
    if kind == "csv":
        df = pd.DataFrame(L["buildings"].drop(columns="geom"))
        buf = io.StringIO()
        buf.write(f"# SolarGeoAI per-building results. Blank = analysis not run. {LICENSE}\n")
        df.to_csv(buf, index=False)
        return buf.getvalue().encode("utf-8"), "text/csv", f"solargeoai_aoi{aoi_id}_buildings.csv"
    if kind == "geojson":
        import json
        fc = {"type": "FeatureCollection", "license": LICENSE, "layers": {k: json.loads(v.to_json()) for k, v in L.items()}}
        return json.dumps(fc).encode("utf-8"), "application/geo+json", f"solargeoai_aoi{aoi_id}.geojson"
    if kind == "gpkg":
        with tempfile.TemporaryDirectory() as td:
            path = Path(td) / "x.gpkg"
            for name, g in L.items():
                g.to_file(path, layer=name, driver="GPKG")
            return path.read_bytes(), "application/geopackage+sqlite3", f"solargeoai_aoi{aoi_id}.gpkg"
    raise ValueError("kind must be csv, geojson or gpkg")
