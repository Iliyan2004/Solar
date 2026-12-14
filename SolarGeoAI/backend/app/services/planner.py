"""Energy-requirement planner: appliances and wattage in, hourly load, PV size, battery effect, and where in the area it can go.

Simulation uses every hour of the stored 19-year PVGIS-ERA5 series (so weather variability is real, not a typical-day shortcut) against a
load profile built from the user's appliances. Appliance wattages are the user's inputs; the preset values are typical nameplate figures
offered as editable assumptions, not measurements of any particular device.
"""

from __future__ import annotations

import numpy as np
from sqlalchemy import text

from backend.app.core.db import get_engine
from backend.app.services.cycles import _prepare
from backend.app.services.solar import latest_resource_row

SUMMER = {4, 5, 6, 7, 8, 9, 10}
WINTER = {11, 12, 1, 2}
RTE = 0.90                       # battery round-trip efficiency (assumed, stated in the output)
DOD = 0.90                       # usable depth of discharge applied to the stated capacity (assumed)

PRESETS = [
    # name, watts, hours/day, start hour (local), duty cycle, season
    ("LED bulb", 10, 6, 18, 1.0, "all"), ("Ceiling fan", 75, 10, 10, 1.0, "summer"), ("Refrigerator (inverter)", 150, 24, 0, 0.4, "all"),
    ("Split AC 1.5 ton (inverter)", 1400, 8, 12, 0.6, "summer"), ("Television", 100, 5, 18, 1.0, "all"), ("Laptop", 60, 8, 9, 1.0, "all"),
    ("Washing machine", 500, 1, 10, 1.0, "all"), ("Water pump 0.75 kW", 750, 1, 7, 1.0, "all"), ("Electric iron", 1000, 0.5, 9, 1.0, "all"),
    ("Microwave oven", 1200, 0.5, 13, 1.0, "all"), ("Electric water heater", 3000, 1.5, 6, 1.0, "winter"), ("Room heater", 1500, 5, 18, 0.7, "winter"),
    ("Router", 12, 24, 0, 1.0, "all"), ("Desktop computer", 200, 6, 10, 1.0, "all"), ("Air cooler", 200, 8, 11, 1.0, "summer"),
    ("EV charger (3.3 kW)", 3300, 3, 22, 1.0, "all"),
]


def presets() -> list[dict]:
    return [{"name": n, "watts": w, "hours_per_day": h, "start_hour": s, "duty_cycle": d, "season": se, "source": "typical nameplate figure, editable assumption"}
            for n, w, h, s, d, se in PRESETS]


def load_matrix(appliances: list[dict], n_consumers: int = 1) -> np.ndarray:
    """12 x 24 matrix of mean electrical load in kW (month x local hour)."""
    L = np.zeros((12, 24))
    for a in appliances:
        w = float(a["watts"]) * float(a.get("quantity", 1)) * float(a.get("duty_cycle", 1.0)) / 1000.0
        hrs = min(24.0, max(0.0, float(a.get("hours_per_day", 0))))
        start = int(a.get("start_hour", 0)) % 24
        prof = np.zeros(24)
        full, part = int(hrs), hrs - int(hrs)
        for k in range(full):
            prof[(start + k) % 24] = 1.0
        if part > 0 and full < 24:
            prof[(start + full) % 24] = part
        for m in range(1, 13):
            s = a.get("season", "all")
            if (s == "summer" and m not in SUMMER) or (s == "winter" and m not in WINTER):
                continue
            L[m - 1] += w * prof
    return L * max(1, int(n_consumers))


def _series(aoi_id: int, tilt: float, az: float):
    row = latest_resource_row(aoi_id)
    p = _prepare(aoi_id, row["id"], float(tilt), float(az))
    h = p["h"]
    return h, h["p_ac"].to_numpy(dtype=float), (h["month"].to_numpy() - 1), h["hour"].to_numpy(), h.index.year.to_numpy()


def _balance(pv1: np.ndarray, load: np.ndarray, k: float, battery_kwh: float = 0.0):
    pv = pv1 * k
    if battery_kwh <= 0:
        direct = np.minimum(load, pv)
        return direct, np.maximum(pv - direct, 0.0), np.maximum(load - direct, 0.0)
    cap, soc = battery_kwh * DOD, 0.0
    pmax = cap / 2.0                                   # C/2 charge and discharge power limit (assumed)
    n = len(pv)
    direct, exp, imp = np.empty(n), np.empty(n), np.empty(n)
    eta = RTE ** 0.5
    for i in range(n):
        d = pv[i] if pv[i] < load[i] else load[i]
        surplus, deficit = pv[i] - d, load[i] - d
        if surplus > 0 and soc < cap:
            c = min(surplus, pmax, (cap - soc) / eta)
            soc += c * eta
            surplus -= c
        elif deficit > 0 and soc > 0:
            dis = min(deficit, pmax, soc * eta)
            soc -= dis / eta
            deficit -= dis
            d += dis
        direct[i], exp[i], imp[i] = d, surplus, deficit
    return direct, exp, imp


def _summ(load, direct, exp, imp, years, k):
    ys = np.unique(years)
    tl, ds, ex, im = (np.array([a[years == y].sum() for y in ys]) for a in (load, direct, exp, imp))
    frac = ds / np.maximum(tl, 1e-9)
    pv = ds + ex
    return {"capacity_kwp": round(k, 2), "solar_fraction": round(float(frac.mean()), 4), "solar_fraction_p05_p95": [round(float(np.quantile(frac, .05)), 4), round(float(np.quantile(frac, .95)), 4)],
            "self_consumption_of_pv": round(float((ds / np.maximum(pv, 1e-9)).mean()), 4) if k > 0 else None,
            "pv_generation_kwh_year": round(float(pv.mean()), 0), "grid_import_kwh_year": round(float(im.mean()), 0), "grid_export_kwh_year": round(float(ex.mean()), 0)}


def simulate_plan(aoi_id: int, appliances: list[dict], n_consumers: int = 1, tilt: float = 25.0, azimuth: float = 180.0, coverage_targets=(0.5, 0.7, 0.9),
                  battery_kwh: float = 0.0) -> dict:
    L = load_matrix(appliances, n_consumers)
    annual_load = float(L.sum() * 365.25 * 1.0)        # kWh per year (monthly lengths averaged)
    if annual_load <= 0:
        raise ValueError("The appliance list has no energy use: add an appliance with watts, hours and quantity above zero.")
    h, pv1, mi, hr, yr = _series(aoi_id, tilt, azimuth)
    load = L[mi, hr]
    spec_yield = float(pv1.sum() / len(np.unique(yr)))                     # kWh per kWp-year (AC)
    # monthly day lengths make the average-day assumption exact only on average; the simulation uses the actual number of hours.
    sim_load_year = float(load.sum() / len(np.unique(yr)))
    def frac_at(k):
        d, e, i = _balance(pv1, load, k)
        return float(np.mean([d[yr == y].sum() / max(load[yr == y].sum(), 1e-9) for y in np.unique(yr)])), (d, e, i)

    k_big = 200.0 * max(1.0, sim_load_year / max(spec_yield, 1.0))
    ceiling = frac_at(k_big)[0]                         # the most a grid-tied PV system with no battery can ever supply
    sizing = []
    for tgt in coverage_targets:
        if tgt > ceiling - 0.005:
            sizing.append({"target_solar_fraction": tgt, "reachable": False, "capacity_kwp": None,
                           "message": f"Not reachable without storage: PV can only meet about {ceiling:.0%} of this load because the rest falls outside daylight hours."})
            continue
        lo, hi = 0.0, k_big
        for _ in range(30):                              # solar fraction is monotone in capacity
            mid = (lo + hi) / 2
            lo, hi = (mid, hi) if frac_at(mid)[0] < tgt else (lo, mid)
        k = round(hi, 2)
        d, e, i = frac_at(k)[1]
        sm = _summ(load, d, e, i, yr, k)
        sizing.append({"target_solar_fraction": tgt, "reachable": True, **sm, "diminishing_returns": bool((sm["self_consumption_of_pv"] or 1) < 0.5)})
    # balanced size: the largest system whose PV is still mostly used on site (self-consumption of PV >= 70%)
    lo, hi = 0.0, k_big
    for _ in range(30):
        mid = (lo + hi) / 2
        d, e, i = _balance(pv1, load, mid)
        sc = float(np.mean([d[yr == y].sum() / max((d + e)[yr == y].sum(), 1e-9) for y in np.unique(yr)]))
        lo, hi = (mid, hi) if sc >= 0.70 else (lo, mid)
    kb = round(lo, 2)
    d, e, i = _balance(pv1, load, kb)
    balanced = {"basis": "largest PV size whose output is at least 70% used on site", **_summ(load, d, e, i, yr, kb)}
    k_nz = round(sim_load_year / spec_yield, 2)                            # annual energy balance (net-zero on paper)
    d, e, i = _balance(pv1, load, k_nz)
    net_zero = {"basis": "annual PV generation = annual consumption (energy balance, export valued as if consumed)", **_summ(load, d, e, i, yr, k_nz)}
    curve = []
    for mult in np.linspace(0.1, 2.0, 14):
        k = float(round(mult * k_nz, 2))
        d, e, i = _balance(pv1, load, k)
        s = _summ(load, d, e, i, yr, k)
        curve.append({"capacity_kwp": k, "solar_fraction": s["solar_fraction"], "self_consumption_of_pv": s["self_consumption_of_pv"], "grid_export_kwh_year": s["grid_export_kwh_year"]})
    out = {
        "status": "computed", "label": "simulated with the stored 19-year hourly series; load is the user's stated appliance use",
        "orientation": {"tilt_deg": tilt, "azimuth_deg": azimuth}, "specific_yield_kwh_kwp": round(spec_yield, 0),
        "load": {"annual_kwh": round(sim_load_year, 0), "daily_kwh_mean": round(sim_load_year / 365.25, 2), "peak_kw": round(float(L.max()), 2),
                 "monthly_kwh": [round(float(L[m].sum() * [31, 28.25, 31, 30, 31, 30, 31, 31, 30, 31, 30, 31][m]), 0) for m in range(12)],
                 "profile_kw_by_month_hour": [[round(float(x), 3) for x in r] for r in L], "n_consumers": n_consumers},
        "mean_diurnal_pv_kw_per_kwp": [round(float(np.mean(pv1[hr == k])), 4) for k in range(24)],
        "sizing_for_solar_fraction": sizing, "balanced": balanced, "ceiling_solar_fraction_no_battery": round(ceiling, 4), "net_zero": net_zero, "curve": curve,
        "assumptions": ["Load repeats every day of a month (no weekday pattern, no growth).", "Solar fraction = share of consumption met directly by PV, hour by hour (grid-tied, no battery, no export credit).",
                        "Weather: every hour of 2005-2023 ERA5 reanalysis; interval is the 5th-95th percentile across those years.", "Losses and inverter: the same pvlib chain used elsewhere (stated loss budget)."],
    }
    if battery_kwh > 0:
        k0 = max(1.0, balanced["capacity_kwp"] or k_nz)
        d, e, i = _balance(pv1, load, k0, battery_kwh)
        s0 = _summ(load, d, e, i, yr, k0)
        d, e, i = _balance(pv1, load, k0)
        s1 = _summ(load, d, e, i, yr, k0)
        out["battery"] = {"capacity_kwh": battery_kwh, "usable_fraction": DOD, "round_trip_efficiency": RTE, "power_limit": "C/2 (assumed)", "at_capacity_kwp": k0,
                          "without_battery": s1, "with_battery": s0, "gain_in_solar_fraction": round(s0["solar_fraction"] - s1["solar_fraction"], 4),
                          "note": "Battery parameters are generic assumptions; replace with the datasheet of the intended product."}
    return out


def roof_capacity_rows(aoi_id: int) -> tuple[list[dict], str]:
    """Per-roof available capacity: optimizer result if it ran, otherwise the screening potential. Returns (rows, basis)."""
    with get_engine().connect() as c:
        j = c.execute(text("SELECT id FROM analysis_jobs WHERE study_area_id=:a AND kind='optimization' AND status='succeeded' ORDER BY finished_at DESC LIMIT 1"), {"a": aoi_id}).scalar()
        if j:
            rows = c.execute(text(
                "SELECT b.building_id, b.area_m2, l.capacity_kwp_dc AS kwp, l.n_panels, l.annual_kwh_ac AS kwh, ST_X(b.centroid) AS lon, ST_Y(b.centroid) AS lat "
                "FROM optimized_layouts l JOIN buildings b ON b.id = l.building_id WHERE l.job_id = :j AND l.n_panels > 0 ORDER BY l.capacity_kwp_dc DESC"), {"j": j}).mappings().all()
            return [dict(r) for r in rows], "optimized layout (exact panel placement)"
        sj = c.execute(text("SELECT id FROM analysis_jobs WHERE study_area_id=:a AND kind='roof_screening' AND status='succeeded' ORDER BY finished_at DESC LIMIT 1"), {"a": aoi_id}).scalar()
        if not sj:
            return [], "none"
        rows = c.execute(text(
            "SELECT b.building_id, b.area_m2, g.capacity_kwp_dc AS kwp, NULL::int AS n_panels, g.annual_kwh_ac AS kwh, ST_X(b.centroid) AS lon, ST_Y(b.centroid) AS lat "
            "FROM generation_estimates g JOIN buildings b ON b.id = g.building_id "
            "WHERE g.job_id = :j AND g.scope = 'screening_potential' AND g.capacity_kwp_dc > 0 ORDER BY g.capacity_kwp_dc DESC"), {"j": sj}).mappings().all()
    return [dict(r) for r in rows], "rooftop screening potential (area-based estimate)"


def recommend_roofs(aoi_id: int, required_kwp: float, strategy: str = "fewest_roofs", n_consumers: int = 1) -> dict:
    rows, basis = roof_capacity_rows(aoi_id)
    if not rows:
        return {"status": "not_available", "message": "Analysis not available — processing required. Run Rooftop screening or Solar optimization first."}
    total_avail = sum(r["kwp"] for r in rows)
    out = {"status": "computed", "basis": basis, "required_kwp": round(required_kwp, 2), "area_available_kwp": round(total_avail, 1), "n_roofs_with_capacity": len(rows)}
    if strategy == "best_fit_single":
        fit = sorted([r for r in rows if r["kwp"] >= required_kwp], key=lambda r: r["kwp"])
        out["single_roofs_that_fit"] = [{**r, "headroom_kwp": round(r["kwp"] - required_kwp, 2)} for r in fit[:25]]
        out["n_single_roofs_that_fit"] = len(fit)
    order = sorted(rows, key=lambda r: -r["kwp"]) if strategy in ("fewest_roofs", "best_fit_single") else sorted(rows, key=lambda r: r["kwp"])
    remaining, picked = required_kwp, []
    for r in order:
        if remaining <= 1e-9:
            break
        use = min(r["kwp"], remaining)
        picked.append({"building_id": r["building_id"], "lon": r["lon"], "lat": r["lat"], "roof_area_m2": round(r["area_m2"], 0), "available_kwp": round(r["kwp"], 2),
                       "assigned_kwp": round(use, 2), "n_panels_available": r["n_panels"], "annual_kwh_if_assigned": round(r["kwh"] * use / r["kwp"], 0)})
        remaining -= use
    got = required_kwp - max(remaining, 0)
    out.update({"strategy": strategy, "assigned_kwp": round(got, 2), "requirement_met": remaining <= 1e-6, "unmet_kwp": round(max(remaining, 0), 2),
                "n_roofs_used": len(picked), "roofs": picked,
                "note": "Capacity per roof is what the roof geometry can host under the stated setbacks and obstacle allowance; mapped existing PV is excluded and unmapped roofs may already carry PV."})
    return out
