"""Unit tests for rooftop screening geometry, energy helpers and the Monte Carlo (no network, no database)."""

import math

import numpy as np
import pandas as pd
import pytest
from shapely.geometry import box

from geospatial.utilities.geo import from_utm, to_utm
from optimization.roof_geometry.screening import (ModuleSpec, ScreeningParams, capacity_density_kwp_per_m2, effective_orientation,
                                                  row_gcr_no_winter_shading, screen)
from solar_energy.capacity.yield_table import YieldInterpolator
from solar_energy.pvlib_models.simulate import LossBudget, rapid_annual_kwh
from solar_energy.uncertainty.screening_mc import MCConfig, run as run_mc

EPSG = 32643
LAT = 33.68


def _roof(w, h):
    c = to_utm(box(72.98, 33.68, 72.98, 33.68).centroid, EPSG)
    return from_utm(box(c.x, c.y, c.x + w, c.y + h), EPSG)


def test_setback_removes_exact_margin():
    # 10 m x 10 m roof, 1 m setback -> 8 m x 8 m = 64 m2; 25 % obstacles -> 48 m2 usable
    p = ScreeningParams(setback_m=1.0, obstacle_fraction=0.25)
    r = screen(np.array([_roof(10, 10)], dtype=object), EPSG, LAT, p)
    assert abs(r["roof_area_m2"][0] - 100) < 0.2
    assert abs(r["area_after_setback_m2"][0] - 64) < 0.3
    assert abs(r["usable_area_m2"][0] - 48) < 0.3


def test_small_roof_vanishes_with_large_setback_and_is_unsuitable():
    r = screen(np.array([_roof(3, 3)], dtype=object), EPSG, LAT, ScreeningParams(setback_m=1.6))
    assert r["usable_area_m2"][0] == 0 and r["suitability"][0] == "unsuitable" and r["capacity_kwp_dc"][0] == 0
    assert r["usable_geom"][0] is None or r["usable_geom"][0].is_empty


@pytest.mark.parametrize("usable_target, label", [(60, "suitable"), (25, "marginal"), (6, "unsuitable")])
def test_suitability_thresholds(usable_target, label):
    side = math.sqrt(usable_target / 0.75)          # no setback, 25 % obstacles
    r = screen(np.array([_roof(side, side)], dtype=object), EPSG, LAT, ScreeningParams(setback_m=0.0))
    assert r["suitability"][0] == label


def test_capacity_scales_with_area_and_is_non_negative():
    p = ScreeningParams(setback_m=0.0)
    r = screen(np.array([_roof(10, 10), _roof(20, 10)], dtype=object), EPSG, LAT, p)
    assert (r["capacity_kwp_dc"] >= 0).all()
    assert abs(r["capacity_kwp_dc"][1] / r["capacity_kwp_dc"][0] - 2.0) < 0.01


def test_row_gcr_properties():
    g25 = row_gcr_no_winter_shading(25, LAT)
    assert 0.2 < g25 < 0.6
    assert row_gcr_no_winter_shading(10, LAT) > g25           # flatter rows can be packed closer
    assert row_gcr_no_winter_shading(25, 10.0) > g25          # lower latitude: higher winter sun, tighter rows


def test_density_flush_vs_tilted():
    p_f = ScreeningParams(scenario="flush")
    p_t = ScreeningParams(scenario="tilted_south", tilt_deg=25)
    assert capacity_density_kwp_per_m2(p_f, LAT) > capacity_density_kwp_per_m2(p_t, LAT)
    m = ModuleSpec()
    assert abs(m.kwp_per_m2 - 0.55 / (2.279 * 1.134)) < 1e-9
    assert effective_orientation(p_f) == (0.0, 180.0)


def test_loss_budget_total_is_compounded_not_summed():
    b = LossBudget(soiling=2, shading=3, snow=0, mismatch=2, wiring=2, connections=0.5, lid=1.5, nameplate_rating=1, age=0, availability=3)
    expect = (1 - (0.98 * 0.97 * 0.98 * 0.98 * 0.995 * 0.985 * 0.99 * 0.97)) * 100
    assert abs(b.total_percent() - expect) < 1e-9 and b.total_percent() < 2 + 3 + 2 + 2 + 0.5 + 1.5 + 1 + 3


def test_rapid_annual_and_validation():
    assert rapid_annual_kwh(10, 1500) == 15000
    with pytest.raises(ValueError):
        rapid_annual_kwh(-1, 1500)


def test_yield_interpolator_exact_at_nodes_and_bounded():
    tab = pd.DataFrame([{"tilt_deg": t, "azimuth_deg": a, "specific_yield_kwh_kwp": 1000 + 2 * t - abs(a - 180)} for t in (0, 20, 40) for a in (90, 180, 270)])
    yi = YieldInterpolator(tab)
    assert abs(yi(20, 180) - 1040) < 1e-6
    assert 1040 < yi(30, 180) < 1080                     # interpolated between nodes
    assert yi(99, 180) == yi(40, 180)                    # clipped to the table range, no extrapolation
    assert yi.best()["tilt_deg"] == 40


def test_monte_carlo_invariants_and_reproducibility():
    areas = np.array([40.0, 80.0, 120.0, 0.0])
    elig = np.array([True, True, False, False])
    yearly = np.array([1500.0, 1550.0, 1600.0])
    a = run_mc(areas, 0.25, 0.14, yearly, MCConfig(n_draws=800, seed=1), eligible=elig)
    b = run_mc(areas, 0.25, 0.14, yearly, MCConfig(n_draws=800, seed=1), eligible=elig)
    cq = a["capacity_kwp_q05_q50_q95"]
    assert (cq[:, 0] <= cq[:, 1] + 1e-6).all() and (cq[:, 1] <= cq[:, 2] + 1e-6).all() and (cq >= 0).all()
    assert (cq[2:] == 0).all()                           # ineligible or zero-area roofs contribute nothing
    lo, mid, hi = a["aggregate_capacity_kwp_q05_q50_q95"]
    assert lo <= mid <= hi
    np.testing.assert_allclose(a["aggregate_energy_kwh_q05_q50_q95"], b["aggregate_energy_kwh_q05_q50_q95"])  # same seed, same result
    # Energy per kWp must lie inside the observed-yield range scaled by the model-structure factor.
    e_over_c = a["aggregate_energy_kwh_q05_q50_q95"][1] / a["aggregate_capacity_kwp_q05_q50_q95"][1]
    assert 1500 * 0.95 * 0.99 < e_over_c < 1600 * 1.02 * 1.01


def test_monte_carlo_aggregate_interval_is_not_falsely_narrow():
    # Shared terms must keep the interval wide even with thousands of roofs (no sqrt(N) collapse).
    areas = np.full(3000, 60.0)
    r = run_mc(areas, 0.25, 0.14, np.array([1550.0, 1560.0]), MCConfig(n_draws=600, seed=2))
    lo, mid, hi = r["aggregate_capacity_kwp_q05_q50_q95"]
    assert (hi - lo) / mid > 0.10
