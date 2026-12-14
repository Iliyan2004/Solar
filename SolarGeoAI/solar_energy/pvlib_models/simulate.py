"""Detailed PV simulation with pvlib (MODE B) and rapid specific-yield estimation (MODE A).

Chain per hour: solar position -> plane-of-array irradiance (Perez transposition) -> angle-of-
incidence loss -> cell temperature (SAPM) -> DC power (PVWatts, temperature coefficient) ->
explicit system losses -> inverter (PVWatts AC, with clipping).

Loss accounting (no double counting): irradiance-side optical losses (AOI) and temperature are
modelled physically; the remaining DC-side losses are a stated budget (`LossBudget`, PVWatts
categories). No separate "performance ratio" factor is ever applied on top. DC and AC outputs
are both returned and labelled; the primary reported energy is AC (after the inverter).
"""

from __future__ import annotations

from dataclasses import asdict, dataclass, field

import numpy as np
import pandas as pd
from pvlib import atmosphere, iam, inverter, irradiance, pvsystem, temperature

from solar_energy.irradiation.providers import ResourceData

SAPM_MOUNTS = {
    "open_rack": temperature.TEMPERATURE_MODEL_PARAMETERS["sapm"]["open_rack_glass_polymer"],
    "roof_mount": temperature.TEMPERATURE_MODEL_PARAMETERS["sapm"]["close_mount_glass_glass"],
}


@dataclass(frozen=True)
class LossBudget:
    """DC-side losses in percent (PVWatts categories; defaults are the PVWatts defaults, an assumption
    that is carried into every result). Total = 1 - prod(1 - l_i)."""

    soiling: float = 2.0
    shading: float = 3.0
    snow: float = 0.0
    mismatch: float = 2.0
    wiring: float = 2.0
    connections: float = 0.5
    lid: float = 1.5
    nameplate_rating: float = 1.0  # PVWatts default
    age: float = 0.0
    availability: float = 3.0

    def total_percent(self) -> float:
        keep = 1.0
        for v in asdict(self).values():
            keep *= 1.0 - v / 100.0
        return (1.0 - keep) * 100.0


@dataclass(frozen=True)
class SystemSpec:
    capacity_kwp_dc: float = 1.0
    tilt_deg: float = 25.0
    azimuth_deg: float = 180.0
    mounting: str = "open_rack"          # open_rack | roof_mount (cell temperature model)
    gamma_pdc: float = -0.0035           # 1/degC, assumed for mono-Si PERC; datasheet value should replace it
    dc_ac_ratio: float = 1.15
    eta_inv_nom: float = 0.96
    albedo: float = 0.20
    losses: LossBudget = field(default_factory=LossBudget)
    apply_inverter: bool = True          # False: report DC after losses only (used for PVGIS comparison)
    use_iam: bool = True


@dataclass
class SimResult:
    spec: SystemSpec
    hourly: pd.DataFrame            # poa_global, poa_effective, temp_cell, p_dc_kw, p_ac_kw
    annual_kwh_ac: pd.Series        # per calendar year
    annual_kwh_dc: pd.Series
    monthly_kwh_ac: pd.Series       # mean over the years, index 1..12
    specific_yield_kwh_kwp: float   # mean annual AC kWh per kWp DC
    capacity_factor: float          # AC energy / (kWp DC x hours)
    performance_ratio: float        # IEC 61724: E_ac / (P_dc x H_poa / G_stc)
    poa_annual_kwh_m2: float
    assumptions: dict


def simulate(res: ResourceData, spec: SystemSpec) -> SimResult:
    h = res.hourly
    ghi, dni, dhi = h["ghi"], h["dni"], h["dhi"]
    zen, azs = h["zenith"], h["azimuth_sun"]
    extra = irradiance.get_extra_radiation(h.index)
    am = atmosphere.get_relative_airmass(zen).fillna(40.0)
    poa = irradiance.get_total_irradiance(spec.tilt_deg, spec.azimuth_deg, zen, azs, dni, ghi, dhi, dni_extra=extra,
                                          airmass=am, albedo=spec.albedo, model="perez")
    poa = poa.fillna(0.0).clip(lower=0.0)
    if spec.use_iam:
        aoi = irradiance.aoi(spec.tilt_deg, spec.azimuth_deg, zen, azs)
        beam_iam = iam.physical(aoi).fillna(0.0)
        sky_iam = float(iam.marion_diffuse("physical", spec.tilt_deg)["sky"])
        gnd_iam = float(iam.marion_diffuse("physical", spec.tilt_deg)["ground"])
        poa_eff = poa["poa_direct"] * beam_iam + poa["poa_sky_diffuse"] * sky_iam + poa["poa_ground_diffuse"] * gnd_iam
    else:
        poa_eff = poa["poa_global"]
    t_cell = temperature.sapm_cell(poa["poa_global"], h["temp_air"], h["wind_speed"], **SAPM_MOUNTS[spec.mounting])
    pdc0_kw = spec.capacity_kwp_dc
    p_dc = pvsystem.pvwatts_dc(poa_eff, t_cell, pdc0_kw, spec.gamma_pdc, temp_ref=25.0)  # kW at STC 1000 W/m2
    p_dc = p_dc * (1.0 - spec.losses.total_percent() / 100.0)
    if spec.apply_inverter:
        # AC nameplate = DC STC capacity / ratio; PVWatts takes the DC input rating, AC rating / eta_nom.
        inv_dc_rating_kw = pdc0_kw / spec.dc_ac_ratio / spec.eta_inv_nom
        p_ac = inverter.pvwatts(p_dc, inv_dc_rating_kw, eta_inv_nom=spec.eta_inv_nom)
    else:
        p_ac = p_dc.copy()
    out = pd.DataFrame({"poa_global": poa["poa_global"], "poa_effective": poa_eff, "temp_cell": t_cell,
                        "p_dc_kw": p_dc, "p_ac_kw": p_ac}).fillna(0.0)
    yrs = out.index.year
    n_years = len(set(yrs))
    annual_ac = out["p_ac_kw"].groupby(yrs).sum()   # hourly kW x 1 h = kWh
    annual_dc = out["p_dc_kw"].groupby(yrs).sum()
    monthly = out["p_ac_kw"].groupby([yrs, out.index.month]).sum().groupby(level=1).mean()
    poa_ann = float(out["poa_global"].sum() / 1000.0 / n_years)
    e_ac = float(annual_ac.mean())
    return SimResult(
        spec=spec, hourly=out, annual_kwh_ac=annual_ac, annual_kwh_dc=annual_dc, monthly_kwh_ac=monthly,
        specific_yield_kwh_kwp=e_ac / pdc0_kw, capacity_factor=e_ac / (pdc0_kw * 8766.0),
        performance_ratio=e_ac / (pdc0_kw * poa_ann) if poa_ann > 0 else float("nan"), poa_annual_kwh_m2=poa_ann,
        assumptions={
            "resource": res.dataset, "period": f"{res.period_start}-{res.period_end}", "transposition": "perez",
            "iam": "pvlib physical (n=1.526, K=4, L=2 mm); diffuse via Marion" if spec.use_iam else "none",
            "cell_temperature": f"SAPM {spec.mounting}", "dc_model": f"PVWatts, gamma_pdc={spec.gamma_pdc}/degC",
            "dc_losses_percent": round(spec.losses.total_percent(), 2), "loss_budget": asdict(spec.losses),
            "inverter": f"PVWatts, eta_nom={spec.eta_inv_nom}, DC/AC={spec.dc_ac_ratio}" if spec.apply_inverter else "not applied (DC after losses)",
            "albedo": spec.albedo, "output": "AC (after inverter)" if spec.apply_inverter else "DC after losses",
        },
    )


def specific_yield_table(res: ResourceData, tilts=(0, 10, 15, 20, 25, 30, 35, 40), azimuths=(90, 135, 180, 225, 270),
                         **spec_kwargs) -> pd.DataFrame:
    """Annual AC specific yield (kWh/kWp) for a grid of orientations (used for rapid estimates and by the optimizer)."""
    rows = []
    for tilt in tilts:
        for az in azimuths:
            r = simulate(res, SystemSpec(tilt_deg=float(tilt), azimuth_deg=float(az), **spec_kwargs))
            rows.append({"tilt_deg": tilt, "azimuth_deg": az, "specific_yield_kwh_kwp": r.specific_yield_kwh_kwp,
                         "poa_kwh_m2": r.poa_annual_kwh_m2})
    return pd.DataFrame(rows)


def rapid_annual_kwh(capacity_kwp_dc: float, specific_yield_kwh_kwp: float) -> float:
    """MODE A: E_annual = P_DC x Y_specific (Y_specific must come from a simulation or PVGIS, AC basis)."""
    if capacity_kwp_dc < 0 or specific_yield_kwh_kwp < 0:
        raise ValueError("capacity and specific yield must be non-negative")
    return capacity_kwp_dc * specific_yield_kwh_kwp
