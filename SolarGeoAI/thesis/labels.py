"""Reference data (proposal objective 1, 5.2/5.3).

Building labels
  positive  : footprint covered >= 5 % by a hand-traced OSM PV outline (outline area >= 2 m2 after label cleaning).
  unlabelled: everything else. OSM misses PV, so unlabelled is not negative.
  presumed negative: unlabelled buildings inside 500 m blocks that mappers covered thoroughly (>= 8 mapped arrays and >= 4 %
             of buildings mapped). This is the positive-unlabelled trick that lets precision be estimated at all; it is stated,
             not hidden, and the blocks are listed.
  Strata (proposal 5.2): building density (buildings/km2 of the block), roof-size class and land-use proxy (footprint size).
  Spatial splits: 1 km blocks assigned to train/val/test with a fixed hash, so the three sets never touch.

Dated reference (addition 2): first-mapped date of each OSM PV outline from the OSM API (version 1 timestamp). It is an
  upper bound on installation (PV existed when someone traced it). Usernames are never stored.

Orientation reference: azimuth from the outline geometry of large arrays. Tilted rows run perpendicular to the facing direction,
  so facing = long-axis bearing + 90 deg, taken in the southern half (90-270). This is an image-based measurement (outlines are
  traced from imagery) with a stated ambiguity: it cannot see tilt and cannot separate east from west facing for E-W rows.
"""

from __future__ import annotations

import hashlib
import json
import logging
import time

import httpx
import numpy as np
import pandas as pd
import shapely
from sqlalchemy import text

from backend.app.core.db import get_engine
from thesis.study import BBOX, OUT

log = logging.getLogger("labels")
SPLIT = {0: "train", 1: "train", 2: "train", 3: "val", 4: "test"}


def _block_split(bx: int, by: int) -> str:
    h = int(hashlib.sha1(f"{bx}_{by}".encode()).hexdigest(), 16) % 5
    return SPLIT[h]


def building_labels() -> pd.DataFrame:
    env = "ST_MakeEnvelope(:x0,:y0,:x1,:y1,4326)"
    p = dict(zip(["x0", "y0", "x1", "y1"], BBOX))
    with get_engine().connect() as c:
        b = pd.DataFrame(c.execute(text(
            f"SELECT id, building_id, area_m2, ST_AsBinary(ST_Transform(geom,32643)) wkb FROM buildings WHERE ST_Intersects(geom,{env}) AND area_m2 >= 15"), p).all(),
            columns=["id", "building_id", "area_m2", "wkb"])
        pv = pd.DataFrame(c.execute(text(
            f"SELECT id, area_m2, ST_AsBinary(ST_Transform(geom,32643)) wkb, attributes FROM solar_detections WHERE branch='osm_mapped' AND ST_Intersects(geom,{env})"), p).all(),
            columns=["pv_id", "pv_area", "wkb", "attr"])
    b["geom"] = shapely.from_wkb(b.wkb.map(bytes)); b = b.drop(columns="wkb")
    pv["geom"] = shapely.from_wkb(pv.wkb.map(bytes)); pv = pv.drop(columns="wkb")
    n_raw = len(pv)
    pv = pv[shapely.area(pv.geom.to_numpy()) >= 2.0].reset_index(drop=True)          # label cleaning: slivers / point-like traces
    tree = shapely.STRtree(pv.geom.to_numpy())
    bi, pi = tree.query(b.geom.to_numpy(), predicate="intersects")
    inter = shapely.area(shapely.intersection(b.geom.to_numpy()[bi], pv.geom.to_numpy()[pi]))
    cover = np.bincount(bi, weights=inter, minlength=len(b))
    b["pv_area_m2"] = cover
    b["pv_cover"] = cover / b.area_m2.clip(lower=1)
    b["pos"] = b.pv_cover >= 0.05
    cen = shapely.centroid(b.geom.to_numpy())
    b["x"], b["y"] = shapely.get_x(cen), shapely.get_y(cen)
    b["bx500"], b["by500"] = (b.x // 500).astype(int), (b.y // 500).astype(int)
    b["bx1k"], b["by1k"] = (b.x // 1000).astype(int), (b.y // 1000).astype(int)
    b["split"] = [_block_split(x, y) for x, y in zip(b.bx1k, b.by1k)]
    blk = b.groupby(["bx500", "by500"]).agg(n=("id", "size"), npos=("pos", "sum")).reset_index()
    blk["density_km2"] = blk.n / 0.25
    blk["well_mapped"] = (blk.npos >= 8) & (blk.npos / blk.n >= 0.04)
    b = b.merge(blk[["bx500", "by500", "density_km2", "well_mapped"]], on=["bx500", "by500"])
    b["label"] = np.where(b.pos, "positive", np.where(b.well_mapped, "presumed_negative", "unlabelled"))
    b["size_class"] = pd.cut(b.area_m2, [0, 50, 200, 1000, 1e9], labels=["<50", "50-200", "200-1000", ">=1000"], right=False).astype(str)
    b["density_class"] = pd.cut(b.density_km2, [0, 1000, 3000, 1e9], labels=["low", "medium", "high"], right=False).astype(str)
    summary = {"n_buildings": int(len(b)), "n_osm_outlines_raw": int(n_raw), "n_outlines_after_cleaning": int(len(pv)),
               "labels": b.label.value_counts().to_dict(), "splits": b.split.value_counts().to_dict(),
               "positives_by_split": b[b.pos].split.value_counts().to_dict(),
               "n_well_mapped_blocks": int(blk.well_mapped.sum()), "n_blocks": int(len(blk)),
               "positives_by_size": b[b.pos].size_class.value_counts().to_dict(), "positives_by_density": b[b.pos].density_class.value_counts().to_dict()}
    b.drop(columns="geom").to_parquet(OUT / "building_labels.parquet")
    (OUT / "labels_summary.json").write_text(json.dumps(summary, indent=1))
    pv["axis_bearing"] = [a.get("axis_bearing_deg") if isinstance(a, dict) else None for a in pv.attr]
    pv["osm_ids"] = [str(a.get("osm_ids")) if isinstance(a, dict) else None for a in pv.attr]
    pv["x"], pv["y"] = shapely.get_x(shapely.centroid(pv.geom.to_numpy())), shapely.get_y(shapely.centroid(pv.geom.to_numpy()))
    pv["area"] = shapely.area(pv.geom.to_numpy())
    pv["wkb"] = shapely.to_wkb(pv.geom.to_numpy())
    pv.drop(columns=["geom", "attr"]).to_parquet(OUT / "pv_outlines.parquet")
    log.info("labels: %s", summary)
    return b


def orientation_reference() -> dict:
    """Facing azimuth of large traced arrays from their minimum rotated rectangle."""
    pv = pd.read_parquet(OUT / "pv_outlines.parquet")
    g = shapely.from_wkb(pv.wkb)
    rect = shapely.oriented_envelope(g)
    rows = []
    for i, (poly, r) in enumerate(zip(g, rect)):
        if pv.area.iloc[i] < 30:
            continue
        c = np.asarray(r.exterior.coords)[:4]
        e1, e2 = c[1] - c[0], c[2] - c[1]
        L, S = (e1, e2) if np.hypot(*e1) >= np.hypot(*e2) else (e2, e1)
        elong = np.hypot(*L) / max(np.hypot(*S), 1e-6)
        rectangularity = poly.area / max(r.area, 1e-6)
        bearing = np.degrees(np.arctan2(L[0], L[1])) % 180                     # long axis, 0-180 from north
        facing = (bearing + 90) % 180 + 90                                    # perpendicular, southern half: 90..270
        rows.append({"pv_id": int(pv.pv_id.iloc[i]), "area_m2": float(pv.area.iloc[i]), "long_axis_deg": float(bearing), "facing_az_deg": float(facing),
                     "elongation": float(elong), "rectangularity": float(rectangularity), "x": float(pv.x.iloc[i]), "y": float(pv.y.iloc[i]),
                     "reliable": bool(elong >= 1.6 and rectangularity >= 0.75)})
    df = pd.DataFrame(rows)
    df.to_parquet(OUT / "orientation_reference.parquet")
    rel = df[df.reliable]
    hist = np.histogram(rel.facing_az_deg, bins=np.arange(90, 271, 15))[0].tolist()
    s = {"n_arrays_ge_30m2": int(len(df)), "n_reliable": int(len(rel)), "facing_hist_90_270_by15": hist,
         "median_facing_deg": float(rel.facing_az_deg.median()) if len(rel) else None,
         "share_within_south_pm20": float(((rel.facing_az_deg - 180).abs() <= 20).mean()) if len(rel) else None,
         "note": "From traced outline geometry; tilt not observable; E-W row ambiguity remains."}
    (OUT / "orientation_reference.json").write_text(json.dumps(s, indent=1))
    return s


def first_mapped_dates(n: int = 600, seed: int = 7, rate_s: float = 0.5) -> dict:
    """Version-1 timestamps for a size-stratified sample of OSM PV outlines (upper bound on installation)."""
    path = OUT / "osm_first_mapped.json"
    have = json.loads(path.read_text()) if path.exists() else {}
    pv = pd.read_parquet(OUT / "pv_outlines.parquet")
    pv = pv[pv.osm_ids.notna()]
    pv["sc"] = pd.cut(pv.area, [0, 20, 60, 200, 1e9], labels=False)
    samp = pv.groupby("sc", group_keys=False).apply(lambda d: d.sample(min(len(d), n // 4), random_state=seed))
    cli = httpx.Client(headers={"User-Agent": "SolarGeoAI/0.1"}, timeout=30)
    for _, r in samp.iterrows():
        oid = r.osm_ids.split(",")[0].strip().split(";")[0]
        if str(r.pv_id) in have or not oid.isdigit():
            continue
        ts = None
        for kind in ("way", "relation", "node"):
            resp = cli.get(f"https://api.openstreetmap.org/api/0.6/{kind}/{oid}/1.json")
            if resp.status_code == 200:
                ts = resp.json()["elements"][0]["timestamp"]
                break
            time.sleep(rate_s)
        have[str(r.pv_id)] = {"osm_id": oid, "first_mapped": ts, "area_m2": float(r.area)}
        time.sleep(rate_s)
        if len(have) % 50 == 0:
            path.write_text(json.dumps(have))
    path.write_text(json.dumps(have))
    yrs = pd.Series([v["first_mapped"][:4] for v in have.values() if v["first_mapped"]]).value_counts().sort_index().to_dict()
    return {"n": len(have), "by_year": yrs}


if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO)
    building_labels()
    print(json.dumps(json.loads((OUT / "labels_summary.json").read_text()), indent=1))
    print(json.dumps(orientation_reference(), indent=1))
