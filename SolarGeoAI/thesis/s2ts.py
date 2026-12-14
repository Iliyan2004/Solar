"""Quarterly Sentinel-2 L2A composites 2018-2025 (proposal 5.4).

* SCL cloud/shadow masking (valid classes 4-7), per-pixel median of the clearest scenes per MGRS tile.
* Harmonisation across processing baselines: from baseline 04.00 (25 Jan 2022) L2A reflectance carries a +1000 DN offset.
  Earth Search removes it for most products (`earthsearch:boa_offset_applied`); any baseline >= 04.00 scene without that flag
  is corrected here, so 2018-2021 and 2022-2025 composites are on the same scale (DN = reflectance x 10000).
* Same 10 m UTM grid and band order as the Phase 4 composite, so one feature extractor serves every quarter.

Run:  python -m thesis.s2ts [--workers 2] [quarters...]
"""

from __future__ import annotations

import argparse
import json
import logging
import os
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import numpy as np
import rasterio
from rasterio.enums import Resampling
from rasterio.transform import from_origin
from rasterio.windows import Window
from pyproj import Transformer

from geospatial.detection.sentinel2 import BANDS, NAMES, NATIVE20, VALID_SCL, search
from thesis.study import BBOX, EPSG, OUT, QUARTERS, quarter_range

log = logging.getLogger("s2ts")
# Older Earth Search items point at public s3:// buckets: read them unsigned, with retries.
for k, v in {"AWS_NO_SIGN_REQUEST": "YES", "AWS_REGION": "us-west-2", "GDAL_HTTP_MAX_RETRY": "5", "GDAL_HTTP_RETRY_DELAY": "2",
             "GDAL_HTTP_TIMEOUT": "60", "GDAL_HTTP_CONNECTTIMEOUT": "20",
             "GDAL_DISABLE_READDIR_ON_OPEN": "EMPTY_DIR", "CPL_VSIL_CURL_ALLOWED_EXTENSIONS": ".tif"}.items():
    os.environ.setdefault(k, v)
DIR = OUT / "s2"
DIR.mkdir(parents=True, exist_ok=True)


def offset_for(item) -> int:
    """+1000 DN offset present in baseline >= 04.00 products unless the provider already removed it (Earth Search flags this;
    Planetary Computer serves the ESA values unchanged, so its baseline-04 scenes are always corrected)."""
    pb = str(item.properties.get("s2:processing_baseline", "00.00"))
    applied = bool(item.properties.get("earthsearch:boa_offset_applied", False))
    return 1000 if (pb >= "04.00" and not applied) else 0


PC_STAC = "https://planetarycomputer.microsoft.com/api/stac/v1"
PC_BANDS = ["B02", "B03", "B04", "B05", "B06", "B07", "B08", "B8A", "B11", "B12"]


class _PCItem:
    """Planetary Computer item exposed with the Earth Search asset names used below."""
    def __init__(self, it):
        import planetary_computer as pc
        self.id = it.id
        self.properties = dict(it.properties)
        self.properties.setdefault("grid:code", it.properties.get("s2:mgrs_tile"))
        names = dict(zip(BANDS, PC_BANDS)) | {"scl": "SCL"}
        self.assets = {k: type("A", (), {"href": pc.sign(it.assets[v].href)})() for k, v in names.items()}


def search_pc(bbox, date_range: str, max_cloud: float, per_tile: int):
    import planetary_computer as pc
    import pystac_client
    c = pystac_client.Client.open(PC_STAC, modifier=pc.sign_inplace)
    its = list(c.search(collections=["sentinel-2-l2a"], bbox=bbox, datetime=date_range, query={"eo:cloud_cover": {"lt": max_cloud}}, max_items=200).items())
    by: dict = {}
    for it in sorted(its, key=lambda i: i.properties["eo:cloud_cover"]):
        by.setdefault(it.properties.get("s2:mgrs_tile"), []).append(it)
    return [_PCItem(it) for v in by.values() for it in v[:per_tile]]


def grid():
    tr = Transformer.from_crs(4326, EPSG, always_xy=True)
    x0, y0 = tr.transform(BBOX[0], BBOX[1]); x1, y1 = tr.transform(BBOX[2], BBOX[3])
    x0, y0 = np.floor(x0 / 10) * 10, np.floor(y0 / 10) * 10
    x1, y1 = np.ceil(x1 / 10) * 10, np.ceil(y1 / 10) * 10
    return x0, y0, x1, y1, int((x1 - x0) / 10), int((y1 - y0) / 10)


def composite_quarter(q: str, per_tile: int = 5, max_cloud: float = 20, strip: int = 128) -> dict:
    out = DIR / f"s2_{q}.tif"
    meta_p = out.with_suffix(".json")
    if meta_p.exists():
        return json.loads(meta_p.read_text())
    x0, y0, x1, y1, W, H = grid()
    # Source: Microsoft Planetary Computer (fast, reliable from this machine); Earth Search's older archive stalled and served some
    # 2018 scenes only as requester-pays JP2. Quarters made earlier from Earth Search are on the same harmonised scale.
    items = search_pc(BBOX, quarter_range(q), max_cloud, per_tile)
    if not items:
        meta = {"quarter": q, "n_scenes": 0, "status": "no_clear_scenes"}
        meta_p.write_text(json.dumps(meta))
        return meta
    offs = [offset_for(i) for i in items]
    srcs = {}

    def open_all(i):
        for b in BANDS + ["scl"]:
            srcs[(i, b)] = rasterio.open(items[i].assets[b].href)
    with ThreadPoolExecutor(8) as ex:
        list(ex.map(open_all, range(len(items))))
    nobs = np.zeros((H, W), dtype=np.uint8)
    tmp = out.with_suffix(".part.tif")
    with rasterio.open(tmp, "w", driver="GTiff", width=W, height=H, count=10, dtype="uint16", crs=f"EPSG:{EPSG}", transform=from_origin(x0, y1, 10, 10),
                       nodata=0, compress="deflate", tiled=True, blockxsize=256, blockysize=256) as dst:
        for r0 in range(0, H, strip):
            h = min(strip, H - r0)
            ty = y1 - r0 * 10
            wb = (x0, ty - h * 10, x1, ty)

            def read(i):
                s0 = srcs[(i, "blue")]
                if not (wb[0] < s0.bounds.right and wb[2] > s0.bounds.left and wb[1] < s0.bounds.top and wb[3] > s0.bounds.bottom):
                    return None
                arr = np.zeros((10, h, W), dtype=np.float32)
                for k, b in enumerate(BANDS):
                    s = srcs[(i, b)]
                    arr[k] = s.read(1, window=rasterio.windows.from_bounds(*wb, transform=s.transform), out_shape=(h, W), boundless=True, fill_value=0,
                                    resampling=Resampling.bilinear if b in NATIVE20 else Resampling.nearest)
                s = srcs[(i, "scl")]
                scl = s.read(1, window=rasterio.windows.from_bounds(*wb, transform=s.transform), out_shape=(h, W), boundless=True, fill_value=0, resampling=Resampling.nearest)
                ok = np.isin(scl, VALID_SCL) & (arr[2] > 0)
                if offs[i]:
                    arr = np.where(arr > 0, np.maximum(arr - offs[i], 1), 0)
                arr[:, ~ok] = np.nan
                return arr
            with ThreadPoolExecutor(6) as ex:
                got = [a for a in ex.map(read, range(len(items))) if a is not None]
            if not got:
                continue
            st = np.stack(got)
            with np.errstate(all="ignore"):
                med = np.nanmedian(st, axis=0)
            dst.write(np.nan_to_num(med, nan=0).clip(0, 65535).astype(np.uint16), window=Window(0, r0, W, h))
            nobs[r0:r0 + h] = np.minimum((~np.isnan(st[:, 2])).sum(0), 255)
    for s in srcs.values():
        s.close()
    tmp.replace(out)
    meta = {"quarter": q, "path": str(out), "n_scenes": len(items), "source": "Planetary Computer sentinel-2-l2a", "scene_ids": [i.id for i in items],
            "processing_baselines": sorted({str(i.properties.get("s2:processing_baseline")) for i in items}),
            "n_offset_corrected": int(sum(1 for o in offs if o)), "median_valid_obs": float(np.median(nobs[nobs > 0])) if (nobs > 0).any() else 0.0,
            "valid_fraction": float((nobs > 0).mean()), "bands": NAMES, "epsg": EPSG}
    meta_p.write_text(json.dumps(meta, indent=1))
    return meta


if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(message)s")
    ap = argparse.ArgumentParser()
    ap.add_argument("quarters", nargs="*")
    ap.add_argument("--workers", type=int, default=2)
    a = ap.parse_args()
    qs = a.quarters or QUARTERS
    with ThreadPoolExecutor(a.workers) as ex:
        def safe(q):
            try:
                m = composite_quarter(q)
            except Exception as e:  # noqa: BLE001 - one bad quarter must not stop the series
                log.error("quarter %s failed: %s", q, e)
                return {"quarter": q, "status": "failed", "error": str(e)[:300]}
            log.info("done %s", q)
            return m
        for m in ex.map(safe, qs):
            print(json.dumps({k: v for k, v in m.items() if k != "scene_ids"}), flush=True)
