"""Screening-mode rooftop analysis from building footprints.

For each footprint: setback inward in metres (UTM), obstacle allowance as an area fraction, usable
area, suitability class, and a capacity from an area-based packing density. This is a screening
approximation: footprints stand in for roofs (roof slope, tanks, stair enclosures and structure are
not observable here) and layout is by area, not geometry. The geometric optimizer (Phase 3) is the
authoritative layout; `layout_efficiency` here is meant to be calibrated against it.
Nothing from this module is an engineering design.
"""

from __future__ import annotations

import math
from dataclasses import dataclass

import numpy as np
import shapely
from pyproj import Transformer

SUITABLE, MARGINAL, UNSUITABLE = "suitable", "marginal", "unsuitable"


@dataclass(frozen=True)
class ModuleSpec:
    """Typical current market module (assumption, user-configurable)."""

    power_wp: float = 550.0
    length_m: float = 2.279
    width_m: float = 1.134

    @property
    def area_m2(self) -> float:
        return self.length_m * self.width_m

    @property
    def kwp_per_m2(self) -> float:
        return self.power_wp / 1000.0 / self.area_m2


@dataclass(frozen=True)
class ScreeningParams:
    setback_m: float = 0.8
    obstacle_fraction: float = 0.25          # share of the setback-reduced roof lost to tanks, stair rooms, vents, access paths
    scenario: str = "tilted_south"           # tilted_south | flush
    tilt_deg: float = 25.0                   # tilted_south only
    azimuth_deg: float = 180.0
    layout_efficiency: float = 0.85          # fraction of the ideal packing realised on real, small, irregular roofs
    flush_coverage: float = 0.85             # flush: share of usable area covered by modules
    min_suitable_m2: float = 40.0            # usable area at or above this: suitable
    min_marginal_m2: float = 15.0            # below this: unsuitable
    module: ModuleSpec = ModuleSpec()


def row_gcr_no_winter_shading(tilt_deg: float, latitude_deg: float) -> float:
    """Ground coverage ratio so that rows do not shade each other at solar noon on the winter solstice.

    GCR = cos(b) / (cos(b) + sin(b)/tan(alpha)), alpha = 90 - |lat| - 23.44 (noon solar elevation).
    """
    alpha = math.radians(90.0 - abs(latitude_deg) - 23.44)
    b = math.radians(tilt_deg)
    return math.cos(b) / (math.cos(b) + math.sin(b) / math.tan(alpha))


def capacity_density_kwp_per_m2(p: ScreeningParams, latitude_deg: float) -> float:
    """kWp per m2 of usable roof, before layout efficiency."""
    if p.scenario == "flush":
        return p.flush_coverage * p.module.kwp_per_m2
    if p.scenario == "tilted_south":
        gcr = row_gcr_no_winter_shading(p.tilt_deg, latitude_deg)
        # modules of slope-length L occupy a roof strip D = L cos(b) / GCR; capacity per roof area = kWp/m2_module * GCR / cos(b)
        return p.module.kwp_per_m2 * gcr / math.cos(math.radians(p.tilt_deg))
    raise ValueError(f"unknown scenario {p.scenario!r}")


def effective_orientation(p: ScreeningParams) -> tuple[float, float]:
    """Tilt and azimuth used for the energy yield of the scenario."""
    return (0.0, 180.0) if p.scenario == "flush" else (p.tilt_deg, p.azimuth_deg)


def project_geoms(geoms: np.ndarray, epsg: int, inverse: bool = False) -> np.ndarray:
    tr = Transformer.from_crs(epsg, 4326, always_xy=True) if inverse else Transformer.from_crs(4326, epsg, always_xy=True)

    def f(c: np.ndarray) -> np.ndarray:
        x, y = tr.transform(c[:, 0], c[:, 1])
        return np.column_stack([x, y])

    return shapely.transform(geoms, f)


def screen(footprints_lonlat: np.ndarray, epsg: int, latitude_deg: float, p: ScreeningParams) -> dict:
    """Vectorised screening of an array of lon/lat polygons.

    Returns arrays aligned with the input: roof_area_m2, setback_area_m2 (area after setback), usable_area_m2,
    suitability, capacity_kwp_dc (central, with layout efficiency) and the usable polygons in lon/lat.
    """
    utm = project_geoms(footprints_lonlat, epsg)
    roof_area = shapely.area(utm)
    inner = shapely.buffer(utm, -p.setback_m, join_style="mitre", mitre_limit=2.0)
    inner = shapely.make_valid(inner)
    after_setback = np.where(shapely.is_empty(inner), 0.0, shapely.area(inner))
    usable = after_setback * (1.0 - p.obstacle_fraction)
    suit = np.where(usable >= p.min_suitable_m2, SUITABLE, np.where(usable >= p.min_marginal_m2, MARGINAL, UNSUITABLE))
    dens = capacity_density_kwp_per_m2(p, latitude_deg)
    cap = usable * dens * p.layout_efficiency
    inner_ll = project_geoms(np.where(shapely.is_empty(inner), None, inner), epsg, inverse=True)
    return {"roof_area_m2": roof_area, "area_after_setback_m2": after_setback, "usable_area_m2": usable, "suitability": suit,
            "capacity_kwp_dc": cap, "usable_geom": inner_ll, "density_kwp_per_m2": dens}
