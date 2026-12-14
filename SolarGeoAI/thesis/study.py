"""Study area (proposal 5.2, scoped to Islamabad) and shared paths.

The study box is the Islamabad urban core covered by the Sentinel-2 composites (~230 km2): dense sectors (F/G/I), the Blue Area
commercial strip, industrial I-9/I-10, and the Margalla foothills for the mountainous-terrain addition.
"""

from __future__ import annotations

import json
import os
import uuid
from pathlib import Path

from shapely.geometry import box, mapping
from sqlalchemy import text

from backend.app.core.db import get_engine

BBOX = (72.965, 33.645, 73.18, 33.75)  # lon/lat, same grid as the Phase 4 composite
EPSG = 32643
DATA = Path(os.environ.get("SGAI_DATA", "C:/sgai/data"))
OUT = DATA / "thesis"
OUT.mkdir(parents=True, exist_ok=True)
NAME = "Thesis study area (Islamabad core)"
QUARTERS = [f"{y}Q{q}" for y in range(2018, 2026) for q in range(1, 5)]
# extension used by change-point dating so that 2025 installations are followed by >= 2 observed quarters (imagery to Sep 2026)
QUARTERS_EXT = QUARTERS + ["2026Q1", "2026Q2", "2026Q3"]


def quarter_range(q: str) -> str:
    y, n = int(q[:4]), int(q[-1])
    start = {1: "01-01", 2: "04-01", 3: "07-01", 4: "10-01"}[n]
    end = {1: "03-31", 2: "06-30", 3: "09-30", 4: "12-31"}[n]
    return f"{y}-{start}/{y}-{end}"


def study_area_id() -> int:
    """The study area row (kind 'preset'), created on first use."""
    with get_engine().begin() as c:
        r = c.execute(text("SELECT id FROM study_areas WHERE name=:n"), {"n": NAME}).first()
        if r:
            return int(r[0])
        g = json.dumps(mapping(box(*BBOX)))
        return int(c.execute(text(
            "INSERT INTO study_areas (name, kind, geom, area_km2, utm_epsg) VALUES (:n, 'preset', ST_SetSRID(ST_GeomFromGeoJSON(:g),4326), "
            "ST_Area(ST_Transform(ST_SetSRID(ST_GeomFromGeoJSON(:g),4326), 32643))/1e6, 32643) RETURNING id"), {"n": NAME, "g": g}).scalar())


def ensure_buildings() -> dict:
    """Load every VIDA (+OSM gap-fill) footprint in the study box through the same pipeline as user AOIs."""
    from backend.app.services.buildings import acquire_buildings, create_job, get_job
    sid = study_area_id()
    jid = create_job(sid, "acquire_buildings")
    acquire_buildings(jid, sid)
    j = get_job(jid)
    if j["status"] != "succeeded":
        raise RuntimeError(j.get("error"))
    return j["result"]


if __name__ == "__main__":
    print(json.dumps(ensure_buildings(), indent=1, default=str))
