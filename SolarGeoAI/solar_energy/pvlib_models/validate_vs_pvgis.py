"""Independent check: our pvlib simulation vs PVGIS's own PV power for the same point, tilt and azimuth.

PVGIS (`pvcalculation=True`) reports hourly PV power for a 1 kWp crystalline-silicon system with a
stated total system loss (default 14 %, which in PVGIS includes cables, inverter and dirt). To compare
like with like, our chain is run with the same total loss and without a separate inverter stage, and the
two annual and monthly energies and the hourly correlation are reported. A difference is a result,
not something to be tuned away.
"""

from __future__ import annotations

import json
from pathlib import Path

import numpy as np
import pandas as pd
import pvlib

from solar_energy.irradiation.providers import PVGISProvider
from solar_energy.pvlib_models.simulate import LossBudget, SystemSpec, simulate


def compare(lat: float, lon: float, tilt: float, azimuth: float, cache_dir: Path, start=2005, end=2023, loss_pct=14.0) -> dict:
    res = PVGISProvider(cache_dir).fetch(lat, lon, start, end)
    pv, meta = pvlib.iotools.get_pvgis_hourly(lat, lon, start=start, end=end, raddatabase="PVGIS-ERA5", components=False,
                                              surface_tilt=tilt, surface_azimuth=azimuth, usehorizon=True,
                                              pvcalculation=True, peakpower=1.0, pvtechchoice="crystSi", mountingplace="free",
                                              loss=loss_pct, optimalangles=False, map_variables=True, timeout=180)
    p_pvgis_kw = pv["P"] / 1000.0
    spec = SystemSpec(tilt_deg=tilt, azimuth_deg=azimuth, apply_inverter=False,
                      losses=LossBudget(soiling=0, shading=loss_pct, snow=0, mismatch=0, wiring=0, connections=0, lid=0,
                                        nameplate_rating=0, age=0, availability=0), mounting="open_rack")
    ours = simulate(res, spec)
    common = ours.hourly.index.intersection(p_pvgis_kw.index)
    a, b = ours.hourly.loc[common, "p_dc_kw"], p_pvgis_kw.loc[common]
    n_years = len(set(common.year))
    e_ours, e_pvgis = float(a.sum() / n_years), float(b.sum() / n_years)
    m_ours = a.groupby(common.month).sum() / n_years
    m_pvgis = b.groupby(common.month).sum() / n_years
    out = {
        "location": {"lat": lat, "lon": lon}, "tilt_deg": tilt, "azimuth_deg": azimuth, "period": f"{start}-{end}",
        "pvgis_annual_kwh_per_kwp": e_pvgis, "ours_annual_kwh_per_kwp_dc_after_losses": e_ours,
        "annual_difference_percent": 100.0 * (e_ours - e_pvgis) / e_pvgis,
        "hourly_correlation": float(np.corrcoef(a, b)[0, 1]),
        "hourly_rmse_kw": float(np.sqrt(np.mean((a - b) ** 2))),
        "monthly_difference_percent": {int(m): float(100 * (m_ours[m] - m_pvgis[m]) / m_pvgis[m]) for m in range(1, 13)},
        "n_hours": int(len(common)),
        "note": "PVGIS loss includes the inverter; ours is DC after the same total loss with no inverter stage.",
    }
    return out


if __name__ == "__main__":
    import sys
    cache = Path("C:/sgai/data/resources")
    results = [compare(33.68, 72.985, t, az, cache) for t, az in [(25, 180), (0, 180), (15, 90), (30, 270)]]
    Path("C:/sgai/data/resources/validation_vs_pvgis.json").write_text(json.dumps(results, indent=1), encoding="utf-8")
    for r in results:
        print(f"tilt {r['tilt_deg']:>2} az {r['azimuth_deg']:>3}: PVGIS {r['pvgis_annual_kwh_per_kwp']:.0f}  ours {r['ours_annual_kwh_per_kwp_dc_after_losses']:.0f} kWh/kWp  "
              f"diff {r['annual_difference_percent']:+.2f}%  hourly r={r['hourly_correlation']:.4f}  worst month {max(r['monthly_difference_percent'].values(), key=abs):+.1f}%")
    sys.exit(0)
