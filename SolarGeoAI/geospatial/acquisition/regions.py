"""Supported analysis regions, from geoBoundaries (administrative boundaries).

Initial coverage is Islamabad Capital Territory. A new region is one entry in REGIONS: the
building source (ISO3 for VIDA), the geoBoundaries level and the shape name.
Boundary file: geoBoundaries gbOpen PAK ADM1 release 9469f09 (year represented 2019).
"""

from __future__ import annotations

import json
import logging
from dataclasses import dataclass
from pathlib import Path

import geopandas as gpd
import httpx
from shapely.geometry import shape, mapping

log = logging.getLogger(__name__)

GB_RELEASE = "9469f09"


@dataclass(frozen=True)
class Region:
    key: str
    name: str
    iso3: str
    adm_level: str
    shape_name: str
    boundary_url: str
    utm_epsg: int


REGIONS: dict[str, Region] = {
    "islamabad": Region(
        key="islamabad",
        name="Islamabad Capital Territory",
        iso3="PAK",
        adm_level="ADM1",
        shape_name="Islamabad Capital Territory",
        boundary_url=f"https://github.com/wmgeolab/geoBoundaries/raw/{GB_RELEASE}/releaseData/gbOpen/PAK/ADM1/geoBoundaries-PAK-ADM1.geojson",
        utm_epsg=32643,
    )
}


def region_polygon(region: Region, data_dir: Path, user_agent: str = "SolarGeoAI/0.1"):
    """Shapely geometry of the region (downloads and caches the boundary on first use)."""
    cache = data_dir / "regions" / f"{region.key}.geojson"
    if not cache.exists():
        cache.parent.mkdir(parents=True, exist_ok=True)
        log.info("Downloading %s", region.boundary_url)
        r = httpx.get(region.boundary_url, headers={"User-Agent": user_agent}, follow_redirects=True, timeout=120)
        r.raise_for_status()
        gdf = gpd.read_file(r.text)
        sel = gdf[gdf["shapeName"] == region.shape_name]
        if sel.empty:
            raise RuntimeError(f"{region.shape_name!r} not found in {region.boundary_url}")
        cache.write_text(json.dumps({"type": "Feature", "properties": {"name": region.name, "source": region.boundary_url},
                                     "geometry": mapping(sel.geometry.iloc[0])}), encoding="utf-8")
    return shape(json.loads(cache.read_text(encoding="utf-8"))["geometry"])
