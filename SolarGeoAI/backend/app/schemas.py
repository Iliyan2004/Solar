"""Pydantic request/response models."""

from __future__ import annotations

from datetime import datetime
from typing import Any, Literal
from uuid import UUID

from pydantic import BaseModel, Field

NOT_AVAILABLE = "Analysis not available — processing required."


class AOICreate(BaseModel):
    name: str | None = Field(default=None, max_length=120)
    geometry: dict[str, Any]


class AOIOut(BaseModel):
    id: int
    name: str
    kind: str
    area_km2: float
    utm_epsg: int
    created_at: datetime
    geometry: dict[str, Any]
    buildings_acquired: bool


class AcquireRequest(BaseModel):
    aoi_id: int


class JobOut(BaseModel):
    id: UUID
    study_area_id: int | None
    kind: str
    status: Literal["queued", "running", "succeeded", "failed"]
    progress: float
    message: str | None
    result: dict[str, Any] | None
    error: str | None
    attempts: int
    created_at: datetime
    started_at: datetime | None
    finished_at: datetime | None


class Metric(BaseModel):
    """A dashboard value. `status` says whether it was computed; never a placeholder number."""

    label: str
    value: float | int | None
    unit: str | None = None
    status: Literal["computed", "not_available"]
    kind: Literal["observed", "derived_from_stored_data", "estimate", "none"] = "none"
    message: str | None = None


class ModuleIn(BaseModel):
    power_wp: float | None = Field(default=None, ge=100, le=800)
    length_m: float | None = Field(default=None, ge=0.5, le=3)
    width_m: float | None = Field(default=None, ge=0.5, le=2)


class RoofRequest(BaseModel):
    aoi_id: int
    setback_m: float | None = Field(default=None, ge=0, le=5)
    obstacle_fraction: float | None = Field(default=None, ge=0, le=0.7)
    scenario: Literal["tilted_south", "flush"] | None = None
    tilt_deg: float | None = Field(default=None, ge=0, le=40)
    azimuth_deg: float | None = Field(default=None, ge=90, le=270)
    layout_efficiency: float | None = Field(default=None, ge=0.3, le=1.0)
    module: ModuleIn | None = None


class OptimizeRequest(BaseModel):
    aoi_id: int
    objective: Literal["max_capacity", "max_energy"] = "max_capacity"
    orientation_mode: Literal["tilted_south", "east_west", "flush", "mixed"] = "tilted_south"
    tilt_deg: float = Field(default=25, ge=0, le=40)
    azimuth_deg: float = Field(default=180, ge=90, le=270)
    setback_m: float = Field(default=0.8, ge=0, le=5)
    obstacle_fraction: float = Field(default=0.15, ge=0, le=0.7)
    module: ModuleIn | None = None
    max_capacity_kwp: float | None = Field(default=None, gt=0, le=1000)
    time_limit_s: float = Field(default=2.0, ge=0.2, le=30)
    min_footprint_m2: float = Field(default=12.0, ge=4, le=500)


class ApplianceIn(BaseModel):
    name: str = Field(default="Appliance", max_length=80)
    watts: float = Field(gt=0, le=50000)
    quantity: int = Field(default=1, ge=1, le=1000)
    hours_per_day: float = Field(default=1, ge=0, le=24)
    start_hour: int = Field(default=0, ge=0, le=23)
    duty_cycle: float = Field(default=1.0, gt=0, le=1.0)
    season: Literal["all", "summer", "winter"] = "all"


class PlanRequest(BaseModel):
    aoi_id: int
    appliances: list[ApplianceIn] = Field(min_length=1, max_length=60)
    n_consumers: int = Field(default=1, ge=1, le=100000)
    tilt_deg: float = Field(default=25, ge=0, le=40)
    azimuth_deg: float = Field(default=180, ge=90, le=270)
    target_solar_fraction: float = Field(default=0.7, gt=0.05, le=1.0)
    battery_kwh: float = Field(default=0, ge=0, le=5000)
    strategy: Literal["fewest_roofs", "smallest_first", "best_fit_single"] = "fewest_roofs"
    sizing_basis: Literal["target_fraction", "balanced", "net_zero"] = "balanced"
