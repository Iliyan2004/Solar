"""Thesis inventory endpoints: read-only views of the stored outputs of the `thesis` pipeline (SGAI_DATA/thesis).

Public views are aggregated (grid cells, totals, curves); building-level rows are never exposed here (proposal 5.11).
A result that has not been computed is returned as {"status": "not_available"}, never as a placeholder.
"""

from __future__ import annotations

import json
from pathlib import Path

from fastapi import APIRouter, HTTPException

from backend.app.core.config import get_settings

router = APIRouter(prefix="/api/inventory", tags=["inventory"])


def _dir() -> Path:
    return get_settings().data_dir / "thesis"


def _read(rel: str):
    p = _dir() / rel
    if not p.exists():
        return {"status": "not_available", "message": f"{rel} has not been computed yet"}
    # Pipeline outputs may contain NaN/Infinity (pandas): serve them as null so the response is valid JSON.
    return json.loads(p.read_text(encoding="utf-8"), parse_constant=lambda _c: None)


def _strip(d, drop=("rows", "scene_ids")):
    if isinstance(d, dict):
        return {k: _strip(v, drop) for k, v in d.items() if k not in drop}
    return d


@router.get("/overview")
def overview():
    cap = _read("capacity/reference.json")
    dat = _read("dating/dating.json")
    lab = _read("labels_summary.json")
    bm = _read("detect/benchmark.json")
    sp = _read("spatial/spatial.json")
    return {"capacity": cap, "labels": lab, "selected_model": bm.get("selected"), "moran": sp.get("moran"),
            "growth": dat.get("growth") if isinstance(dat, dict) else None, "dating_validation": _strip(dat.get("validation")) if isinstance(dat, dict) and dat.get("validation") else None,
            "study_area": {"bbox": [72.965, 33.645, 73.18, 33.75], "name": "Islamabad core (~232 km2)"}}


@router.get("/models")
def models():
    return {"benchmark": _read("detect/benchmark.json"), "segmentation": _read("seg/seg.json"), "foundation": _read("foundation/foundation.json")}


@router.get("/temporal")
def temporal():
    d = _read("dating/dating.json")
    s2 = sorted(p.stem.replace("s2_", "") for p in (_dir() / "s2").glob("s2_*.json")) if (_dir() / "s2").exists() else []
    return {"dating": d, "s2_quarters_available": s2, "tessera_annual": _strip(_read("dating/tessera_annual.json")),
            "hybrid": _strip(_read("dating/hybrid.json"))}


@router.get("/orientation")
def orientation():
    return {"simulation": _read("glint/simulation.json"), "applied": _read("glint/applied.json"), "outline_reference": _read("orientation_reference.json"),
            "image_validation": _strip(_read("glint/orientation_validation.json"))}


@router.get("/additions")
def additions():
    return {k: _read(f"additions/{k}.json") for k in ("soiling", "terrain", "grid_impact", "policy", "scenario", "thermal")}


@router.get("/grid.geojson")
def grid():
    p = _dir() / "spatial" / "grid500.geojson"
    if not p.exists():
        raise HTTPException(404, "grid not computed")
    return json.loads(p.read_text())


@router.get("/methods")
def methods():
    return {"sources": [
        {"name": "Sentinel-2 L2A", "via": "Earth Search (AWS), quarterly composites 2018-2025, baseline-04.00 harmonised", "licence": "Copernicus open"},
        {"name": "Sentinel-1 RTC", "via": "Microsoft Planetary Computer, gamma0 asc/desc, Lee-filtered", "licence": "Copernicus open"},
        {"name": "TESSERA embeddings", "via": "geotessera v1.1 (Feng et al. 2025)", "licence": "see TESSERA terms"},
        {"name": "SSL4EO-S12 ResNet-50 MoCo", "via": "torchgeo weights (Wang et al. 2023)", "licence": "Apache-2.0 / CC-BY-4.0"},
        {"name": "VIDA Open Buildings + OSM", "via": "source.coop / Geofabrik", "licence": "ODbL"},
        {"name": "OSM PV outlines", "via": "Geofabrik Pakistan", "licence": "ODbL"},
        {"name": "Esri World Imagery Wayback", "via": "visual interpretation only", "licence": "Esri terms (not redistributed)"},
        {"name": "Copernicus GLO-30 DEM", "via": "Planetary Computer", "licence": "Copernicus"},
        {"name": "Landsat 8/9 C2 L2 ST", "via": "Planetary Computer", "licence": "USGS public domain"},
        {"name": "Open-Meteo (ERA5, CAMS)", "via": "archive and air-quality APIs", "licence": "CC-BY-4.0"}],
        "limitations": ["10 m pixels: roofs < 50 m2 are detected statistically, not individually.",
                        "Labels: OSM outlines (traced 2026) are positives; unlabelled is not negative; presumed negatives come from well-mapped blocks.",
                        "Dating reference: 32 arrays interpreted on Wayback imagery by one interpreter (Claude); no second human interpreter.",
                        "Orientation: at the 10:30 overpass only south-east facing arrays (az ~127-166 deg) can glint; south- and west-facing panels are unobservable.",
                        "TerraMind not run (installing terratorch replaces the CUDA PyTorch build); ECOSTRESS not used (needs Earthdata login).",
                        "Grid impact uses a stated demand proxy; no feeder data."]}


@router.get("/surfaces")
def surfaces():
    return _read("surfaces/surfaces.json")


def _clip_surface(name: str, aoi_id: int):
    """Crop a stored surface to the AOI's bounding box and make every pixel outside the AOI polygon transparent."""
    import io

    import numpy as np
    import shapely
    from PIL import Image
    from rasterio.features import geometry_mask
    from rasterio.transform import from_origin
    from sqlalchemy import text

    from backend.app.core.db import get_engine
    meta = _read("surfaces/surfaces.json")
    p = _dir() / "surfaces" / f"{name}.png"
    if not p.exists() or "bounds" not in meta:
        raise HTTPException(404, "surface not computed")
    with get_engine().connect() as c:
        g = c.execute(text("SELECT ST_AsBinary(geom) FROM study_areas WHERE id = :a"), {"a": aoi_id}).scalar()
    if g is None:
        raise HTTPException(404, "AOI not found")
    poly = shapely.from_wkb(bytes(g))
    x0, y0, x1, y1 = meta["bounds"]
    step = meta["step_deg"]
    img = np.array(Image.open(p).convert("RGBA"))
    H, W = img.shape[:2]
    ax0, ay0, ax1, ay1 = poly.bounds
    c0, c1 = max(int((ax0 - x0) / step), 0), min(int(np.ceil((ax1 - x0) / step)), W)
    r0, r1 = max(int((y1 - ay1) / step), 0), min(int(np.ceil((y1 - ay0) / step)), H)
    if c1 <= c0 or r1 <= r0:
        raise HTTPException(404, "the drawn area is outside the inventory study box")
    crop = img[r0:r1, c0:c1].copy()
    tr = from_origin(x0 + c0 * step, y1 - r0 * step, step, step)
    outside = geometry_mask([poly.__geo_interface__], out_shape=crop.shape[:2], transform=tr, all_touched=True)
    crop[outside, 3] = 0
    corners = [[x0 + c0 * step, y1 - r0 * step], [x0 + c1 * step, y1 - r0 * step], [x0 + c1 * step, y1 - r1 * step], [x0 + c0 * step, y1 - r1 * step]]
    buf = io.BytesIO(); Image.fromarray(crop, "RGBA").save(buf, "PNG")
    return buf.getvalue(), corners


@router.get("/surface/{name}.json")
def surface_meta(name: str, aoi: int):
    if name not in ("density", "hotspots", "grid"):
        raise HTTPException(404, "unknown surface")
    _, corners = _clip_surface(name, aoi)
    return {"coordinates": corners, "ramp": _read("surfaces/surfaces.json")["layers"][name]}


@router.get("/surface/{name}.png")
def surface_png(name: str, aoi: int):
    from fastapi import Response
    if name not in ("density", "hotspots", "grid"):
        raise HTTPException(404, "unknown surface")
    png, _ = _clip_surface(name, aoi)
    return Response(content=png, media_type="image/png", headers={"Cache-Control": "no-cache"})


# ---------------------------------------------------------------- second-interpreter reference check
from pydantic import BaseModel, Field  # noqa: E402


class RefLabel(BaseModel):
    interpreter: str = Field(min_length=2, max_length=40, pattern=r"^[A-Za-z0-9 _.-]+$")
    id: int
    labels: dict[str, str]                                   # capture date (YYYYMMDD) -> absent | present | unsure


def _ref():
    p = _dir() / "dated_reference.json"
    return json.loads(p.read_text()) if p.exists() else []


def _claude_state(r: dict, d: str) -> str:
    """First interpreter's interval turned into a per-capture state."""
    day = f"{d[:4]}-{d[4:6]}-{d[6:]}"
    if r.get("last_absent") and day <= r["last_absent"]:
        return "absent"
    if day >= r["first_present"]:
        return "present"
    return "unsure"


@router.get("/reference/tasks")
def reference_tasks():
    """Blind tasks: chips and capture dates only - the first interpreter's answers are never sent."""
    chips = _dir() / "wayback" / "chips"
    out = []
    for r in _ref():
        caps = [d for d in r["captures"] if (chips / f"{r['id']}_{d}.jpg").exists()]
        if len(caps) >= 2:
            out.append({"id": r["id"], "captures": caps})
    return {"tasks": out, "instructions": "For every capture, mark whether a solar array is visible on the building under the red ring."}


@router.get("/reference/chip/{name}")
def reference_chip(name: str):
    from fastapi.responses import FileResponse
    import re
    if not re.fullmatch(r"\d+_\d{8}\.jpg", name):
        raise HTTPException(400, "bad chip name")
    p = _dir() / "wayback" / "chips" / name
    if not p.exists():
        raise HTTPException(404, "chip not found")
    return FileResponse(p, media_type="image/jpeg")


@router.post("/reference/label")
def reference_label(body: RefLabel):
    if any(v not in ("absent", "present", "unsure") for v in body.labels.values()):
        raise HTTPException(422, "labels must be absent, present or unsure")
    d = _dir() / "reference_labels"; d.mkdir(exist_ok=True)
    p = d / f"{body.interpreter.strip().replace(' ', '_')}.json"
    cur = json.loads(p.read_text()) if p.exists() else {}
    cur[str(body.id)] = body.labels
    p.write_text(json.dumps(cur, indent=1))
    return {"saved": len(cur)}


@router.get("/reference/agreement")
def reference_agreement():
    """Agreement of every second interpreter with the first (Claude): Cohen's kappa over captures both called absent/present,
    and interval agreement (first 'present' capture identical)."""
    ref = {r["id"]: r for r in _ref()}
    d = _dir() / "reference_labels"
    res = {}
    for p in sorted(d.glob("*.json")) if d.exists() else []:
        lab = json.loads(p.read_text())
        a, b, same_first, n_rows = [], [], 0, 0
        for sid, caps in lab.items():
            r = ref.get(int(sid))
            if not r:
                continue
            n_rows += 1
            for day, v in caps.items():
                c = _claude_state(r, day)
                if v != "unsure" and c != "unsure":
                    a.append(c == "present"); b.append(v == "present")
            first_h = min((k for k, v in caps.items() if v == "present"), default=None)
            first_c = min((k for k in caps if _claude_state(r, k) == "present"), default=None)
            same_first += int(first_h == first_c)
        n = len(a)
        if n == 0:
            res[p.stem] = {"rows": n_rows, "captures": 0}
            continue
        po = sum(x == y for x, y in zip(a, b)) / n
        pa, pb = sum(a) / n, sum(b) / n
        pe = pa * pb + (1 - pa) * (1 - pb)
        res[p.stem] = {"rows": n_rows, "captures": n, "observed_agreement": po, "cohen_kappa": (po - pe) / (1 - pe) if pe < 1 else 1.0,
                       "same_first_present_capture": same_first / max(n_rows, 1)}
    return {"interpreters": res, "first_interpreter": "Claude (visual, Wayback contact sheets)", "n_reference": len(ref)}
