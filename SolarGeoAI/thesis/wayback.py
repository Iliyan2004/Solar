"""Dated high-resolution reference from Esri World Imagery Wayback (proposal 5.3 / 5.7 / addition 2).

For a stratified sample of buildings, fetch a ~40 m chip from the last Wayback release of every year 2018-2026, look up the real
capture date (SRC_DATE) of the imagery under that point from the release's metadata layer, de-duplicate identical captures,
and lay the chips out as contact sheets (one row per building, one column per distinct capture). An interpreter then records
PV absent / present per capture, which bounds the installation date, and the facing direction where rows and shadows are visible.
Imagery is used for visual interpretation only (Esri terms); chips are not redistributed.
"""

from __future__ import annotations

import io
import json
import math
from concurrent.futures import ThreadPoolExecutor

import httpx
import numpy as np
import pandas as pd
from PIL import Image, ImageDraw, ImageFont
from pyproj import Transformer

from thesis.study import OUT

DIR = OUT / "wayback"
DIR.mkdir(parents=True, exist_ok=True)
CFG = json.loads((OUT / "waybackconfig.json").read_text())
UA = {"User-Agent": "SolarGeoAI/0.1"}
TO_LL = Transformer.from_crs(32643, 4326, always_xy=True)


def yearly_releases(years=range(2018, 2027)) -> list[dict]:
    rel = sorted(({"date": v["itemTitle"][-11:-1], "num": k, "meta": v["metadataLayerUrl"]} for k, v in CFG.items()), key=lambda r: r["date"])
    out = []
    for y in years:
        cand = [r for r in rel if r["date"].startswith(str(y))]
        if cand:
            out.append(cand[-1])
    return out


def src_date(cli: httpx.Client, meta_url: str, lon: float, lat: float) -> str | None:
    p = {"geometry": f"{lon},{lat}", "geometryType": "esriGeometryPoint", "sr": 4326, "layers": "all", "tolerance": 1,
         "mapExtent": f"{lon-0.01},{lat-0.01},{lon+0.01},{lat+0.01}", "imageDisplay": "400,400,96", "returnGeometry": "false", "f": "json"}
    try:
        res = cli.get(f"{meta_url}/identify", params=p).json().get("results", [])
    except Exception:  # noqa: BLE001
        return None
    best = sorted(res, key=lambda r: float(r["attributes"].get("SRC_RES") or 99))
    return best[0]["attributes"].get("SRC_DATE") if best else None


def _tile(cli: httpx.Client, num: str, z: int, row: int, col: int) -> Image.Image | None:
    """Wayback releases hold only changed tiles; the tilemap says which release actually serves this one."""
    try:
        j = cli.get(f"https://wayback.maptiles.arcgis.com/arcgis/rest/services/World_Imagery/MapServer/tilemap/{num}/{z}/{row}/{col}/1/1").json()
    except Exception:  # noqa: BLE001
        return None
    if not j.get("data") or not j["data"][0]:
        return None
    src = j.get("select", [num])[0]
    try:
        r = cli.get(f"https://wayback.maptiles.arcgis.com/arcgis/rest/services/World_Imagery/WMTS/1.0.0/default028mm/MapServer/tile/{src}/{z}/{row}/{col}")
    except httpx.HTTPError:
        return None
    if r.status_code != 200 or not r.headers.get("content-type", "").startswith("image"):
        return None
    try:
        return Image.open(io.BytesIO(r.content)).convert("RGB")
    except Exception:  # noqa: BLE001
        return None


def chip(cli: httpx.Client, num: str, lon: float, lat: float, size: int = 176) -> Image.Image:
    """~45 m chip centred on the point; z19 (0.25 m) where the release has it, else z18 upsampled."""
    for z in (19, 18):
        n = 2 ** z
        fx = (lon + 180) / 360 * n
        fy = (1 - math.log(math.tan(math.radians(lat)) + 1 / math.cos(math.radians(lat))) / math.pi) / 2 * n
        tx, ty = int(fx), int(fy)
        canvas = Image.new("RGB", (768, 768))
        got = 0
        for dx in (-1, 0, 1):
            for dy in (-1, 0, 1):
                t = _tile(cli, num, z, ty + dy, tx + dx)
                if t is not None:
                    canvas.paste(t, ((dx + 1) * 256, (dy + 1) * 256)); got += 1
        if got >= 4:
            px, py = 256 + (fx - tx) * 256, 256 + (fy - ty) * 256
            half = size / 2 if z == 19 else size / 4
            c = canvas.crop((int(px - half), int(py - half), int(px + half), int(py + half)))
            return c.resize((size, size), Image.LANCZOS)
    return Image.new("RGB", (size, size))


def build_sheets(n_per_class: int = 8, seed: int = 3, rows_per_sheet: int = 6, tag: str = "", exclude: set | None = None) -> list[str]:
    lab = pd.read_parquet(OUT / "building_labels.parquet")
    pos = lab[lab.pos & (lab.pv_area_m2 >= 8)]
    if exclude:
        pos = pos[~pos.id.isin(exclude)]
    pos = pos.assign(sc=pd.cut(pos.pv_area_m2, [0, 25, 60, 150, 1e9], labels=False))
    samp = pos.groupby("sc", group_keys=False).apply(lambda d: d.sample(min(len(d), n_per_class), random_state=seed)).reset_index(drop=True)
    rels = yearly_releases()
    cli = httpx.Client(headers=UA, timeout=30, transport=httpx.HTTPTransport(retries=4))
    recs = []

    def one(i):
        r = samp.iloc[i]
        lon, lat = TO_LL.transform(r.x, r.y)
        seen, cols = set(), []
        for rel in rels:
            d = src_date(cli, rel["meta"], lon, lat)
            if not d or d in seen:
                continue
            seen.add(d)
            cols.append((d, chip(cli, rel["num"], lon, lat)))
        return {"building_id": r.building_id, "id": int(r.id), "lon": lon, "lat": lat, "pv_area_m2": float(r.pv_area_m2), "cols": sorted(cols)}
    with ThreadPoolExecutor(3) as ex:
        recs = list(ex.map(one, range(len(samp))))
    font = ImageFont.load_default()
    paths = []
    for s in range(0, len(recs), rows_per_sheet):
        block = recs[s:s + rows_per_sheet]
        ncol = max(len(b["cols"]) for b in block)
        W, H = 60 + ncol * 182, len(block) * 196
        sheet = Image.new("RGB", (W, H), (20, 20, 18))
        d = ImageDraw.Draw(sheet)
        for ri, b in enumerate(block):
            d.text((4, ri * 196 + 80), f"#{s+ri}", fill=(255, 210, 0), font=font)
            for ci, (dt, im) in enumerate(b["cols"]):
                x, y = 60 + ci * 182, ri * 196 + 16
                sheet.paste(im, (x, y))
                c = im.size[0] // 2
                d.ellipse((x + c - 4, y + c - 4, x + c + 4, y + c + 4), outline=(255, 40, 40))
                d.text((x, y - 13), f"{dt[:4]}-{dt[4:6]}-{dt[6:]}", fill=(230, 230, 230), font=font)
        p = DIR / f"sheet{tag}_{s // rows_per_sheet:02d}.jpg"
        sheet.save(p, quality=88)
        paths.append(str(p))
    chips = DIR / "chips"
    chips.mkdir(exist_ok=True)
    for b in recs:                                                   # individual chips for the dashboard reference-check tool
        for dt, im in b["cols"]:
            im.save(chips / f"{b['id']}_{dt}.jpg", quality=90)
    meta = [{k: v for k, v in b.items() if k != "cols"} | {"captures": [dt for dt, _ in b["cols"]], "row": i} for i, b in enumerate(recs)]
    (DIR / f"sample{tag}.json").write_text(json.dumps(meta, indent=1))
    return paths


if __name__ == "__main__":
    import sys
    if sys.argv[1:] == ["second"]:
        first = {r["id"] for r in json.loads((DIR / "sample.json").read_text())}
        print(build_sheets(seed=11, tag="2", exclude=first))
    elif sys.argv[1:] == ["chips"]:
        print(build_sheets())                                         # re-run the first sample only to save its chips
    else:
        print(build_sheets())
