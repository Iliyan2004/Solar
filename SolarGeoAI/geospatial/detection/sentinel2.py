"""Cloud-masked Sentinel-2 L2A median composite on a 10 m UTM grid (data: Copernicus Sentinel-2 via the public AWS STAC, free, no account).

Bands follow EarthPV's order: B02 B03 B04 B05 B06 B07 B08 B8A B11 B12, kept as raw digital numbers (processing-baseline offset retained).
The 20 m bands are bilinearly resampled to 10 m; SCL classes 4-7 are treated as valid; the reducer is the per-pixel median.
Rows are processed in strips so memory stays bounded.
"""

from __future__ import annotations

import logging
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import numpy as np
import pystac_client
import rasterio
from rasterio.enums import Resampling
from rasterio.transform import from_origin
from rasterio.windows import Window
from pyproj import Transformer

log = logging.getLogger(__name__)
STAC = "https://earth-search.aws.element84.com/v1"
BANDS = ["blue", "green", "red", "rededge1", "rededge2", "rededge3", "nir", "nir08", "swir16", "swir22"]
NAMES = ["B02", "B03", "B04", "B05", "B06", "B07", "B08", "B8A", "B11", "B12"]
NATIVE20 = {"rededge1", "rededge2", "rededge3", "nir08", "swir16", "swir22"}
VALID_SCL = (4, 5, 6, 7)


def search(bbox, date_range: str, max_cloud: float = 15, per_tile: int = 8):
    c = pystac_client.Client.open(STAC)
    its = list(c.search(collections=["sentinel-2-l2a"], bbox=bbox, datetime=date_range, query={"eo:cloud_cover": {"lt": max_cloud}}, max_items=200).items())
    by: dict[str, list] = {}
    for it in its:
        by.setdefault(it.properties.get("grid:code", "?"), []).append(it)
    keep = []
    for k, v in by.items():
        keep += sorted(v, key=lambda i: i.properties["eo:cloud_cover"])[:per_tile]
    return keep


def composite(bbox_ll, out_path: Path, date_range: str = "2025-10-01/2025-12-31", epsg: int = 32643, strip: int = 96, max_cloud=15, per_tile=8) -> dict:
    tr = Transformer.from_crs(4326, epsg, always_xy=True)
    x0, y0 = tr.transform(bbox_ll[0], bbox_ll[1]); x1, y1 = tr.transform(bbox_ll[2], bbox_ll[3])
    x0, y0 = np.floor(x0 / 10) * 10, np.floor(y0 / 10) * 10
    x1, y1 = np.ceil(x1 / 10) * 10, np.ceil(y1 / 10) * 10
    W, H = int((x1 - x0) / 10), int((y1 - y0) / 10)
    items = search(bbox_ll, date_range, max_cloud, per_tile)
    if not items:
        raise RuntimeError("No Sentinel-2 L2A scenes found for the area and dates.")
    log.info("%d scenes, grid %dx%d", len(items), W, H)
    transform = from_origin(x0, y1, 10, 10)
    out_path.parent.mkdir(parents=True, exist_ok=True)
    srcs: dict[tuple[int, str], rasterio.DatasetReader] = {}

    def open_all(i_it):
        i, it = i_it
        for b in BANDS + ["scl"]:
            srcs[(i, b)] = rasterio.open(it.assets[b].href)
    with ThreadPoolExecutor(8) as ex:
        list(ex.map(open_all, enumerate(items)))
    nobs = np.zeros((H, W), dtype=np.uint8)
    with rasterio.open(out_path, "w", driver="GTiff", width=W, height=H, count=10, dtype="uint16", crs=f"EPSG:{epsg}", transform=transform, nodata=0, compress="deflate",
                       tiled=True, blockxsize=256, blockysize=256) as dst:
        for r0 in range(0, H, strip):
            h = min(strip, H - r0)
            ty = y1 - r0 * 10
            win_bounds = (x0, ty - h * 10, x1, ty)

            def read_scene(i):
                src0 = srcs[(i, "blue")]
                if not (win_bounds[0] < src0.bounds.right and win_bounds[2] > src0.bounds.left and win_bounds[1] < src0.bounds.top and win_bounds[3] > src0.bounds.bottom):
                    return None
                arr = np.zeros((10, h, W), dtype=np.uint16)
                for k, b in enumerate(BANDS):
                    s = srcs[(i, b)]
                    win = rasterio.windows.from_bounds(*win_bounds, transform=s.transform)
                    arr[k] = s.read(1, window=win, out_shape=(h, W), boundless=True, fill_value=0, resampling=Resampling.bilinear if b in NATIVE20 else Resampling.nearest)
                s = srcs[(i, "scl")]
                scl = s.read(1, window=rasterio.windows.from_bounds(*win_bounds, transform=s.transform), out_shape=(h, W), boundless=True, fill_value=0, resampling=Resampling.nearest)
                ok = np.isin(scl, VALID_SCL) & (arr[2] > 0)
                arr = np.where(ok[None], arr, 0).astype(np.uint16)
                return arr
            with ThreadPoolExecutor(6) as ex:
                got = [a for a in ex.map(read_scene, range(len(items))) if a is not None]
            if not got:
                continue
            st = np.stack(got).astype(np.float32)
            st[st == 0] = np.nan
            med = np.nan_to_num(np.nanmedian(st, axis=0), nan=0).astype(np.uint16)
            nobs[r0:r0 + h] = np.minimum((~np.isnan(st[:, 2])).sum(0), 255).astype(np.uint8)
            dst.write(med, window=Window(0, r0, W, h))
            log.info("strip %d/%d", r0 // strip + 1, -(-H // strip))
    for s in srcs.values():
        s.close()
    return {"path": str(out_path), "n_scenes": len(items), "scene_ids": [i.id for i in items], "date_range": date_range, "bands": NAMES, "epsg": epsg, "width": W, "height": H,
            "median_valid_obs": float(np.median(nobs[nobs > 0])) if (nobs > 0).any() else 0, "source": "Copernicus Sentinel-2 L2A via earth-search (AWS), free and open"}
