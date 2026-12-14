"""OpenStreetMap building footprints from the Geofabrik Pakistan extract, clipped to a region.

OSM building coverage in Pakistan is uneven (mapped by volunteers), and many OSM polygons are whole blocks or
compounds rather than single roofs. It is therefore used only to FILL GAPS where VIDA has no footprint
(see geospatial/buildings/processing.py), and its descriptive tags are kept. License: ODbL.
"""

from __future__ import annotations

import json
import logging
import re
from datetime import datetime, timezone
from pathlib import Path

import geopandas as gpd
import shapely

log = logging.getLogger(__name__)
_TAG = re.compile(r'"((?:[^"\\]|\\.)*)"=>"((?:[^"\\]|\\.)*)"')


def _tags(s: str | None) -> dict[str, str]:
    return {k: v for k, v in _TAG.findall(s)} if isinstance(s, str) else {}


def _num(v: str | None) -> float | None:
    try:
        return float(str(v).replace("m", "").strip())
    except (TypeError, ValueError):
        return None


class OsmBuildingSource:
    """Lazy, cached per-region extract (parquet) with bbox queries."""

    def __init__(self, pbf: Path, region_polygon, cache: Path):
        self.pbf, self.region, self.cache = Path(pbf), region_polygon, Path(cache)
        self._gdf: gpd.GeoDataFrame | None = None

    @property
    def snapshot_date(self) -> str:
        return datetime.fromtimestamp(self.pbf.stat().st_mtime, timezone.utc).date().isoformat()

    def _load(self) -> gpd.GeoDataFrame:
        if self._gdf is not None:
            return self._gdf
        if not self.cache.exists():
            log.info("Extracting OSM buildings from %s", self.pbf)
            g = gpd.read_file(self.pbf, sql="SELECT osm_id, osm_way_id, building, name, other_tags FROM multipolygons WHERE building IS NOT NULL",
                              sql_dialect="OGRSQL", bbox=tuple(self.region.bounds), engine="pyogrio")
            g = g[g.intersects(self.region)].copy()
            g.to_parquet(self.cache)
        self._gdf = gpd.read_parquet(self.cache)
        self._gdf.sindex  # build the spatial index once
        return self._gdf

    def fetch_bbox(self, xmin: float, ymin: float, xmax: float, ymax: float) -> list[dict]:
        g = self._load()
        sub = g.iloc[g.sindex.query(shapely.box(xmin, ymin, xmax, ymax), predicate="intersects")]
        rows = []
        for r in sub.itertuples():
            t = _tags(r.other_tags)
            osm_id = r.osm_way_id if r.osm_way_id not in (None, "") and str(r.osm_way_id) != "nan" else r.osm_id
            rows.append({
                "source": "osm", "confidence": None, "source_area_m2": None, "geom": r.geometry,
                "attributes": {k: v for k, v in {
                    "osm_id": str(osm_id), "building": r.building, "name": r.name if isinstance(r.name, str) else None,
                    "levels": _num(t.get("building:levels")), "height_m": _num(t.get("height")), "roof_shape": t.get("roof:shape"),
                    "dataset": "OpenStreetMap (ODbL) via Geofabrik extract", "snapshot": self.snapshot_date,
                }.items() if v is not None},
            })
        log.info("OSM buildings bbox (%.4f,%.4f,%.4f,%.4f): %d", xmin, ymin, xmax, ymax, len(rows))
        return rows
