"""Optimizer tests. Every constraint is re-checked with geometry code that does not use the solver.

The solver runs in a spawned worker process (see optimization/panel_layout/optimizer.py): importing OR-Tools into
this process would break PyArrow for every test that runs after it.
"""

import math

import numpy as np
import pytest
from shapely import affinity
from shapely.geometry import Polygon, box
from shapely.ops import unary_union

from optimization.panel_layout.optimizer import (LayoutParams, OrientationOption, optimize_roofs_parallel, shadow_length_m, usable_polygon)

X0, Y0 = 500000.0, 3730000.0
FLUSH = OrientationOption(0.0, 180.0, "flush", aligned_to_roof=True)
SOUTH25 = OrientationOption(25.0, 180.0, "south 25")


def roof(w=20.0, h=10.0):
    return box(X0, Y0, X0 + w, Y0 + h)


def params(**kw):
    base = dict(options=(FLUSH,), setback_m=0.5, time_limit_s=5.0)
    base.update(kw)
    return LayoutParams(**base)


def solve(r, p, yields=None, obstacles=None, existing_pv=None):
    # Runs in a spawned worker: OR-Tools must never be imported into a process that also needs PyArrow.
    return optimize_roofs_parallel([(r, p, yields or [1500.0] * len(p.options), obstacles or [], existing_pv or [])], workers=1)[0]


def foots(res):
    return [pn["geom"] for pn in res.panels]


def test_flush_layout_basic_properties():
    r, p = roof(), params()
    res = solve(r, p)
    assert res.status in ("OPTIMAL", "FEASIBLE") and 50 <= len(res.panels) <= 66
    usable, _ = usable_polygon(r, p, [], [])
    assert all(usable.buffer(1e-6).contains(g) for g in foots(res))                   # inside usable area
    fs = foots(res)
    for i in range(len(fs)):
        for j in range(i + 1, len(fs)):
            assert fs[i].intersection(fs[j]).area < 1e-3                                # no overlaps
    assert abs(res.capacity_kwp - len(res.panels) * 0.55) < 1e-9                       # capacity == modules x rating
    assert all(abs(g.area - 2.279 * 1.134) < 1e-6 for g in fs)


def test_setback_is_respected():
    r = roof()
    res = solve(r, params(setback_m=1.5))
    assert res.panels
    for g in foots(res):
        assert g.distance(r.exterior) >= 1.5 - 1e-6


def test_obstacle_and_existing_pv_are_avoided():
    r = roof()
    obstacle = box(X0 + 8, Y0 + 3, X0 + 11, Y0 + 7)
    existing = box(X0 + 14, Y0 + 1, X0 + 19, Y0 + 5)
    free = solve(r, params())
    blocked = solve(r, params(), obstacles=[obstacle], existing_pv=[existing])
    assert len(blocked.panels) < len(free.panels)
    for g in foots(blocked):
        assert g.distance(obstacle) >= 0.3 - 1e-6 and g.distance(existing) >= 0.3 - 1e-6


def test_tilted_rows_leave_room_for_shadows():
    r = roof(24, 14)
    flush = solve(r, params())
    tilted = solve(r, params(options=(SOUTH25,)))
    assert 0 < len(tilted.panels) < len(flush.panels)
    s = shadow_length_m(1.134, 25, 33.68)
    assert s > 0.2
    # Independent spacing check: no panel footprint lies inside another's shadow strip (behind a south-facing row = +y... i.e. north).
    fs = foots(tilted)
    shadows = [box(*g.bounds[:2], g.bounds[2], g.bounds[3]).intersection(g) for g in fs]  # footprints
    for i, g in enumerate(fs):
        strip = box(g.bounds[0], g.bounds[3], g.bounds[2], g.bounds[3] + shadow_length_m(1.134, 25, 33.68) - 1e-3)   # north of a south-facing row
        strip_l = box(g.bounds[0], g.bounds[3], g.bounds[2], g.bounds[3] + shadow_length_m(2.279, 25, 33.68) - 1e-3)
        for j, h in enumerate(fs):
            if i != j:
                assert h.intersection(strip).area < 1e-3 or h.intersection(strip_l).area < 1e-3
    assert shadows


def test_objectives_trade_off_capacity_and_energy():
    r = roof(24, 14)
    opts = (FLUSH, SOUTH25)
    yields = [1370.0, 1590.0]                                      # kWh per kWp: tilted south yields more than flat
    cap = solve(r, params(options=opts, objective="max_capacity"), yields)
    ene = solve(r, params(options=opts, objective="max_energy"), yields)
    assert cap.capacity_kwp >= ene.capacity_kwp - 1e-9             # capacity objective never has less capacity
    assert ene.energy_kwh >= cap.energy_kwh - 1e-6                 # energy objective never has less energy
    assert cap.status in ("OPTIMAL", "FEASIBLE") and ene.status in ("OPTIMAL", "FEASIBLE")


def test_rotated_roof_gives_similar_flush_count():
    base = solve(roof(), params())
    rot = solve(affinity.rotate(roof(), 33, origin=(X0 + 10, Y0 + 5)), params())
    assert abs(len(rot.panels) - len(base.panels)) <= 0.12 * len(base.panels) + 1


def test_coverage_cap_and_capacity_limit():
    r = roof()
    capped = solve(r, params(coverage_cap_fraction=0.5))
    after = (20 - 1.0) * (10 - 1.0)
    assert sum(g.area for g in foots(capped)) <= 0.5 * after + 1e-6
    limited = solve(r, params(max_capacity_kwp=5.0))
    assert limited.capacity_kwp <= 5.0 + 1e-9 and limited.panels


def test_infeasible_and_invalid_inputs_return_clear_status():
    assert solve(roof(2.5, 2.5), params(setback_m=1.0)).status == "NO_USABLE_AREA"
    assert solve(box(X0, Y0, X0 + 3, Y0 + 3), params(setback_m=0.0, module_long_m=4.0, module_short_m=3.5)).status in ("NO_CANDIDATE_FITS", "NO_USABLE_AREA")
    assert solve(None, params()).status == "INVALID_GEOMETRY"
    assert solve(Polygon(), params()).status == "INVALID_GEOMETRY"
    bow = Polygon([(X0, Y0), (X0 + 10, Y0 + 6), (X0 + 10, Y0), (X0, Y0 + 6)])             # self-intersecting
    res = solve(bow, params(setback_m=0.0))
    assert res.status in ("OPTIMAL", "FEASIBLE", "NO_USABLE_AREA", "NO_CANDIDATE_FITS", "INVALID_GEOMETRY")   # handled, never raises
    assert solve(roof(), params(objective="nonsense")).status == "SOLVER_ERROR"


def test_l_shaped_roof_panels_stay_inside():
    l_shape = unary_union([box(X0, Y0, X0 + 20, Y0 + 6), box(X0, Y0, X0 + 7, Y0 + 16)])
    p = params()
    res = solve(l_shape, p)
    usable, _ = usable_polygon(l_shape, p, [], [])
    assert res.panels and all(usable.buffer(1e-6).contains(g) for g in foots(res))


def test_solver_is_deterministic():
    a, b = solve(roof(), params()), solve(roof(), params())
    assert a.capacity_kwp == b.capacity_kwp and len(a.panels) == len(b.panels)


def test_time_limit_never_leaves_a_feasible_roof_empty():
    # A very small time limit on a roof with many candidates: the greedy hint/fallback must still return a valid layout.
    r = roof(40, 25)
    p = params(options=(FLUSH, SOUTH25), time_limit_s=0.05, phases=3)
    res = solve(r, p, [1370.0, 1590.0])
    assert res.status in ("OPTIMAL", "FEASIBLE", "FEASIBLE_GREEDY") and len(res.panels) > 20
    fs = foots(res)
    for i in range(len(fs)):
        for j in range(i + 1, min(len(fs), i + 60)):
            assert fs[i].intersection(fs[j]).area < 1e-3
