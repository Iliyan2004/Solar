"""Per-building PV-likeness classifier from Sentinel-2 spectra, trained with positive-unlabelled (PU) labels from OpenStreetMap.

Positive = footprint intersects a hand-mapped PV outline. Everything else is UNLABELLED, not negative: OSM misses PV, so the
metrics below are conservative for recall of the true population and cannot give true precision. Validation is spatial-block
cross-validation (1 km blocks) so neighbouring buildings never sit in both train and test. An area-only baseline is reported:
the model is only worth using if spectra add skill beyond "bigger roofs carry PV".
"""

from __future__ import annotations

import json
from pathlib import Path

import numpy as np
import pandas as pd
import rasterio
import shapely
from rasterio.features import rasterize
from sklearn.metrics import average_precision_score, roc_auc_score
from sklearn.model_selection import GroupKFold
from sqlalchemy import text

from backend.app.core.db import get_engine

NAMES = ["B02", "B03", "B04", "B05", "B06", "B07", "B08", "B8A", "B11", "B12"]


def load_buildings() -> pd.DataFrame:
    with get_engine().connect() as c:
        rows = c.execute(text(
            "SELECT DISTINCT ON (b.id) b.id, b.building_id, b.area_m2, ST_AsBinary(ST_Transform(b.geom, 32643)) AS wkb, "
            "EXISTS (SELECT 1 FROM solar_detections d WHERE d.branch='osm_mapped' AND ST_Intersects(d.geom, b.geom)) AS pos "
            "FROM buildings b JOIN study_areas a ON ST_Intersects(b.geom, a.geom) WHERE b.area_m2 >= 15 ORDER BY b.id")).all()
    df = pd.DataFrame(rows, columns=["id", "building_id", "area_m2", "wkb", "pos"])
    df["geom"] = shapely.from_wkb(df["wkb"].map(bytes))
    return df.drop(columns="wkb")


def features(df: pd.DataFrame, tif: Path) -> pd.DataFrame:
    with rasterio.open(tif) as src:
        b = shapely.total_bounds(df["geom"].to_numpy())
        win = rasterio.windows.from_bounds(b[0] - 40, b[1] - 40, b[2] + 40, b[3] + 40, src.transform).round_offsets().round_lengths()
        arr = src.read(window=win).astype("float32")
        tr = src.window_transform(win)
    lab = rasterize(((g, i + 1) for i, g in enumerate(df["geom"])), out_shape=arr.shape[1:], transform=tr, all_touched=True, dtype="int32")
    valid = arr[2] > 0
    n = len(df)
    idx = lab[valid & (lab > 0)]
    cnt = np.bincount(idx, minlength=n + 1)[1:].astype("float32")
    out = {"n_px": cnt}
    X = arr / 10000.0
    eps = 1e-6
    layers = {nm: X[i] for i, nm in enumerate(NAMES)}
    layers["NDVI"] = (X[6] - X[2]) / (X[6] + X[2] + eps)
    layers["NDBI"] = (X[8] - X[6]) / (X[8] + X[6] + eps)
    layers["bright"] = X[:3].mean(0)
    layers["swir_ratio"] = X[8] / (X[9] + eps)
    layers["vis_nir"] = X[2] / (X[6] + eps)
    for nm, L in layers.items():
        s = np.bincount(idx, weights=L[valid & (lab > 0)], minlength=n + 1)[1:]
        s2 = np.bincount(idx, weights=L[valid & (lab > 0)] ** 2, minlength=n + 1)[1:]
        m = np.divide(s, cnt, out=np.full(n, np.nan, dtype="float64"), where=cnt > 0)
        out[f"{nm}_mean"] = m
        if nm in ("B04", "B08", "B11", "NDVI", "bright"):
            out[f"{nm}_std"] = np.sqrt(np.maximum(np.divide(s2, cnt, out=np.zeros(n), where=cnt > 0) - m ** 2, 0))
    # local context: mean NDVI/brightness in a 50 m neighbourhood (separates a bright roof from a bright district)
    from scipy.ndimage import uniform_filter
    for nm in ("NDVI", "bright"):
        ctx = uniform_filter(np.where(valid, layers[nm], 0), 11) / np.maximum(uniform_filter(valid.astype("float32"), 11), 1e-3)
        s = np.bincount(idx, weights=ctx[valid & (lab > 0)], minlength=n + 1)[1:]
        out[f"{nm}_ctx"] = np.divide(s, cnt, out=np.full(n, np.nan), where=cnt > 0)
    f = pd.DataFrame(out)
    f["log_area"] = np.log1p(df["area_m2"].to_numpy())
    cen = shapely.centroid(df["geom"].to_numpy())
    f["_bx"], f["_by"] = (shapely.get_x(cen) // 1000).astype(int), (shapely.get_y(cen) // 1000).astype(int)
    for nm in ("B04", "B08", "B11", "bright"):
        f[f"{nm}_rel"] = f[f"{nm}_mean"] - f[f"{nm}_ctx"] if f"{nm}_ctx" in f else np.nan
    f["bright_rel"] = f["bright_mean"] - f["bright_ctx"]
    f["NDVI_rel"] = f["NDVI_mean"] - f["NDVI_ctx"]
    return f.drop(columns=[c for c in f.columns if c.endswith("_rel") and c not in ("bright_rel", "NDVI_rel")])


def _fit(Xtr, ytr, seed=0):
    import xgboost as xgb
    spw = (len(ytr) - ytr.sum()) / max(ytr.sum(), 1)
    m = xgb.XGBClassifier(n_estimators=400, max_depth=5, learning_rate=0.05, subsample=0.8, colsample_bytree=0.8, scale_pos_weight=min(spw, 20.0),
                          tree_method="hist", device="cuda", random_state=seed, eval_metric="aucpr", min_child_weight=3)
    m.fit(Xtr, ytr)
    return m


def evaluate_and_fit(df: pd.DataFrame, F: pd.DataFrame, n_splits: int = 5) -> tuple[object, np.ndarray, dict]:
    y = df["pos"].to_numpy().astype(int)
    cols = [c for c in F.columns if not c.startswith("_") and c != "n_px"]
    X = F[cols].to_numpy(dtype="float32")
    ok = (F["n_px"].to_numpy() > 0)
    groups = (F["_bx"].astype(str) + "_" + F["_by"].astype(str)).to_numpy()
    oof = np.full(len(y), np.nan)
    base = np.full(len(y), np.nan)
    for tr, te in GroupKFold(n_splits).split(X, y, groups):
        tr, te = tr[ok[tr]], te[ok[te]]
        oof[te] = _fit(X[tr], y[tr]).predict_proba(X[te])[:, 1]
        ia = cols.index("log_area")
        base[te] = _fit(X[tr][:, [ia]], y[tr]).predict_proba(X[te][:, [ia]])[:, 1]
    m = ok & ~np.isnan(oof)
    area = df["area_m2"].to_numpy()
    res = {"n_buildings": int(len(y)), "n_with_pixels": int(ok.sum()), "n_positive_osm_mapped": int(y.sum()), "positive_rate": float(y[ok].mean()), "cv": "spatial 1 km blocks, GroupKFold(5)",
           "roc_auc": float(roc_auc_score(y[m], oof[m])), "pr_auc": float(average_precision_score(y[m], oof[m])), "baseline_area_only_roc_auc": float(roc_auc_score(y[m], base[m])),
           "baseline_area_only_pr_auc": float(average_precision_score(y[m], base[m])), "pr_auc_if_random": float(y[m].mean())}
    thr = float(np.quantile(oof[m], 1 - max(y[m].mean(), 0.01)))              # flag the same share as the OSM positive rate
    res["threshold_flag_same_rate_as_osm"] = thr
    bands = [("<50 m2", 0, 50), ("50-200", 50, 200), ("200-1000", 200, 1000), (">=1000", 1000, 1e9)]
    res["by_size"] = []
    for nm, lo, hi in bands:
        s = m & (area >= lo) & (area < hi)
        if s.sum() < 30 or y[s].sum() < 5 or y[s].sum() == s.sum():
            res["by_size"].append({"class": nm, "n": int(s.sum()), "n_pos": int(y[s].sum()), "roc_auc": None})
            continue
        res["by_size"].append({"class": nm, "n": int(s.sum()), "n_pos": int(y[s].sum()), "positive_rate": float(y[s].mean()), "roc_auc": float(roc_auc_score(y[s], oof[s])),
                               "recall_at_threshold": float((oof[s & (y == 1)] >= thr).mean()), "flag_rate_among_unlabelled": float((oof[s & (y == 0)] >= thr).mean())})
    model = _fit(X[ok], y[ok])
    imp = sorted(zip(cols, model.feature_importances_.tolist()), key=lambda t: -t[1])[:10]
    res["top_features"] = imp
    score = np.full(len(y), np.nan)
    score[ok] = model.predict_proba(X[ok])[:, 1]
    score_oof = oof                                                       # honest scores for labelled buildings: out-of-block predictions
    return model, np.where(np.isnan(score_oof), score, score_oof), res
