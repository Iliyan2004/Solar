"""Hand-mapped solar PV from OpenStreetMap (Geofabrik Pakistan extract), clipped to a region.

Why the extract and not Overpass: the public Overpass servers timed out from this machine, and an
extract is a dated, reproducible snapshot. The extract's timestamp is recorded in provenance.

OSM solar is INCOMPLETE: an unmapped building is NOT a confirmed negative. These features are
observations of mapped PV, not an inventory. Outlines are often roof outlines or site perimeters,
not module footprints, so area-to-capacity conversion carries a wide uncertainty.
"""

from __future__ import annotations

import json
import re
from pathlib import Path

import geopandas as gpd
import numpy as np
import shapely
from shapely.geometry import LineString, Polygon
from shapely.ops import unary_union

from geospatial.utilities.geo import to_utm

_TAG = re.compile(r'"((?:[^"\\]|\\.)*)"=>"((?:[^"\\]|\\.)*)"')
SOLAR_SQL = ("other_tags LIKE '%\"generator:source\"=>\"solar\"%' OR other_tags LIKE '%\"plant:source\"=>\"solar\"%'")


def parse_tags(s: str | None) -> dict[str, str]:
    return {k: v for k, v in _TAG.findall(s or "")}


def extract(pbf: Path, region_polygon, out_geojson: Path) -> dict:
    """Read solar features inside the region from the PBF, close ways into polygons, merge overlaps.

    Returns counts of every step so nothing is silently dropped.
    """
    parts = []
    for layer in ("points", "lines", "multipolygons"):
        g = gpd.read_file(pbf, sql=f"SELECT osm_id, other_tags FROM {layer} WHERE {SOLAR_SQL}", sql_dialect="OGRSQL",
                          bbox=tuple(region_polygon.bounds), engine="pyogrio")
        g["osm_layer"] = layer
        parts.append(g)
    g = gpd.GeoDataFrame(gpd.pd.concat(parts, ignore_index=True), crs=4326)
    g = g[g.intersects(region_polygon)].copy()
    stats = {"raw_features": len(g), "by_layer": g["osm_layer"].value_counts().to_dict()}

    polys, ids, tags = [], [], []
    n_open = n_points = 0
    for geom, oid, ot in zip(g.geometry, g["osm_id"], g["other_tags"]):
        t = parse_tags(ot)
        if t.get("generator:method") in ("thermal",) or t.get("generator:type") == "solar_thermal_collector" or "solar_thermal" in ot:
            stats["dropped_solar_thermal"] = stats.get("dropped_solar_thermal", 0) + 1
            continue
        if geom.geom_type == "Point":
            n_points += 1
            continue
        if geom.geom_type == "LineString":
            if len(geom.coords) >= 4 and geom.is_closed:
                geom = Polygon(geom)
            else:
                n_open += 1
                continue
        if not geom.is_valid:
            geom = shapely.make_valid(geom)
        for p in getattr(geom, "geoms", [geom]):
            if p.geom_type == "Polygon" and not p.is_empty:
                polys.append(p)
                ids.append(str(oid))
                tags.append(t)
    stats.update({"point_features_not_areas": n_points, "open_lines_dropped": n_open, "polygons": len(polys)})

    # Merge overlapping/touching outlines (nested plant + generator ways, duplicate mapping) into one installation.
    gdf = gpd.GeoDataFrame({"osm_id": ids, "tags": [json.dumps(t) for t in tags]}, geometry=polys, crs=4326)
    tree = shapely.STRtree(gdf.geometry.values)
    left, right = tree.query(gdf.geometry.values, predicate="intersects")
    parent = list(range(len(gdf)))

    def find(i):
        while parent[i] != i:
            parent[i] = parent[parent[i]]
            i = parent[i]
        return i

    for a, b in zip(left, right):
        ra, rb = find(a), find(b)
        if ra != rb:
            parent[ra] = rb
    groups: dict[int, list[int]] = {}
    for i in range(len(gdf)):
        groups.setdefault(find(i), []).append(i)
    rows = []
    for members in groups.values():
        u = unary_union([gdf.geometry.iloc[i] for i in members])
        for p in getattr(u, "geoms", [u]):
            tg = [json.loads(gdf["tags"].iloc[i]) for i in members]
            rows.append({"osm_ids": ",".join(gdf["osm_id"].iloc[i] for i in members), "n_merged": len(members),
                         "location_roof": any(t.get("location") == "roof" or t.get("building") for t in tg),
                         "capacity_tag": next((t.get("generator:output:electricity") for t in tg if re.search(r"\d", t.get("generator:output:electricity", ""))), None),
                         "operator": next((t.get("operator") for t in tg if t.get("operator")), None), "geometry": p})
    out = gpd.GeoDataFrame(rows, crs=4326)
    stats["installations_after_merge"] = len(out)
    stats["with_numeric_capacity_tag"] = int(out["capacity_tag"].notna().sum())
    out.to_file(out_geojson, driver="GeoJSON")
    return stats


def installation_area_m2(geom, epsg: int) -> float:
    return float(to_utm(geom, epsg).area)
