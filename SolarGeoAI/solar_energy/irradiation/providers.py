"""Solar resource providers behind one interface, so the energy model never depends on a provider.

PVGISProvider: hourly ERA5-based series (2005-2023) with irradiance components, temperature and
wind, through pvlib's PVGIS client. NASAPowerProvider: monthly climatology used only as an
independent cross-check of annual GHI.
"""

from __future__ import annotations

import json
import logging
from dataclasses import asdict, dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Protocol

import httpx
import numpy as np
import pandas as pd
import pvlib
from pvlib import irradiance as pvirr
from pvlib import solarposition

log = logging.getLogger(__name__)


@dataclass
class ResourceData:
    """Hourly resource at one point. Units: W/m2 for irradiance, degC, m/s. Index: UTC, mid-hour."""

    latitude: float
    longitude: float
    elevation_m: float
    hourly: pd.DataFrame  # columns: ghi, dni, dhi, temp_air, wind_speed
    provider: str
    dataset: str
    period_start: int
    period_end: int
    source_url: str
    license: str
    retrieved_at: str
    notes: list[str] = field(default_factory=list)

    @property
    def meta(self) -> dict:
        d = asdict(self)
        d.pop("hourly")
        return d

    def annual_ghi_kwh_m2(self) -> float:
        n_years = self.hourly.index.year.nunique()
        return float(self.hourly["ghi"].sum() / 1000.0 / n_years)


class ResourceProvider(Protocol):
    def fetch(self, latitude: float, longitude: float, start_year: int, end_year: int) -> ResourceData: ...


def derive_dni(ghi: pd.Series, dhi: pd.Series, zenith: pd.Series) -> pd.Series:
    """DNI = (GHI - DHI) / cos(zenith), set to 0 at low sun (zenith > 87 deg), clipped to extraterrestrial."""
    cosz = np.cos(np.radians(zenith))
    dni = (ghi - dhi) / cosz.where(cosz > np.cos(np.radians(87.0)))
    dni = dni.replace([np.inf, -np.inf], np.nan).fillna(0.0).clip(lower=0.0)
    extra = pvirr.get_extra_radiation(ghi.index)
    return dni.clip(upper=extra)


class PVGISProvider:
    """PVGIS 5.x hourly series. Timestamps are mid-hour UTC; the radiation database is ERA5."""

    LICENSE = "European Commission JRC PVGIS; reuse with attribution (check terms before redistributing the series)"

    def __init__(self, cache_dir: Path, database: str = "PVGIS-ERA5", use_horizon: bool = True):
        self.cache_dir = Path(cache_dir)
        self.database = database
        self.use_horizon = use_horizon

    def _paths(self, lat: float, lon: float, y0: int, y1: int) -> tuple[Path, Path]:
        stem = f"pvgis_{self.database}_{lat:.4f}_{lon:.4f}_{y0}_{y1}"
        return self.cache_dir / f"{stem}.parquet", self.cache_dir / f"{stem}.json"

    def fetch(self, latitude: float, longitude: float, start_year: int = 2005, end_year: int = 2023) -> ResourceData:
        pq, js = self._paths(latitude, longitude, start_year, end_year)
        if pq.exists() and js.exists():
            meta = json.loads(js.read_text(encoding="utf-8"))
            return ResourceData(hourly=pd.read_parquet(pq), **meta)
        self.cache_dir.mkdir(parents=True, exist_ok=True)
        log.info("PVGIS fetch lat=%.4f lon=%.4f %d-%d", latitude, longitude, start_year, end_year)
        # Horizontal plane: beam on horizontal (BHI) + sky diffuse (DHI) -> GHI.
        data, meta = pvlib.iotools.get_pvgis_hourly(
            latitude, longitude, start=start_year, end=end_year, raddatabase=self.database, components=True,
            surface_tilt=0, surface_azimuth=180, usehorizon=self.use_horizon, pvcalculation=False,
            map_variables=True, timeout=180,
        )
        bhi, dhi = data["poa_direct"], data["poa_sky_diffuse"]
        ghi = bhi + dhi
        elev = float(meta["inputs"]["location"]["elevation"])
        zen = 90.0 - data["solar_elevation"]
        out = pd.DataFrame({"ghi": ghi, "dhi": dhi, "dni": derive_dni(ghi, dhi, zen), "temp_air": data["temp_air"],
                            "wind_speed": data["wind_speed"], "zenith": zen, "azimuth_sun": np.nan})
        sp = solarposition.get_solarposition(out.index, latitude, longitude, altitude=elev)
        out["azimuth_sun"] = sp["azimuth"].values
        out = out.drop(columns="zenith").assign(zenith=sp["apparent_zenith"].values)
        inputs = meta["inputs"]
        rd = ResourceData(
            latitude=latitude, longitude=longitude, elevation_m=elev, hourly=out, provider="pvgis",
            dataset=f"{inputs['meteo_data']['radiation_db']} (meteo {inputs['meteo_data']['meteo_db']}, "
                    f"horizon {inputs['meteo_data']['horizon_data']})",
            period_start=int(inputs["meteo_data"]["year_min"]), period_end=int(inputs["meteo_data"]["year_max"]),
            source_url=f"{pvlib.iotools.pvgis.URL}v5_3/seriescalc (via pvlib {pvlib.__version__})",
            license=self.LICENSE, retrieved_at=datetime.now(timezone.utc).isoformat(),
            notes=["DNI derived as (GHI-DHI)/cos(zenith) with zenith from pvlib; 0 where zenith > 87 deg",
                   "Ground-diffuse on the horizontal plane is zero by construction"],
        )
        out.to_parquet(pq)
        js.write_text(json.dumps(rd.meta), encoding="utf-8")
        return rd


class NASAPowerProvider:
    """Monthly climatology of all-sky GHI, used only to cross-check the PVGIS annual GHI."""

    URL = "https://power.larc.nasa.gov/api/temporal/climatology/point"

    def __init__(self, user_agent: str = "SolarGeoAI/0.1"):
        self.user_agent = user_agent

    def annual_ghi_kwh_m2(self, latitude: float, longitude: float) -> dict:
        r = httpx.get(self.URL, params={"parameters": "ALLSKY_SFC_SW_DWN", "community": "RE", "longitude": longitude,
                                        "latitude": latitude, "format": "JSON"},
                      headers={"User-Agent": self.user_agent}, timeout=60)
        r.raise_for_status()
        j = r.json()
        vals = j["properties"]["parameter"]["ALLSKY_SFC_SW_DWN"]
        # Units: kWh/m2/day per month plus "ANN" (annual mean daily value)
        return {"annual_kwh_m2": float(vals["ANN"]) * 365.25, "monthly_kwh_m2_day": {k: v for k, v in vals.items() if k != "ANN"},
                "source_url": r.url.__str__(), "units": "kWh/m2/day (monthly), annual converted x365.25"}
