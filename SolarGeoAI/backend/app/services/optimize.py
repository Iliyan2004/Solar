"""Panel layout optimization job (Phase 3).

OR-Tools runs only in spawned worker processes (optimization/panel_layout/optimizer.py); this module never imports it.
"""

from __future__ import annotations

import json
import logging
import traceback
import uuid
from collections import Counter
from dataclasses import asdict
from datetime import datetime, timezone
from uuid import UUID

import numpy as np
import shapely
from psycopg2.extras import execute_values
from sqlalchemy import text

from backend.app.core.db import get_engine
from backend.app.services.buildings import aoi_is_acquired, get_aoi, update_job
from backend.app.services.existing import existing_summary, roof_detections
from backend.app.services.solar import latest_resource_row, yield_interpolator
from optimization.panel_layout.optimizer import LayoutParams, OrientationOption, optimize_roofs_parallel
from optimization.roof_geometry.screening import project_geoms

log = logging.getLogger(__name__)
VERSION = "optimizer-1.0"
MODES = ("tilted_south", "east_west", "flush", "mixed")


def build_options(mode: str, tilt: float, azimuth: float) -> tuple[OrientationOption, ...]:
    if mode == "tilted_south":
        return (OrientationOption(tilt, azimuth, f"tilt {tilt:g} az {azimuth:g}"),)
    if mode == "east_west":
        return (OrientationOption(10.0, 90.0, "east-west east 10"), OrientationOption(10.0, 270.0, "east-west west 10"))
    if mode == "flush":
        return (OrientationOption(0.0, 180.0, "flat, aligned to roof", aligned_to_roof=True),)
    if mode == "mixed":
        return (OrientationOption(0.0, 180.0, "flat, aligned to roof", aligned_to_roof=True), OrientationOption(tilt, azimuth, f"tilt {tilt:g} az {azimuth:g}"),
                OrientationOption(10.0, 90.0, "east-west east 10"), OrientationOption(10.0, 270.0, "east-west west 10"))
    raise ValueError(f"orientation_mode must be one of {MODES}")


def validate_request(r: dict) -> None:
    if r.get("objective", "max_capacity") not in ("max_capacity", "max_energy"):
        raise ValueError("objective must be max_capacity or max_energy")
    if r.get("orientation_mode", "tilted_south") not in MODES:
        raise ValueError(f"orientation_mode must be one of {MODES}")
    if not 0 <= float(r.get("tilt_deg", 25)) <= 40 or not 90 <= float(r.get("azimuth_deg", 180)) <= 270:
        raise ValueError("tilt_deg must be 0-40 and azimuth_deg 90-270")
    if not 0 <= float(r.get("setback_m", 0.8)) <= 5 or not 0 <= float(r.get("obstacle_fraction", 0.15)) <= 0.7:
        raise ValueError("setback_m must be 0-5 and obstacle_fraction 0-0.7")
    m = r.get("module") or {}
    if not (100 <= float(m.get("power_wp", 550)) <= 800 and 0.5 <= float(m.get("length_m", 2.279)) <= 3 and 0.5 <= float(m.get("width_m", 1.134)) <= 2):
        raise ValueError("module power/dimensions are outside the supported range")


def run_optimization_job(job_id: UUID, aoi_id: int, req: dict) -> None:
    update_job(job_id, status="running", started_at=datetime.now(timezone.utc), progress=0.02, message="Validating inputs", attempts=1)
    try:
        validate_request(req)
        if not aoi_is_acquired(aoi_id):
            raise RuntimeError("Buildings have not been retrieved for this area yet.")
        res_row = latest_resource_row(aoi_id)
        if res_row is None:
            raise RuntimeError("Solar resource has not been retrieved for this area yet.")
        aoi = get_aoi(aoi_id)
        epsg, lat = aoi["utm_epsg"], res_row["lat"]
        mod = req.get("module") or {}
        objective = req.get("objective", "max_capacity")
        mode = req.get("orientation_mode", "tilted_south")
        tilt, az = float(req.get("tilt_deg", 25)), float(req.get("azimuth_deg", 180))
        options = build_options(mode, tilt, az)
        yi = yield_interpolator(res_row)
        yields = [yi(o.tilt_deg, o.azimuth_deg) for o in options]
        params = LayoutParams(
            objective=objective, options=options, module_power_wp=float(mod.get("power_wp", 550)), module_long_m=float(mod.get("length_m", 2.279)),
            module_short_m=float(mod.get("width_m", 1.134)), setback_m=float(req.get("setback_m", 0.8)),
            coverage_cap_fraction=1.0 - float(req.get("obstacle_fraction", 0.15)), max_capacity_kwp=req.get("max_capacity_kwp"),
            latitude_deg=lat, time_limit_s=float(req.get("time_limit_s", 2.0)), max_candidates=int(req.get("max_candidates", 3000)))

        update_job(job_id, progress=0.05, message="Reading roofs and mapped PV")
        min_area = float(req.get("min_footprint_m2", 12.0))
        with get_engine().connect() as conn:
            rows = conn.execute(text("SELECT b.id, b.area_m2, ST_AsBinary(b.geom) FROM buildings b JOIN study_areas a ON ST_Intersects(b.geom, a.geom) "
                                     "WHERE a.id = :a AND b.area_m2 >= :m ORDER BY b.id"), {"a": aoi_id, "m": min_area}).all()
        if not rows:
            raise RuntimeError("No roofs large enough to analyse.")
        ids = [r[0] for r in rows]
        roofs_ll = np.array([shapely.from_wkb(bytes(r[2])) for r in rows], dtype=object)
        roofs = project_geoms(roofs_ll, epsg)
        det = roof_detections(aoi_id)
        pv = project_geoms(np.array([d["geom"] for d in det], dtype=object), epsg) if det else np.array([], dtype=object)
        tree = shapely.STRtree(pv) if len(pv) else None
        tasks = []
        n_with_pv = 0
        for k, rf in enumerate(roofs):
            ex = [pv[i] for i in tree.query(rf, predicate="intersects")] if tree is not None else []
            n_with_pv += bool(ex)
            tasks.append((rf, params, yields, [], ex))

        def prog(done: int, total: int) -> None:
            if done % max(1, total // 40) == 0 or done == total:
                update_job(job_id, progress=0.1 + 0.75 * done / total, message=f"Optimizing roofs ({done}/{total})")

        update_job(job_id, progress=0.1, message=f"Optimizing {len(tasks)} roofs ({objective}, {mode})")
        results = optimize_roofs_parallel(tasks, progress=prog)

        update_job(job_id, progress=0.88, message="Storing panel polygons")
        scenario_id = uuid.uuid4()
        status_counts = Counter(r.status for r in results)
        errors = [r for r in results if r.status == "SOLVER_ERROR"]
        if errors and len(errors) > 0.5 * len(results):
            # Most roofs failing is an infrastructure problem (workers, solver), not a property of the roofs: fail loudly.
            raise RuntimeError(f"The solver failed on {len(errors)} of {len(results)} roofs. First error: {errors[0].message}")
        layouts, panels = [], []
        panels_by_opt: Counter = Counter()
        for bid, res in zip(ids, results):
            if not res.panels:
                continue
            layout_id = uuid.uuid4()
            layouts.append((str(scenario_id), str(layout_id), str(job_id), bid, objective, len(res.panels), res.capacity_kwp, res.energy_kwh, res.status,
                            json.dumps({"n_candidates": res.n_candidates, "usable_area_m2": res.usable_area_m2, "solve_seconds": res.solve_seconds,
                                        "objective_value": res.objective_value, "best_bound": res.best_bound, "mode": mode})))
            geoms_ll = project_geoms(np.array([p["geom"] for p in res.panels], dtype=object), epsg, inverse=True)
            for pn, g in zip(res.panels, geoms_ll):
                panels_by_opt[(pn["tilt"], pn["azimuth"])] += 1
                panels.append((str(uuid.uuid4()), str(layout_id), str(scenario_id), bid, shapely.to_wkb(g), pn["length"], pn["width"], pn["tilt"], pn["azimuth"],
                               pn["power_wp"], pn["kwh"]))
        raw = get_engine().raw_connection()
        try:
            with raw.cursor() as cur:
                execute_values(cur, "INSERT INTO optimized_layouts (scenario_id, layout_id, job_id, building_id, objective, n_panels, capacity_kwp_dc, annual_kwh_ac, "
                                    "solver_status, params) VALUES %s", layouts,
                               template="(%s::uuid, %s::uuid, %s::uuid, %s, %s, %s, %s, %s, %s, %s::jsonb)", page_size=2000)
                execute_values(cur, "INSERT INTO candidate_panels (panel_id, layout_id, scenario_id, building_id, geom, panel_length_m, panel_width_m, tilt_degrees, "
                                    "azimuth_degrees, rated_power_wp, estimated_annual_kwh) VALUES %s", panels,
                               template="(%s::uuid, %s::uuid, %s::uuid, %s, ST_SetSRID(ST_GeomFromWKB(%s),4326), %s, %s, %s, %s, %s, %s)", page_size=5000)
            raw.commit()
        finally:
            raw.close()

        n_panels = len(panels)
        cap_kwp = sum(p[9] for p in panels) / 1000.0
        en_kwh = sum(p[10] for p in panels)
        # Energy uncertainty: one observed ERA5 year (relative to the mean) times a model-structure factor, shared by every panel.
        rng = np.random.default_rng(20261113)
        yearly = np.array(list(res_row["annual"]["reference_system"]["annual_kwh_by_year"].values()), dtype=float)
        draws = en_kwh * (yearly[rng.integers(0, len(yearly), 4000)] / yearly.mean()) * rng.uniform(0.95, 1.02, 4000)
        eq = [float(v) for v in np.quantile(draws, [0.05, 0.5, 0.95])]
        ex = existing_summary(aoi_id)
        existing_block = None
        if ex:
            existing_block = {"capacity_kwp_q": ex["capacity_kwp_dc_q05_q50_q95"], "energy_kwh_q": ex["annual_kwh_ac_q05_q50_q95"], "is_floor": True}
        summary = {
            "scenario_id": str(scenario_id), "version": VERSION, "objective": objective, "orientation_mode": mode,
            "n_roofs_analysed": len(ids), "n_roofs_with_mapped_pv": n_with_pv, "n_roofs_with_panels": len(layouts),
            "solver_status_counts": dict(status_counts), "n_panels": n_panels, "capacity_kwp_dc": cap_kwp, "energy_kwh_ac": en_kwh,
            "energy_kwh_ac_q05_q50_q95": eq, "specific_yield_kwh_kwp": en_kwh / cap_kwp if cap_kwp else None,
            "panel_area_m2": sum(p[5] * p[6] * np.cos(np.radians(p[7])) for p in panels),
            "panels_by_orientation": {f"tilt {k[0]:g} az {k[1]:g}": v for k, v in panels_by_opt.items()},
            "existing": existing_block, "params": {**{k: v for k, v in asdict(params).items() if k != "options"}, "options": [asdict(o) for o in options]},
            "request": req, "yields_kwh_kwp": dict(zip([o.label for o in options], yields)),
            "total_solve_seconds": float(sum(r.solve_seconds for r in results)),
            "limits": ("Optimal over the generated candidate placements, not over every continuous placement. Shading is modelled only as the "
                       "winter-solstice solar-noon row-spacing rule. Flat roofs are assumed; roof slope, structure and electrical limits are not observed."),
        }
        update_job(job_id, status="succeeded", progress=1.0, message="Optimization complete", result=summary, finished_at=datetime.now(timezone.utc))
    except Exception as exc:  # noqa: BLE001
        log.error("optimization job failed: %s", traceback.format_exc())
        update_job(job_id, status="failed", error=f"{type(exc).__name__}: {exc}", finished_at=datetime.now(timezone.utc))


def latest_optimization(aoi_id: int, objective: str | None = None) -> dict | None:
    q = ("SELECT id, result, finished_at FROM analysis_jobs WHERE study_area_id = :a AND kind = 'optimization' AND status = 'succeeded' "
         + ("AND result->>'objective' = :o " if objective else "") + "ORDER BY finished_at DESC LIMIT 1")
    with get_engine().connect() as conn:
        r = conn.execute(text(q), {"a": aoi_id, **({"o": objective} if objective else {})}).mappings().first()
    return {"job_id": str(r["id"]), "finished_at": r["finished_at"], **r["result"]} if r else None
