"""Existing PV: hand-mapped OSM installations, capacity and generation with uncertainty.

What this is and is not:
* OBSERVED: an installation is mapped in OpenStreetMap (a person traced it). Mapping date and the imagery
  used are unknown, so presence today is not guaranteed.
* ESTIMATED: capacity = outline area x kWp per m2. OSM outlines are often roof or site outlines, so this is a
  wide-uncertainty conversion. The 0.18 kWp/m2 median is EarthPV's constant for OSM outlines (an external
  calibration, not validated for Islamabad here); the 90% range is an assumption.
* INCOMPLETE: unmapped does not mean no PV. The totals are therefore a FLOOR of what exists, never a census.
"""

from __future__ import annotations

import json
import logging
import traceback
from datetime import datetime, timezone
from pathlib import Path
from uuid import UUID

import geopandas as gpd
import numpy as np
import shapely
from psycopg2.extras import execute_values
from sqlalchemy import text

from backend.app.core.config import get_settings
from backend.app.core.db import get_engine
from backend.app.services.buildings import get_aoi, update_job
from backend.app.services.solar import latest_resource_row
from geospatial.acquisition.regions import REGIONS, region_polygon
from geospatial.utilities.geo import to_utm

log = logging.getLogger(__name__)
DATASET = "OpenStreetMap via Geofabrik Pakistan extract"
KWP_PER_M2_MEDIAN = 0.18
KWP_PER_M2_P05_P95 = (0.12, 0.27)   # assumption: ~lognormal, median 0.18
LOG_SD = float(np.log(KWP_PER_M2_P05_P95[1] / KWP_PER_M2_P05_P95[0]) / (2 * 1.645))


def _clean(v):
    """NaN/None from pandas -> None (NaN is not valid JSON)."""
    return None if v is None or (isinstance(v, float) and np.isnan(v)) else v


def pbf_path() -> Path:
    return get_settings().data_dir / "inventories" / "osm_pakistan_latest.osm.pbf"


def ensure_osm_ingested() -> int:
    """Extract (once) and load mapped installations for the supported region into solar_detections."""
    with get_engine().connect() as conn:
        n = conn.execute(text("SELECT count(*) FROM solar_detections WHERE branch = 'osm_mapped'")).scalar_one()
    if n:
        return n
    from geospatial.acquisition import osm_pv

    s = get_settings()
    region = REGIONS["islamabad"]
    gj = s.data_dir / "inventories" / "osm_solar_ict_installations.geojson"
    pbf = pbf_path()
    if not gj.exists():
        if not pbf.exists():
            raise FileNotFoundError(f"OSM extract not found at {pbf}")
        osm_pv.extract(pbf, region_polygon(region, s.data_dir, s.user_agent), gj)
    g = gpd.read_file(gj)
    stamp = datetime.fromtimestamp(pbf.stat().st_mtime, timezone.utc).date().isoformat() if pbf.exists() else None
    rows = []
    for r in g.itertuples():
        c = r.geometry.centroid
        epsg = 32643
        rows.append((shapely.to_wkb(r.geometry), float(to_utm(r.geometry, epsg).area),
                     f"Human-traced in OpenStreetMap; extract file dated {stamp}. Outline may be a roof or site outline, not module footprint.",
                     DATASET, json.dumps({"osm_ids": r.osm_ids, "n_merged": int(r.n_merged), "location_roof": bool(r.location_roof),
                                          "capacity_tag": _clean(r.capacity_tag), "operator": _clean(r.operator)})))
    raw = get_engine().raw_connection()
    try:
        with raw.cursor() as cur:
            execute_values(cur, "INSERT INTO solar_detections (branch, geom, area_m2, verification_status, geometry_note, source_dataset, attributes) VALUES %s",
                           rows, template="('osm_mapped', ST_SetSRID(ST_GeomFromWKB(%s),4326), %s, 'verified', %s, %s, %s::jsonb)", page_size=3000)
        raw.commit()
    finally:
        raw.close()
    return len(rows)


def aoi_detections(aoi_id: int) -> list[dict]:
    with get_engine().connect() as conn:
        rows = conn.execute(text(
            "SELECT d.id, d.area_m2, ST_AsBinary(d.geom) AS wkb FROM solar_detections d JOIN study_areas a ON ST_Intersects(d.geom, a.geom) "
            "WHERE a.id = :a AND d.branch = 'osm_mapped' ORDER BY d.id"), {"a": aoi_id}).all()
    return [{"id": r[0], "area_m2": r[1], "geom": shapely.from_wkb(bytes(r[2]))} for r in rows]


def roof_detections(aoi_id: int) -> list[dict]:
    """Mapped PV intersecting any building that touches the area. Differs from aoi_detections for roofs straddling the area
    edge: their PV may lie wholly outside the area polygon yet still occupies the roof."""
    with get_engine().connect() as conn:
        rows = conn.execute(text(
            "SELECT DISTINCT d.id, d.area_m2, ST_AsBinary(d.geom) AS wkb FROM solar_detections d JOIN buildings b ON ST_Intersects(d.geom, b.geom) "
            "JOIN study_areas a ON ST_Intersects(b.geom, a.geom) WHERE a.id = :a AND d.branch = 'osm_mapped' ORDER BY d.id"), {"a": aoi_id}).all()
    return [{"id": r[0], "area_m2": r[1], "geom": shapely.from_wkb(bytes(r[2]))} for r in rows]


def run_existing_job(job_id: UUID, aoi_id: int) -> None:
    update_job(job_id, status="running", started_at=datetime.now(timezone.utc), progress=0.05, message="Loading hand-mapped PV", attempts=1)
    try:
        import torch

        n_total = ensure_osm_ingested()
        det = aoi_detections(aoi_id)
        res_row = latest_resource_row(aoi_id)
        if res_row is None:
            raise RuntimeError("Solar resource has not been retrieved for this area yet.")
        update_job(job_id, progress=0.3, message=f"{len(det)} mapped installations in the area")
        areas = np.array([d["area_m2"] for d in det], dtype=np.float32)
        D = 4000
        device = "cuda" if torch.cuda.is_available() else "cpu"
        g = torch.Generator(device=device)
        g.manual_seed(20261112)
        # Shared draws: kWp/m2 (lognormal), yield (orientation unknown: sample the simulated table's moderate-tilt, south-ish cells;
        # and one observed ERA5 year).
        kw = KWP_PER_M2_MEDIAN * torch.exp(LOG_SD * torch.randn(D, generator=g, device=device))
        import pandas as pd
        tab = pd.DataFrame(res_row["annual"]["specific_yield_table"])
        ok = tab[(tab.tilt_deg.between(0, 30)) & (tab.azimuth_deg.between(135, 225))]["specific_yield_kwh_kwp"].to_numpy(dtype=np.float32)
        ref = res_row["annual"]["reference_system"]
        yearly = np.array(list(ref["annual_kwh_by_year"].values()), dtype=np.float32)
        yr_scale = torch.as_tensor(yearly / yearly.mean(), device=device)
        y_orient = torch.as_tensor(ok, device=device)
        yld = y_orient[torch.randint(0, len(ok), (D,), generator=g, device=device)] * yr_scale[torch.randint(0, len(yearly), (D,), generator=g, device=device)]
        A = torch.as_tensor(areas, device=device)
        tot_area = float(A.sum())
        qs = torch.tensor([0.05, 0.5, 0.95], device=device)
        cap_draw = tot_area * kw                       # kWp DC, per draw
        en_draw = cap_draw * yld                       # kWh/yr AC
        cq = [float(v) for v in torch.quantile(cap_draw, qs).cpu()]
        eq = [float(v) for v in torch.quantile(en_draw, qs).cpu()]
        # Per-installation central values (median conversion; the interval is aggregate-level because the conversion is shared).
        y_med = float(torch.median(yld))
        per_cap = areas * KWP_PER_M2_MEDIAN
        update_job(job_id, progress=0.7, message="Storing results")
        raw = get_engine().raw_connection()
        try:
            with raw.cursor() as cur:
                cur.execute("DELETE FROM existing_capacity WHERE study_area_id = %s", (aoi_id,))
                cur.execute("DELETE FROM generation_estimates WHERE study_area_id = %s AND scope = 'existing'", (aoi_id,))
                assum = json.dumps({"kwp_per_m2_median": KWP_PER_M2_MEDIAN, "kwp_per_m2_p05_p95_assumed": KWP_PER_M2_P05_P95, "source_of_median":
                                    "EarthPV constant for OSM outlines (external calibration, not validated for Islamabad)", "dataset": DATASET})
                execute_values(cur, "INSERT INTO existing_capacity (job_id, study_area_id, detection_id, method, status, capacity_kwp, assumptions) VALUES %s",
                               [(str(job_id), aoi_id, d["id"], "osm_area", "estimated", float(c), assum) for d, c in zip(det, per_cap)],
                               template="(%s::uuid, %s, %s, %s, %s, %s, %s::jsonb)", page_size=3000)
                cur.execute("INSERT INTO generation_estimates (job_id, study_area_id, scope, mode, capacity_kwp_dc, annual_kwh_ac, specific_yield, capacity_p05_kwp, "
                            "capacity_p95_kwp, p05_kwh, p50_kwh, p95_kwh, resource_id, assumptions) VALUES (%s,%s,'existing','rapid_annual',%s,%s,%s,%s,%s,%s,%s,%s,%s,%s::jsonb)",
                            (str(job_id), aoi_id, cq[1], eq[1], y_med, cq[0], cq[2], eq[0], eq[1], eq[2], res_row["id"], assum))
            raw.commit()
        finally:
            raw.close()
        result = {
            "n_mapped_installations": len(det), "n_installations_in_region": n_total,
            "mapped_outline_area_m2": tot_area, "capacity_kwp_dc_q05_q50_q95": cq, "annual_kwh_ac_q05_q50_q95": eq,
            "median_installation_area_m2": float(np.median(areas)) if len(areas) else None, "mc_device": device, "n_draws": D,
            "status": "observed presence, estimated capacity", "is_floor": True,
            "caveat": "Hand-mapped OSM only. Unmapped buildings may have PV. Outlines may be roof/site outlines. Mapping dates unknown.",
            "assumptions": json.loads(assum), "interval": "5th-95th percentile of Monte Carlo draws under the stated assumptions",
        }
        update_job(job_id, status="succeeded", progress=1.0, message="Existing PV ready", result=result, finished_at=datetime.now(timezone.utc))
    except Exception as exc:  # noqa: BLE001
        log.error("existing job failed: %s", traceback.format_exc())
        update_job(job_id, status="failed", error=f"{type(exc).__name__}: {exc}", finished_at=datetime.now(timezone.utc))


def existing_summary(aoi_id: int) -> dict | None:
    with get_engine().connect() as conn:
        r = conn.execute(text("SELECT id, result, finished_at FROM analysis_jobs WHERE study_area_id=:a AND kind='existing_pv' AND status='succeeded' "
                              "ORDER BY finished_at DESC LIMIT 1"), {"a": aoi_id}).mappings().first()
    return {"job_id": str(r["id"]), "finished_at": r["finished_at"], **r["result"]} if r else None


def building_existing_area(geoms_lonlat: np.ndarray, aoi_id: int, epsg: int) -> np.ndarray:
    """Area (m2) of mapped PV intersecting each building footprint; NaN where no mapped PV touches the building."""
    det = roof_detections(aoi_id)
    out = np.full(len(geoms_lonlat), np.nan)
    if not det:
        return out
    from optimization.roof_geometry.screening import project_geoms

    b = project_geoms(geoms_lonlat, epsg)
    d = project_geoms(np.array([x["geom"] for x in det], dtype=object), epsg)
    tree = shapely.STRtree(b)
    di, bi = tree.query(d, predicate="intersects")
    acc: dict[int, float] = {}
    for dd, bb in zip(di, bi):
        a = shapely.intersection(d[dd], b[bb]).area
        if a > 0:
            acc[bb] = acc.get(bb, 0.0) + a
    for k, v in acc.items():
        out[k] = min(v, shapely.area(b[k]))
    return out
