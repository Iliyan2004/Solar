"""Monte Carlo uncertainty for screening-level rooftop potential, on GPU when available.

Structure (all distributions are explicit ASSUMPTIONS unless marked observed):

* Area-wide (shared by every building in a draw), because what is unknown is mostly systematic:
  - mean obstacle fraction        ~ Triangular(f - 0.15, f, f + 0.15), clipped to [0, 0.7]
  - layout efficiency             ~ Triangular(0.70, 0.85, 0.95) mode at the chosen value
  - specific yield                = one of the 19 OBSERVED ERA5 annual yields (2005-2023)
  - model-structure factor        ~ Uniform(0.95, 1.02), from the pvlib-vs-PVGIS comparison
* Per building: obstacle fraction = shared mean + Normal(0, 0.08), clipped to [0, 0.7]
  (roofs differ around the area mean).

Treating these as independent per building would make the aggregate interval collapse to a
fraction of a percent, which is false precision. The central value reported to users is the
Monte Carlo median, so it always lies inside its own interval.

Device order follows the project rule: CUDA, else CPU.
"""

from __future__ import annotations

from dataclasses import dataclass

import numpy as np


@dataclass(frozen=True)
class MCConfig:
    n_draws: int = 2000
    seed: int = 20261111
    obstacle_half_width: float = 0.15
    obstacle_building_sd: float = 0.08
    layout_eff: tuple[float, float, float] = (0.70, 0.85, 0.95)
    model_factor: tuple[float, float] = (0.95, 1.02)
    chunk: int = 8000


def run(area_after_setback_m2: np.ndarray, obstacle_fraction: float, density_kwp_per_m2: float, yearly_yields_kwh_kwp: np.ndarray,
        cfg: MCConfig = MCConfig(), eligible: np.ndarray | None = None, layout_efficiency: float | None = None) -> dict:
    """Per-building and aggregate q05/q50/q95 of capacity (kWp DC) and energy (kWh/yr AC)."""
    import torch

    device = "cuda" if torch.cuda.is_available() else "cpu"
    g = torch.Generator(device=device)
    g.manual_seed(cfg.seed)
    n, D = len(area_after_setback_m2), cfg.n_draws
    A = torch.as_tensor(area_after_setback_m2, dtype=torch.float32, device=device)
    elig = torch.ones(n, dtype=torch.float32, device=device) if eligible is None else torch.as_tensor(eligible, dtype=torch.float32, device=device)
    y_obs = torch.as_tensor(yearly_yields_kwh_kwp, dtype=torch.float32, device=device)

    def tri(shape, lo, mode, hi):
        u = torch.rand(shape, generator=g, device=device)
        fc = (mode - lo) / (hi - lo)
        return torch.where(u < fc, lo + torch.sqrt(u * (hi - lo) * (mode - lo)), hi - torch.sqrt((1 - u) * (hi - lo) * (hi - mode)))

    f0 = obstacle_fraction
    lo_o, hi_o = max(0.0, f0 - cfg.obstacle_half_width), min(0.7, f0 + cfg.obstacle_half_width)
    le_lo, le_mode, le_hi = cfg.layout_eff
    if layout_efficiency is not None:
        le_mode = float(np.clip(layout_efficiency, le_lo + 1e-3, le_hi - 1e-3))

    # Shared per draw
    obs_mean = tri((D,), lo_o, f0, hi_o)
    eff = tri((D,), le_lo, le_mode, le_hi)
    year_idx = torch.randint(0, len(y_obs), (D,), generator=g, device=device)
    model_f = cfg.model_factor[0] + (cfg.model_factor[1] - cfg.model_factor[0]) * torch.rand(D, generator=g, device=device)
    yld = y_obs[year_idx] * model_f

    qs = torch.tensor([0.05, 0.5, 0.95], device=device)
    cap_q = np.zeros((n, 3), dtype=np.float32)
    en_q = np.zeros((n, 3), dtype=np.float32)
    agg_cap = torch.zeros(D, device=device)
    agg_en = torch.zeros(D, device=device)
    for s in range(0, n, cfg.chunk):
        e = min(n, s + cfg.chunk)
        obs = (obs_mean[None, :] + cfg.obstacle_building_sd * torch.randn((e - s, D), generator=g, device=device)).clamp(0.0, 0.7)
        cap = A[s:e, None] * (1.0 - obs) * density_kwp_per_m2 * eff[None, :] * elig[s:e, None]
        en = cap * yld[None, :]
        agg_cap += cap.sum(0)
        agg_en += en.sum(0)
        cap_q[s:e] = torch.quantile(cap, qs, dim=1).T.cpu().numpy()
        en_q[s:e] = torch.quantile(en, qs, dim=1).T.cpu().numpy()
    q = lambda t: [float(v) for v in torch.quantile(t, qs).cpu()]  # noqa: E731
    return {
        "device": device, "n_draws": D, "seed": cfg.seed,
        "capacity_kwp_q05_q50_q95": cap_q, "energy_kwh_q05_q50_q95": en_q,
        "aggregate_capacity_kwp_q05_q50_q95": q(agg_cap), "aggregate_energy_kwh_q05_q50_q95": q(agg_en),
        "interval": "5th-95th percentile of the Monte Carlo draws (a 90% interval under the stated assumptions, not a measured error)",
        "distributions": {
            "obstacle_fraction_area_mean": f"Triangular({lo_o:.2f}, {f0:.2f}, {hi_o:.2f}), shared (assumption)",
            "obstacle_fraction_building": f"area mean + Normal(0, {cfg.obstacle_building_sd}), clipped [0, 0.7] (assumption)",
            "layout_efficiency": f"Triangular({le_lo}, {le_mode}, {le_hi}), shared (assumption)",
            "specific_yield": f"one of {len(yearly_yields_kwh_kwp)} observed ERA5 annual yields, shared",
            "model_structure_factor": f"Uniform{cfg.model_factor}, shared (assumption from the PVGIS comparison)",
        },
    }
