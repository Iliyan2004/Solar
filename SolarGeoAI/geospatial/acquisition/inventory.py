"""Region-wide solar inventory from OpenStreetMap, with placement, orientation, province split and comparison
against published inventories.

Honesty rules baked in:
* OSM PV is what people mapped. Counts and capacity are FLOORS; mapping effort differs strongly by province.
* Capacity = outline area x kWp/m2 (median 0.18, EarthPV's constant for OSM outlines; not validated here).
* Rooftop/ground comes from footprint overlap and the OSM `location=roof` tag; ambiguous cases stay "uncertain".
* Orientation here is the bearing of the outline's long axis. It is NOT module tilt or facing direction, which
  OSM and Sentinel-2 cannot give.
* Published inventories are other studies' outputs (different dates, scopes, licenses); they are compared, never merged.
"""

from __future__ import annotations

import json
import logging
import math
from pathlib import Path

import duckdb
import geopandas as gpd
import numpy as np
import shapely

from geospatial.acquisition import osm_pv

log = logging.getLogger(__name__)
KWP_PER_M2 = 0.18
EQUAL_AREA = 6933  # EASE-Grid 2.0 global equal-area: areas are preserved country-wide


def national_installations(pbf: Path, adm1: gpd.GeoDataFrame, out_geojson: Path) -> dict:
    """All merged OSM solar installations inside the Pakistan boundaries (geoBoundaries ADM1 union)."""
    union = shapely.union_all(adm1.geometry.values)
    stats = osm_pv.extract(pbf, union, out_geojson)
    return stats


def attach_province_and_area(gdf: gpd.GeoDataFrame, adm1: gpd.GeoDataFrame) -> gpd.GeoDataFrame:
    g = gdf.copy()
    g["area_m2"] = g.to_crs(EQUAL_AREA).area
    pts = g.copy()
    pts["geometry"] = g.geometry.representative_point()
    j = gpd.sjoin(pts[["geometry"]], adm1[["shapeName", "geometry"]], how="left", predicate="within")
    j = j[~j.index.duplicated(keep="first")]
    g["province"] = j["shapeName"].reindex(g.index).fillna("Unassigned")
    return g


def province_table(g: gpd.GeoDataFrame) -> list[dict]:
    rows = []
    for prov, sub in g.groupby("province"):
        a = float(sub.area_m2.sum())
        roof_tag = int(sub.location_roof.sum())
        rows.append({
            "province": prov, "n_installations": int(len(sub)), "outline_area_km2": a / 1e6, "capacity_mwp_median": a * KWP_PER_M2 / 1000.0,
            "median_outline_m2": float(sub.area_m2.median()), "n_tagged_roof": roof_tag, "share_tagged_roof": roof_tag / len(sub) if len(sub) else 0.0,
        })
    rows.sort(key=lambda r: -r["capacity_mwp_median"])
    return rows


def _coverage_by_buildings(pv: gpd.GeoDataFrame, vida_url: str, bbox: tuple, osm_buildings: Path | None, user_agent: str) -> np.ndarray:
    """Fraction of each installation's area lying on building footprints (VIDA, then OSM buildings as a fallback).

    Area ratios are computed in lon/lat degrees: anisotropic scaling cancels in a ratio of areas over the same small polygon.
    """
    con = duckdb.connect(config={"custom_user_agent": user_agent})
    con.execute("INSTALL httpfs; LOAD httpfs; INSTALL spatial; LOAD spatial;")
    con.execute("CREATE TABLE pv (id INTEGER, g GEOMETRY)")
    ids = np.arange(len(pv))
    con.executemany("INSERT INTO pv VALUES (?, ST_GeomFromWKB(?))", [(int(i), bytes(shapely.to_wkb(geom))) for i, geom in zip(ids, pv.geometry.values)])
    x0, y0, x1, y1 = bbox
    cov = np.zeros(len(pv))

    def run(source_sql: str) -> dict[int, float]:
        q = f"""
            SELECT pv.id, sum(ST_Area(ST_Intersection(pv.g, b.g))) / ST_Area(pv.g) AS frac
            FROM pv JOIN ({source_sql}) b ON ST_Intersects(pv.g, b.g) GROUP BY pv.id, pv.g"""
        return {int(i): float(f) for i, f in con.execute(q).fetchall()}

    vida = f"SELECT geometry AS g FROM read_parquet('{vida_url}') WHERE bbox.xmin < {x1} AND bbox.xmax > {x0} AND bbox.ymin < {y1} AND bbox.ymax > {y0}"
    for i, f in run(vida).items():
        cov[i] = min(1.0, f)
    if osm_buildings is not None and Path(osm_buildings).exists():
        ob = gpd.read_parquet(osm_buildings)
        con.execute("CREATE TABLE ob (g GEOMETRY)")
        con.executemany("INSERT INTO ob VALUES (ST_GeomFromWKB(?))", [(bytes(shapely.to_wkb(geom)),) for geom in ob.geometry.values])
        for i, f in run("SELECT g FROM ob").items():
            cov[i] = max(cov[i], min(1.0, f))
    return cov


def classify_placement(coverage: np.ndarray, tagged_roof: np.ndarray) -> np.ndarray:
    """rooftop: mostly on a footprint or tagged roof; ground: essentially off any footprint and not tagged roof; else uncertain."""
    out = np.full(len(coverage), "uncertain", dtype=object)
    out[(coverage >= 0.5) | tagged_roof] = "rooftop"
    out[(coverage < 0.1) & ~tagged_roof] = "ground"
    return out


def long_axis_bearing_deg(geoms_utm) -> np.ndarray:
    """Bearing (0-180, clockwise from north) of the long side of each outline's minimum rotated rectangle."""
    out = np.zeros(len(geoms_utm))
    for k, g in enumerate(geoms_utm):
        try:
            xs, ys = g.minimum_rotated_rectangle.exterior.coords.xy
            e = [(xs[i + 1] - xs[i], ys[i + 1] - ys[i]) for i in range(2)]
            dx, dy = max(e, key=lambda v: math.hypot(*v))
            out[k] = math.degrees(math.atan2(dx, dy)) % 180.0     # atan2(east, north) = compass bearing
        except Exception:  # noqa: BLE001 - degenerate geometry: leave 0 and flag via NaN below
            out[k] = np.nan
    return out


def compare_with_published(osm: gpd.GeoDataFrame, ref: gpd.GeoDataFrame, name: str, min_overlap_frac: float = 0.05) -> dict:
    """How many polygons of a published inventory have no mapped OSM installation on them (and vice versa)."""
    if ref.empty:
        return {"name": name, "n_reference": 0}
    r = ref.to_crs(EQUAL_AREA)
    o = osm.to_crs(EQUAL_AREA)
    tree = shapely.STRtree(o.geometry.values)
    matched = np.zeros(len(r), dtype=bool)
    for k, geom in enumerate(r.geometry.values):
        for j in tree.query(geom, predicate="intersects"):
            inter = geom.intersection(o.geometry.values[j]).area
            if inter > 0 and (inter / geom.area >= min_overlap_frac or inter / o.geometry.values[j].area >= min_overlap_frac):
                matched[k] = True
                break
    areas = r.area.values
    return {"name": name, "n_reference": int(len(r)), "n_matched_in_osm": int(matched.sum()), "n_not_in_osm": int((~matched).sum()),
            "reference_area_km2": float(areas.sum() / 1e6), "not_in_osm_area_km2": float(areas[~matched].sum() / 1e6),
            "not_in_osm_capacity_mwp_median": float(areas[~matched].sum() * KWP_PER_M2 / 1000.0),
            "median_unmatched_area_m2": float(np.median(areas[~matched])) if (~matched).any() else None, "min_overlap_fraction": min_overlap_frac}


def to_json(obj, path: Path) -> None:
    path.write_text(json.dumps(obj, indent=1, default=lambda o: o.item() if hasattr(o, "item") else str(o)), encoding="utf-8")
