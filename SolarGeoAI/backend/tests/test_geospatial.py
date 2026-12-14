"""Unit tests for AOI validation, CRS handling and building cleaning (no network, no database)."""

import math

import pytest
from shapely.geometry import Polygon, box

from geospatial.buildings.processing import clean_buildings
from geospatial.utilities.geo import AOIError, area_m2, to_utm, utm_epsg_for, validate_aoi

# 0.01 deg square near Islamabad
SQ = {"type": "Polygon", "coordinates": [[[72.98, 33.68], [72.99, 33.68], [72.99, 33.69], [72.98, 33.69], [72.98, 33.68]]]}


def test_utm_zone_islamabad():
    assert utm_epsg_for(73.05, 33.68) == 32643
    assert utm_epsg_for(-0.1, 51.5) == 32630
    assert utm_epsg_for(151.2, -33.9) == 32756


def test_area_is_metric_not_degrees():
    # 0.01 x 0.01 degree at 33.7N: about 1,110 m (lat) x 926 m (lon) -> ~1.03 km2, not 1e-4
    a = area_m2(box(72.98, 33.68, 72.99, 33.69)) / 1e6
    assert 1.02 < a < 1.04
    # Cross-check against an independent spherical estimate.
    r = 6371008.8
    sph = (r**2) * math.radians(0.01) * (math.sin(math.radians(33.69)) - math.sin(math.radians(33.68))) / 1e6
    assert abs(a - sph) / sph < 0.003


def test_valid_aoi():
    v = validate_aoi(SQ, max_km2=25, max_vertices=500)
    assert v.utm_epsg == 32643 and 1.02 < v.area_km2 < 1.04


@pytest.mark.parametrize(
    "geom, msg",
    [
        ({"type": "Point", "coordinates": [0, 0]}, "Polygon"),
        ({"type": "Polygon", "coordinates": []}, "no coordinates"),
        ({"type": "Polygon", "coordinates": [[[0, 0], [1, 1], [1, 0], [0, 1], [0, 0]]]}, "not valid"),  # bow-tie
        ({"type": "Polygon", "coordinates": [[[300, 0], [301, 0], [301, 1], [300, 1], [300, 0]]]}, "degrees"),
        ({"type": "Polygon", "coordinates": [[[72, 33], [73, 33], [73, 34], [72, 34], [72, 33]]]}, "limit is 25"),
        ({"type": "Polygon", "coordinates": [[[72, 33], [72.0000001, 33], [72.0000001, 33.0000001], [72, 33.0000001], [72, 33]]]}, "too small"),
    ],
)
def test_invalid_aoi_rejected(geom, msg):
    with pytest.raises(AOIError) as e:
        validate_aoi(geom, max_km2=25, max_vertices=500)
    assert msg in str(e.value)


def test_vertex_limit():
    ring = [[72.98 + i * 1e-6, 33.68] for i in range(600)] + [[72.99, 33.69], [72.98, 33.69], [72.98, 33.68]]
    with pytest.raises(AOIError, match="vertices"):
        validate_aoi({"type": "Polygon", "coordinates": [ring]}, max_km2=25, max_vertices=500)


def _raw(poly, source="google", conf=0.8):
    return {"source": source, "confidence": conf, "source_area_m2": None, "geom": poly}


def test_clean_area_matches_utm_and_ids_stable():
    # 10 m x 10 m building, measured in UTM
    c = to_utm(box(72.98, 33.68, 72.98, 33.68).centroid, 32643)
    from geospatial.utilities.geo import from_utm

    sq = from_utm(box(c.x, c.y, c.x + 10, c.y + 10), 32643)
    out, st = clean_buildings([_raw(sq)])
    assert len(out) == 1 and abs(out[0]["area_m2"] - 100.0) < 0.5
    out2, _ = clean_buildings([_raw(sq)])
    assert out[0]["building_id"] == out2[0]["building_id"]
    assert out[0]["building_id"].startswith("google:")


def test_overlap_resolution_drops_smaller_duplicate_across_sources():
    from geospatial.utilities.geo import from_utm

    c = to_utm(box(72.98, 33.68, 72.98, 33.68).centroid, 32643)
    big = from_utm(box(c.x, c.y, c.x + 20, c.y + 20), 32643)
    small_inside = from_utm(box(c.x + 2, c.y + 2, c.x + 12, c.y + 12), 32643)
    far = from_utm(box(c.x + 100, c.y, c.x + 110, c.y + 10), 32643)
    out, st = clean_buildings([_raw(big, "google"), _raw(small_inside, "microsoft", None), _raw(far)])
    assert st.n_overlap_dropped == 1 and len(out) == 2
    assert {round(b["area_m2"]) for b in out} == {400, 100}


def test_invalid_geometry_repaired_and_counted():
    bow = Polygon([(72.98, 33.68), (72.9801, 33.6801), (72.9801, 33.68), (72.98, 33.6801)])
    out, st = clean_buildings([_raw(bow)])
    assert st.n_invalid_repaired == 1 and all(b["geom"].is_valid for b in out)


def test_exact_duplicates_removed():
    sq = box(72.98, 33.68, 72.9801, 33.6801)
    out, st = clean_buildings([_raw(sq), _raw(sq)])
    assert len(out) == 1 and st.n_exact_duplicates == 1


# ---- OSM gap-fill rules -------------------------------------------------------------------

def _sq_utm(x, y, w, h):
    from geospatial.utilities.geo import from_utm

    c = to_utm(box(72.98, 33.68, 72.98, 33.68).centroid, 32643)
    return from_utm(box(c.x + x, c.y + y, c.x + x + w, c.y + y + h), 32643)


def test_osm_building_covered_by_vida_is_dropped():
    vida = _raw(_sq_utm(0, 0, 20, 20), "google")
    osm = _raw(_sq_utm(1, 1, 18, 18), "osm", None)            # entirely inside the VIDA footprint
    out, st = clean_buildings([vida, osm])
    assert [b["source"] for b in out] == ["vida_google"]
    assert st.n_osm_input == 1 and st.n_osm_dropped_covered_by_vida == 1 and st.n_osm_kept == 0


def test_osm_building_in_a_gap_is_kept_with_its_tags():
    vida = _raw(_sq_utm(0, 0, 20, 20), "google")
    osm = {**_raw(_sq_utm(100, 0, 30, 30), "osm", None), "attributes": {"building": "house", "levels": 2.0}}
    out, st = clean_buildings([vida, osm])
    assert sorted(b["source"] for b in out) == ["osm", "vida_google"]
    assert [b for b in out if b["source"] == "osm"][0]["attributes"]["levels"] == 2.0
    assert st.n_osm_kept == 1


def test_osm_block_over_several_small_vida_houses_is_dropped_by_union_coverage():
    # No single VIDA footprint covers half of the OSM block, but together they cover most of it.
    houses = [_raw(_sq_utm(x, 0, 9, 20), "google") for x in (0, 10, 20, 30)]
    block = _raw(_sq_utm(0, 0, 39, 20), "osm", None)
    out, st = clean_buildings(houses + [block])
    assert st.n_osm_dropped_covered_by_vida == 1 and len(out) == 4


def test_vida_is_never_dropped_in_favour_of_osm():
    vida = _raw(_sq_utm(0, 0, 10, 10), "google")               # smaller than the OSM polygon, but VIDA has priority
    osm = _raw(_sq_utm(0, 0, 25, 25), "osm", None)
    out, _ = clean_buildings([vida, osm])
    assert "vida_google" in {b["source"] for b in out}
