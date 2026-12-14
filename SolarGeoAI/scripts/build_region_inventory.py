"""Build the region inventory answers (national OSM PV by province, Islamabad placement/orientation/size, comparison with
published inventories) and store them in PostGIS (`regional_summaries`, `solar_detections.attributes`).

Run from the project root as a file (spawn-safe):  python scripts/build_region_inventory.py [--force]
"""

from __future__ import annotations

import json
import sys
import time
import zipfile
from datetime import datetime, timezone
from pathlib import Path

import geopandas as gpd
import numpy as np
import pandas as pd
import shapely
from shapely.geometry import shape
from sqlalchemy import text

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from backend.app.core.config import get_settings  # noqa: E402
from backend.app.core.db import get_engine, migrate  # noqa: E402
from geospatial.acquisition import inventory as inv  # noqa: E402
from geospatial.acquisition.vida import country_url  # noqa: E402

DATA = get_settings().data_dir
INV = DATA / "inventories"
OUT = DATA / "inventory"
OUT.mkdir(parents=True, exist_ok=True)
PBF = INV / "osm_pakistan_latest.osm.pbf"


def log(msg: str) -> None:
    print(f"[{time.strftime('%H:%M:%S')}] {msg}", flush=True)


def store(key: str, payload: dict, provenance: dict) -> None:
    with get_engine().begin() as c:
        c.execute(text("DELETE FROM regional_summaries WHERE key = :k"), {"k": key})
        c.execute(text("INSERT INTO regional_summaries (key, payload, provenance) VALUES (:k, CAST(:p AS jsonb), CAST(:v AS jsonb))"),
                  {"k": key, "p": json.dumps(payload, default=str), "v": json.dumps(provenance, default=str)})


def main(force: bool = False) -> None:
    migrate()
    adm1 = gpd.read_file(DATA / "regions" / "pak_adm1.geojson")
    snapshot = datetime.fromtimestamp(PBF.stat().st_mtime, timezone.utc).date().isoformat()

    # --- A. national OSM PV
    nat = OUT / "osm_pv_pakistan.geojson"
    stats_file = OUT / "osm_pv_pakistan_stats.json"
    if force or not nat.exists():
        log("extracting national OSM solar features (several minutes)")
        stats = inv.national_installations(PBF, adm1, nat)
        inv.to_json(stats, stats_file)
        log(f"national extraction: {stats}")
    stats = json.loads(stats_file.read_text())
    g = gpd.read_file(nat)
    g = inv.attach_province_and_area(g, adm1)
    prov = inv.province_table(g)
    log("province table:\n" + pd.DataFrame(prov)[["province", "n_installations", "capacity_mwp_median", "share_tagged_roof"]].to_string(index=False))
    store("pakistan_provinces", {"rows": prov, "extraction": stats, "n_total": int(len(g)), "capacity_mwp_median_total": float(g.area_m2.sum() * inv.KWP_PER_M2 / 1000)},
          {"source": "OpenStreetMap via Geofabrik Pakistan extract", "snapshot": snapshot, "boundaries": "geoBoundaries gbOpen PAK ADM1 (2019)", "license": "ODbL",
           "capacity_rule": f"outline area x {inv.KWP_PER_M2} kWp/m2 (EarthPV constant, not validated here)", "area_crs": f"EPSG:{inv.EQUAL_AREA} equal area"})

    # --- B. Islamabad: placement and orientation
    # Classify the STORED detections (the ones the product shows) so every row gets a placement and bearing.
    with get_engine().connect() as c:
        drows = c.execute(text("SELECT id, ST_AsBinary(geom), (attributes->>'location_roof') = 'true', attributes->>'osm_ids' FROM solar_detections WHERE branch='osm_mapped' ORDER BY id")).all()
    ict = gpd.GeoDataFrame({"det_id": [r[0] for r in drows], "location_roof": [bool(r[2]) for r in drows], "osm_ids": [r[3] for r in drows]},
                           geometry=[shapely.from_wkb(bytes(r[1])) for r in drows], crs=4326)
    log(f"Islamabad installations: {len(ict)}")
    bbox = tuple(ict.total_bounds)
    log("computing footprint overlap (VIDA + OSM buildings)")
    cov = inv._coverage_by_buildings(ict, country_url("PAK"), (72.78, 33.49, 73.30, 33.82), INV / "osm_buildings_ict_raw.parquet", get_settings().user_agent)
    ict["building_cover"] = cov
    ict["placement"] = inv.classify_placement(cov, ict.location_roof.to_numpy(dtype=bool))
    utm = ict.to_crs(32643)
    ict["axis_bearing_deg"] = inv.long_axis_bearing_deg(utm.geometry.values)
    ict["area_utm_m2"] = utm.area.values
    for k, v in ict.placement.value_counts().items():
        log(f"  placement {k}: {v} ({100 * v / len(ict):.1f}%), area {ict[ict.placement == k].area_utm_m2.sum() / 1e6:.3f} km2")

    # --- C. published inventories (comparison only)
    refs = {}
    xmin, ymin, xmax, ymax = 72.78, 33.49, 73.30, 33.82
    try:
        with zipfile.ZipFile(INV / "kruitwagen_global_pv_inventory_all.zip") as z:
            names = [n for n in z.namelist() if n.lower().endswith((".geojson", ".gpkg"))]
            log(f"Kruitwagen zip members: {names}")
            exdir = OUT / "kruitwagen"
            exdir.mkdir(exist_ok=True)
            for n in names:
                if not (exdir / Path(n).name).exists():
                    z.extract(n, exdir)
            pred = next(p for p in exdir.rglob("*.geojson") if "predicted" in p.name)
        kr = gpd.read_file(pred, bbox=(xmin, ymin, xmax, ymax))
        refs["Kruitwagen et al. 2021 (Nature), imagery to end of 2018, CC BY 4.0"] = inv.compare_with_published(ict, kr.set_crs(4326, allow_override=True), "Kruitwagen 2021")
    except Exception as exc:  # noqa: BLE001 - one comparison failing must not hide the others
        refs["Kruitwagen et al. 2021"] = {"error": f"{type(exc).__name__}: {exc}"}
    for label, path, nm in [("TransitionZero Solar Asset Mapper Q1 2024 (CC BY-NC 4.0, comparison only)", INV / "tzsam_2024Q1_final_analysis_polygons.gpkg", "TZ-SAM Q1 2024"),
                            ("Microsoft Global Renewables Watch 2024 Q2", INV / "grw_solar_all_2024q2_v1.gpkg", "Global Renewables Watch 2024Q2")]:
        try:
            rf = gpd.read_file(path, bbox=(xmin, ymin, xmax, ymax))
            refs[label] = inv.compare_with_published(ict, rf.to_crs(4326), nm)
        except Exception as exc:  # noqa: BLE001
            refs[label] = {"error": f"{type(exc).__name__}: {exc}"}
    for k, v in refs.items():
        log(f"  {k}: {v}")

    # --- D. store per-installation attributes + summary
    with get_engine().begin() as c:
        n_upd = 0
        for r in ict.itertuples():
            c.execute(text("UPDATE solar_detections SET attributes = attributes || CAST(:a AS jsonb) WHERE id = :i"),
                      {"i": int(r.det_id), "a": json.dumps({"placement": r.placement, "building_cover": round(float(r.building_cover), 3),
                                                            "axis_bearing_deg": None if np.isnan(r.axis_bearing_deg) else round(float(r.axis_bearing_deg), 1)})})
            n_upd += 1
    log(f"updated attributes of {n_upd} stored detections")

    a = ict.area_utm_m2
    bins = [0, 20, 50, 100, 400, 1e12]
    labels = ["< 20 m2", "20-50 m2", "50-100 m2", "100-400 m2", ">= 400 m2"]
    sizes = pd.cut(a, bins=bins, labels=labels, right=False)
    by_size = [{"class": lab, "n": int((sizes == lab).sum()), "area_m2": float(a[sizes == lab].sum())} for lab in labels]
    ax = ict.axis_bearing_deg.dropna()
    edges = np.arange(0, 181, 15)
    hist = np.histogram(ax, bins=edges)[0]
    near_ns_ew = float((((ax % 90) < 15) | ((ax % 90) > 75)).mean())    # long axis within 15 deg of a cardinal direction
    place = {}
    for k, sub in ict.groupby("placement"):
        place[k] = {"n": int(len(sub)), "area_m2": float(sub.area_utm_m2.sum()), "capacity_mwp_median": float(sub.area_utm_m2.sum() * inv.KWP_PER_M2 / 1000)}
    store("islamabad_inventory", {
        "n_installations": int(len(ict)), "outline_area_m2": float(a.sum()), "capacity_mwp_median": float(a.sum() * inv.KWP_PER_M2 / 1000),
        "placement": place, "size_classes": by_size, "size_quantiles_m2": {str(q): float(a.quantile(q)) for q in (0.05, 0.25, 0.5, 0.75, 0.95)},
        "axis_bearing_hist": {"bin_edges_deg": edges.tolist(), "counts": hist.tolist()}, "axis_within_15deg_of_cardinal_share": near_ns_ew,
        "published_comparison": refs,
    }, {"source": "OpenStreetMap via Geofabrik Pakistan extract", "snapshot": snapshot, "footprints": "VIDA Open Buildings + OSM buildings",
        "placement_rule": "rooftop if >= 50% of the outline is on a footprint or tagged location=roof; ground if < 10% and not tagged; otherwise uncertain",
        "orientation_meaning": "bearing of the outline's long axis; NOT module tilt or facing direction", "published_inventories": list(refs.keys())})
    log("done")


if __name__ == "__main__":
    main("--force" in sys.argv)
