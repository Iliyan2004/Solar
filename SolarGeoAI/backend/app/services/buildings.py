"""AOI storage, tiled building acquisition into PostGIS, and building statistics."""

from __future__ import annotations

import json
import logging
import math
import traceback
from datetime import datetime, timezone
from uuid import UUID

import shapely
from psycopg2.extras import execute_values
from shapely.geometry import box, mapping
from sqlalchemy import text

from backend.app.core.config import get_settings
from backend.app.core.db import get_engine
from geospatial.acquisition.regions import REGIONS, region_polygon
from geospatial.acquisition.osm_buildings import OsmBuildingSource
from geospatial.acquisition.vida import VidaSource
from geospatial.buildings.processing import clean_buildings
from geospatial.utilities.geo import AOIError, ValidAOI, validate_aoi

log = logging.getLogger(__name__)

TILE_DEG = 0.02
SOURCE_KEY = "vida_pak+osm"   # tiles fetched with both sources; older "vida_pak" tiles are re-fetched to add the OSM gap-fill
PROCESSING_VERSION = "buildings-1.1"


def tiles_for_bounds(xmin: float, ymin: float, xmax: float, ymax: float) -> list[tuple[int, int]]:
    return [
        (tx, ty)
        for tx in range(math.floor(xmin / TILE_DEG), math.floor(xmax / TILE_DEG) + 1)
        for ty in range(math.floor(ymin / TILE_DEG), math.floor(ymax / TILE_DEG) + 1)
    ]


def check_in_region(aoi: ValidAOI, region_key: str = "islamabad", min_inside: float = 0.9) -> None:
    """The AOI must lie (at least `min_inside` of its area) within the supported region."""
    s = get_settings()
    region = REGIONS[region_key]
    poly = region_polygon(region, s.data_dir, s.user_agent)
    inside = aoi.polygon.intersection(poly).area / aoi.polygon.area
    if inside < min_inside:
        raise AOIError(
            f"Only {inside:.0%} of the area lies inside {region.name}, the currently supported region. "
            "Draw the area inside the region boundary."
        )


def create_aoi(name: str | None, geometry: dict, region_key: str = "islamabad") -> dict:
    s = get_settings()
    aoi = validate_aoi(geometry, max_km2=s.max_aoi_km2, max_vertices=s.max_aoi_vertices)
    check_in_region(aoi, region_key)
    with get_engine().begin() as conn:
        row = conn.execute(
            text(
                "INSERT INTO study_areas (name, kind, geom, area_km2, utm_epsg) "
                "VALUES (:n, 'user_aoi', ST_SetSRID(ST_GeomFromGeoJSON(:g), 4326), :a, :e) RETURNING id"
            ),
            {"n": name or "Area of interest", "g": json.dumps(mapping(aoi.polygon)), "a": aoi.area_km2, "e": aoi.utm_epsg},
        ).one()
    return get_aoi(row[0])


def get_aoi(aoi_id: int) -> dict | None:
    with get_engine().connect() as conn:
        r = conn.execute(
            text("SELECT id, name, kind, area_km2, utm_epsg, created_at, ST_AsGeoJSON(geom)::json AS geometry "
                 "FROM study_areas WHERE id = :i"),
            {"i": aoi_id},
        ).mappings().first()
    return dict(r) if r else None


# ---------------------------------------------------------------- jobs

def create_job(aoi_id: int, kind: str, params: dict | None = None) -> UUID:
    with get_engine().begin() as conn:
        return conn.execute(
            text("INSERT INTO analysis_jobs (study_area_id, kind, status, params) VALUES (:a, :k, 'queued', CAST(:p AS jsonb)) RETURNING id"),
            {"a": aoi_id, "k": kind, "p": json.dumps(params or {})},
        ).scalar_one()


def update_job(job_id: UUID, **fields) -> None:
    sets = ", ".join(f"{k} = :{k}" if k != "result" else "result = CAST(:result AS jsonb)" for k in fields)
    if "result" in fields:
        fields["result"] = json.dumps(fields["result"])
    with get_engine().begin() as conn:
        conn.execute(text(f"UPDATE analysis_jobs SET {sets} WHERE id = :id"), {**fields, "id": job_id})


def get_job(job_id: UUID) -> dict | None:
    with get_engine().connect() as conn:
        r = conn.execute(
            text("SELECT id, study_area_id, kind, status, progress, message, result, error, attempts, "
                 "created_at, started_at, finished_at FROM analysis_jobs WHERE id = :i"),
            {"i": job_id},
        ).mappings().first()
    return dict(r) if r else None


def fail_orphaned_jobs() -> int:
    """Jobs left 'running' by a previous server process can never finish: mark them failed."""
    with get_engine().begin() as conn:
        return conn.execute(
            text("UPDATE analysis_jobs SET status='failed', error='server restarted while the job was running', "
                 "finished_at=now() WHERE status IN ('queued','running')")
        ).rowcount


# ---------------------------------------------------------------- acquisition

def acquire_buildings(job_id: UUID, aoi_id: int) -> None:
    """Background job: make sure every tile touching the AOI is in PostGIS."""
    s = get_settings()
    update_job(job_id, status="running", started_at=datetime.now(timezone.utc), progress=0.02,
               message="Checking which tiles are already stored", attempts=1)
    try:
        aoi = get_aoi(aoi_id)
        if aoi is None:
            raise RuntimeError(f"AOI {aoi_id} does not exist")
        poly = shapely.from_geojson(json.dumps(aoi["geometry"]))
        wanted = [
            t for t in tiles_for_bounds(*poly.bounds) if box(t[0] * TILE_DEG, t[1] * TILE_DEG, (t[0] + 1) * TILE_DEG, (t[1] + 1) * TILE_DEG).intersects(poly)
        ]
        with get_engine().connect() as conn:
            have = {(r[0], r[1]) for r in conn.execute(text("SELECT tile_x, tile_y FROM acquisition_tiles WHERE source = :s"), {"s": SOURCE_KEY})}
        missing = [t for t in wanted if t not in have]
        result: dict = {"tiles_needed": len(wanted), "tiles_fetched": len(missing), "cache_hits": len(wanted) - len(missing)}

        if missing:
            xs = [t[0] for t in missing]
            ys = [t[1] for t in missing]
            bx = (min(xs) * TILE_DEG, min(ys) * TILE_DEG, (max(xs) + 1) * TILE_DEG, (max(ys) + 1) * TILE_DEG)
            update_job(job_id, progress=0.1, message="Reading building footprints from VIDA Open Buildings")
            src = VidaSource("PAK", s.user_agent)
            raw = src.fetch_bbox(*bx)
            update_job(job_id, progress=0.4, message="Reading OpenStreetMap buildings (gap fill)")
            osm_src = OsmBuildingSource(s.data_dir / "inventories" / "osm_pakistan_latest.osm.pbf", region_polygon(REGIONS["islamabad"], s.data_dir, s.user_agent),
                                        s.data_dir / "inventories" / "osm_buildings_ict_raw.parquet")
            osm_rows = osm_src.fetch_bbox(*bx) if osm_src.pbf.exists() else []
            update_job(job_id, progress=0.5, message=f"Cleaning {len(raw.rows)} VIDA + {len(osm_rows)} OSM footprints")
            cleaned, stats = clean_buildings(raw.rows + osm_rows)
            result["cleaning"] = stats.asdict()
            update_job(job_id, progress=0.7, message=f"Storing {len(cleaned)} buildings in PostGIS")
            prov = json.dumps({"dataset": "VIDA Open Buildings (Google + Microsoft)", "url": raw.source_url,
                               "retrieved_at": datetime.now(timezone.utc).isoformat(), "processing": PROCESSING_VERSION,
                               "bbox": bx})
            osm_prov = json.dumps({"dataset": "OpenStreetMap (ODbL) via Geofabrik Pakistan extract", "snapshot": osm_src.snapshot_date if osm_rows else None,
                                   "retrieved_at": datetime.now(timezone.utc).isoformat(), "processing": PROCESSING_VERSION,
                                   "role": "gap fill where VIDA footprints cover <= 50% of the OSM building"})
            n_ins = _insert_buildings(cleaned, prov, osm_prov)
            tile_counts: dict[tuple[int, int], int] = {t: 0 for t in missing}
            for b in cleaned:
                key = (math.floor(b["centroid"].x / TILE_DEG), math.floor(b["centroid"].y / TILE_DEG))
                if key in tile_counts:
                    tile_counts[key] += 1
            with get_engine().begin() as conn:
                for (tx, ty), n in tile_counts.items():
                    conn.execute(
                        text("INSERT INTO acquisition_tiles (source, tile_x, tile_y, n_buildings, source_url) "
                             "VALUES (:s,:x,:y,:n,:u) ON CONFLICT DO NOTHING"),
                        {"s": SOURCE_KEY, "x": tx, "y": ty, "n": n, "u": raw.source_url},
                    )
            result["inserted_new_buildings"] = n_ins
        result["stats"] = aoi_building_stats(aoi_id)
        update_job(job_id, status="succeeded", progress=1.0, message="Buildings ready", result=result,
                   finished_at=datetime.now(timezone.utc))
    except Exception as exc:  # noqa: BLE001 - reported to the user with the cause, never swallowed
        log.error("acquire_buildings failed: %s", traceback.format_exc())
        update_job(job_id, status="failed", error=f"{type(exc).__name__}: {exc}", finished_at=datetime.now(timezone.utc))


def _insert_buildings(buildings: list[dict], provenance: str, osm_provenance: str | None = None) -> int:
    if not buildings:
        return 0
    rows = [
        (b["building_id"], b["source"], shapely.to_wkb(b["geom"]), b["area_m2"], shapely.to_wkb(b["centroid"]),
         b["confidence"], osm_provenance if b["source"] == "osm" and osm_provenance else provenance, json.dumps(b.get("attributes") or {}))
        for b in buildings
    ]
    raw = get_engine().raw_connection()
    try:
        with raw.cursor() as cur:
            cur.execute("SELECT count(*) FROM buildings")
            before = cur.fetchone()[0]
            execute_values(
                cur,
                "INSERT INTO buildings (building_id, source, geom, area_m2, centroid, confidence, provenance, attributes) VALUES %s "
                "ON CONFLICT (building_id) DO NOTHING",
                rows,
                template="(%s, %s, ST_SetSRID(ST_GeomFromWKB(%s),4326), %s, ST_SetSRID(ST_GeomFromWKB(%s),4326), %s, %s::jsonb, %s::jsonb)",
                page_size=5000,
            )
            cur.execute("SELECT count(*) FROM buildings")
            n = cur.fetchone()[0] - before  # execute_values pages, so rowcount only covers the last page
        raw.commit()
        return n
    finally:
        raw.close()


# ---------------------------------------------------------------- statistics

def aoi_building_stats(aoi_id: int) -> dict:
    """Counts and areas computed from the stored geometries that intersect the AOI."""
    with get_engine().connect() as conn:
        r = conn.execute(
            text(
                """
                SELECT count(*) AS n, COALESCE(sum(b.area_m2), 0) AS total_area_m2,
                       COALESCE(avg(b.area_m2), 0) AS mean_area_m2,
                       COALESCE(percentile_cont(0.5) WITHIN GROUP (ORDER BY b.area_m2), 0) AS median_area_m2,
                       count(*) FILTER (WHERE b.area_m2 < 20) AS n_lt_20,
                       count(*) FILTER (WHERE b.area_m2 >= 20 AND b.area_m2 < 50) AS n_20_50,
                       count(*) FILTER (WHERE b.area_m2 >= 50 AND b.area_m2 < 100) AS n_50_100,
                       count(*) FILTER (WHERE b.area_m2 >= 100 AND b.area_m2 < 400) AS n_100_400,
                       count(*) FILTER (WHERE b.area_m2 >= 400) AS n_ge_400
                FROM buildings b JOIN study_areas a ON ST_Intersects(b.geom, a.geom) WHERE a.id = :i
                """
            ),
            {"i": aoi_id},
        ).mappings().one()
        by_source = {
            row[0]: row[1]
            for row in conn.execute(
                text("SELECT b.source, count(*) FROM buildings b JOIN study_areas a ON ST_Intersects(b.geom, a.geom) "
                     "WHERE a.id = :i GROUP BY b.source"),
                {"i": aoi_id},
            )
        }
        area_km2 = conn.execute(text("SELECT area_km2 FROM study_areas WHERE id=:i"), {"i": aoi_id}).scalar_one()
    return {
        "selected_area_km2": float(area_km2),
        "n_buildings": int(r["n"]),
        "total_footprint_area_m2": float(r["total_area_m2"]),
        "mean_footprint_area_m2": float(r["mean_area_m2"]),
        "median_footprint_area_m2": float(r["median_area_m2"]),
        "by_source": by_source,
        "size_classes": {
            "lt_20_m2": int(r["n_lt_20"]), "20_50_m2": int(r["n_20_50"]), "50_100_m2": int(r["n_50_100"]),
            "100_400_m2": int(r["n_100_400"]), "ge_400_m2": int(r["n_ge_400"]),
        },
        "buildings_per_km2": float(r["n"]) / float(area_km2),
        "footprint_coverage_fraction": float(r["total_area_m2"]) / (float(area_km2) * 1e6),
    }


def aoi_is_acquired(aoi_id: int) -> bool:
    """True when every tile touching the AOI has been fetched."""
    aoi = get_aoi(aoi_id)
    if aoi is None:
        return False
    poly = shapely.from_geojson(json.dumps(aoi["geometry"]))
    wanted = [t for t in tiles_for_bounds(*poly.bounds)
              if box(t[0] * TILE_DEG, t[1] * TILE_DEG, (t[0] + 1) * TILE_DEG, (t[1] + 1) * TILE_DEG).intersects(poly)]
    with get_engine().connect() as conn:
        have = {(r[0], r[1]) for r in conn.execute(text("SELECT tile_x, tile_y FROM acquisition_tiles WHERE source=:s"), {"s": SOURCE_KEY})}
    return all(t in have for t in wanted)
