"""CRS helpers and AOI validation.

All metric quantities (areas, setbacks, spacing) are computed in a projected UTM CRS chosen
from the geometry's centroid, never directly on lon/lat coordinates.
"""

from __future__ import annotations

import math
from dataclasses import dataclass

import shapely
from pyproj import Transformer
from shapely.geometry import Polygon, shape
from shapely.ops import transform
from shapely.validation import explain_validity


class AOIError(ValueError):
    """Raised for an AOI that cannot be analysed. The message is safe to show to the user."""


def utm_epsg_for(lon: float, lat: float) -> int:
    """EPSG code of the WGS84 UTM zone containing (lon, lat)."""
    zone = int(math.floor((lon + 180.0) / 6.0) % 60) + 1
    return (32600 if lat >= 0 else 32700) + zone


def _transformer(src: int, dst: int) -> Transformer:
    return Transformer.from_crs(src, dst, always_xy=True)


def to_utm(geom, epsg: int):
    return transform(_transformer(4326, epsg).transform, geom)


def from_utm(geom, epsg: int):
    return transform(_transformer(epsg, 4326).transform, geom)


def area_m2(geom_lonlat, epsg: int | None = None) -> float:
    """Planar area in square metres, measured in UTM (not in degrees)."""
    c = geom_lonlat.centroid
    epsg = epsg or utm_epsg_for(c.x, c.y)
    return float(to_utm(geom_lonlat, epsg).area)


@dataclass(frozen=True)
class ValidAOI:
    polygon: Polygon
    area_km2: float
    utm_epsg: int


def validate_aoi(geojson_geometry: dict, *, max_km2: float, max_vertices: int, min_km2: float = 0.0005) -> ValidAOI:
    """Validate a user-drawn AOI and return it with its metric area.

    Rejects: non-polygons, non-finite or out-of-range coordinates, too many vertices,
    self-intersections, empty/too small and too large areas. Never silently repairs a
    geometry: the user is told what is wrong.
    """
    if not isinstance(geojson_geometry, dict) or geojson_geometry.get("type") != "Polygon":
        raise AOIError("The area of interest must be a single GeoJSON Polygon.")
    coords = geojson_geometry.get("coordinates")
    if not coords or not isinstance(coords, list):
        raise AOIError("The polygon has no coordinates.")
    nverts = sum(len(r) for r in coords)
    if nverts > max_vertices:
        raise AOIError(f"The polygon has {nverts} vertices; the limit is {max_vertices}.")
    try:
        poly = shape(geojson_geometry)
    except Exception as exc:  # noqa: BLE001 - shapely raises several types for bad rings
        raise AOIError(f"The polygon is malformed: {exc}") from exc
    if not isinstance(poly, Polygon) or poly.is_empty:
        raise AOIError("The polygon is empty.")
    minx, miny, maxx, maxy = poly.bounds
    if not all(math.isfinite(v) for v in (minx, miny, maxx, maxy)):
        raise AOIError("The polygon contains non-finite coordinates.")
    if minx < -180 or maxx > 180 or miny < -90 or maxy > 90:
        raise AOIError("Coordinates must be longitude/latitude in degrees (EPSG:4326).")
    if not shapely.is_valid(poly):
        raise AOIError(f"The polygon is not valid ({explain_validity(poly)}). Redraw it without crossing edges.")
    c = poly.centroid
    epsg = utm_epsg_for(c.x, c.y)
    km2 = area_m2(poly, epsg) / 1e6
    if km2 < min_km2:
        raise AOIError(f"The area is {km2 * 1e6:.0f} m2, which is too small to analyse.")
    if km2 > max_km2:
        raise AOIError(f"The area is {km2:.1f} km2; the limit is {max_km2:g} km2. Draw a smaller area.")
    return ValidAOI(polygon=poly, area_km2=km2, utm_epsg=epsg)
