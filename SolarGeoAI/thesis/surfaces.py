"""Continuous map surfaces for the inventory (proposal 5.10), replacing classed 500 m cells.

All surfaces live on one regular lon/lat lattice (0.0005 deg ~ 46 x 56 m) over the study box and are built from building-level values:
  density   kernel density of expected PV capacity, Gaussian sigma 300 m, in kW per km2 (integrates to the capacity estimate).
  hotspots  local Getis-Ord Gi* evaluated at every lattice cell with Gaussian distance weights (sigma 400 m) - the continuous form of
            the statistic (Getis & Ord 1992 with non-binary weights), not smoothed classes. Signed z-score.
  grid      kernel-smoothed peak PV injection divided by kernel-smoothed daytime-demand proxy (same assumptions as grid_impact).
Each is written as an RGBA PNG (perceptual ramp, opacity fading with weak values / no buildings) plus a JSON with the image corners and
the ramp, so the dashboard draws it as a georeferenced image with a matching gradient legend.
"""

from __future__ import annotations

import json

import numpy as np
import pandas as pd
from PIL import Image
from pyproj import Transformer
from scipy.ndimage import gaussian_filter

from thesis.spatial import building_kw
from thesis.study import BBOX, OUT

DIR = OUT / "surfaces"
DIR.mkdir(parents=True, exist_ok=True)
STEP = 0.0005
SEQ = ["#2d1b5e", "#6a2c8a", "#b23a7a", "#e8585a", "#f9963f", "#ffd23f"]
DIV = ["#2c6fbb", "#77a8d8", "#cfe0ef", "#f5f5f5", "#f6c9a0", "#ef7d4c", "#c2261a"]
GRID = ["#1a9850", "#91cf60", "#fee08b", "#fc8d59", "#d73027", "#7f0019"]


def _hex(c):
    return np.array([int(c[i:i + 2], 16) for i in (1, 3, 5)], dtype="float32")


def colorize(v: np.ndarray, stops: list[float], colors: list[str], alpha: np.ndarray) -> np.ndarray:
    C = np.stack([_hex(c) for c in colors])
    rgb = np.stack([np.interp(v, stops, C[:, k]) for k in range(3)], -1)
    a = np.clip(alpha, 0, 1)[..., None] * 255
    out = np.concatenate([rgb, a], -1)
    out[~np.isfinite(v)] = 0
    return out.astype("uint8")


def run() -> dict:
    d = building_kw()
    lon, lat = Transformer.from_crs(32643, 4326, always_xy=True).transform(d.x.to_numpy(), d.y.to_numpy())
    nx, ny = int(np.ceil((BBOX[2] - BBOX[0]) / STEP)), int(np.ceil((BBOX[3] - BBOX[1]) / STEP))
    ix = np.clip(((lon - BBOX[0]) / STEP).astype(int), 0, nx - 1)
    iy = np.clip(((BBOX[3] - lat) / STEP).astype(int), 0, ny - 1)              # row 0 = north
    cell_km2 = (STEP * 111.32 * np.cos(np.radians((BBOX[1] + BBOX[3]) / 2))) * (STEP * 110.57)
    dx_m = STEP * 111320 * np.cos(np.radians((BBOX[1] + BBOX[3]) / 2)); dy_m = STEP * 110570

    def raster(w):
        r = np.zeros((ny, nx), "float64"); np.add.at(r, (iy, ix), w); return r

    def smooth(r, sigma_m):
        return gaussian_filter(r, (sigma_m / dy_m, sigma_m / dx_m), mode="constant")
    kw = raster(d.kw.to_numpy())
    foot = raster(d.area_m2.to_numpy())
    has_b = smooth((foot > 0).astype(float), 250) > 0.02
    out = {"bounds": [BBOX[0], BBOX[1], BBOX[0] + nx * STEP, BBOX[3]], "step_deg": STEP, "shape": [ny, nx], "layers": {}}
    # density
    dens = smooth(kw, 300) / cell_km2                                            # kW per km2
    vmax = float(np.quantile(dens[has_b], 0.995))
    st = list(np.linspace(0, vmax, len(SEQ)))
    img = colorize(dens, st, SEQ, np.where(has_b, np.clip(dens / (0.15 * vmax), 0, 1) * 0.85, 0))
    Image.fromarray(img, "RGBA").save(DIR / "density.png", optimize=True)
    out["layers"]["density"] = {"title": "PV capacity density (kW/km²)", "stops": st, "colors": SEQ,
                                "ticks": [[0, "0"], [vmax / 2, f"{vmax / 2:,.0f}"], [vmax, f"{vmax:,.0f}+"]], "check_total_mwp": float(dens.sum() * cell_km2 / 1000)}
    # continuous Gi* with Gaussian weights w = exp(-d^2 / 2 sigma^2) (w_ii = 1), evaluated at every lattice cell.
    # sum_j w_j f_j = gaussian_filter(f, sigma) * 2*pi*sx*sy   and   sum_j w_j^2 f_j = gaussian_filter(f, sigma/sqrt2) * pi*sx*sy
    x = smooth(kw, 50)                                                           # light pre-smoothing removes single-cell noise
    m = has_b.astype(float)
    n = float(m.sum()); xb = float(x[has_b].mean()); s = float(x[has_b].std())
    sx, sy = 400 / dx_m, 400 / dy_m
    S1 = lambda f: gaussian_filter(f, (sy, sx), mode="constant") * 2 * np.pi * sx * sy
    S2 = lambda f: gaussian_filter(f, (sy / np.sqrt(2), sx / np.sqrt(2)), mode="constant") * np.pi * sx * sy
    W1, W2 = S1(m), S2(m)
    num = S1(x * m) - xb * W1
    den = s * np.sqrt(np.maximum((n * W2 - W1 ** 2) / (n - 1), 1e-12))
    z = np.clip(np.where(has_b, num / den, np.nan), -6, 6)
    zs = [-6, -4, -1.96, 0, 1.96, 4, 6]
    img = colorize(np.nan_to_num(z), zs, DIV, np.where(has_b, np.clip(np.abs(z) / 2.576, 0, 1) * 0.8, 0))
    Image.fromarray(img, "RGBA").save(DIR / "hotspots.png", optimize=True)
    out["layers"]["hotspots"] = {"title": "Getis–Ord Gi* (z-score)", "stops": zs, "colors": DIV,
                                 "ticks": [[-6, "cold"], [-1.96, "−1.96"], [0, "0"], [1.96, "1.96"], [6, "hot"]],
                                 "note": "Continuous Gi* with Gaussian distance weights (σ 400 m); |z| > 1.96 ≈ 95 %"}
    # grid stress
    gi = json.loads((OUT / "additions" / "grid_impact.json").read_text())
    pv = smooth(kw, 250) * gi["peak_kw_per_kwp"]
    bd = pd.read_parquet(OUT / "additions" / "building_demand.parquet")
    dem_kw = d[["id"]].merge(bd, on="id", how="left").demand_kw.fillna(0).to_numpy()
    dem = smooth(raster(dem_kw), 250)                                            # land-use-specific daytime demand (kW)
    ratio = np.where(has_b & (dem > 1e-6), pv / np.maximum(dem, 1e-9), np.nan)
    rs = [0, 0.25, 0.5, 1, 1.5, 2.5]
    img = colorize(np.nan_to_num(np.clip(ratio, 0, 2.5)), rs, GRID, np.where(np.isfinite(ratio), 0.7, 0))
    Image.fromarray(img, "RGBA").save(DIR / "grid.png", optimize=True)
    out["layers"]["grid"] = {"title": "Peak PV ÷ daytime demand", "stops": rs, "colors": GRID,
                             "ticks": [[0, "0"], [0.5, "0.5"], [1, "1"], [2.5, "2.5+"]], "note": "Demand by OSM land use (stated W/m² per class; no feeder data)"}
    (DIR / "surfaces.json").write_text(json.dumps(out, indent=1))
    return out


if __name__ == "__main__":
    print(json.dumps(run(), indent=1)[:1500])
