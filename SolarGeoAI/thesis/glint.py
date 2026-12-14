"""Panel tilt and azimuth from Sentinel-2 solar glint (proposal 5.8, objective 4, RQ3).

Physics (Ho et al. 2011): a glass-covered array is brightest when its normal n lies along the bisector of the sun direction s and the
satellite direction v, n_spec = (s + v)/|s + v|; tilt = arccos(n_up), azimuth = atan2(n_east, n_north). Sun and view angles of
every scene come from the granule metadata (mean viewing incidence per band; Reda & Andreas 2004 SPA is what ESA uses for the sun).

Model per array and scene k:  r_k = b + A * exp(-theta_k^2 / (2 sigma^2)) + e_k,  e_k ~ N(0, s^2)
  theta_k = angle between the candidate normal n(tilt, az) and n_spec,k.  b, A >= 0 are solved in closed form (non-negative least
  squares on two columns) for every grid cell and sigma, so the likelihood is profiled over b, A and s. All clear scenes enter,
  including the many without glint, which is what constrains the fit away from orientations that would have glinted.
Bayesian combination: log posterior = log L(glint) + log prior(roof geometry) + log prior(tilt) [+ S1 term, assessed separately].
  * roof prior: von Mises mixture on azimuth centred on south and on the two roof-edge normals closest to south (rooftop frames are
    built either facing south or square to the parapet).
  * tilt prior: N(22 deg, 10 deg) truncated to 0-60 (Pakistani rooftop frames are 15-30 deg; latitude 33.7 deg).
Outputs MAP tilt/azimuth, 90 % credible intervals, a fit flag (glint detected: likelihood-ratio test against the no-glint model),
and an observability flag: n_spec,k from the 10:30 descending overpass always lies in the south-east to south quadrant, so
west-facing (az > ~200 deg) and steep north-facing arrays cannot glint and are reported as unobservable, never guessed.

Run:  python -m thesis.glint simulate     (synthetic recovery on real geometry)
      python -m thesis.glint apply        (real arrays; needs the per-scene extraction)
"""

from __future__ import annotations

import json
import logging
import re
import sys
from concurrent.futures import ThreadPoolExecutor

import httpx
import numpy as np
import pandas as pd

from thesis.study import BBOX, OUT

log = logging.getLogger("glint")
DIR = OUT / "glint"
DIR.mkdir(parents=True, exist_ok=True)
TILT = np.arange(0, 61, 2.0)
AZ = np.arange(60, 301, 4.0)
SIGMAS = np.array([2.0, 3.5, 5.0, 7.0])


def unit(zen_deg, az_deg):
    z, a = np.radians(zen_deg), np.radians(az_deg)
    return np.stack([np.sin(z) * np.sin(a), np.sin(z) * np.cos(a), np.cos(z)], -1)   # east, north, up


def spec_normal(sun_zen, sun_az, view_zen, view_az):
    n = unit(sun_zen, sun_az) + unit(view_zen, view_az)
    return n / np.linalg.norm(n, axis=-1, keepdims=True)


def tilt_az(n):
    return np.degrees(np.arccos(np.clip(n[..., 2], -1, 1))), np.degrees(np.arctan2(n[..., 0], n[..., 1])) % 360


GRID_N = unit(TILT[:, None] + 0 * AZ[None], AZ[None] + 0 * TILT[:, None])            # (nT, nA, 3)


# ---------------------------------------------------------------- geometry of real scenes
def _f(x, tag, band=None):
    if band is None:
        m = re.search(rf"<{tag}>\s*<ZENITH_ANGLE[^>]*>([\d.]+)</ZENITH_ANGLE>\s*<AZIMUTH_ANGLE[^>]*>([\d.]+)</AZIMUTH_ANGLE>", x)
        return float(m.group(1)), float(m.group(2))
    vals = re.findall(rf'<Mean_Viewing_Incidence_Angle bandId="{band}">\s*<ZENITH_ANGLE[^>]*>([\d.]+)</ZENITH_ANGLE>\s*<AZIMUTH_ANGLE[^>]*>([\d.]+)</AZIMUTH_ANGLE>', x)
    return (float(vals[0][0]), float(vals[0][1])) if vals else (np.nan, np.nan)


def scene_geometry(date_range: str = "2023-01-01/2025-12-31", max_cloud: float = 30) -> pd.DataFrame:
    """Sun and mean view angles (B03 = bandId 2, B08 = bandId 7) for every clear-ish scene over the study area."""
    p = DIR / "scene_geometry.parquet"
    if p.exists():
        return pd.read_parquet(p)
    import pystac_client
    c = pystac_client.Client.open("https://earth-search.aws.element84.com/v1")
    its = list(c.search(collections=["sentinel-2-l2a"], bbox=BBOX, datetime=date_range, query={"eo:cloud_cover": {"lt": max_cloud}}, max_items=2000).items())
    cli = httpx.Client(timeout=60, transport=httpx.HTTPTransport(retries=3))

    def one(it):
        href = it.assets["granule_metadata"].href.replace("s3://sentinel-cogs/", "https://sentinel-cogs.s3.us-west-2.amazonaws.com/")
        try:
            x = cli.get(href).text
            sz, sa = _f(x, "Mean_Sun_Angle")
            vz3, va3 = _f(x, None, 2)
            vz8, va8 = _f(x, None, 7)
        except Exception:  # noqa: BLE001
            return None
        return {"id": it.id, "datetime": it.properties["datetime"], "tile": it.properties.get("grid:code"), "cloud": it.properties["eo:cloud_cover"],
                "sun_zen": sz, "sun_az": sa, "view_zen_b03": vz3, "view_az_b03": va3, "view_zen_b08": vz8, "view_az_b08": va8,
                "href_green": it.assets["green"].href, "href_nir": it.assets["nir"].href, "href_scl": it.assets["scl"].href}
    with ThreadPoolExecutor(12) as ex:
        rows = [r for r in ex.map(one, its) if r]
    df = pd.DataFrame(rows).sort_values("datetime").reset_index(drop=True)
    df.to_parquet(p)
    return df


# ---------------------------------------------------------------- likelihood and posterior
def _profile_rss(r: np.ndarray, theta: np.ndarray, sigma: float) -> np.ndarray:
    """RSS after the best b >= 0, A >= 0 for r = b + A g(theta). theta: (nT, nA, K)."""
    g = np.exp(-theta ** 2 / (2 * sigma ** 2))                                       # (nT, nA, K)
    K = r.size
    gm, rm = g.mean(-1), r.mean()
    sgg = (g * g).sum(-1) - K * gm * gm
    sgr = (g * r).sum(-1) - K * gm * rm
    A = np.where(sgg > 1e-12, sgr / np.maximum(sgg, 1e-12), 0.0)
    A = np.maximum(A, 0.0)
    b = rm - A * gm
    neg = b < 0                                                                       # rare: refit with b = 0
    if neg.any():
        A2 = np.maximum((g * r).sum(-1) / np.maximum((g * g).sum(-1), 1e-12), 0)
        A, b = np.where(neg, A2, A), np.where(neg, 0, b)
    res = r - b[..., None] - A[..., None] * g
    return (res ** 2).sum(-1)


def log_prior(roof_edge_az: float | None = None, tilt_mu: float = 22, tilt_sd: float = 10, kappa: float = 6.0) -> np.ndarray:
    t = -0.5 * ((TILT - tilt_mu) / tilt_sd) ** 2
    centres = [180.0]
    if roof_edge_az is not None and np.isfinite(roof_edge_az):
        for k in range(4):                                                            # the 4 edge normals; keep the 2 nearest south
            centres.append((roof_edge_az + 90 * k) % 360)
        centres = [180.0] + sorted(centres[1:], key=lambda a: abs(((a - 180 + 180) % 360) - 180))[:2]
    w = np.array([0.5] + [0.25] * (len(centres) - 1)); w /= w.sum()
    az = sum(wi * np.exp(kappa * np.cos(np.radians(AZ - c))) for wi, c in zip(w, centres))
    return t[:, None] + np.log(az / az.max())[None, :]


def fit(r: np.ndarray, nspec: np.ndarray, prior: np.ndarray | None = None, Z: np.ndarray | None = None) -> dict:
    """r: (K,) reflectance; nspec: (K,3); Z: (K,p) nuisance covariates (illumination/view terms; intercept added).
    Null model: r = Z beta + e (every roof brightens and darkens with season and view angle).
    Glint model: r = Z beta + A g(theta) + e, A >= 0. Both are profiled in closed form after projecting out Z."""
    ok = np.isfinite(r)
    if Z is not None:
        ok &= np.isfinite(Z).all(1)
    r, nspec = r[ok], nspec[ok]
    K = r.size
    if K < 12:
        return {"status": "too_few_scenes", "n_scenes": int(K)}
    Zm = np.ones((K, 1)) if Z is None else np.column_stack([np.ones(K), Z[ok]])
    Q, _ = np.linalg.qr(Zm)
    rp = r - Q @ (Q.T @ r)
    rss0 = float(rp @ rp)
    cos = np.clip(np.einsum("tac,kc->tak", GRID_N, nspec), -1, 1)
    theta = np.degrees(np.arccos(cos))
    lls = []
    for sgm in SIGMAS:
        g = np.exp(-theta ** 2 / (2 * sgm ** 2))
        gp = g - (g @ Q) @ Q.T
        gg = (gp * gp).sum(-1)
        gr = gp @ rp
        A = np.maximum(np.where(gg > 1e-12, gr / np.maximum(gg, 1e-12), 0), 0)
        rss = rss0 - A * A * gg
        lls.append(-0.5 * K * np.log(np.maximum(rss / K, 1e-12)))
    ll = np.logaddexp.reduce(np.stack(lls), axis=0) - np.log(len(SIGMAS))
    sig_best = SIGMAS[int(np.argmax([l.max() for l in lls]))]
    ll0 = -0.5 * K * np.log(max(rss0 / K, 1e-12))
    lr = 2 * (max(l.max() for l in lls) - ll0)
    post = ll + (prior if prior is not None else 0)
    post = post - post.max()
    P = np.exp(post); P /= P.sum()
    it, ia = np.unravel_index(np.argmax(P), P.shape)
    pt, pa = P.sum(1), P.sum(0)

    def ci(p, x):
        c = np.cumsum(p)
        return [float(x[np.searchsorted(c, 0.05)]), float(x[min(np.searchsorted(c, 0.95), len(x) - 1)])]
    return {"status": "ok", "n_scenes": int(K), "tilt_map": float(TILT[it]), "az_map": float(AZ[ia]), "tilt_ci90": ci(pt, TILT), "az_ci90": ci(pa, AZ),
            "sigma_best": float(sig_best), "lr_stat": float(lr), "glint_detected": bool(lr > 13.8)}


def nuisance(G: pd.DataFrame) -> np.ndarray:
    """Illumination and view covariates shared by every surface: cos(sun zenith), its square, view zenith."""
    c = np.cos(np.radians(G.sun_zen.to_numpy()))
    return np.column_stack([c, c * c, G.view_zen_b08.to_numpy()])


def observable(tilt: float, az: float, nspec: np.ndarray, tol_deg: float = 6.0) -> bool:
    n = unit(tilt, az)
    return bool((np.degrees(np.arccos(np.clip(nspec @ n, -1, 1))) < tol_deg).sum() >= 2)


# ---------------------------------------------------------------- simulation (real geometry)
def simulate(n: int = 600, seed: int = 0) -> dict:
    g = scene_geometry()
    ns = spec_normal(g.sun_zen.to_numpy(), g.sun_az.to_numpy(), g.view_zen_b08.to_numpy(), g.view_az_b08.to_numpy())
    rng = np.random.default_rng(seed)
    rows = []
    for i in range(n):
        tilt = rng.uniform(5, 40)
        az = rng.uniform(90, 270)
        frac = rng.choice([0.1, 0.25, 0.5, 1.0])                                      # share of the 10 m pixel covered by the array
        A_full = rng.uniform(0.15, 0.6)                                               # glint amplitude of a fully covered pixel (B08)
        noise = rng.uniform(0.01, 0.03)
        keep = rng.random(len(ns)) > rng.uniform(0.1, 0.4)                            # residual cloud / masking gaps
        th = np.degrees(np.arccos(np.clip(ns @ unit(tilt, az), -1, 1)))
        sig = rng.uniform(2.5, 6)
        r = 0.25 + frac * A_full * np.exp(-th ** 2 / (2 * sig ** 2)) + rng.normal(0, noise, len(ns))
        r[~keep] = np.nan
        res = fit(r, ns, log_prior())
        obs = observable(tilt, az, ns[keep])
        if res["status"] != "ok":
            continue
        n_true, n_hat = unit(tilt, az), unit(res["tilt_map"], res["az_map"])
        rows.append({"tilt": tilt, "az": az, "frac": frac, "amp": A_full, "noise": noise, "observable": obs, "detected": res["glint_detected"],
                     "tilt_err": res["tilt_map"] - tilt, "az_err": (res["az_map"] - az + 180) % 360 - 180,
                     "ang_err": float(np.degrees(np.arccos(np.clip(n_true @ n_hat, -1, 1)))),
                     "in_ci_tilt": res["tilt_ci90"][0] <= tilt <= res["tilt_ci90"][1], "in_ci_az": res["az_ci90"][0] <= az <= res["az_ci90"][1]})
    df = pd.DataFrame(rows)
    df.to_parquet(DIR / "simulation.parquet")

    def summ(d):
        dd = d[d.detected]
        return {"n": int(len(d)), "fit_rate": float(d.detected.mean()) if len(d) else None,
                "median_angular_error_deg": float(dd.ang_err.median()) if len(dd) else None,
                "p90_angular_error_deg": float(dd.ang_err.quantile(0.9)) if len(dd) else None,
                "median_abs_az_error_deg": float(dd.az_err.abs().median()) if len(dd) else None,
                "median_abs_tilt_error_deg": float(dd.tilt_err.abs().median()) if len(dd) else None,
                "ci90_coverage_az": float(dd.in_ci_az.mean()) if len(dd) else None}
    out = {"n_scenes_geometry": int(len(g)), "date_range": f"{g.datetime.min()[:10]} to {g.datetime.max()[:10]}",
           "nspec_tilt_range_deg": [float(tilt_az(ns)[0].min()), float(tilt_az(ns)[0].max())],
           "nspec_az_range_deg": [float(tilt_az(ns)[1].min()), float(tilt_az(ns)[1].max())],
           "all": summ(df), "observable_only": summ(df[df.observable]), "unobservable": summ(df[~df.observable]),
           "by_pixel_fraction": {str(f): summ(df[(df.frac == f) & df.observable]) for f in sorted(df.frac.unique())},
           "by_azimuth": {lab: summ(df[(df.az >= lo) & (df.az < hi)]) for lab, lo, hi in [("E 90-135", 90, 135), ("SE 135-170", 135, 170), ("S 170-190", 170, 190), ("SW 190-225", 190, 225), ("W 225-270", 225, 270)]},
           "share_orientations_observable": float(df.observable.mean())}
    (DIR / "simulation.json").write_text(json.dumps(out, indent=1))
    return out


# ---------------------------------------------------------------- application to real arrays
def extract_scene_values(min_area: float = 150.0, controls: bool = False) -> pd.DataFrame:
    """Per-scene mean B03/B08 reflectance over pixels >= 50 % inside each traced array (SCL-clear only)."""
    import os
    import rasterio
    import shapely
    from rasterio.features import rasterize
    from rasterio.transform import from_origin
    from thesis.s2ts import grid
    os.environ.setdefault("AWS_NO_SIGN_REQUEST", "YES")
    p = DIR / ("scene_values_controls.parquet" if controls else "scene_values.parquet")
    if p.exists():
        return pd.read_parquet(p)
    g = scene_geometry()
    if controls:                                          # presumed-negative roofs of similar size: the false-glint control group
        geo = pd.read_parquet(OUT / "detect" / "geoms.parquet")
        geo = geo[(geo.label == "presumed_negative") & (geo.area_m2 >= min_area)].sample(1500, random_state=0)
        pv = pd.DataFrame({"pv_id": geo.id.to_numpy(), "area": geo.area_m2.to_numpy(), "x": geo.x.to_numpy(), "y": geo.y.to_numpy(), "wkb": geo.wkb.to_numpy()})
    else:
        pv = pd.read_parquet(OUT / "pv_outlines.parquet")
        pv = pv[pv.area >= min_area].reset_index(drop=True)
    geoms = shapely.from_wkb(pv.wkb)
    x0, y0, x1, y1, W, H = grid()
    tr = from_origin(x0, y1, 10, 10)
    fine = rasterize(((gg, i + 1) for i, gg in enumerate(geoms)), out_shape=(H * 4, W * 4), transform=from_origin(x0, y1, 2.5, 2.5), dtype="int32")
    # pixel belongs to array k if >= 50 % of its 16 sub-cells are k
    blocks = fine.reshape(H, 4, W, 4).transpose(0, 2, 1, 3).reshape(H, W, 16)
    mode = np.zeros((H, W), "int32")
    nz = blocks.max(-1) > 0
    for j, i in zip(*np.where(nz)):
        v, c = np.unique(blocks[j, i][blocks[j, i] > 0], return_counts=True)
        if c.max() >= 8:
            mode[j, i] = v[np.argmax(c)]
    lab = mode
    m = lab > 0
    idx = lab[m]
    n = len(pv)

    def one(r):
        out = {}
        try:
            with rasterio.open(r.href_scl) as s:
                scl = s.read(1, window=rasterio.windows.from_bounds(x0, y0, x1, y1, transform=s.transform), out_shape=(H, W), boundless=True, fill_value=0)
            ok = np.isin(scl, (4, 5, 6, 7))[m]
            for band, href in (("b03", r.href_green), ("b08", r.href_nir)):
                with rasterio.open(href) as s:
                    a = s.read(1, window=rasterio.windows.from_bounds(x0, y0, x1, y1, transform=s.transform), out_shape=(H, W), boundless=True, fill_value=0).astype("float32")[m] / 10000.0
                v = ok & (a > 0)
                ssum = np.bincount(idx[v], weights=a[v], minlength=n + 1)[1:]
                cnt = np.bincount(idx[v], minlength=n + 1)[1:]
                out[band] = np.divide(ssum, cnt, out=np.full(n, np.nan), where=cnt > 0)
        except Exception as e:  # noqa: BLE001
            log.warning("scene %s skipped: %s", r.id, e)
            return None
        return r.id, out
    from concurrent.futures import ThreadPoolExecutor
    with ThreadPoolExecutor(8) as ex:
        res = [x for x in ex.map(one, list(g.itertuples())) if x]
    rows = []
    for sid, o in res:
        rows.append(pd.DataFrame({"pv_id": pv.pv_id, "scene": sid, "b03": o["b03"], "b08": o["b08"]}))
    df = pd.concat(rows)
    df.to_parquet(p)
    pv[["pv_id", "area", "x", "y", "wkb"]].to_parquet(DIR / ("controls.parquet" if controls else "arrays.parquet"))
    return df


def _run_set(sv: pd.DataFrame, arr: pd.DataFrame, g: pd.DataFrame, min_scenes: int) -> pd.DataFrame:
    import shapely
    rect = shapely.oriented_envelope(shapely.from_wkb(arr.wkb))
    edge = {}
    for pid, r in zip(arr.pv_id, rect):
        c = np.asarray(r.exterior.coords)[:2]
        edge[pid] = float(np.degrees(np.arctan2(*(c[1] - c[0]))) % 90)
    meta = arr.set_index("pv_id")
    rows = []
    for pid, grp in sv.groupby("pv_id"):
        grp = grp[grp.scene.isin(g.index)]
        if grp.b08.notna().sum() < min_scenes:
            continue
        G = g.loc[grp.scene]
        ns = spec_normal(G.sun_zen.to_numpy(), G.sun_az.to_numpy(), G.view_zen_b08.to_numpy(), G.view_az_b08.to_numpy())
        res = fit(grp.b08.to_numpy(), ns, log_prior(roof_edge_az=edge[pid]), Z=nuisance(G))
        if res.get("status") != "ok":
            continue
        a = meta.loc[pid]
        rows.append({"pv_id": int(pid), "area": float(a.area), "x": float(a.x), "y": float(a.y), "n_scenes": res["n_scenes"], "lr": res["lr_stat"],
                     "tilt": res["tilt_map"], "az": res["az_map"]})
    return pd.DataFrame(rows)


def apply(min_scenes: int = 20) -> dict:
    g = scene_geometry().set_index("id")
    sim = pd.read_parquet(DIR / "simulation.parquet")
    sd = sim[sim.detected & sim.observable]
    cal = {"az_abs_err_p90": float(sd.az_err.abs().quantile(0.9)), "tilt_abs_err_p90": float(sd.tilt_err.abs().quantile(0.9))}
    D = _run_set(extract_scene_values(), pd.read_parquet(DIR / "arrays.parquet"), g, min_scenes)
    C = _run_set(extract_scene_values(controls=True), pd.read_parquet(DIR / "controls.parquet"), g, min_scenes)
    # Threshold set on the CONTROL group: the LR exceeded by only 5 % of non-PV roofs (empirical false-glint rate 5 %).
    thr = float(np.quantile(C.lr, 0.95)) if len(C) else 13.8
    D["glint"] = D.lr > thr
    C["glint"] = C.lr > thr
    D.to_parquet(DIR / "applied.parquet")
    C.to_parquet(DIR / "applied_controls.parquet")
    gl = D[D.glint]
    hist = np.histogram(gl.az, bins=np.arange(90, 271, 15))[0].tolist() if len(gl) else [0] * 12
    out = {"n_arrays": int(len(D)), "n_controls": int(len(C)), "lr_threshold_from_controls": thr,
           "lr_median_pv": float(D.lr.median()), "lr_median_controls": float(C.lr.median()),
           "n_glint": int(len(gl)), "glint_rate": float(D.glint.mean()), "false_glint_rate_controls": float(C.glint.mean()),
           "excess_glint_rate": float(D.glint.mean() - C.glint.mean()),
           "naive_threshold_glint_rate_pv": float((D.lr > 13.8).mean()), "naive_threshold_glint_rate_controls": float((C.lr > 13.8).mean()),
           "median_tilt": float(gl.tilt.median()) if len(gl) else None, "median_az": float(gl.az.median()) if len(gl) else None,
           "az_hist_90_270_by15": hist, "calibrated_error_p90": cal,
           "note": f"B08 over ~{int(D.n_scenes.median()) if len(D) else 0} clear scenes per array, illumination covariates (cos sun zenith, its square, view zenith) "
                   f"in both null and glint models, roof-edge prior. The detection threshold is set so only 5 % of {len(C)} non-PV control roofs pass; the PV "
                   f"glint rate above that is the share of arrays whose orientation the method can read. Errors are simulation-calibrated "
                   f"(az +/- {cal['az_abs_err_p90']:.0f} deg, tilt +/- {cal['tilt_abs_err_p90']:.0f} deg, 90 %). Arrays without a glint get no orientation."}
    (DIR / "applied.json").write_text(json.dumps(out, indent=1))
    return out

# ---------------------------------------------------------------- v2: longer record, joint multi-band fit, neighbourhood pooling
BANDS_V2 = {"b03": ("B03", 2), "b04": ("B04", 3), "b08": ("B08", 7), "b8a": ("B8A", 8)}     # PC asset, granule bandId


def scene_geometry_v2(date_range: str = "2019-01-01/2025-12-31", max_cloud: float = 30) -> pd.DataFrame:
    p = DIR / "scene_geometry_v2.parquet"
    if p.exists():
        return pd.read_parquet(p)
    import planetary_computer as pc
    import pystac_client
    from concurrent.futures import ThreadPoolExecutor
    c = pystac_client.Client.open("https://planetarycomputer.microsoft.com/api/stac/v1", modifier=pc.sign_inplace)
    its = list(c.search(collections=["sentinel-2-l2a"], bbox=BBOX, datetime=date_range, query={"eo:cloud_cover": {"lt": max_cloud}}, max_items=3000).items())
    cli = httpx.Client(timeout=90, transport=httpx.HTTPTransport(retries=3))

    def one(it):
        try:
            x = cli.get(pc.sign(it.assets["granule-metadata"].href)).text
            sz, sa = _f(x, "Mean_Sun_Angle")
            row = {"id": it.id, "datetime": it.properties["datetime"], "tile": it.properties.get("s2:mgrs_tile"), "sun_zen": sz, "sun_az": sa,
                   "baseline": str(it.properties.get("s2:processing_baseline", "00.00")), "href_scl": it.assets["SCL"].href}
            for k, (asset, bid) in BANDS_V2.items():
                vz, va = _f(x, None, bid)
                row[f"view_zen_{k}"], row[f"view_az_{k}"], row[f"href_{k}"] = vz, va, it.assets[asset].href
            return row
        except Exception:  # noqa: BLE001
            return None
    with ThreadPoolExecutor(12) as ex:
        rows = [r for r in ex.map(one, its) if r]
    df = pd.DataFrame(rows).sort_values("datetime").reset_index(drop=True)
    df.to_parquet(p)
    return df


def extract_v2(controls: bool = False) -> pd.DataFrame:
    """Per-scene mean reflectance of each array (or control roof) in 4 bands, SCL-clear pixels >= 50 % inside the outline."""
    import planetary_computer as pc
    import rasterio
    import shapely
    from concurrent.futures import ThreadPoolExecutor
    from rasterio.features import rasterize
    from rasterio.transform import from_origin
    from thesis.s2ts import grid
    p = DIR / ("v2_values_controls.parquet" if controls else "v2_values.parquet")
    if p.exists():
        return pd.read_parquet(p)
    g = scene_geometry_v2()
    arr = pd.read_parquet(DIR / ("controls.parquet" if controls else "arrays.parquet"))
    geoms = shapely.from_wkb(arr.wkb)
    x0, y0, x1, y1, W, H = grid()
    fine = rasterize(((gg, i + 1) for i, gg in enumerate(geoms)), out_shape=(H * 4, W * 4), transform=from_origin(x0, y1, 2.5, 2.5), dtype="int32")
    blocks = fine.reshape(H, 4, W, 4).transpose(0, 2, 1, 3).reshape(H, W, 16)
    lab = np.zeros((H, W), "int32")
    for j, i in zip(*np.where(blocks.max(-1) > 0)):
        v, cnt = np.unique(blocks[j, i][blocks[j, i] > 0], return_counts=True)
        if cnt.max() >= 8:
            lab[j, i] = v[np.argmax(cnt)]
    m = lab > 0
    idx = lab[m]
    n = len(arr)

    def one(r):
        try:
            def win(s):
                return rasterio.windows.from_bounds(x0, y0, x1, y1, transform=s.transform)
            with rasterio.open(pc.sign(r.href_scl)) as s:
                scl = s.read(1, window=win(s), out_shape=(H, W), boundless=True, fill_value=0)
            ok = np.isin(scl, (4, 5, 6, 7))[m]
            off = 1000 if r.baseline >= "04.00" else 0                                  # PC keeps the baseline-04 offset
            out = {}
            for k in BANDS_V2:
                with rasterio.open(pc.sign(getattr(r, f"href_{k}"))) as s:
                    a = s.read(1, window=win(s), out_shape=(H, W), boundless=True, fill_value=0).astype("float32")[m]
                v = ok & (a > off)
                a = (a - off) / 10000.0
                ss = np.bincount(idx[v], weights=a[v], minlength=n + 1)[1:]
                cc = np.bincount(idx[v], minlength=n + 1)[1:]
                out[k] = np.divide(ss, cc, out=np.full(n, np.nan), where=cc > 0)
            return r.id, out
        except Exception as e:  # noqa: BLE001
            log.warning("scene %s skipped: %s", r.id, e)
            return None
    with ThreadPoolExecutor(8) as ex:
        res = [x for x in ex.map(one, list(g.itertuples())) if x]
    df = pd.concat([pd.DataFrame({"pv_id": arr.pv_id, "scene": sid, **o}) for sid, o in res])
    df.to_parquet(p)
    return df


def fit_multi(R: np.ndarray, NS: list, Z: np.ndarray, prior: np.ndarray | None = None) -> dict:
    """Joint fit over bands: shared orientation and lobe width, band-specific baseline (Z beta_b) and amplitude A_b >= 0."""
    ok = np.isfinite(R).all(1) & np.isfinite(Z).all(1)
    R, Z = R[ok], Z[ok]
    NS = [n[ok] for n in NS]
    K, B = R.shape
    if K < 20:
        return {"status": "too_few_scenes", "n_scenes": int(K)}
    Q, _ = np.linalg.qr(np.column_stack([np.ones(K), Z]))
    Rp = R - Q @ (Q.T @ R)
    rss0 = (Rp ** 2).sum(0)
    th = [np.degrees(np.arccos(np.clip(np.einsum("tac,kc->tak", GRID_N, n), -1, 1))) for n in NS]
    lls = []
    for sgm in SIGMAS:
        tot = 0.0
        for b in range(B):
            gb = np.exp(-th[b] ** 2 / (2 * sgm ** 2))
            gp = gb - (gb @ Q) @ Q.T
            gg = (gp * gp).sum(-1)
            gr = gp @ Rp[:, b]
            A = np.maximum(np.where(gg > 1e-12, gr / np.maximum(gg, 1e-12), 0), 0)
            tot = tot - 0.5 * K * np.log(np.maximum((rss0[b] - A * A * gg) / K, 1e-12))
        lls.append(tot)
    ll0 = float(sum(-0.5 * K * np.log(max(r / K, 1e-12)) for r in rss0))
    ll = np.logaddexp.reduce(np.stack(lls), axis=0) - np.log(len(SIGMAS))
    lr = 2 * (max(l.max() for l in lls) - ll0)
    post = ll + (prior if prior is not None else 0)
    post -= post.max()
    P = np.exp(post)
    P /= P.sum()
    it, ia = np.unravel_index(np.argmax(P), P.shape)
    return {"status": "ok", "n_scenes": int(K), "tilt_map": float(TILT[it]), "az_map": float(AZ[ia]), "lr_stat": float(lr), "post": P}


def apply_v2(min_scenes: int = 40, pool_radius_m: float = 400.0) -> dict:
    import shapely
    g = scene_geometry_v2().set_index("id")
    sim = pd.read_parquet(DIR / "simulation.parquet")
    sd = sim[sim.detected & sim.observable]
    cal = {"az_abs_err_p90": float(sd.az_err.abs().quantile(0.9)), "tilt_abs_err_p90": float(sd.tilt_err.abs().quantile(0.9))}

    def run_set(controls: bool):
        sv = extract_v2(controls)
        arr = pd.read_parquet(DIR / ("controls.parquet" if controls else "arrays.parquet"))
        rect = shapely.oriented_envelope(shapely.from_wkb(arr.wkb))
        edge = {}
        for pid, r in zip(arr.pv_id, rect):
            c2 = np.asarray(r.exterior.coords)
            edge[pid] = float(np.degrees(np.arctan2(*(c2[1] - c2[0]))) % 90)
        meta = arr.set_index("pv_id")
        rows, posts = [], {}
        for pid, grp in sv.groupby("pv_id"):
            grp = grp[grp.scene.isin(g.index)]
            if grp.b08.notna().sum() < min_scenes:
                continue
            G = g.loc[grp.scene]
            NS = [spec_normal(G.sun_zen.to_numpy(), G.sun_az.to_numpy(), G[f"view_zen_{k}"].to_numpy(), G[f"view_az_{k}"].to_numpy()) for k in BANDS_V2]
            cz = np.cos(np.radians(G.sun_zen.to_numpy()))
            Z = np.column_stack([cz, cz * cz, G.view_zen_b08.to_numpy()])
            res = fit_multi(grp[list(BANDS_V2)].to_numpy(), NS, Z, log_prior(roof_edge_az=edge[pid]))
            if res.get("status") != "ok":
                continue
            a = meta.loc[pid]
            rows.append({"pv_id": int(pid), "area": float(a.area), "x": float(a.x), "y": float(a.y), "n_scenes": res["n_scenes"], "lr": res["lr_stat"],
                         "tilt": res["tilt_map"], "az": res["az_map"]})
            posts[int(pid)] = res["post"]
        return pd.DataFrame(rows), posts
    D, posts = run_set(False)
    C, _ = run_set(True)
    thr = float(np.quantile(C.lr, 0.95))
    D["glint"] = D.lr > thr
    xy = D[["x", "y"]].to_numpy()
    conf = D.glint.to_numpy()
    pt, pa = [], []
    for i, r in D.iterrows():
        dd = np.hypot(*(xy - xy[i]).T)
        nb = conf & (dd < pool_radius_m) & (dd > 0)
        Pi = posts[int(r.pv_id)]
        if nb.sum() >= 3:
            h = np.histogram(D.az[nb], bins=np.append(AZ - 2, AZ[-1] + 2))[0].astype(float) + 0.5
            Pi = Pi * (h / h.sum())[None, :]
            Pi = Pi / Pi.sum()
        it, ia = np.unravel_index(np.argmax(Pi), Pi.shape)
        pt.append(float(TILT[it]))
        pa.append(float(AZ[ia]))
    D["tilt_pooled"], D["az_pooled"] = pt, pa
    D.to_parquet(DIR / "applied_v2.parquet")
    gl = D[D.glint]
    v1 = json.loads((DIR / "applied.json").read_text())
    out = {"version": "v2: 2019-2025, joint B03/B04/B08/B8A, control-calibrated threshold, neighbourhood pooling", "n_scenes_available": int(len(g)),
           "n_arrays": int(len(D)), "n_controls": int(len(C)), "lr_threshold_from_controls": thr,
           "n_glint": int(len(gl)), "glint_rate": float(D.glint.mean()), "false_glint_rate_controls": float((C.lr > thr).mean()),
           "excess_glint_rate": float(D.glint.mean() - (C.lr > thr).mean()), "v1_glint_rate": v1.get("glint_rate"),
           "median_tilt": float(gl.tilt_pooled.median()) if len(gl) else None, "median_az": float(gl.az_pooled.median()) if len(gl) else None,
           "az_hist_90_270_by15": np.histogram(gl.az_pooled, bins=np.arange(90, 271, 15))[0].tolist() if len(gl) else [0] * 12,
           "calibrated_error_p90": cal,
           "physical_ceiling": "Only orientations whose normal can bisect sun and satellite at 10:30 can glint (simulation: ~24 % of plausible orientations).",
           "note": f"Joint 4-band likelihood over {int(D.n_scenes.median()) if len(D) else 0} clear scenes per array (median), illumination covariates in null and glint "
                   f"models, roof-edge prior, threshold set on {len(C)} non-PV roofs (5 % false glint). Orientation for glinting arrays is pooled with confident "
                   f"neighbours within {pool_radius_m:.0f} m."}
    (DIR / "applied.json").write_text(json.dumps(out, indent=1))
    return out



if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO)
    if sys.argv[1:] == ["simulate"]:
        print(json.dumps(simulate(), indent=1))
    if sys.argv[1:] == ["apply_v2"]:
        print(json.dumps(apply_v2(), indent=1))
    if sys.argv[1:] == ["apply"]:
        print(json.dumps(apply(), indent=1))
