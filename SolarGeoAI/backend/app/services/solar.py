"""Solar resource acquisition job and energy-engine helpers."""

from __future__ import annotations

import json
import logging
import traceback
from datetime import datetime, timezone
from uuid import UUID

import numpy as np
import pandas as pd
import shapely
from sqlalchemy import text

from backend.app.core.config import get_settings
from backend.app.core.db import get_engine
from backend.app.services.buildings import get_aoi, update_job
from solar_energy.capacity.yield_table import YieldInterpolator
from solar_energy.irradiation.providers import NASAPowerProvider, PVGISProvider, ResourceData
from solar_energy.pvlib_models.simulate import SystemSpec, simulate, specific_yield_table

log = logging.getLogger(__name__)
GRID_DEG = 0.05
TILTS = (0, 10, 20, 30, 40)
AZIMUTHS = (90, 135, 180, 225, 270)


def resource_point(aoi_id: int) -> tuple[float, float]:
    """Resource location: AOI centroid snapped to a 0.05 degree grid (PVGIS-ERA5 itself is ~0.25 degree)."""
    aoi = get_aoi(aoi_id)
    c = shapely.from_geojson(json.dumps(aoi["geometry"])).centroid
    return round(round(c.y / GRID_DEG) * GRID_DEG, 4), round(round(c.x / GRID_DEG) * GRID_DEG, 4)


def run_resource_job(job_id: UUID, aoi_id: int) -> None:
    s = get_settings()
    update_job(job_id, status="running", started_at=datetime.now(timezone.utc), progress=0.05, message="Reading PVGIS hourly series", attempts=1)
    try:
        lat, lon = resource_point(aoi_id)
        res = PVGISProvider(s.data_dir / "resources").fetch(lat, lon, 2005, 2023)
        update_job(job_id, progress=0.4, message="Simulating reference systems")
        table = specific_yield_table(res, tilts=TILTS, azimuths=AZIMUTHS)
        yi = YieldInterpolator(table)
        ref = simulate(res, SystemSpec(tilt_deg=25, azimuth_deg=180))
        h = res.hourly
        yrs = h.index.year
        ghi_y = h["ghi"].groupby(yrs).sum() / 1000.0
        dni_y = h["dni"].groupby(yrs).sum() / 1000.0
        dhi_y = h["dhi"].groupby(yrs).sum() / 1000.0
        monthly_ghi = (h["ghi"].groupby([yrs, h.index.month]).sum() / 1000.0).groupby(level=1).mean()
        update_job(job_id, progress=0.8, message="Cross-checking with NASA POWER")
        nasa = None
        try:
            nasa = NASAPowerProvider(s.user_agent).annual_ghi_kwh_m2(lat, lon)
        except Exception as exc:  # noqa: BLE001 - a failed cross-check is reported, not hidden
            nasa = {"error": f"{type(exc).__name__}: {exc}"}
        annual = {
            "ghi_kwh_m2_year": float(ghi_y.mean()), "dni_kwh_m2_year": float(dni_y.mean()), "dhi_kwh_m2_year": float(dhi_y.mean()),
            "ghi_by_year": {int(k): float(v) for k, v in ghi_y.items()},
            "ghi_interannual_cv_percent": float(100 * ghi_y.std() / ghi_y.mean()),
            "temp_air_mean_c": float(h["temp_air"].mean()), "wind_speed_mean_ms": float(h["wind_speed"].mean()),
            "reference_system": {"tilt_deg": 25, "azimuth_deg": 180, "capacity_kwp_dc": 1.0,
                                 "specific_yield_kwh_kwp_ac": ref.specific_yield_kwh_kwp,
                                 "annual_kwh_by_year": {int(k): float(v) for k, v in ref.annual_kwh_ac.items()},
                                 "yield_p05_p95_across_years": [float(ref.annual_kwh_ac.quantile(0.05)), float(ref.annual_kwh_ac.quantile(0.95))],
                                 "capacity_factor_dc": ref.capacity_factor, "performance_ratio": ref.performance_ratio,
                                 "poa_kwh_m2_year": ref.poa_annual_kwh_m2, "assumptions": ref.assumptions,
                                 "monthly_kwh_ac": {int(k): float(v) for k, v in ref.monthly_kwh_ac.items()}},
            "specific_yield_table": table.to_dict(orient="records"), "best_orientation": yi.best(),
            "nasa_power_crosscheck": nasa,
            "nasa_ghi_difference_percent": (100 * (nasa["annual_kwh_m2"] - ghi_y.mean()) / ghi_y.mean()) if nasa and "annual_kwh_m2" in nasa else None,
        }
        monthly = {"ghi_kwh_m2": {int(k): float(v) for k, v in monthly_ghi.items()}}
        units = {"irradiance": "kWh/m2 (annual or monthly sums of W/m2 hourly means)", "yield": "kWh per kWp DC per year, AC basis",
                 "temp": "degC", "wind": "m/s at 10 m"}
        hpath = PVGISProvider(s.data_dir / "resources")._paths(lat, lon, 2005, 2023)[0]
        with get_engine().begin() as conn:
            rid = conn.execute(text(
                "INSERT INTO solar_resources (study_area_id, location, elevation_m, provider, dataset, period_start, period_end, annual, monthly, "
                "hourly_path, units, license, source_url) VALUES (:a, ST_SetSRID(ST_MakePoint(:lon,:lat),4326), :el, :p, :d, :ps, :pe, CAST(:an AS jsonb), "
                "CAST(:mo AS jsonb), :hp, CAST(:u AS jsonb), :li, :url) RETURNING id"),
                {"a": aoi_id, "lon": lon, "lat": lat, "el": res.elevation_m, "p": res.provider, "d": res.dataset,
                 "ps": datetime(res.period_start, 1, 1), "pe": datetime(res.period_end, 12, 31), "an": json.dumps(annual),
                 "mo": json.dumps(monthly), "hp": str(hpath), "u": json.dumps(units), "li": res.license, "url": res.source_url}).scalar_one()
        update_job(job_id, status="succeeded", progress=1.0, message="Solar resource ready", finished_at=datetime.now(timezone.utc),
                   result={"resource_id": rid, "ghi_kwh_m2_year": annual["ghi_kwh_m2_year"],
                           "reference_specific_yield_kwh_kwp": ref.specific_yield_kwh_kwp, "best_orientation": yi.best()})
    except Exception as exc:  # noqa: BLE001
        log.error("resource job failed: %s", traceback.format_exc())
        update_job(job_id, status="failed", error=f"{type(exc).__name__}: {exc}", finished_at=datetime.now(timezone.utc))


def latest_resource_row(aoi_id: int) -> dict | None:
    with get_engine().connect() as conn:
        r = conn.execute(text(
            "SELECT id, ST_Y(location) AS lat, ST_X(location) AS lon, elevation_m, provider, dataset, period_start, period_end, annual, monthly, "
            "hourly_path, units, license, source_url, retrieved_at FROM solar_resources WHERE study_area_id = :a ORDER BY id DESC LIMIT 1"),
            {"a": aoi_id}).mappings().first()
    return dict(r) if r else None


def load_resource(aoi_id: int) -> tuple[dict, ResourceData]:
    row = latest_resource_row(aoi_id)
    if not row:
        raise LookupError("Solar resource has not been retrieved for this area yet.")
    hourly = pd.read_parquet(row["hourly_path"])
    rd = ResourceData(latitude=row["lat"], longitude=row["lon"], elevation_m=row["elevation_m"], hourly=hourly, provider=row["provider"],
                      dataset=row["dataset"], period_start=row["period_start"].year, period_end=row["period_end"].year,
                      source_url=row["source_url"], license=row["license"], retrieved_at=str(row["retrieved_at"]))
    return row, rd


def yield_interpolator(row: dict) -> YieldInterpolator:
    return YieldInterpolator(pd.DataFrame(row["annual"]["specific_yield_table"]))
