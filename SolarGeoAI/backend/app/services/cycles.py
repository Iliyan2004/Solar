"""Daily and seasonal solar cycles at an area, from the stored hourly PVGIS-ERA5 series (observed-reanalysis years, not a forecast).

Everything here is derived from the stored series and pvlib: hour x month irradiance and PV output, typical clear / median / overcast
days, and cloud statistics from the clear-sky index kt = GHI / GHI_clear-sky (Ineichen-Perez with climatological Linke turbidity).
Local time is Pakistan Standard Time, UTC+5 (no daylight saving).
"""

from __future__ import annotations

from functools import lru_cache

import numpy as np
import pandas as pd
from pvlib import clearsky, location

from backend.app.services.solar import load_resource
from solar_energy.pvlib_models.simulate import SystemSpec, simulate

LOCAL_TZ = "Etc/GMT-5"            # POSIX sign inverted: this is UTC+5
KT_CLEAR, KT_OVERCAST = 0.70, 0.40  # clear-sky-index class limits (stated thresholds, not a standard)


@lru_cache(maxsize=16)
def _prepare(aoi_id: int, resource_id: int, tilt: float, azimuth: float) -> dict:
    row, res = load_resource(aoi_id)
    h = res.hourly.copy()
    sim = simulate(res, SystemSpec(tilt_deg=tilt, azimuth_deg=azimuth))
    loc = location.Location(res.latitude, res.longitude, tz="UTC", altitude=res.elevation_m)
    cs = loc.get_clearsky(h.index, model="ineichen")        # Linke turbidity from pvlib's climatology
    h["ghi_cs"] = cs["ghi"].to_numpy()
    h["p_ac"] = sim.hourly["p_ac_kw"].to_numpy()
    li = h.index.tz_convert(LOCAL_TZ)
    h["month"], h["hour"], h["date"] = li.month, li.hour, li.date
    h["elev"] = 90.0 - h["zenith"]
    day = (h["elev"] > 10) & (h["ghi_cs"] > 50)
    h["kt"] = np.where(day, (h["ghi"] / h["ghi_cs"]).clip(0, 1.2), np.nan)
    return {"h": h, "lat": res.latitude, "lon": res.longitude, "dataset": res.dataset, "sim": sim, "period": (res.period_start, res.period_end)}


def cycles(aoi_id: int, resource_id: int, tilt: float = 25.0, azimuth: float = 180.0) -> dict:
    p = _prepare(aoi_id, resource_id, float(tilt), float(azimuth))
    h: pd.DataFrame = p["h"]
    ghi_hm = h.groupby(["month", "hour"])["ghi"].mean().unstack().reindex(index=range(1, 13), columns=range(24)).fillna(0.0)
    ac_hm = h.groupby(["month", "hour"])["p_ac"].mean().unstack().reindex(index=range(1, 13), columns=range(24)).fillna(0.0)
    temp_m = h.groupby("month")["temp_air"].mean()

    # daily clearness: whole-day GHI relative to the clear-sky day. Representative days are real days of the series.
    d = h.groupby("date").agg(ghi=("ghi", "sum"), cs=("ghi_cs", "sum"), ac=("p_ac", "sum"), month=("month", "first"))
    d["kt_day"] = d["ghi"] / d["cs"].where(d["cs"] > 0)
    reps = {}
    for m in (1, 4, 7, 10):
        dm = d[d["month"] == m].dropna(subset=["kt_day"]).sort_values("kt_day")
        if len(dm) < 20:
            continue
        picks = {"overcast_p10": dm.iloc[int(0.10 * (len(dm) - 1))], "median": dm.iloc[int(0.50 * (len(dm) - 1))], "clear_p90": dm.iloc[int(0.90 * (len(dm) - 1))]}
        reps[str(m)] = {}
        for k, r in picks.items():
            dd = h[h["date"] == r.name]
            reps[str(m)][k] = {"date": str(r.name), "kt_day": round(float(r["kt_day"]), 3), "ghi_w_m2": [round(float(x), 1) for x in dd.groupby("hour")["ghi"].mean().reindex(range(24)).fillna(0)],
                               "ac_kw_per_kwp": [round(float(x), 4) for x in dd.groupby("hour")["p_ac"].mean().reindex(range(24)).fillna(0)],
                               "kwh_per_kwp": round(float(r["ac"]), 3)}

    # cloud classes from the clear-sky index, over daylight hours (sun above 10 degrees)
    dl = h.dropna(subset=["kt"]).copy()
    dl["cls"] = np.where(dl["kt"] >= KT_CLEAR, "clear", np.where(dl["kt"] >= KT_OVERCAST, "partly_cloudy", "overcast"))
    share = dl.groupby(["month", "cls"]).size().unstack(fill_value=0)
    share = share.div(share.sum(axis=1), axis=0).reindex(range(1, 13)).fillna(0.0)
    yield_by_cls = dl.groupby("cls")["p_ac"].sum() / dl["p_ac"].sum()
    ann_cls = dl["cls"].value_counts(normalize=True)
    return {
        "scope": "observed_reanalysis_years", "dataset": p["dataset"], "period": list(p["period"]), "lat": p["lat"], "lon": p["lon"],
        "local_time": "UTC+5 (Pakistan Standard Time), hour = start of the local hour",
        "system": {"tilt_deg": tilt, "azimuth_deg": azimuth, "capacity_kwp_dc": 1.0, "output": "AC kW per kWp DC, mean over all years"},
        "heatmap": {"months": list(range(1, 13)), "hours": list(range(24)),
                    "ghi_w_m2": [[round(float(x), 1) for x in r] for r in ghi_hm.to_numpy()],
                    "ac_kw_per_kwp": [[round(float(x), 4) for x in r] for r in ac_hm.to_numpy()]},
        "monthly": {"temp_air_c": [round(float(temp_m.get(m, np.nan)), 1) for m in range(1, 13)],
                    "ghi_kwh_m2": [round(float(h[h.month == m]["ghi"].sum() / 1000 / (p["period"][1] - p["period"][0] + 1)), 1) for m in range(1, 13)],
                    "ac_kwh_per_kwp": [round(float(h[h.month == m]["p_ac"].sum() / (p["period"][1] - p["period"][0] + 1)), 1) for m in range(1, 13)]},
        "typical_days": reps,
        "cloud": {"definition": f"clear-sky index kt = GHI / clear-sky GHI over daylight hours (sun > 10 deg); clear kt >= {KT_CLEAR}, partly cloudy {KT_OVERCAST}-{KT_CLEAR}, overcast < {KT_OVERCAST}",
                  "clear_sky_model": "pvlib Ineichen-Perez, Linke turbidity climatology",
                  "annual_share_of_daylight_hours": {k: round(float(v), 4) for k, v in ann_cls.items()},
                  "annual_share_of_pv_energy": {k: round(float(v), 4) for k, v in yield_by_cls.items()},
                  "monthly_share": {c: [round(float(share[c].get(m, 0.0)), 4) if c in share else 0.0 for m in range(1, 13)] for c in ("clear", "partly_cloudy", "overcast")},
                  "mean_kt": round(float(dl["kt"].mean()), 3)},
        "label": "observed-reanalysis climatology (ERA5 via PVGIS), modelled PV output; not today's weather and not a forecast",
    }
