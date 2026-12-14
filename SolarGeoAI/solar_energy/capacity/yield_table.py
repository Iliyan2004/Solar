"""Specific-yield lookup over tilt and azimuth (bilinear), built from pvlib simulations."""

from __future__ import annotations

import numpy as np
import pandas as pd
from scipy.interpolate import RegularGridInterpolator


class YieldInterpolator:
    """Annual AC specific yield (kWh/kWp) as a smooth function of tilt (deg) and azimuth (deg, 180 = south)."""

    def __init__(self, table: pd.DataFrame):
        self.tilts = np.sort(table["tilt_deg"].unique()).astype(float)
        self.azimuths = np.sort(table["azimuth_deg"].unique()).astype(float)
        grid = table.pivot(index="tilt_deg", columns="azimuth_deg", values="specific_yield_kwh_kwp").loc[self.tilts, self.azimuths]
        self._f = RegularGridInterpolator((self.tilts, self.azimuths), grid.to_numpy(), method="linear", bounds_error=True)
        self.table = table

    def __call__(self, tilt_deg: float, azimuth_deg: float) -> float:
        t = float(np.clip(tilt_deg, self.tilts[0], self.tilts[-1]))
        a = float(np.clip(azimuth_deg, self.azimuths[0], self.azimuths[-1]))
        return float(self._f([[t, a]])[0])

    def best(self) -> dict:
        r = self.table.loc[self.table["specific_yield_kwh_kwp"].idxmax()]
        return {"tilt_deg": float(r["tilt_deg"]), "azimuth_deg": float(r["azimuth_deg"]),
                "specific_yield_kwh_kwp": float(r["specific_yield_kwh_kwp"])}
