"""Earth-observation foundation models in the benchmark (proposal 5.5, deliverable 3).

TESSERA (Feng et al. 2025): pixel-wise 128-d annual embeddings learned from the full-year Sentinel-1 + Sentinel-2 time series,
  released globally at 10 m. Fetched with the official `geotessera` client, reprojected to the study grid, averaged per footprint,
  then evaluated with the same LR / XGB heads, labels and spatial splits as the spectral models (thesis.detect.benchmark).
  It is S1+S2 by construction, so there is no S2-only TESSERA variant: the S2-vs-S1+S2 question is answered by the spectral rows.
TerraMind (Jakubik et al. 2025): run through IBM's `terratorch` when that stack installs without replacing the CUDA PyTorch; the
  attempt and its outcome are recorded in foundation.json either way.
"""

from __future__ import annotations

import json
import logging

import numpy as np
import pandas as pd
from rasterio.features import rasterize
from rasterio.transform import from_origin
from rasterio.warp import Resampling, reproject

from thesis.detect import benchmark, geometries
from thesis.s2ts import grid
from thesis.study import BBOX, EPSG, OUT

log = logging.getLogger("foundation")
DIR = OUT / "foundation"
DIR.mkdir(parents=True, exist_ok=True)


def tessera_building_embeddings(year: int) -> pd.DataFrame:
    p = DIR / f"tessera_{year}.parquet"
    if p.exists():
        return pd.read_parquet(p)
    from geotessera import GeoTessera
    gt = GeoTessera(cache_dir=str(DIR / "cache"), embeddings_dir=str(DIR / "tiles"))
    arr, tr, crs = gt.fetch_mosaic_for_region(BBOX, year=year, target_crs="EPSG:4326")
    arr = np.asarray(arr, dtype="float32")                                     # (H, W, 128)
    x0, y0, x1, y1, W, H = grid()
    dst_tr = from_origin(x0, y1, 10, 10)
    g = geometries()
    lab = rasterize(((gg, i + 1) for i, gg in enumerate(g.geom)), out_shape=(H, W), transform=dst_tr, all_touched=True, dtype="int32")
    m = lab > 0
    cnt = np.bincount(lab[m], minlength=len(g) + 1)[1:]
    E = np.full((len(g), arr.shape[2]), np.nan, dtype="float32")
    band = np.empty((H, W), dtype="float32")
    for k in range(arr.shape[2]):
        band.fill(np.nan)
        reproject(arr[:, :, k], band, src_transform=tr, src_crs=crs, dst_transform=dst_tr, dst_crs=f"EPSG:{EPSG}", resampling=Resampling.bilinear, src_nodata=np.nan, dst_nodata=np.nan)
        v = m & np.isfinite(band)
        s = np.bincount(lab[v], weights=band[v], minlength=len(g) + 1)[1:]
        c = np.bincount(lab[v], minlength=len(g) + 1)[1:]
        E[:, k] = np.divide(s, c, out=np.full(len(g), np.nan), where=c > 0)
    df = pd.DataFrame(E, columns=[f"t{k:03d}" for k in range(E.shape[1])])
    df.insert(0, "id", g.id.to_numpy())
    df.to_parquet(p)
    return df


def terramind_building_embeddings(variant: str, size: str = "small", n_comp: int = 64) -> pd.DataFrame:
    """Per-building TerraMind features: the 16-px token grid is bilinearly interpolated to each footprint centroid, then reduced to
    n_comp principal components (fitted on all buildings) so the heads see a comparable dimensionality to TESSERA."""
    from scipy.ndimage import map_coordinates
    from sklearn.decomposition import PCA
    f = np.load(DIR / f"terramind_{size}_{variant}.npy").astype("float32")               # (D, Hp, Wp)
    g = geometries()
    x0, y0, x1, y1, W, H = grid()
    col = (g.x.to_numpy() - x0) / 10.0 / 16.0 - 0.5
    row = (y1 - g.y.to_numpy()) / 10.0 / 16.0 - 0.5
    E = np.stack([map_coordinates(f[k], [row, col], order=1, mode="nearest") for k in range(f.shape[0])], 1)
    Z = PCA(n_components=n_comp, random_state=0).fit_transform((E - E.mean(0)) / (E.std(0) + 1e-6))
    df = pd.DataFrame(Z, columns=[f"m{k:02d}" for k in range(n_comp)]); df.insert(0, "id", g.id.to_numpy())
    return df


def run() -> dict:
    out = {"tessera": None, "terramind": None}
    extra = {}
    for year in (2025, 2024):
        try:
            E = tessera_building_embeddings(year)
            extra[f"TESSERA{year}"] = E
            out["tessera"] = {"year": year, "dims": E.shape[1] - 1, "coverage": float(E.iloc[:, 1].notna().mean())}
            break
        except Exception as e:  # noqa: BLE001
            log.warning("TESSERA %s unavailable: %s", year, e)
            out.setdefault("tessera_errors", []).append(f"{year}: {type(e).__name__}: {e}"[:300])
    tm = {}
    for variant in ("S2", "S2S1"):
        if (DIR / f"terramind_small_{variant}.npy").exists():
            extra[f"TerraMind-{variant}"] = terramind_building_embeddings(variant)
            tm[variant] = "ok"
    out["terramind"] = {"model": "TerraMind-1.0-small (ibm-esa-geospatial), 2025Q4 S2 L2A (+ S1 RTC), token grid 16 px = 160 m, 64 PCA comps",
                        "env": "separate environment C:\sgai\tm (terratorch) so the main CUDA PyTorch stays intact", "variants": tm}
    bm = benchmark(extra=extra)
    out["benchmark_models"] = {k: {kk: v[kk] for kk in ("roc_auc", "pr_auc", "f1", "roc_auc_ci90")} for k, v in bm["models"].items()}
    out["selected"] = bm["selected"]
    (DIR / "foundation.json").write_text(json.dumps(out, indent=1))
    return out


if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(message)s")
    print(json.dumps(run(), indent=1))
