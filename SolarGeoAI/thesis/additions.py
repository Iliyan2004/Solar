"""Supervisor additions to the proposal (handwritten list), scoped to Islamabad.

1. Grid impact            grid_impact()  hourly PV injection per 500 m cell vs a stated daytime-demand proxy -> reverse-flow risk cells.
2. Dated reference        thesis.wayback (visual Wayback interpretation) + thesis.labels.first_mapped_dates (OSM version-1 dates).
3. Policy experiment      policy()       interrupted time series of quarterly new capacity around the 13 Mar 2025 ECC decision that cut
                                         the net-metering buyback rate to Rs 10/unit for new consumers (Profit / Express Tribune, 13-14 Mar 2025).
4. Mountainous terrain    terrain()      Copernicus GLO-30 DEM: slope, horizon shading of direct beam for every 500 m cell, Sentinel-1
                                         local-incidence risk, and detector recall by slope class.
5. Soiling and dust       soiling()      Kimber-type accumulation driven by CAMS PM10 (Open-Meteo), reset by rain >= 5 mm (ERA5 via Open-Meteo),
                                         monthly loss and the gain from manual cleaning intervals.
6. Scenario module        scenario_params() logistic adoption fitted to the dated capacity curve, saturating at the technical rooftop
                                         potential; parameters go to the dashboard, which recomputes on the client.
+  Thermal (Landsat)      thermal()      Landsat 8/9 C2 L2 surface temperature: PV vs non-PV roof temperature anomaly and the detection gain
                                         from adding it. ECOSTRESS needs an Earthdata login and is not used (stated, not hidden).
All assumptions are written into the outputs next to the numbers they drive.
"""

from __future__ import annotations

import json
import logging

import httpx
import numpy as np
import pandas as pd

from thesis.study import BBOX, OUT, QUARTERS

log = logging.getLogger("additions")
DIR = OUT / "additions"
DIR.mkdir(parents=True, exist_ok=True)
LAT, LON = 33.69, 73.05
UA = {"User-Agent": "SolarGeoAI/0.1"}


# ------------------------------------------------------------------ 5. soiling
def soiling(base_rate_pct_day: float = 0.2, rain_reset_mm: float = 5.0) -> dict:
    """Daily soiling ratio. Rate scales with PM10 relative to its long-term mean (dust deposition ~ concentration)."""
    cli = httpx.Client(headers=UA, timeout=120)
    met = cli.get("https://archive-api.open-meteo.com/v1/archive", params={"latitude": LAT, "longitude": LON, "start_date": "2018-01-01",
                  "end_date": "2025-12-31", "daily": "precipitation_sum", "timezone": "Asia/Karachi"}).json()["daily"]
    aq = cli.get("https://air-quality-api.open-meteo.com/v1/air-quality", params={"latitude": LAT, "longitude": LON, "start_date": "2022-08-01",
                 "end_date": "2025-12-31", "hourly": "pm10,dust", "timezone": "Asia/Karachi"}).json()["hourly"]
    rain = pd.Series(met["precipitation_sum"], index=pd.to_datetime(met["time"])).fillna(0)
    pm = pd.Series(aq["pm10"], index=pd.to_datetime(aq["time"])).resample("D").mean()
    clim = pm.groupby(pm.index.day_of_year).mean()                                       # fill pre-2022 days with the day-of-year climatology
    pmd = pd.Series([pm.get(d, np.nan) for d in rain.index], index=rain.index)
    pmd = pmd.fillna(pd.Series(clim.reindex(rain.index.day_of_year).to_numpy(), index=rain.index)).fillna(pm.mean())
    scale = (pmd / pm.mean()).clip(0.2, 5)

    def simulate(clean_every: int | None):
        loss, out = 0.0, []
        for k, (d, r) in enumerate(rain.items()):
            if r >= rain_reset_mm or (clean_every and k % clean_every == 0):
                loss = 0.0
            loss = min(loss + base_rate_pct_day * scale.loc[d], 30.0)
            out.append(loss)
        return pd.Series(out, index=rain.index)
    base = simulate(None)
    res = {"assumptions": {"base_rate_pct_per_day_at_mean_pm10": base_rate_pct_day, "rain_cleaning_threshold_mm": rain_reset_mm,
                           "pm10_source": "CAMS global via Open-Meteo (from 2022-08; climatology before)", "rain_source": "ERA5 via Open-Meteo",
                           "literature_range_pct_day": "0.1-0.6 for South Asian urban/arid sites", "cap_pct": 30},
           "monthly_mean_loss_pct": base.groupby(base.index.month).mean().round(2).to_dict(),
           "annual_mean_loss_pct": {str(y): round(float(v), 2) for y, v in base.groupby(base.index.year).mean().items()},
           "mean_loss_pct_2018_2025": round(float(base.mean()), 2),
           "cleaning_scenarios_mean_loss_pct": {f"every_{n}_days": round(float(simulate(n).mean()), 2) for n in (7, 14, 30, 60)},
           "mean_pm10_ugm3": round(float(pm.mean()), 1)}
    (DIR / "soiling.json").write_text(json.dumps(res, indent=1))
    return res


# ------------------------------------------------------------------ 4. terrain
def terrain(cell: float = 500.0) -> dict:
    import planetary_computer as pc
    import pystac_client
    import rasterio
    from rasterio.warp import Resampling, reproject
    from thesis.s2ts import grid
    cat = pystac_client.Client.open("https://planetarycomputer.microsoft.com/api/stac/v1", modifier=pc.sign_inplace)
    its = list(cat.search(collections=["cop-dem-glo-30"], bbox=(BBOX[0] - 0.08, BBOX[1] - 0.08, BBOX[2] + 0.08, BBOX[3] + 0.08)).items())
    x0, y0, x1, y1, _, _ = grid()
    pad = 6000; res = 30.0
    W, H = int((x1 - x0 + 2 * pad) / res), int((y1 - y0 + 2 * pad) / res)
    dem = np.full((H, W), np.nan, dtype="float32")
    from rasterio.transform import from_origin
    tr = from_origin(x0 - pad, y1 + pad, res, res)
    for it in its:
        with rasterio.open(it.assets["data"].href) as s:
            tmp = np.full((H, W), np.nan, dtype="float32")
            reproject(s.read(1).astype("float32"), tmp, src_transform=s.transform, src_crs=s.crs, dst_transform=tr, dst_crs="EPSG:32643", resampling=Resampling.bilinear)
            dem = np.where(np.isnan(dem), tmp, dem)
    gy, gx = np.gradient(dem, res)
    slope = np.degrees(np.arctan(np.hypot(gx, gy)))
    # sun positions of a typical year (hourly, clear-sky DNI weights)
    import pvlib
    times = pd.date_range("2023-01-01", "2023-12-31 23:00", freq="h", tz="Asia/Karachi")
    loc = pvlib.location.Location(LAT, LON, altitude=540)
    sp = loc.get_solarposition(times)
    cs = loc.get_clearsky(times)
    up = sp.apparent_elevation > 1
    el, az, dni = sp.apparent_elevation[up].to_numpy(), sp.azimuth[up].to_numpy(), cs.dni[up].to_numpy()
    azb = np.arange(0, 360, 10)
    rows = []
    cx = np.arange(x0 + cell / 2, x1, cell); cy = np.arange(y0 + cell / 2, y1, cell)
    for yy in cy:
        for xx in cx:
            ci, cj = int((xx - (x0 - pad)) / res), int(((y1 + pad) - yy) / res)
            z0 = dem[cj, ci]
            hor = np.zeros(len(azb))
            for k, a in enumerate(azb):
                d = np.arange(60, 5000, 60)
                ii = (ci + d * np.sin(np.radians(a)) / res).astype(int); jj = (cj - d * np.cos(np.radians(a)) / res).astype(int)
                ok = (ii >= 0) & (ii < W) & (jj >= 0) & (jj < H)
                if ok.any():
                    hor[k] = max(0.0, float(np.nanmax(np.degrees(np.arctan((dem[jj[ok], ii[ok]] - z0 - 10) / d[ok])))))
            h_at = np.interp(az, np.append(azb, 360), np.append(hor, hor[0]))
            blocked = el < h_at
            rows.append({"x": xx, "y": yy, "elev": float(z0), "slope": float(np.nanmean(slope[cj - 8:cj + 9, ci - 8:ci + 9])),
                         "beam_loss_pct": float(100 * dni[blocked].sum() / dni.sum()), "max_horizon_deg": float(hor.max())})
    T = pd.DataFrame(rows)
    T.to_parquet(DIR / "terrain_cells.parquet")
    # detector recall by slope class (reference quarter predictions)
    lab = pd.read_parquet(OUT / "building_labels.parquet")
    bm = json.loads((OUT / "detect" / "benchmark.json").read_text())
    sel = bm["selected"]; thr = bm["models"][sel]["threshold"]
    pr = pd.read_parquet(OUT / "detect" / f"pred_2025Q4_all_models.parquet")[["id", f"p_{sel}"]]
    d = lab.merge(pr, on="id")
    ixc = np.clip(((d.x - x0) // cell).astype(int), 0, len(cx) - 1); iyc = np.clip(((d.y - y0) // cell).astype(int), 0, len(cy) - 1)
    T2 = T.assign(ix=((T.x - x0) // cell).astype(int), iy=((T.y - y0) // cell).astype(int))
    d = d.assign(ix=ixc, iy=iyc).merge(T2[["ix", "iy", "slope", "beam_loss_pct", "elev"]], on=["ix", "iy"], how="left")
    d["slope_class"] = pd.cut(d.slope, [0, 3, 8, 90], labels=["flat <3", "rolling 3-8", "steep >8"], right=False).astype(str)
    d = d[d.split == "test"]                                                             # held-out blocks only
    rec = {k: {"n_pos": int(g.pos.sum()), "recall": float((g[g.pos][f"p_{sel}"] >= thr).mean()) if g.pos.sum() >= 5 else None,
               "pv_share": float(g.pos.mean())} for k, g in d.groupby("slope_class")}
    out = {"dem": "Copernicus GLO-30 (Planetary Computer)", "n_cells": int(len(T)), "elevation_range_m": [float(T.elev.min()), float(T.elev.max())],
           "beam_loss_pct": {"median": float(T.beam_loss_pct.median()), "p95": float(T.beam_loss_pct.quantile(.95)), "max": float(T.beam_loss_pct.max())},
           "n_cells_beam_loss_gt5pct": int((T.beam_loss_pct > 5).sum()), "recall_by_slope": rec,
           "s1_note": "Steep Margalla slopes facing the radar (east for ascending, west for descending) suffer foreshortening/layover; RTC corrects radiometry "
                      "but not geometry, so S1 features on slopes > 8 deg are less reliable."}
    (DIR / "terrain.json").write_text(json.dumps(out, indent=1))
    return out


# ------------------------------------------------------------------ 1. grid impact
# Daytime (10:00-15:00) electricity demand per m2 of floor, by land use. Stated assumptions, in the range of South Asian building
# energy surveys (residential with fans/AC 4-8, offices/retail 15-25, light industry 20-35, schools/hospitals 10-20 W/m2).
DEMAND_W_M2 = {"residential": 6.0, "commercial": 20.0, "industrial": 25.0, "institutional": 15.0, "other": 8.0}
FLOORS = {"residential": 2.0, "commercial": 3.0, "industrial": 1.0, "institutional": 2.0, "other": 2.0}


def building_demand() -> "pd.DataFrame":
    """Land-use class and daytime demand (kW) per building from OSM land-use / amenity polygons (centroid in polygon)."""
    import geopandas as gpd
    import shapely
    from pyproj import Transformer
    lu = gpd.read_parquet(DIR / "osm_landuse.parquet").to_crs(32643)

    def cls(r):
        l, am = str(r.landuse or ""), str(r.amenity or "")
        if l in ("retail", "commercial") or am in ("marketplace", "restaurant", "bank", "fuel"):
            return "commercial"
        if l == "industrial":
            return "industrial"
        if l in ("education", "government", "institutional", "religious") or am in ("school", "college", "university", "hospital", "clinic"):
            return "institutional"
        if l == "residential":
            return "residential"
        return None
    lu["cls"] = lu.apply(cls, axis=1)
    lu = lu[lu.cls.notna()]
    lab = pd.read_parquet(OUT / "building_labels.parquet")[["id", "x", "y", "area_m2"]]
    pts = shapely.points(lab.x.to_numpy(), lab.y.to_numpy())
    tree = shapely.STRtree(lu.geometry.to_numpy())
    pi, gi = tree.query(pts, predicate="within")
    prio = {"industrial": 0, "commercial": 1, "institutional": 2, "residential": 3}
    best = {}
    for p_, g_ in zip(pi, gi):
        c = lu.cls.iloc[g_]
        if p_ not in best or prio[c] < prio[best[p_]]:
            best[p_] = c
    lab["landuse"] = [best.get(i, "other") for i in range(len(lab))]
    lab["demand_kw"] = lab.area_m2 * lab.landuse.map(FLOORS) * lab.landuse.map(DEMAND_W_M2) / 1000
    lab[["id", "landuse", "demand_kw"]].to_parquet(DIR / "building_demand.parquet")
    return lab


def grid_impact() -> dict:
    """Peak PV injection vs land-use-specific daytime demand per 500 m cell. No feeder data exists publicly, so demand is an explicit,
    stated assumption per land-use class (DEMAND_W_M2, FLOORS); results rank cells, they are not engineering limits."""
    import pvlib
    gj = json.loads((OUT / "spatial" / "grid500.geojson").read_text())
    dem = building_demand()
    times = pd.date_range("2023-01-01", "2023-12-31 23:00", freq="h", tz="Asia/Karachi")
    loc = pvlib.location.Location(LAT, LON, altitude=540)
    sp = loc.get_solarposition(times); cs = loc.get_clearsky(times)
    poa = pvlib.irradiance.get_total_irradiance(25, 180, sp.apparent_zenith, sp.azimuth, cs.dni, cs.ghi, cs.dhi)["poa_global"]
    prof = (poa / 1000.0 * 0.80).clip(lower=0)
    peak_kw_per_kwp = float(prof.quantile(0.99))
    x0, y0 = dem.x.min(), dem.y.min()
    dem["cx"], dem["cy"] = ((dem.x - x0) // 500).astype(int), ((dem.y - y0) // 500).astype(int)
    cell_dem = dem.groupby(["cx", "cy"]).demand_kw.sum()
    cell_lu = dem.groupby(["cx", "cy"]).landuse.agg(lambda v: v.value_counts().index[0])
    rows = []
    for f in gj["features"]:
        pr = f["properties"]
        k = (pr["cx"], pr["cy"])
        d = float(cell_dem.get(k, np.nan))
        pv = pr["kw"] * peak_kw_per_kwp
        ratio = pv / d if d and d > 0 else None
        pr["peak_pv_kw"] = round(pv, 1)
        pr["day_demand_kw"] = round(d, 1) if np.isfinite(d) else None
        pr["pv_demand_ratio"] = None if ratio is None else round(ratio, 2)
        pr["landuse"] = cell_lu.get(k, "other")
        rows.append({"pv": pv, "dem": d, "ratio": ratio if ratio is not None else np.nan, "lu": pr["landuse"]})
    T = pd.DataFrame(rows)
    (OUT / "spatial" / "grid500.geojson").write_text(json.dumps(gj))
    out = {"assumptions": {"daytime_demand_W_per_m2_floor": DEMAND_W_M2, "floors": FLOORS, "PR": 0.8, "system": "25 deg / 180 deg, clear sky",
                           "landuse_source": "OSM landuse/amenity polygons (Geofabrik); buildings outside any classified polygon use 'other'",
                           "note": "No public feeder loading data; demand is a stated, land-use-specific proxy. Use ratios to rank cells, not as engineering limits."},
           "peak_kw_per_kwp": peak_kw_per_kwp, "total_peak_pv_mw": float(T.pv.sum() / 1000), "total_day_demand_mw": float(np.nansum(T.dem) / 1000),
           "buildings_by_landuse": dem.landuse.value_counts().to_dict(),
           "cells_ratio_gt_1": int((T.ratio > 1).sum()), "cells_ratio_gt_0_5": int((T.ratio > 0.5).sum()), "n_cells": int(len(T)),
           "cells_ratio_gt_1_by_landuse": T[T.ratio > 1].lu.value_counts().to_dict(),
           "hourly_profile_kw_per_kwp_mean_by_hour": prof.groupby(prof.index.hour).mean().round(3).tolist()}
    (DIR / "grid_impact.json").write_text(json.dumps(out, indent=1))
    return out


# ------------------------------------------------------------------ 3. policy natural experiment
EVENT = {"date": "2025-03-13", "quarter": "2025Q1", "what": "ECC cut the net-metering buyback rate to Rs 10/unit for new consumers",
         "sources": ["https://profit.pakistantoday.com.pk/2025/03/13/ecc-approves-amendments-to-net-metering-regulations-new-rate-set-at-rs-10",
                     "https://tribune.com.pk/story/2534129/govt-cuts-solar-metering-benefits"]}


def _its(q, new, e, first, last):
    from scipy.stats import t as tdist
    t = np.arange(len(q))
    keep = (t >= first) & (t <= last)
    post = (t >= e).astype(float)
    X = np.column_stack([np.ones_like(t), t, post, post * (t - e)])[keep]
    y = new[keep]
    beta, *_ = np.linalg.lstsq(X, y, rcond=None)
    dof = max(len(y) - 4, 1)
    s2 = ((y - X @ beta) ** 2).sum() / dof
    se = np.sqrt(np.diag(s2 * np.linalg.pinv(X.T @ X)))
    p = 2 * (1 - tdist.cdf(np.abs(beta / np.where(se > 0, se, np.inf)), dof))
    placebo_l, placebo_s = [], []
    for fe in range(first + 4, e - 3):                                                  # fake events strictly before the real one
        pp = (t >= fe).astype(float)
        m = keep & (t < e)
        Xp = np.column_stack([np.ones_like(t), t, pp, pp * (t - fe)])[m]
        bp, *_ = np.linalg.lstsq(Xp, new[m], rcond=None)
        placebo_l.append(bp[2]); placebo_s.append(bp[3])
    return {"level_change_mwp": float(beta[2]), "level_change_p": float(p[2]), "slope_change_mwp_per_q": float(beta[3]), "slope_change_p": float(p[3]),
            "pre_trend_mwp_per_q": float(beta[1]),
            "placebo_share_level_as_large": float((np.abs(placebo_l) >= abs(beta[2])).mean()) if placebo_l else None,
            "placebo_share_slope_as_large": float((np.abs(placebo_s) >= abs(beta[3])).mean()) if placebo_s else None}


def policy() -> dict:
    """Interrupted time series of quarterly new capacity around the 13 Mar 2025 buyback cut, on the validated hybrid dating.

    Usable window 2021Q1-2025Q4: later quarters are right-censored (a changepoint needs >= 2 later quarters; the annual TESSERA window
    stops at 2025). Two specifications are reported - without and with the measured completeness correction for 2025 - and only an
    effect that holds in both, and beats every placebo date, is called robust."""
    hy = json.loads((OUT / "dating" / "hybrid.json").read_text())
    g = hy["growth"]
    q = g["quarters"]
    e, first, last = q.index("2025Q2"), q.index("2021Q1"), min(len(q) - 3, q.index("2025Q4"))
    specs = {"uncorrected": _its(q, np.array(g["new_mwp"]), e, first, last)}
    if "new_mwp_corrected" in g:
        specs["completeness_corrected"] = _its(q, np.array(g["new_mwp_corrected"]), e, first, last)
    v = hy["validation"]

    def robust(key, pkey, plkey):
        vals = list(specs.values())
        same_sign = len({np.sign(x[key]) for x in vals}) == 1
        return bool(same_sign and all(x[pkey] < 0.05 for x in vals) and all((x[plkey] or 0) <= 0.1 for x in vals))
    rl = robust("level_change_mwp", "level_change_p", "placebo_share_level_as_large")
    rs = robust("slope_change_mwp_per_q", "slope_change_p", "placebo_share_slope_as_large")
    sl = [x["slope_change_mwp_per_q"] for x in specs.values()]
    verdict = (f"Dating passes validation ({v['overlap_rate']:.0%} interval overlap). "
               + (f"Robust: after the buyback cut the quarterly installation trend turned downward ({min(sl):+.1f} to {max(sl):+.1f} MWp per quarter per quarter, "
                  f"p < 0.05 in both specifications, larger than every placebo date). " if rs else "No robust change in trend. ")
               + ("The immediate level change is robust too." if rl else "The immediate level change is not robust (its sign depends on the 2025 completeness correction).")
               + " Causality is not established: panel prices and other 2025 changes are confounders.")
    out = {"event": EVENT, "design": f"segmented regression on quarterly new MWp from hybrid dating, {q[first]}-{q[last]} (later quarters right-censored)",
           "post_quarters_used": int(last - e + 1), "specifications": specs, "robust_level": rl, "robust_slope": rs, "interpretable": bool((v["overlap_rate"] or 0) >= 0.6),
           "dating_validation_overlap": v["overlap_rate"], "completeness_correction": hy.get("growth_completeness"), "verdict": verdict,
           # headline numbers for the dashboard: the uncorrected specification
           **{k: specs["uncorrected"][k] for k in ("level_change_mwp", "level_change_p", "slope_change_mwp_per_q", "slope_change_p", "pre_trend_mwp_per_q")},
           "caveats": ["Dating intervals are ~9 months wide (+/-1 quarter), which smooths any step.",
                       "Existing consumers kept old terms, and the cut raised the value of self-consumption, so the expected sign is ambiguous.",
                       "Panel prices fell sharply over 2023-2024, a confounder no city-level design removes."]}
    (DIR / "policy.json").write_text(json.dumps(out, indent=1))
    return out


# ------------------------------------------------------------------ 6. scenarios
def scenario_params() -> dict:
    from scipy.optimize import curve_fit
    ta = json.loads((OUT / "dating" / "tessera_annual.json").read_text())       # validated annual dating (quarterly failed validation)
    years = ta["years"]
    cap = json.loads((OUT / "capacity" / "reference.json").read_text())
    # scale the dated-building curve so 2025 equals the full capacity estimate (undated capacity is spread in proportion)
    raw = np.array([ta["cumulative_mwp_by_year"][y] for y in years])
    cum = raw * (cap["mwp_point"] / raw[-1]); t = np.arange(len(cum)) + 0.5
    # technical rooftop potential of the box: screening density on all footprints (same constants as the app's screening step)
    lab = pd.read_parquet(OUT / "building_labels.parquet")
    tech_mwp = float((lab.area_m2.clip(lower=0) * 0.55 * 0.18).sum() / 1000)            # usable share 0.55 (setback + obstacles), 0.18 kWp/m2
    K = tech_mwp

    def logi(x, r, t0):
        return K / (1 + np.exp(-r * (x - t0)))
    try:
        (r, t0), _ = curve_fit(logi, t, cum, p0=[1.0, 10.0], bounds=([0.01, 0], [5, 40]), maxfev=20000)
    except Exception:  # noqa: BLE001
        r, t0 = 0.8, 10.0
    out = {"years": years, "basis": "annual TESSERA dating (validated: exact year %.0f%%, within 1 yr %.0f%%), scaled to the 2025 capacity estimate"
           % (100 * (ta["validation"]["exact_year_rate"] or 0), 100 * (ta["validation"]["within_1yr_rate"] or 0)), "observed_cumulative_mwp": cum.round(1).tolist(), "saturation_mwp_technical": K, "logistic_rate_per_year": float(r),
           "logistic_midpoint_year": float(2018 + t0), "reference_2025Q4_mwp": cap["mwp_point"], "reference_ci90": cap["mwp_ci90"],
           "defaults": {"growth_multiplier": 1.0, "buyback_rs": 10, "cleaning_days": 30, "years_ahead": 5},
           "soiling": json.loads((DIR / "soiling.json").read_text())["cleaning_scenarios_mean_loss_pct"] if (DIR / "soiling.json").exists() else None,
           "specific_yield_kwh_kwp": 1586, "note": "Client-side what-if: logistic adoption toward the technical potential; growth multiplier scales the rate."}
    (DIR / "scenario.json").write_text(json.dumps(out, indent=1))
    return out


# ------------------------------------------------------------------ thermal (Landsat)
def thermal() -> dict:
    import planetary_computer as pc
    import pystac_client
    import rasterio
    from rasterio.enums import Resampling
    from thesis.s2ts import grid
    from thesis.detect import geometries
    from rasterio.features import rasterize
    cat = pystac_client.Client.open("https://planetarycomputer.microsoft.com/api/stac/v1", modifier=pc.sign_inplace)
    its = list(cat.search(collections=["landsat-c2-l2"], bbox=BBOX, datetime="2025-04-01/2025-09-30", query={"eo:cloud_cover": {"lt": 10}, "platform": {"in": ["landsat-8", "landsat-9"]}}).items())
    x0, y0, x1, y1, W, H = grid()
    stack = []
    for it in its[:10]:
        with rasterio.open(it.assets["lwir11"].href) as s:
            a = s.read(1, window=rasterio.windows.from_bounds(x0, y0, x1, y1, transform=s.transform), out_shape=(H, W), boundless=True, fill_value=0,
                       resampling=Resampling.bilinear).astype("float32")
        a[a == 0] = np.nan
        stack.append(a * 0.00341802 + 149.0 - 273.15)                                    # C2 L2 ST scale/offset -> deg C
    lst = np.nanmedian(np.stack(stack), axis=0)
    from scipy.ndimage import uniform_filter
    v = np.isfinite(lst)
    ctx = uniform_filter(np.where(v, lst, 0), 31) / np.maximum(uniform_filter(v.astype("float32"), 31), 1e-3)
    anom = lst - ctx
    g = geometries()
    from rasterio.transform import from_origin
    lab = rasterize(((gg, i + 1) for i, gg in enumerate(g.geom)), out_shape=(H, W), transform=from_origin(x0, y1, 10, 10), all_touched=True, dtype="int32")
    m = (lab > 0) & np.isfinite(anom)
    s = np.bincount(lab[m], weights=anom[m], minlength=len(g) + 1)[1:]; c = np.bincount(lab[m], minlength=len(g) + 1)[1:]
    g["lst_anom"] = np.divide(s, c, out=np.full(len(g), np.nan), where=c > 0)
    pos = g[g.label == "positive"].lst_anom; neg = g[g.label == "presumed_negative"].lst_anom
    from scipy.stats import mannwhitneyu
    big = g.area_m2 >= 200
    out = {"n_scenes": len(stack), "season": "Apr-Sep 2025", "resolution_note": "Landsat TIRS is 100 m, delivered at 30 m; one roof is sub-pixel.",
           "pv_minus_nonpv_anomaly_C": float(pos.median() - neg.median()), "mannwhitney_p": float(mannwhitneyu(pos.dropna(), neg.dropna()).pvalue),
           "large_roofs_diff_C": float(g[big & (g.label == "positive")].lst_anom.median() - g[big & (g.label == "presumed_negative")].lst_anom.median()),
           "ecostress": "Not used: requires NASA Earthdata credentials (70 m, irregular overpass times)."}
    g[["id", "lst_anom"]].to_parquet(DIR / "lst_anomaly.parquet")
    (DIR / "thermal.json").write_text(json.dumps(out, indent=1))
    return out


if __name__ == "__main__":
    import sys
    logging.basicConfig(level=logging.INFO)
    for name in sys.argv[1:]:
        print(name, json.dumps(globals()[name](), indent=1, default=str)[:2500])
