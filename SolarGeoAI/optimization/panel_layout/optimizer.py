"""Geometric rooftop panel layout optimizer (CP-SAT integer program).

Inputs per roof (all in a metric UTM CRS): roof polygon, obstacle polygons, existing-PV polygons.
Pipeline: usable polygon = roof - setback - (obstacles + existing PV, each buffered) ->
candidate rectangles -> conflict graph -> maximise sum(w_i x_i), x_i in {0,1}.

Candidate generation. For each orientation option (tilt, azimuth) the geometry is rotated into a local frame
whose +y axis is the direction the modules face. A module of sloped length L and width w has a plan-view
footprint w x (L cos(tilt)). Rows are spaced so that a row does not shade the next at solar noon on the
winter solstice: the plan-view shadow behind a row is L sin(tilt) / tan(alpha), alpha = 90 - |lat| - 23.44 deg.
Each candidate therefore carries an "occupied" rectangle = footprint + shadow strip behind it. Two candidates
conflict if one footprint overlaps (positive area) the other's occupied rectangle. Grid offsets (phases),
portrait and landscape, and several orientation options give the solver real choices.

What the optimum means: it is optimal over THIS candidate set, not over every continuous placement. Shading
at other hours is not modelled (a stated limitation); the winter-noon rule only removes the worst case.

Constraints enforced: panels inside the usable polygon (hence inside the setback and clear of obstacles and
existing PV), no overlaps, row spacing, optional coverage cap (statistical obstacle allowance), optional
per-roof capacity limit (electrical).
"""

from __future__ import annotations

import math
from dataclasses import dataclass, field

import numpy as np
import shapely
from shapely import affinity
from shapely.geometry import MultiPolygon, Polygon
from shapely.ops import unary_union
from shapely.strtree import STRtree
from shapely.validation import make_valid

MIN_OVERLAP_M2 = 5e-4        # intersections smaller than 5 cm2 are numerical noise, not conflicts


@dataclass(frozen=True)
class OrientationOption:
    tilt_deg: float
    azimuth_deg: float            # facing direction, compass degrees (180 = south)
    label: str = ""
    aligned_to_roof: bool = False  # flush: grid follows the roof's principal axis instead of the azimuth


@dataclass(frozen=True)
class LayoutParams:
    objective: str = "max_capacity"                 # max_capacity | max_energy
    options: tuple[OrientationOption, ...] = (OrientationOption(25.0, 180.0, "south 25"),)
    module_power_wp: float = 550.0
    module_long_m: float = 2.279
    module_short_m: float = 1.134
    setback_m: float = 0.8
    module_gap_m: float = 0.02                      # gap between modules in a row and between flush rows
    obstacle_buffer_m: float = 0.3                  # clearance around obstacles and existing PV
    coverage_cap_fraction: float | None = None      # max share of area-after-setback covered by modules (statistical obstacle allowance)
    max_capacity_kwp: float | None = None           # electrical or structural limit per roof
    latitude_deg: float = 33.68
    time_limit_s: float = 3.0
    max_candidates: int = 4000
    phases: int = 2                                 # grid offsets per axis
    orientations: tuple[str, ...] = ("landscape", "portrait")


@dataclass
class RoofResult:
    status: str                                      # OPTIMAL | FEASIBLE | NO_USABLE_AREA | NO_CANDIDATE_FITS | INVALID_GEOMETRY | SOLVER_ERROR
    message: str
    panels: list[dict] = field(default_factory=list)  # geom (UTM Polygon), tilt, azimuth, length, width, power_wp, kwh
    n_candidates: int = 0
    usable_area_m2: float = 0.0
    solve_seconds: float = 0.0
    objective_value: float = 0.0
    best_bound: float | None = None

    @property
    def capacity_kwp(self) -> float:
        return sum(p["power_wp"] for p in self.panels) / 1000.0

    @property
    def energy_kwh(self) -> float:
        return sum(p["kwh"] for p in self.panels)


def shadow_length_m(sloped_length_m: float, tilt_deg: float, latitude_deg: float) -> float:
    """Plan-view shadow length behind a row at solar noon on the winter solstice (no shading of the next row)."""
    if tilt_deg <= 0:
        return 0.0
    alpha = math.radians(max(5.0, 90.0 - abs(latitude_deg) - 23.44))
    return sloped_length_m * math.sin(math.radians(tilt_deg)) / math.tan(alpha)


def _polys(g) -> list[Polygon]:
    if g is None or g.is_empty:
        return []
    if isinstance(g, Polygon):
        return [g]
    return [p for x in getattr(g, "geoms", []) for p in _polys(x)]


def usable_polygon(roof: Polygon, p: LayoutParams, obstacles: list, existing_pv: list):
    """Roof minus setback minus buffered obstacles and existing PV. Returns (geometry, area_after_setback)."""
    r = roof if roof.is_valid else make_valid(roof)
    inner = r.buffer(-p.setback_m, join_style="mitre", mitre_limit=2.0) if p.setback_m > 0 else r
    area_after_setback = float(inner.area) if not inner.is_empty else 0.0
    if inner.is_empty:
        return inner, 0.0
    blocked = [g.buffer(p.obstacle_buffer_m) for g in list(obstacles) + list(existing_pv) if g is not None and not g.is_empty]
    if blocked:
        inner = inner.difference(unary_union(blocked))
    keep = [q for q in _polys(inner) if q.area > 0.5]
    return (unary_union(keep) if keep else Polygon()), area_after_setback


def _principal_angle(poly: Polygon) -> float:
    """Angle (deg, counter-clockwise from +x) of the long side of the minimum rotated rectangle."""
    mrr = poly.minimum_rotated_rectangle
    xs, ys = mrr.exterior.coords.xy
    edges = [(xs[i + 1] - xs[i], ys[i + 1] - ys[i]) for i in range(2)]
    ex, ey = max(edges, key=lambda e: math.hypot(*e))
    return math.degrees(math.atan2(ey, ex)) % 180.0


def _estimate(usable_area: float, w: float, d: float, pitch: float, phases: int, n_orient: int, n_options: int) -> int:
    return int(usable_area / max(0.5, w * pitch) * phases * phases * n_orient * n_options * 1.6) + 1


def generate_candidates(usable, p: LayoutParams, option_yields: list[float], roof_angle: float) -> list[dict]:
    """Candidate module placements as plan-view polygons in the roof's (UTM) frame."""
    cx, cy = usable.centroid.x, usable.centroid.y
    cands: list[dict] = []
    area = float(usable.area)
    phases = max(1, p.phases)
    orient = list(p.orientations)
    # Keep the number of candidates bounded: first reduce phases, then drop portrait.
    d0 = p.module_short_m
    est = _estimate(area, p.module_long_m, d0, d0, phases, len(orient), len(p.options))
    while est > p.max_candidates and phases > 1:
        phases -= 1
        est = _estimate(area, p.module_long_m, d0, d0, phases, len(orient), len(p.options))
    if est > p.max_candidates and len(orient) > 1:
        orient = orient[:1]
    for oi, opt in enumerate(p.options):
        frame = roof_angle if opt.aligned_to_roof else opt.azimuth_deg
        local = affinity.rotate(usable, frame, origin=(cx, cy))
        shapely.prepare(local)
        minx, miny, maxx, maxy = local.bounds
        for how in orient:
            sloped_len, w = (p.module_short_m, p.module_long_m) if how == "landscape" else (p.module_long_m, p.module_short_m)
            d = sloped_len * math.cos(math.radians(opt.tilt_deg))
            shadow = shadow_length_m(sloped_len, opt.tilt_deg, p.latitude_deg)
            xstep, ystep = w + p.module_gap_m, d + max(shadow, p.module_gap_m)
            xs = np.concatenate([np.arange(minx, maxx - w + 1e-9, xstep / phases) for _ in (0,)])
            ys = np.arange(miny, maxy - d + 1e-9, ystep / phases)
            if len(xs) == 0 or len(ys) == 0:
                continue
            gx, gy = np.meshgrid(xs, ys)
            gx, gy = gx.ravel(), gy.ravel()
            boxes = shapely.box(gx, gy, gx + w, gy + d)
            ok = shapely.contains(local, boxes)
            if not ok.any():
                continue
            gx, gy = gx[ok], gy[ok]
            foot = shapely.box(gx, gy, gx + w, gy + d)
            occ = shapely.box(gx, gy - shadow, gx + w, gy + d)
            foot_g = shapely.transform(foot, lambda c: _rot_back(c, frame, cx, cy))
            occ_g = shapely.transform(occ, lambda c: _rot_back(c, frame, cx, cy))
            kwp = p.module_power_wp / 1000.0
            for k in range(len(foot_g)):
                cands.append({"foot": foot_g[k], "occ": occ_g[k], "tilt": opt.tilt_deg, "azimuth": opt.azimuth_deg, "length": sloped_len, "width": w,
                              "power_wp": p.module_power_wp, "kwh": kwp * option_yields[oi], "option": oi, "how": how})
    # Exact duplicates (different phases landing on the same rectangle) carry no information.
    seen: set[tuple] = set()
    uniq = []
    for c in cands:
        key = (round(c["foot"].centroid.x, 2), round(c["foot"].centroid.y, 2), c["option"], c["how"])
        if key not in seen:
            seen.add(key)
            uniq.append(c)
    return uniq


def _rot_back(coords: np.ndarray, angle_deg: float, cx: float, cy: float) -> np.ndarray:
    a = math.radians(-angle_deg)
    ca, sa = math.cos(a), math.sin(a)
    x, y = coords[:, 0] - cx, coords[:, 1] - cy
    return np.column_stack([x * ca - y * sa + cx, x * sa + y * ca + cy])


def conflict_pairs(cands: list[dict]) -> list[tuple[int, int]]:
    foots = [c["foot"] for c in cands]
    occs = [c["occ"] for c in cands]
    tree = STRtree(occs)
    pairs: set[tuple[int, int]] = set()
    fi, oj = tree.query(foots, predicate="intersects")
    for i, j in zip(fi, oj):
        if i == j:
            continue
        if shapely.intersection(foots[i], occs[j]).area > MIN_OVERLAP_M2:
            pairs.add((min(i, j), max(i, j)))
    return sorted(pairs)


def _greedy(cands: list[dict], pairs: list[tuple[int, int]], w: list[int], areas: list[float], p: LayoutParams, after_setback: float) -> set[int]:
    """Best of several greedy valid layouts: all candidates by weight, and each orientation option / module orientation alone.

    A single greedy ordering can be poor (e.g. high-yield tilted rows pack sparsely), and a bad hint can trap the solver, so
    the hint is the best of the passes. Used as the solver hint and as the fallback when the time limit expires first."""
    adj: list[list[int]] = [[] for _ in cands]
    for i, j in pairs:
        adj[i].append(j)
        adj[j].append(i)
    groups: list[list[int] | None] = [None]
    keys = sorted({(c["option"], c["how"]) for c in cands})
    groups += [[i for i, c in enumerate(cands) if (c["option"], c["how"]) == k] for k in keys]
    best: set[int] = set()
    best_val = -1
    for subset in groups:
        taken = _greedy_pass(cands, adj, w, areas, p, after_setback, subset if subset is not None else range(len(cands)))
        val = sum(w[i] for i in taken)
        if val > best_val:
            best, best_val = taken, val
    return best


def _greedy_pass(cands, adj, w, areas, p, after_setback, subset) -> set[int]:
    order = sorted(subset, key=lambda i: (-w[i], cands[i]["foot"].centroid.y, cands[i]["foot"].centroid.x))
    taken: set[int] = set()
    blocked: set[int] = set()
    area_cap = p.coverage_cap_fraction * after_setback if p.coverage_cap_fraction is not None else None
    wp_cap = p.max_capacity_kwp * 1000 if p.max_capacity_kwp is not None else None
    area = wp = 0.0
    for i in order:
        if i in blocked:
            continue
        if area_cap is not None and area + areas[i] > area_cap + 1e-9:
            continue
        if wp_cap is not None and wp + cands[i]["power_wp"] > wp_cap + 1e-9:
            continue
        taken.add(i)
        area += areas[i]
        wp += cands[i]["power_wp"]
        blocked.update(adj[i])
    return taken


def optimize_roof(roof: Polygon, p: LayoutParams, option_yields: list[float], obstacles: list | None = None, existing_pv: list | None = None) -> RoofResult:
    """Optimise one roof. Never raises for bad geometry: returns a RoofResult with a clear status."""
    import time

    from ortools.sat.python import cp_model

    t0 = time.time()
    try:
        if roof is None or roof.is_empty or not isinstance(roof, (Polygon, MultiPolygon)):
            return RoofResult("INVALID_GEOMETRY", "The roof geometry is missing or not a polygon.")
        if isinstance(roof, MultiPolygon):
            roof = max(roof.geoms, key=lambda g: g.area)
        if not roof.is_valid:
            roof = make_valid(roof)
            parts = _polys(roof)
            if not parts:
                return RoofResult("INVALID_GEOMETRY", "The roof geometry could not be repaired.")
            roof = max(parts, key=lambda g: g.area)
        usable, after_setback = usable_polygon(roof, p, obstacles or [], existing_pv or [])
        if usable.is_empty or usable.area < p.module_short_m * p.module_long_m:
            return RoofResult("NO_USABLE_AREA", f"After the {p.setback_m} m setback and exclusions less than one module of roof remains.",
                              usable_area_m2=float(usable.area) if not usable.is_empty else 0.0)
        # Use the largest connected piece first only for the principal angle; candidates use the whole usable geometry.
        roof_angle = _principal_angle(max(_polys(usable), key=lambda g: g.area))
        cands = generate_candidates(usable, p, option_yields, roof_angle)
        if not cands:
            return RoofResult("NO_CANDIDATE_FITS", "No module fits inside the usable roof area with the chosen dimensions and spacing.", usable_area_m2=float(usable.area))
        pairs = conflict_pairs(cands)

        m = cp_model.CpModel()
        x = [m.NewBoolVar(f"x{i}") for i in range(len(cands))]
        for i, j in pairs:
            m.AddBoolOr([x[i].Not(), x[j].Not()])
        scale = 10  # weights as integers: capacity in 0.1 W, energy in 0.01 kWh
        if p.objective == "max_capacity":
            w = [int(round(c["power_wp"] * scale)) for c in cands]
            # Tiny energy tie-break so equal-capacity layouts prefer the higher-yield one.
            w = [wi * 1000 + int(round(c["kwh"] * 0.1)) for wi, c in zip(w, cands)]
        elif p.objective == "max_energy":
            w = [int(round(c["kwh"] * 100)) * 1000 + int(round(c["power_wp"])) for c in cands]
        else:
            return RoofResult("SOLVER_ERROR", f"Unknown objective {p.objective!r}")
        m.Maximize(sum(wi * xi for wi, xi in zip(w, x)))
        module_area0 = [c["length"] * c["width"] * math.cos(math.radians(c["tilt"])) for c in cands]
        greedy = _greedy(cands, pairs, w, module_area0, p, after_setback)
        for i in range(len(cands)):
            m.AddHint(x[i], 1 if i in greedy else 0)
        module_area = [c["length"] * c["width"] * math.cos(math.radians(c["tilt"])) for c in cands]
        if p.coverage_cap_fraction is not None:
            cap = int(round(p.coverage_cap_fraction * after_setback * 100))
            m.Add(sum(int(round(a * 100)) * xi for a, xi in zip(module_area, x)) <= cap)
        if p.max_capacity_kwp is not None:
            m.Add(sum(int(round(c["power_wp"])) * xi for c, xi in zip(cands, x)) <= int(round(p.max_capacity_kwp * 1000)))
        solver = cp_model.CpSolver()
        solver.parameters.max_time_in_seconds = p.time_limit_s
        solver.parameters.num_workers = 1
        solver.parameters.random_seed = 20261111
        st = solver.Solve(m)
        name = solver.StatusName(st)
        if st in (cp_model.OPTIMAL, cp_model.FEASIBLE):
            chosen = [i for i in range(len(cands)) if solver.Value(x[i])]
        elif greedy:
            # The solver ran out of time before finding any solution: keep the greedy layout (valid, not proven optimal).
            chosen, name = sorted(greedy), "FEASIBLE_GREEDY"
        else:
            return RoofResult("SOLVER_ERROR" if name != "INFEASIBLE" else "INFEASIBLE", f"Solver status {name}.", n_candidates=len(cands),
                              usable_area_m2=float(usable.area), solve_seconds=time.time() - t0)
        panels = [{"geom": cands[i]["foot"], **{k: cands[i][k] for k in ("tilt", "azimuth", "length", "width", "power_wp", "kwh", "how")}} for i in chosen]
        ov = solver.ObjectiveValue() if name in ("OPTIMAL", "FEASIBLE") else float(sum(w[i] for i in chosen))
        bb = solver.BestObjectiveBound() if name in ("OPTIMAL", "FEASIBLE") else None
        return RoofResult(name, "ok", panels, len(cands), float(usable.area), time.time() - t0, ov, bb)
    except Exception as exc:  # noqa: BLE001 - one bad roof must not abort an area
        return RoofResult("SOLVER_ERROR", f"{type(exc).__name__}: {exc}", solve_seconds=time.time() - t0)


# ----------------------------------------------------------------------------------------------------------
# Process isolation. OR-Tools and PyArrow cannot be loaded in the same process on Windows (they bundle
# incompatible versions of the same native libraries, and whichever loads second fails). The API process
# needs PyArrow (Parquet), so roofs are solved only in spawned worker processes that never import it.
# ----------------------------------------------------------------------------------------------------------
import concurrent.futures as _cf  # noqa: E402
import multiprocessing as _mp  # noqa: E402
import os as _os  # noqa: E402

_POOLS: dict[int, _cf.ProcessPoolExecutor] = {}


def _worker(task: tuple) -> RoofResult:
    roof, p, yields, obstacles, existing = task
    return optimize_roof(roof, p, yields, obstacles, existing)


def get_pool(workers: int) -> _cf.ProcessPoolExecutor:
    if workers not in _POOLS:
        _POOLS[workers] = _cf.ProcessPoolExecutor(max_workers=workers, mp_context=_mp.get_context("spawn"))
    return _POOLS[workers]


def default_workers() -> int:
    return max(1, min(8, (_os.cpu_count() or 4) - 2))


def optimize_roofs_parallel(tasks: list[tuple], workers: int | None = None, progress=None) -> list[RoofResult]:
    """tasks: (roof, LayoutParams, option_yields, obstacles, existing_pv) per roof; order is preserved.

    A crashed worker or timeout becomes a SOLVER_ERROR result for that roof rather than aborting the run.
    """
    workers = workers or default_workers()
    out: list[RoofResult | None] = [None] * len(tasks)
    todo = list(range(len(tasks)))
    for attempt, w in enumerate((workers, min(2, workers))):
        if not todo:
            break
        pool = get_pool(w)
        futs = {i: pool.submit(_worker, tasks[i]) for i in todo}
        failed = []
        for k, (i, f) in enumerate(futs.items()):
            try:
                out[i] = f.result()
            except Exception as exc:  # noqa: BLE001
                failed.append(i)
                out[i] = RoofResult("SOLVER_ERROR", f"worker failure: {type(exc).__name__}: {exc}")
            if progress and attempt == 0:
                progress(k + 1, len(futs))
        if failed:
            # A worker that could not start (for example while the OS commit limit is exhausted) breaks the pool: discard it
            # and retry only the failed roofs once with fewer workers instead of reporting them as solver failures.
            _POOLS.pop(w, None)
            try:
                pool.shutdown(wait=False, cancel_futures=True)
            except Exception:  # noqa: BLE001
                pass
        todo = failed
    return out  # type: ignore[return-value]
