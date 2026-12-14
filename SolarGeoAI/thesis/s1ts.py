"""Quarterly Sentinel-1 IW composites 2018-2025 (proposal 5.4).

Source: Microsoft Planetary Computer `sentinel-1-rtc` (radiometrically terrain-corrected gamma0, 10 m, UTM 43N) which covers the
calibration + terrain-correction steps of the proposal. Here: per-quarter temporal median of linear gamma0 separately for
ascending and descending orbits, a 5x5 Lee speckle filter, conversion to dB and resampling onto the shared 10 m S2 grid.
Output bands (int16, dB x 100): VV_asc, VH_asc, VV_desc, VH_desc. Note Sentinel-1B failed on 23 Dec 2021, so 2022+ quarters
have about half the acquisitions.

Run:  python -m thesis.s1ts [--workers 3] [quarters...]
"""

from __future__ import annotations

import argparse
import json
import logging
from concurrent.futures import ThreadPoolExecutor

import numpy as np
import planetary_computer as pc
import pystac_client
import rasterio
from rasterio.enums import Resampling
from rasterio.transform import from_origin
from scipy.ndimage import uniform_filter

from thesis.s2ts import grid
from thesis.study import BBOX, EPSG, OUT, QUARTERS, quarter_range

log = logging.getLogger("s1ts")
DIR = OUT / "s1"
DIR.mkdir(parents=True, exist_ok=True)
PC = "https://planetarycomputer.microsoft.com/api/stac/v1"
BAND_NAMES = ["VV_asc", "VH_asc", "VV_desc", "VH_desc"]


def lee(img: np.ndarray, size: int = 5) -> np.ndarray:
    """Classic Lee filter on linear intensity; NaN-aware via a valid mask."""
    v = np.isfinite(img)
    x = np.where(v, img, 0)
    w = uniform_filter(v.astype("float32"), size) + 1e-6
    m = uniform_filter(x, size) / w
    m2 = uniform_filter(x * x, size) / w
    var = np.maximum(m2 - m * m, 0)
    noise = np.nanmean(var[v]) if v.any() else 0
    k = var / (var + noise + 1e-12)
    out = m + k * (x - m)
    out[~v] = np.nan
    return out


def composite_quarter(q: str, max_per_orbit: int = 8) -> dict:
    out = DIR / f"s1_{q}.tif"
    mp = out.with_suffix(".json")
    if mp.exists():
        return json.loads(mp.read_text())
    x0, y0, x1, y1, W, H = grid()
    cat = pystac_client.Client.open(PC, modifier=pc.sign_inplace)
    items = list(cat.search(collections=["sentinel-1-rtc"], bbox=BBOX, datetime=quarter_range(q), max_items=120).items())
    res = np.full((4, H, W), np.nan, dtype=np.float32)
    used = {}
    for oi, orbit in enumerate(["ascending", "descending"]):
        its = [i for i in items if i.properties.get("sat:orbit_state") == orbit][:max_per_orbit]
        used[orbit] = [i.id for i in its]
        for pi, pol in enumerate(["vv", "vh"]):
            def read(it):
                try:                                       # recent RTC items can be catalogued before their files exist: skip those
                    with rasterio.open(pc.sign(it.assets[pol].href)) as s:
                        a = s.read(1, window=rasterio.windows.from_bounds(x0, y0, x1, y1, transform=s.transform), out_shape=(H, W), boundless=True,
                                   fill_value=0, resampling=Resampling.average).astype("float32")
                except Exception as e:  # noqa: BLE001
                    log.warning("skip %s: %s", it.id, str(e)[:120])
                    return None
                a[a <= 0] = np.nan
                return a
            if not its:
                continue
            with ThreadPoolExecutor(6) as ex:
                got = [a for a in ex.map(read, its) if a is not None]
            if not got:
                continue
            stack = np.stack(got)
            with np.errstate(all="ignore"):
                med = np.nanmedian(stack, axis=0)
            res[oi * 2 + pi] = 10 * np.log10(lee(med))
    with rasterio.open(out, "w", driver="GTiff", width=W, height=H, count=4, dtype="int16", crs=f"EPSG:{EPSG}", transform=from_origin(x0, y1, 10, 10),
                       nodata=-32768, compress="deflate", tiled=True) as dst:
        dst.write(np.where(np.isfinite(res), np.clip(res * 100, -32000, 32000), -32768).astype("int16"))
        dst.descriptions = tuple(BAND_NAMES)
    meta = {"quarter": q, "path": str(out), "n_asc": len(used["ascending"]), "n_desc": len(used["descending"]), "scene_ids": used, "bands": BAND_NAMES,
            "units": "gamma0 dB x 100", "source": "Sentinel-1 RTC (Planetary Computer)"}
    mp.write_text(json.dumps(meta, indent=1))
    return meta


if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(message)s")
    ap = argparse.ArgumentParser()
    ap.add_argument("quarters", nargs="*")
    ap.add_argument("--workers", type=int, default=3)
    a = ap.parse_args()
    with ThreadPoolExecutor(a.workers) as ex:
        for m in ex.map(composite_quarter, a.quarters or QUARTERS):
            print(json.dumps({k: v for k, v in m.items() if k != "scene_ids"}), flush=True)
