"""Spatial analysis (proposal 5.10): aggregation, global Moran's I and Getis-Ord Gi* hot spots.

Building-level expected capacity (calibrated p * A * c * rho / r) is aggregated to a regular grid in an equal-area frame (UTM 43N is
conformal; for a 20 km box the area distortion is < 0.1 %, so cells are true 500 m squares). The proposal's 0.1 deg grid would give
only 2 x 1 cells over Islamabad, so 500 m (and 1 km) is used for the city and 0.1 deg is reported for completeness.
Moran's I: queen contiguity, row-standardised, 999 permutations. Gi*: queen + self, z-scores; hot/cold at 90/95/99 % (|z| 1.645/1.96/2.576),
with a Benjamini-Hochberg false-discovery check reported alongside.
"""

from __future__ import annotations

import json
import pickle

import numpy as np
import pandas as pd
from pyproj import Transformer
from scipy.stats import norm

from thesis.capacity import RHO_MED, cover_dist
from thesis.study import OUT

DIR = OUT / "spatial"
DIR.mkdir(parents=True, exist_ok=True)


def building_kw() -> pd.DataFrame:
    lab = pd.read_parquet(OUT / "building_labels.parquet")
    ref = json.loads((OUT / "capacity" / "reference.json").read_text())
    iso = pickle.loads((OUT / "capacity" / "calibrator.pkl").read_bytes())
    sel = json.loads((OUT / "detect" / "benchmark.json").read_text())["selected"]
    pr = pd.read_parquet(OUT / "detect" / "pred_2025Q4_all_models.parquet")[["id", f"p_{sel}"]]
    d = lab.merge(pr, on="id", how="left")
    cov = cover_dist(lab)
    c = d.size_class.map({k: float(np.median(v)) for k, v in cov.items()}).fillna(0.3)
    d["p_cal"] = iso.predict(d[f"p_{sel}"].fillna(0).to_numpy())
    d["kw"] = d.p_cal * d.area_m2 * c * RHO_MED / ref["area_recall_point"]
    return d


def neighbours(nx, ny, self_=False):
    idx = np.arange(nx * ny).reshape(ny, nx)
    nb = []
    for j in range(ny):
        for i in range(nx):
            s = [idx[jj, ii] for jj in range(max(0, j - 1), min(ny, j + 2)) for ii in range(max(0, i - 1), min(nx, i + 2)) if self_ or (jj, ii) != (j, i)]
            nb.append(np.array(s))
    return nb


def morans_i(x: np.ndarray, nb, perms: int = 999, seed: int = 0) -> dict:
    z = x - x.mean()
    def stat(zz):
        num = sum((zz[i] * zz[n].mean()) for i, n in enumerate(nb) if len(n))
        return len(zz) * num / (len(nb) * (zz ** 2).sum()) * (len(nb) / len(zz))
    I = stat(z)
    rng = np.random.default_rng(seed)
    sims = np.array([stat(rng.permutation(z)) for _ in range(perms)])
    return {"I": float(I), "expected": float(-1 / (len(x) - 1)), "p_perm": float((1 + (sims >= I).sum()) / (perms + 1)), "z_perm": float((I - sims.mean()) / sims.std())}


def gi_star(x: np.ndarray, nb_self) -> np.ndarray:
    n = len(x); xb = x.mean(); s = np.sqrt((x ** 2).mean() - xb ** 2)
    z = np.zeros(n)
    for i, nbr in enumerate(nb_self):
        w = len(nbr)
        num = x[nbr].sum() - xb * w
        den = s * np.sqrt((n * w - w * w) / (n - 1))
        z[i] = num / den if den > 0 else 0
    return z


def run(cell: float = 500.0) -> dict:
    d = building_kw()
    x0, y0 = d.x.min(), d.y.min()
    d["cx"], d["cy"] = ((d.x - x0) // cell).astype(int), ((d.y - y0) // cell).astype(int)
    nx, ny = d.cx.max() + 1, d.cy.max() + 1
    g = d.groupby(["cx", "cy"]).agg(kw=("kw", "sum"), n_build=("id", "size"), osm_pos=("pos", "sum"), foot=("area_m2", "sum")).reset_index()
    full = pd.DataFrame([(i, j) for j in range(ny) for i in range(nx)], columns=["cx", "cy"]).merge(g, how="left").fillna(0)
    full = full.sort_values(["cy", "cx"]).reset_index(drop=True)
    x = full.kw.to_numpy()
    occupied = full.n_build.to_numpy() > 0
    mi = morans_i(x, neighbours(nx, ny))
    z = gi_star(x, neighbours(nx, ny, self_=True))
    full["gi_z"] = z
    p = 2 * (1 - norm.cdf(np.abs(z)))
    full["class"] = np.select([z >= 2.576, z >= 1.96, z >= 1.645, z <= -2.576, z <= -1.96, z <= -1.645],
                              ["hot99", "hot95", "hot90", "cold99", "cold95", "cold90"], "ns")
    order = np.argsort(p); m = len(p)
    bh = np.zeros(m, bool); passed = p[order] <= 0.05 * np.arange(1, m + 1) / m
    if passed.any():
        bh[order[: np.max(np.where(passed)[0]) + 1]] = True
    full["fdr_sig"] = bh
    to_ll = Transformer.from_crs(32643, 4326, always_xy=True)
    feats = []
    for r in full[occupied].itertuples():
        xs = [x0 + r.cx * cell, x0 + (r.cx + 1) * cell]; ys = [y0 + r.cy * cell, y0 + (r.cy + 1) * cell]
        ring = [to_ll.transform(a, b) for a, b in [(xs[0], ys[0]), (xs[1], ys[0]), (xs[1], ys[1]), (xs[0], ys[1]), (xs[0], ys[0])]]
        feats.append({"type": "Feature", "geometry": {"type": "Polygon", "coordinates": [[list(map(lambda v: round(v, 6), pt)) for pt in ring]]},
                      "properties": {"cx": int(r.cx), "cy": int(r.cy), "footprint_m2": round(float(r.foot), 0), "kw": round(r.kw, 1), "kw_per_km2": round(r.kw / (cell / 1000) ** 2, 1), "n_buildings": int(r.n_build),
                                     "gi_z": round(r.gi_z, 2), "class": getattr(r, "_8"), "fdr": bool(r.fdr_sig)}})
    gj = {"type": "FeatureCollection", "features": feats}
    (DIR / "grid500.geojson").write_text(json.dumps(gj))
    lon0, lat0 = to_ll.transform(d.x.min(), d.y.min()); lon1, lat1 = to_ll.transform(d.x.max(), d.y.max())
    out = {"cell_m": cell, "n_cells": int(len(full)), "n_occupied": int(occupied.sum()), "moran": mi,
           "hot_spots": full[occupied]["class"].value_counts().to_dict(), "n_fdr_significant": int(full.fdr_sig.sum()),
           "top_cells_kw": full.nlargest(5, "kw")[["cx", "cy", "kw", "gi_z"]].round(1).to_dict("records"),
           "grid_0_1deg_cells_covering_box": int((np.floor(lon1 * 10) - np.floor(lon0 * 10) + 1) * (np.floor(lat1 * 10) - np.floor(lat0 * 10) + 1))}
    (DIR / "spatial.json").write_text(json.dumps(out, indent=1))
    return out


if __name__ == "__main__":
    print(json.dumps(run(), indent=1))
