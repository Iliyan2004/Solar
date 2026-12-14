"""VIDA Open Buildings (Google + Microsoft) windowed reader.

Source: https://source.coop/vida/google-microsoft-open-buildings (GeoParquet, one file per
country). Only the requested bounding box is read, through HTTP range requests, so a small AOI
never downloads the 9 GB national file. License: see docs/DATA_SOURCES.md.
"""

from __future__ import annotations

import logging
from dataclasses import dataclass

import duckdb
import shapely
from shapely import wkb
from tenacity import retry, stop_after_attempt, wait_exponential

log = logging.getLogger(__name__)

BASE = "https://data.source.coop/vida/google-microsoft-open-buildings/geoparquet/by_country"


def country_url(iso3: str) -> str:
    return f"{BASE}/country_iso={iso3.upper()}/{iso3.upper()}.parquet"


@dataclass
class RawBuildings:
    rows: list[dict]
    source_url: str


class VidaSource:
    """Reads VIDA footprints intersecting a lon/lat bounding box."""

    def __init__(self, iso3: str = "PAK", user_agent: str = "SolarGeoAI/0.1"):
        self.iso3 = iso3.upper()
        self.url = country_url(self.iso3)
        # In-memory database (RAM first, no temp files); the user agent is a connect-time option.
        self._con = duckdb.connect(config={"custom_user_agent": user_agent})
        self._con.execute("INSTALL httpfs; LOAD httpfs; INSTALL spatial; LOAD spatial;")
        self._con.execute("SET enable_http_metadata_cache=true")
        self._con.execute("SET parquet_metadata_cache=true")

    @retry(stop=stop_after_attempt(4), wait=wait_exponential(multiplier=2, min=2, max=30), reraise=True)
    def fetch_bbox(self, xmin: float, ymin: float, xmax: float, ymax: float) -> RawBuildings:
        """All footprints whose bounding box overlaps the box (overlap, not containment, so
        buildings crossing the edge are included)."""
        sql = f"""
            SELECT bf_source, confidence, area_in_meters, ST_AsWKB(geometry) AS wkb
            FROM read_parquet('{self.url}')
            WHERE bbox.xmin < ? AND bbox.xmax > ? AND bbox.ymin < ? AND bbox.ymax > ?
        """
        res = self._con.execute(sql, [xmax, xmin, ymax, ymin]).fetchall()
        rows = []
        for source, conf, area, blob in res:
            geom = wkb.loads(bytes(blob))
            rows.append({"source": source, "confidence": conf, "source_area_m2": area, "geom": geom})
        log.info("VIDA %s bbox (%.4f,%.4f,%.4f,%.4f): %d footprints", self.iso3, xmin, ymin, xmax, ymax, len(rows))
        return RawBuildings(rows=rows, source_url=self.url)


def stable_building_id(source: str, geom) -> str:
    """Deterministic ID from the source and a 1e-7 degree (about 1 cm) snapped geometry.

    VIDA's `boundary_id` column is a region code shared by every building, so it cannot be used.
    """
    snapped = shapely.set_precision(geom, 1e-7)
    import hashlib

    return f"{source}:{hashlib.md5(snapped.wkb).hexdigest()[:16]}"
