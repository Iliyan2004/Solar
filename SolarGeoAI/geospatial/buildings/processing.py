"""Cleaning and merging of raw building footprints from several sources.

Steps: geometry validation (repairs counted), metric areas in UTM, exact-duplicate removal, overlap
resolution, and OSM gap-filling. Nothing is repaired or dropped silently: every count is returned.

Source priority (documented, not neutral): VIDA footprints are imagery-derived per building and are kept
whenever they exist. An OpenStreetMap building is added only where VIDA does not already cover it:
it is dropped if more than OSM_COVERED_DROP_FRACTION of its area lies inside the union of VIDA footprints.
Within VIDA (Google vs Microsoft) and within OSM, the smaller of two heavily overlapping footprints is dropped.
"""

from __future__ import annotations

from dataclasses import dataclass, field

import numpy as np
import shapely
from shapely import STRtree
from shapely.geometry import MultiPolygon, Polygon
from shapely.validation import make_valid

from geospatial.acquisition.vida import stable_building_id
from geospatial.utilities.geo import to_utm, utm_epsg_for

OVERLAP_DROP_FRACTION = 0.5       # same-priority sources: drop the smaller if >50% of it lies inside the other
OSM_COVERED_DROP_FRACTION = 0.5   # OSM building dropped if >50% of its area is covered by VIDA footprints


@dataclass
class CleanStats:
    n_input: int = 0
    n_invalid_repaired: int = 0
    n_dropped_not_polygon: int = 0
    n_dropped_empty: int = 0
    n_exact_duplicates: int = 0
    n_overlap_dropped: int = 0
    n_osm_input: int = 0
    n_osm_dropped_covered_by_vida: int = 0
    n_osm_kept: int = 0
    n_output: int = 0
    notes: list[str] = field(default_factory=list)

    def asdict(self) -> dict:
        return {k: v for k, v in self.__dict__.items()}


def _polygons(geom) -> list[Polygon]:
    if isinstance(geom, Polygon):
        return [geom]
    if isinstance(geom, MultiPolygon):
        return list(geom.geoms)
    if hasattr(geom, "geoms"):
        out: list[Polygon] = []
        for g in geom.geoms:
            out += _polygons(g)
        return out
    return []


def source_name(src: str) -> str:
    return "osm" if src == "osm" else f"vida_{src}"


def _resolve_pairwise(idx: np.ndarray, utm: list, areas: np.ndarray, keep: np.ndarray) -> int:
    """Within one priority class: drop the smaller footprint of each heavily overlapping pair."""
    if len(idx) < 2:
        return 0
    sub = [utm[i] for i in idx]
    tree = STRtree(sub)
    a, b = tree.query(sub, predicate="intersects")
    dropped = 0
    for p, q in zip(a, b):
        if p >= q:
            continue
        i, j = idx[p], idx[q]
        if not keep[i] or not keep[j]:
            continue
        inter = utm[i].intersection(utm[j]).area
        small = i if areas[i] <= areas[j] else j
        if areas[small] > 0 and inter / areas[small] > OVERLAP_DROP_FRACTION:
            keep[small] = False
            dropped += 1
    return dropped


def clean_buildings(raw_rows: list[dict]) -> tuple[list[dict], CleanStats]:
    """raw rows: {source: google|microsoft|osm, confidence, geom, optional attributes}.

    Returns dicts with: building_id, source, confidence, geom, area_m2, centroid, attributes.
    """
    st = CleanStats(n_input=len(raw_rows))
    staged: list[dict] = []
    for r in raw_rows:
        g = r["geom"]
        if g is None or g.is_empty:
            st.n_dropped_empty += 1
            continue
        if not g.is_valid:
            g = make_valid(g)
            st.n_invalid_repaired += 1
        polys = [p for p in _polygons(g) if not p.is_empty and p.area > 0]
        if not polys:
            st.n_dropped_not_polygon += 1
            continue
        for p in polys:  # a multipart or repaired geometry becomes several buildings
            staged.append({**r, "geom": p})
    if not staged:
        return [], st

    c = staged[0]["geom"].centroid
    epsg = utm_epsg_for(c.x, c.y)
    utm = [to_utm(s["geom"], epsg) for s in staged]
    areas = np.array([u.area for u in utm])
    is_osm = np.array([s["source"] == "osm" for s in staged])
    st.n_osm_input = int(is_osm.sum())

    seen: set[str] = set()
    keep = np.ones(len(staged), dtype=bool)
    for i, s in enumerate(staged):
        s["building_id"] = stable_building_id(s["source"], s["geom"])
        if s["building_id"] in seen:
            keep[i] = False
            st.n_exact_duplicates += 1
        seen.add(s["building_id"])

    vida_idx = np.where(~is_osm & keep)[0]
    osm_idx = np.where(is_osm & keep)[0]
    st.n_overlap_dropped += _resolve_pairwise(vida_idx, utm, areas, keep)
    st.n_overlap_dropped += _resolve_pairwise(osm_idx, utm, areas, keep)

    # OSM gap-fill: drop an OSM building mostly covered by VIDA footprints.
    live_vida = np.where(~is_osm & keep)[0]
    if len(live_vida) and len(osm_idx):
        vgeoms = [utm[i] for i in live_vida]
        vtree = STRtree(vgeoms)
        for i in osm_idx:
            if not keep[i]:
                continue
            hits = vtree.query(utm[i], predicate="intersects")
            if len(hits) == 0:
                continue
            covered = shapely.union_all([vgeoms[h] for h in hits]).intersection(utm[i]).area
            if areas[i] > 0 and covered / areas[i] > OSM_COVERED_DROP_FRACTION:
                keep[i] = False
                st.n_osm_dropped_covered_by_vida += 1
    st.n_osm_kept = int((is_osm & keep).sum())

    out: list[dict] = []
    for i, s in enumerate(staged):
        if not keep[i]:
            continue
        out.append(
            {
                "building_id": s["building_id"],
                "source": source_name(s["source"]),
                "confidence": s.get("confidence"),
                "geom": s["geom"],
                "area_m2": float(areas[i]),
                "centroid": shapely.centroid(s["geom"]),
                "attributes": s.get("attributes") or {},
            }
        )
    st.n_output = len(out)
    return out, st
