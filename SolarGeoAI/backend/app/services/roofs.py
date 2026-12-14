"""Screening-level rooftop potential job (Phase 2): geometry, capacity, energy and uncertainty per building."""

from __future__ import annotations

import json
import logging
import traceback
from dataclasses import asdict, replace
from datetime import datetime, timezone
from uuid import UUID

import numpy as np
import shapely
from psycopg2.extras import execute_values
from sqlalchemy import text

from backend.app.core.db import get_engine
from backend.app.services.buildings import aoi_is_acquired, get_aoi, update_job
from backend.app.services.existing import building_existing_area, ensure_osm_ingested
from backend.app.services.solar import latest_resource_row, yield_interpolator
from optimization.roof_geometry.screening import (ModuleSpec, ScreeningParams, effective_orientation, screen)
from solar_energy.uncertainty.screening_mc import MCConfig, run as run_mc

log = logging.getLogger(__name__)
ANALYSIS_VERSION = "roof-screening-1.1"


def params_from_request(d: dict) -> ScreeningParams:
    base = ScreeningParams()
    mod = d.get("module") or {}
    module = ModuleSpec(power_wp=float(mod.get("power_wp", base.module.power_wp)), length_m=float(mod.get("length_m", base.module.length_m)),
                        width_m=float(mod.get("width_m", base.module.width_m)))
    p = replace(base, module=module, **{k: v for k, v in d.items() if k in asdict(base) and k != "module" and v is not None})
    return p


def validate_params(p: ScreeningParams) -> None:
    if not 0 <= p.setback_m <= 5:
        raise ValueError("setback_m must be between 0 and 5 m")
    if not 0 <= p.obstacle_fraction <= 0.7:
        raise ValueError("obstacle_fraction must be between 0 and 0.7")
    if p.scenario not in ("tilted_south", "flush"):
        raise ValueError("scenario must be tilted_south or flush")
    if not 0 <= p.tilt_deg <= 40:
        raise ValueError("tilt_deg must be between 0 and 40 (the yield table range)")
    if not 90 <= p.azimuth_deg <= 270:
        raise ValueError("azimuth_deg must be between 90 and 270 (east to west through south)")
    m = p.module
    if not (100 <= m.power_wp <= 800 and 0.5 <= m.length_m <= 3 and 0.5 <= m.width_m <= 2):
        raise ValueError("module power/dimensions are outside the supported range")
    if not 0.3 <= p.layout_efficiency <= 1.0:
        raise ValueError("layout_efficiency must be between 0.3 and 1.0")


def run_roof_job(job_id: UUID, aoi_id: int, request: dict) -> None:
    update_job(job_id, status="running", started_at=datetime.now(timezone.utc), progress=0.03, message="Validating inputs", attempts=1)
    try:
        p = params_from_request(request)
        validate_params(p)
        if not aoi_is_acquired(aoi_id):
            raise RuntimeError("Buildings have not been retrieved for this area yet.")
        res_row = latest_resource_row(aoi_id)
        if res_row is None:
            raise RuntimeError("Solar resource has not been retrieved for this area yet.")
        aoi = get_aoi(aoi_id)
        update_job(job_id, progress=0.1, message="Reading building footprints")
        with get_engine().connect() as conn:
            rows = conn.execute(text(
                "SELECT b.id, ST_AsBinary(b.geom) AS wkb FROM buildings b JOIN study_areas a ON ST_Intersects(b.geom, a.geom) WHERE a.id = :a ORDER BY b.id"),
                {"a": aoi_id}).all()
        if not rows:
            raise RuntimeError("No buildings intersect the area.")
        ids = np.array([r[0] for r in rows])
        geoms = shapely.from_wkb([bytes(r[1]) for r in rows])
        lat = res_row["lat"]
        update_job(job_id, progress=0.25, message=f"Screening {len(ids)} roofs (setback {p.setback_m} m, obstacles {p.obstacle_fraction:.0%})")
        s = screen(geoms, aoi["utm_epsg"], lat, p)

        # A_usable = A_roof - A_existing - A_excluded. Existing PV is known only where it is mapped in OSM; elsewhere it is
        # UNKNOWN (stored as NULL), not zero. Unknown is treated as zero in the arithmetic and flagged in the result.
        ensure_osm_ingested()
        ex = building_existing_area(geoms, aoi_id, aoi["utm_epsg"])
        mapped = ~np.isnan(ex)
        ex0 = np.nan_to_num(ex, nan=0.0)
        s["existing_pv_area_m2"] = ex
        s["usable_area_m2"] = np.maximum(0.0, s["usable_area_m2"] - ex0)
        s["area_after_setback_m2"] = np.maximum(0.0, s["area_after_setback_m2"] - ex0 / max(1e-6, 1.0 - p.obstacle_fraction))
        s["suitability"] = np.where(s["usable_area_m2"] >= p.min_suitable_m2, "suitable",
                                    np.where(s["usable_area_m2"] >= p.min_marginal_m2, "marginal", "unsuitable"))
        s["capacity_kwp_dc"] = s["area_after_setback_m2"] * (1.0 - p.obstacle_fraction) * s["density_kwp_per_m2"] * p.layout_efficiency

        yi = yield_interpolator(res_row)
        tilt, az = effective_orientation(p)
        y_spec = yi(tilt, az)
        ref = res_row["annual"]["reference_system"]
        # Observed per-year yields scale with the table's specific yield for the chosen orientation.
        yearly = np.array(list(ref["annual_kwh_by_year"].values()), dtype=float) * (y_spec / ref["specific_yield_kwh_kwp_ac"])

        cand = s["suitability"] != "unsuitable"
        update_job(job_id, progress=0.55, message="Monte Carlo uncertainty")
        mc = run_mc(s["area_after_setback_m2"], p.obstacle_fraction, s["density_kwp_per_m2"], yearly, MCConfig(), eligible=cand,
                    layout_efficiency=p.layout_efficiency)
        # Reported central = Monte Carlo median (always inside its interval); the point value at the
        # chosen parameters is kept separately as `*_at_chosen_parameters`.
        cap_point = np.where(cand, s["capacity_kwp_dc"], 0.0)
        cap_central = np.where(cand, mc["capacity_kwp_q05_q50_q95"][:, 1], 0.0)
        en_central = np.where(cand, mc["energy_kwh_q05_q50_q95"][:, 1], 0.0)

        update_job(job_id, progress=0.8, message="Storing building-level results")
        params_json = json.dumps({**asdict(p), "analysis_version": ANALYSIS_VERSION, "orientation_for_yield": {"tilt_deg": tilt, "azimuth_deg": az},
                                  "specific_yield_kwh_kwp": y_spec, "resource_id": res_row["id"], "mc": {k: mc[k] for k in ("device", "n_draws", "seed", "distributions")}})
        _store(job_id, aoi_id, res_row["id"], ids, s, cand, cap_central, en_central, mc, p, y_spec, params_json)
        usable_total = float(s["usable_area_m2"][cand].sum())
        summary = {
            "n_buildings": int(len(ids)),
            "n_buildings_with_mapped_pv": int(mapped.sum()),
            "mapped_pv_area_on_roofs_m2": float(ex0.sum()),
            "existing_pv_note": "Existing PV is known only where hand-mapped in OSM; buildings without mapped PV are 'unknown', not 'no PV'.",
            "n_by_suitability": {k: int((s["suitability"] == k).sum()) for k in ("suitable", "marginal", "unsuitable")},
            "total_footprint_area_m2": float(s["roof_area_m2"].sum()),
            "candidate_roof_footprint_area_m2": float(s["roof_area_m2"][cand].sum()),
            "estimated_usable_area_m2": usable_total,
            "screening_capacity_kwp_central": mc["aggregate_capacity_kwp_q05_q50_q95"][1],
            "screening_energy_kwh_central": mc["aggregate_energy_kwh_q05_q50_q95"][1],
            "screening_capacity_kwp_at_chosen_parameters": float(cap_point.sum()),
            "screening_energy_kwh_at_chosen_parameters": float(cap_point.sum() * y_spec),
            "interval_definition": mc["interval"],
            "aggregate_capacity_kwp_q05_q50_q95": mc["aggregate_capacity_kwp_q05_q50_q95"],
            "aggregate_energy_kwh_q05_q50_q95": mc["aggregate_energy_kwh_q05_q50_q95"],
            "specific_yield_kwh_kwp": y_spec, "orientation": {"tilt_deg": tilt, "azimuth_deg": az}, "density_kwp_per_m2_before_efficiency": s["density_kwp_per_m2"],
            "mc_device": mc["device"], "params": json.loads(params_json),
            "label": "Screening-level potential from building footprints. Not an optimized layout and not an engineering design.",
        }
        update_job(job_id, status="succeeded", progress=1.0, message="Rooftop screening complete", result=summary, finished_at=datetime.now(timezone.utc))
    except Exception as exc:  # noqa: BLE001
        log.error("roof job failed: %s", traceback.format_exc())
        update_job(job_id, status="failed", error=f"{type(exc).__name__}: {exc}", finished_at=datetime.now(timezone.utc))


def _store(job_id, aoi_id, resource_id, ids, s, cand, cap, en, mc, p, y_spec, params_json):
    eng = get_engine()
    raw = eng.raw_connection()
    try:
        with raw.cursor() as cur:
            cur.execute("DELETE FROM generation_estimates WHERE study_area_id = %s AND scope = 'screening_potential'", (aoi_id,))
            cur.execute("DELETE FROM roof_constraints WHERE building_id = ANY(SELECT b.id FROM buildings b JOIN study_areas a ON ST_Intersects(b.geom, a.geom) WHERE a.id = %s) AND mode = 'screening'", (aoi_id,))
            rc_rows = []
            for i, bid in enumerate(ids):
                ug = s["usable_geom"][i]
                exi = s["existing_pv_area_m2"][i]
                rc_rows.append((str(job_id), int(bid), "screening", p.setback_m, p.obstacle_fraction, float(s["roof_area_m2"][i]),
                                None if np.isnan(exi) else float(exi), float(s["usable_area_m2"][i]),
                                None if ug is None or shapely.is_empty(ug) else shapely.to_wkb(ug), str(s["suitability"][i]), bool(cand[i]),
                                "unknown" if np.isnan(exi) else "mapped", params_json))
            execute_values(cur, "INSERT INTO roof_constraints (job_id, building_id, mode, setback_m, obstacle_fraction, roof_area_m2, existing_pv_area_m2, usable_area_m2, "
                                "usable_geom, suitability, candidate, existing_pv_status, assumptions) VALUES %s", rc_rows,
                           template="(%s::uuid, %s, %s, %s, %s, %s, %s, %s, ST_Multi(ST_SetSRID(ST_GeomFromWKB(%s),4326)), %s, %s, %s, %s::jsonb)", page_size=5000)
            cq, eq = mc["capacity_kwp_q05_q50_q95"], mc["energy_kwh_q05_q50_q95"]
            ge_rows = [(str(job_id), aoi_id, int(bid), float(cap[i]), float(en[i]), float(en[i] / cap[i]) if cap[i] > 0 else float(y_spec), float(cq[i, 0]), float(cq[i, 2]), float(eq[i, 0]), float(eq[i, 1]), float(eq[i, 2]),
                        resource_id, params_json) for i, bid in enumerate(ids) if cand[i]]
            execute_values(cur, "INSERT INTO generation_estimates (job_id, study_area_id, building_id, scope, mode, capacity_kwp_dc, annual_kwh_ac, specific_yield, capacity_p05_kwp, "
                                "capacity_p95_kwp, p05_kwh, p50_kwh, p95_kwh, resource_id, assumptions) VALUES %s", ge_rows,
                           template="(%s::uuid, %s, %s, 'screening_potential', 'rapid_annual', %s, %s, %s, %s, %s, %s, %s, %s, %s, %s::jsonb)", page_size=5000)
        raw.commit()
    except Exception:
        raw.rollback()
        raise
    finally:
        raw.close()


def roof_summary(aoi_id: int) -> dict | None:
    with get_engine().connect() as conn:
        r = conn.execute(text("SELECT id, result, finished_at FROM analysis_jobs WHERE study_area_id = :a AND kind = 'roof_screening' AND status = 'succeeded' "
                              "ORDER BY finished_at DESC LIMIT 1"), {"a": aoi_id}).mappings().first()
    return {"job_id": str(r["id"]), "finished_at": r["finished_at"], **r["result"]} if r else None
