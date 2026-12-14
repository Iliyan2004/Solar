"""Live weather and a PV forecast from Open-Meteo (free for non-commercial use, CC BY 4.0).

Forecast radiation (GHI, DNI, DHI) goes through the same pvlib chain as the climatology (Perez transposition, IAM, SAPM cell temperature,
PVWatts, inverter), so the predicted PV output is a model of the forecast, not a measurement. Only coordinates rounded to 0.05 degrees
are sent; nothing else about the user or project leaves the machine.
"""

from __future__ import annotations

import time

import httpx
import numpy as np
import pandas as pd
from pvlib import solarposition

from backend.app.core.config import get_settings
from solar_energy.irradiation.providers import ResourceData
from solar_energy.pvlib_models.simulate import SystemSpec, simulate

URL = "https://api.open-meteo.com/v1/forecast"
HOURLY = ["temperature_2m", "relative_humidity_2m", "cloud_cover", "cloud_cover_low", "cloud_cover_mid", "cloud_cover_high", "wind_speed_10m",
          "precipitation", "uv_index", "uv_index_clear_sky", "shortwave_radiation", "direct_normal_irradiance", "diffuse_radiation", "visibility"]
LOCAL_TZ = "Etc/GMT-5"
_CACHE: dict[tuple, tuple[float, dict]] = {}
TTL_S = 20 * 60


def q(v: float) -> float:
    return round(round(v / 0.05) * 0.05, 2)


def forecast(lat: float, lon: float, tilt: float = 25.0, azimuth: float = 180.0, days: int = 7) -> dict:
    lat, lon = q(lat), q(lon)
    key = (lat, lon, tilt, azimuth, days)
    hit = _CACHE.get(key)
    if hit and time.time() - hit[0] < TTL_S:
        return hit[1]
    params = {"latitude": lat, "longitude": lon, "hourly": ",".join(HOURLY), "timezone": "UTC", "forecast_days": days, "past_days": 1, "wind_speed_unit": "ms"}
    s = get_settings()
    r = httpx.get(URL, params=params, timeout=30.0, headers={"User-Agent": s.user_agent})
    r.raise_for_status()
    j = r.json()
    hh = pd.DataFrame(j["hourly"])
    t_end = pd.to_datetime(hh.pop("time"), utc=True)
    hh.index = pd.DatetimeIndex(t_end)
    # Open-Meteo radiation is the mean of the PRECEDING hour: centre it on mid-interval for sun geometry.
    mid = hh.index - pd.Timedelta(minutes=30)
    pos = solarposition.get_solarposition(mid, lat, lon, altitude=float(j.get("elevation", 0) or 0))
    res_h = pd.DataFrame({"ghi": hh["shortwave_radiation"].to_numpy(), "dni": hh["direct_normal_irradiance"].to_numpy(), "dhi": hh["diffuse_radiation"].to_numpy(),
                          "temp_air": hh["temperature_2m"].to_numpy(), "wind_speed": hh["wind_speed_10m"].to_numpy(),
                          "zenith": pos["apparent_zenith"].to_numpy(), "azimuth_sun": pos["azimuth"].to_numpy()}, index=mid).astype(float).fillna(0.0)
    rd = ResourceData(latitude=lat, longitude=lon, elevation_m=float(j.get("elevation", 0) or 0), hourly=res_h, provider="Open-Meteo", dataset="Open-Meteo forecast",
                      period_start=int(mid[0].year), period_end=int(mid[-1].year), source_url=URL, license="CC BY 4.0 (non-commercial API)", retrieved_at=pd.Timestamp.utcnow().isoformat())
    sim = simulate(rd, SystemSpec(tilt_deg=tilt, azimuth_deg=azimuth))
    loc = hh.index.tz_convert(LOCAL_TZ)
    now = pd.Timestamp.utcnow()
    def col(name, nd=1):
        return [None if pd.isna(x) else round(float(x), nd) for x in hh[name]]
    ac = sim.hourly["p_ac_kw"].to_numpy()
    out = {
        "status": "forecast", "source": "Open-Meteo (open-meteo.com), CC BY 4.0, non-commercial use", "retrieved_at": now.isoformat(), "lat": lat, "lon": lon,
        "elevation_m": rd.elevation_m, "model_note": "Weather is the Open-Meteo forecast (blend of national weather models). PV output is a pvlib model of that forecast, per kWp DC; it is not measured generation.",
        "system": {"tilt_deg": tilt, "azimuth_deg": azimuth, "capacity_kwp_dc": 1.0},
        "time_utc": [t.strftime("%Y-%m-%dT%H:%M:%SZ") for t in hh.index], "time_local": [t.strftime("%Y-%m-%d %H:%M") for t in loc],
        "now_index": int(np.searchsorted(hh.index.values, now.to_datetime64().astype("datetime64[ns]"))),
        "hourly": {**{n: col(n, 1) for n in ("temperature_2m", "relative_humidity_2m", "cloud_cover", "cloud_cover_low", "cloud_cover_mid", "cloud_cover_high",
                                             "wind_speed_10m", "precipitation", "uv_index", "uv_index_clear_sky", "shortwave_radiation", "direct_normal_irradiance",
                                             "diffuse_radiation")},
                   "visibility_m": col("visibility", 0), "pv_ac_kw_per_kwp": [round(float(x), 4) for x in ac],
                   "sun_elevation_deg": [round(90 - float(z), 2) for z in pos["apparent_zenith"].to_numpy()], "sun_azimuth_deg": [round(float(a), 2) for a in pos["azimuth"].to_numpy()]},
    }
    dd = pd.DataFrame({"d": [t.strftime("%Y-%m-%d") for t in loc], "ac": ac, "ghi": hh["shortwave_radiation"].to_numpy(), "cc": hh["cloud_cover"].to_numpy(),
                       "uv": hh["uv_index"].to_numpy(), "tmax": hh["temperature_2m"].to_numpy(), "rain": hh["precipitation"].to_numpy()})
    g = dd.groupby("d")
    out["daily"] = [{"date": d, "pv_kwh_per_kwp": round(float(x["ac"].sum()), 3), "ghi_kwh_m2": round(float(x["ghi"].sum() / 1000), 2),
                     "cloud_cover_mean_pct": round(float(x["cc"].mean()), 0), "uv_index_max": round(float(x["uv"].max()), 1),
                     "temp_max_c": round(float(x["tmax"].max()), 1), "precip_mm": round(float(x["rain"].sum()), 1)} for d, x in g]
    _CACHE[key] = (time.time(), out)
    return out
