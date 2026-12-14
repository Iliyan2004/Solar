"""Answers to the seven key questions, computed from stored data. Every answer carries its status and its uncertainty.

Status vocabulary: observed (a person mapped it), estimate (a stated model), scenario (a what-if, not a measurement),
not_available (analysis not run: nothing is invented).
"""

from __future__ import annotations

import math
from typing import Any

import numpy as np
from sqlalchemy import text

from backend.app.core.db import get_engine
from backend.app.schemas import NOT_AVAILABLE
from backend.app.services.existing import existing_summary
from backend.app.services.optimize import latest_optimization
from backend.app.services.solar import latest_resource_row

KWP_MED, KWP_P05, KWP_P95 = 0.18, 0.12, 0.27
CONVERSION = {"median_kwp_per_m2": KWP_MED, "p05": KWP_P05, "p95": KWP_P95,
              "basis": "EarthPV's constant for OSM outlines (external calibration); 5-95% range is an assumption; not validated for Islamabad here"}
RECALL_SCENARIOS = (0.1, 0.2, 0.3, 0.5, 0.7, 1.0)
SIZE_BINS = [(0, 20, "< 20 m²"), (20, 50, "20–50 m²"), (50, 100, "50–100 m²"), (100, 400, "100–400 m²"), (400, 1e12, "≥ 400 m²")]


def _summary(key: str) -> dict | None:
    with get_engine().connect() as c:
        r = c.execute(text("SELECT payload, provenance, computed_at FROM regional_summaries WHERE key=:k ORDER BY computed_at DESC LIMIT 1"), {"k": key}).mappings().first()
    return {"payload": r["payload"], "provenance": r["provenance"], "computed_at": r["computed_at"]} if r else None


def _na(question: str, why: str = NOT_AVAILABLE) -> dict:
    return {"question": question, "status": "not_available", "message": why}


def _scope_rows(aoi_id: int | None) -> list[dict]:
    """Installation rows (area, placement, bearing, centroid) for the scope."""
    join = "JOIN study_areas a ON ST_Intersects(d.geom, a.geom) WHERE a.id = :a AND" if aoi_id else "WHERE"
    sql = ("SELECT d.id, d.area_m2, d.attributes->>'placement' AS placement, (d.attributes->>'axis_bearing_deg')::float AS bearing, "
           "ST_X(ST_Centroid(d.geom)) AS lon, ST_Y(ST_Centroid(d.geom)) AS lat FROM solar_detections d " + join + " d.branch = 'osm_mapped'")
    with get_engine().connect() as c:
        return [dict(r) for r in c.execute(text(sql), {"a": aoi_id} if aoi_id else {}).mappings()]


def _bearing_hist(vals: list[float]) -> dict:
    edges = list(range(0, 181, 15))
    h, _ = np.histogram(np.array([v for v in vals if v is not None and not math.isnan(v)]), bins=edges)
    return {"bin_edges_deg": edges, "counts": h.tolist()}


def answers(aoi_id: int | None) -> dict:
    scope = "aoi" if aoi_id else "region"
    rows = _scope_rows(aoi_id)
    n = len(rows)
    areas = np.array([r["area_m2"] for r in rows], dtype=float)
    inv = _summary("islamabad_inventory")
    prov = _summary("pakistan_provinces")
    out: dict[str, Any] = {"scope": scope, "aoi_id": aoi_id, "conversion": CONVERSION}

    # ---------------------------------------------------------------- Q1 capacity
    q1 = "How much solar PV capacity is already installed?"
    if n == 0:
        out["q1"] = _na(q1, "No hand-mapped installations stored for this scope." if scope == "region" else NOT_AVAILABLE)
    else:
        tot = float(areas.sum())
        cap = [tot * KWP_P05 / 1000, tot * KWP_MED / 1000, tot * KWP_P95 / 1000]
        ex = existing_summary(aoi_id) if aoi_id else None
        q1d = {"question": q1, "status": "estimate", "n_installations": n, "outline_area_m2": tot, "capacity_mwp_q05_q50_q95": cap, "is_floor": True,
               "answer": f"At least about {cap[1]:.1f} MWp DC is mapped ({cap[0]:.1f}–{cap[2]:.1f} MWp, 90% interval on the area-to-capacity conversion).",
               "reliability": "A floor: only installations someone mapped in OpenStreetMap. Capacity is outline area × kWp/m², not metered or declared."}
        if ex:
            q1d["annual_generation_gwh_q05_q50_q95"] = [v / 1e6 for v in ex["annual_kwh_ac_q05_q50_q95"]]
            q1d["capacity_mwp_q05_q50_q95"] = [v / 1000 for v in ex["capacity_kwp_dc_q05_q50_q95"]]
        out["q1"] = q1d

    # ---------------------------------------------------------------- Q2 where
    q2 = "Where are the solar installations located?"
    if n == 0:
        out["q2"] = _na(q2)
    else:
        cell = 0.02
        cells: dict[tuple[int, int], list[float]] = {}
        for r in rows:
            cells.setdefault((math.floor(r["lon"] / cell), math.floor(r["lat"] / cell)), []).append(r["area_m2"])
        top = sorted(cells.items(), key=lambda kv: -sum(kv[1]))[:10]
        out["q2"] = {"question": q2, "status": "observed", "n_installations": n, "grid_cell_deg": cell, "n_cells_with_pv": len(cells),
                     "top_cells": [{"lon": (k[0] + 0.5) * cell, "lat": (k[1] + 0.5) * cell, "n": len(v), "capacity_mwp_median": sum(v) * KWP_MED / 1000} for k, v in top],
                     "share_in_top10_cells": sum(sum(v) for _, v in top) / float(areas.sum()),
                     "map_layer": "Existing PV (hand-mapped) layer; use 'All mapped PV in Islamabad' for the region view",
                     "reliability": "Locations are where people traced PV, so mapping effort shapes this map as much as the installations themselves."}

    # ---------------------------------------------------------------- Q3 rooftop vs ground
    q3 = "How much is installed on rooftops versus on the ground?"
    if n == 0:
        out["q3"] = _na(q3)
    else:
        by: dict[str, dict] = {}
        for r in rows:
            k = r["placement"] or "unclassified"
            d = by.setdefault(k, {"n": 0, "area_m2": 0.0})
            d["n"] += 1
            d["area_m2"] += r["area_m2"]
        for d in by.values():
            d["capacity_mwp_median"] = d["area_m2"] * KWP_MED / 1000
            d["share_of_area"] = d["area_m2"] / float(areas.sum())
        out["q3"] = {"question": q3, "status": "estimate", "placement": by,
                     "rule": "rooftop if ≥ 50% of the outline lies on a building footprint (VIDA or OSM) or it is tagged location=roof; ground if < 10% on a footprint and not tagged; otherwise uncertain",
                     "reliability": "Depends on footprint completeness: a rooftop system on an unmapped building would be read as ground or uncertain. Rooftop capacity per m² differs from ground-mount; one constant is used for both here."}

    # ---------------------------------------------------------------- Q4 provinces
    q4 = "Which provinces have the highest solar capacity?"
    if not prov:
        out["q4"] = _na(q4, "The national inventory has not been built. Run scripts/build_region_inventory.py.")
    else:
        out["q4"] = {"question": q4, "status": "estimate", "rows": prov["payload"]["rows"], "n_total": prov["payload"]["n_total"], "provenance": prov["provenance"],
                     "reliability": "Ranks OSM-MAPPED capacity, not installed capacity. Mapping effort differs strongly between provinces, so the ranking can reflect volunteers rather than solar. "
                                    "Islamabad's high figure per area in particular reflects dense local mapping."}

    # ---------------------------------------------------------------- Q5 missing from OSM
    q5 = "How many installations are missing from OpenStreetMap?"
    pc = (inv["payload"]["published_comparison"] if inv else {}) if scope == "region" else None
    scen = []
    if n:
        for r_ in RECALL_SCENARIOS:
            scen.append({"assumed_osm_recall": r_, "implied_total_installations": n / r_, "implied_missing_installations": n / r_ - n, "implied_total_capacity_mwp": float(areas.sum()) * KWP_MED / 1000 / r_})
    out["q5"] = {"question": q5, "status": "not_available" if n == 0 else "scenario",
                 "measured": {"large_arrays_vs_published_inventories": pc if pc is not None else "Computed for the whole region only",
                              "ai_detection_of_unmapped_pv": _ai_block(aoi_id)},
                 "what_if_recall": scen,
                 "reliability": "No measured recall of OSM exists here. The scenario table is arithmetic (mapped ÷ assumed recall), not a result. The only measured gaps are large arrays that "
                                "published inventories list and OSM lacks; small rooftop systems are where most omissions are expected but they cannot yet be counted."}

    # ---------------------------------------------------------------- Q6 size and orientation
    q6 = "What is the approximate size and orientation of the solar installations?"
    if n == 0:
        out["q6"] = _na(q6)
    else:
        classes = [{"class": lab, "n": int(((areas >= lo) & (areas < hi)).sum()), "area_m2": float(areas[(areas >= lo) & (areas < hi)].sum())} for lo, hi, lab in SIZE_BINS]
        bearings = [r["bearing"] for r in rows]
        opt = latest_optimization(aoi_id) if aoi_id else None
        out["q6"] = {"question": q6, "status": "estimate", "outline_area_quantiles_m2": {str(q): float(np.quantile(areas, q)) for q in (0.05, 0.25, 0.5, 0.75, 0.95)},
                     "typical_capacity_kwp_median": float(np.median(areas)) * KWP_MED, "size_classes": classes,
                     "axis_bearing_hist": _bearing_hist(bearings),
                     "orientation_note": "Orientation here is the bearing of each outline's long axis. It is NOT the module tilt or the direction the panels face; neither is observable from OSM or from 10 m imagery.",
                     "proposed_layout_orientation": opt["panels_by_orientation"] if opt else None,
                     "reliability": "Sizes are traced outlines: roofs or sites rather than module areas, so typical kWp is approximate. Tilt and facing direction are not available for existing PV."}

    # ---------------------------------------------------------------- Q7 reliability
    out["q7"] = reliability(aoi_id, n, inv)
    return out


def reliability(aoi_id: int | None, n_pv: int, inv: dict | None) -> dict:
    """Where the estimates are reliable and where uncertainty remains, with quantities where they exist."""
    res = latest_resource_row(aoi_id) if aoi_id else None
    items = [
        {"source": "OSM completeness (existing PV)", "status": "unquantified", "effect": "Existing capacity and counts are floors; unmapped PV is not counted.",
         "how_handled": "Reported as a floor; what-if recall scenarios offered; AI detection (Phase 4) pending."},
        {"source": "Area-to-capacity conversion", "status": "assumed range", "effect": f"{KWP_P05}–{KWP_P95} kWp/m² around {KWP_MED} gives −33% to +50% on capacity",
         "how_handled": "Propagated by Monte Carlo (shared factor); constant is an external calibration, not validated for Islamabad."},
        {"source": "Weather-year variability", "status": "measured", "effect": (f"yield 5–95% across the 19 ERA5 years: {res['annual']['reference_system']['yield_p05_p95_across_years'][0]:.0f}–"
                                                                                f"{res['annual']['reference_system']['yield_p05_p95_across_years'][1]:.0f} kWh/kWp" if res else "see solar resource"),
         "how_handled": "One observed year drawn per Monte Carlo iteration."},
        {"source": "Energy model structure", "status": "measured", "effect": "+1.9% to +4.9% above PVGIS on identical inputs (hourly correlation > 0.999)", "how_handled": "Factor 0.95–1.02 in the Monte Carlo; not tuned to PVGIS."},
        {"source": "Independent irradiation check", "status": "measured", "effect": (f"NASA POWER vs PVGIS GHI: {res['annual']['nasa_ghi_difference_percent']:+.1f}%" if res and res['annual'].get('nasa_ghi_difference_percent') is not None else "not computed for this scope"), "how_handled": "Agreement check only."},
        {"source": "Building footprints (VIDA, OSM)", "status": "unquantified", "effect": "Model-derived or volunteer-mapped; no accuracy assessment in Islamabad.", "how_handled": "Stated; Google confidence kept per building."},
        {"source": "Rooftop vs ground rule", "status": "measured", "effect": "Share classed uncertain is reported with the answer.", "how_handled": "Three classes, never forced into two."},
        {"source": "Orientation of existing PV", "status": "not_available", "effect": "Tilt and facing direction are not observable from OSM or Sentinel-2 here.", "how_handled": "Only the outline axis bearing is shown, labelled as such."},
        {"source": "Dates", "status": "stated", "effect": "OSM snapshot date is the extract's file date; the mapping dates are unknown; weather is the 2005–2023 reference period.", "how_handled": "Shown in provenance."},
        {"source": "Measured generation", "status": "not_available", "effect": "No meter or inverter data exists in the project, so no energy figure is validated against real Islamabad systems.", "how_handled": "Stated in VALIDATION.md."},
        {"source": "Province ranking", "status": "biased", "effect": "Reflects mapping effort as well as solar adoption.", "how_handled": "Labelled as mapped capacity."},
    ]
    return {"question": "How reliable are these estimates, and where does uncertainty remain?", "status": "estimate", "items": items,
            "summary": "Presence of mapped PV is observed; capacity and generation are modelled with stated intervals; the number of unmapped systems is unknown and is the largest open uncertainty."}


def _ai_block(aoi_id):
    """Sentinel-2 building classifier results, if trained. Flags are unverified candidates; PU validation only."""
    na = {"status": "not_available", "message": "AI detection has not run, so no detected-but-unmapped count exists yet."}
    with get_engine().connect() as c:
        m = c.execute(text("SELECT payload FROM regional_summaries WHERE key='building_pv_classifier'")).scalar()
        if not m:
            return na
        where, prm = ("", {}) if aoi_id is None else ("JOIN study_areas a ON ST_Intersects(b.geom, a.geom) AND a.id = :a", {"a": aoi_id})
        r = c.execute(text(
            "SELECT count(*) FILTER (WHERE p.predicted_class='pv_like'), count(*) FILTER (WHERE p.predicted_class='pv_like' AND NOT (p.confidence_info->>'labelled_osm_positive')::bool), count(*) "
            f"FROM rooftop_predictions p JOIN buildings b ON b.id = p.building_id {where} JOIN model_versions mv ON mv.id = p.model_version_id AND mv.name='s2_building_xgb_pu_v1'"), prm).one()
    if not r[2]:
        return na
    return {"status": "estimate", "n_scored_buildings": r[2], "n_flagged_buildings": r[0], "n_flagged_not_mapped_in_osm": r[1],
            "validation": {k: m[k] for k in ("roc_auc", "pr_auc", "baseline_area_only_roc_auc", "pr_auc_if_random", "cv")},
            "message": "Candidates flagged from Sentinel-2 spectra (10 m). Not verified; with positive-unlabelled labels the validation measures recovery of OSM-mapped PV, not true precision."}
