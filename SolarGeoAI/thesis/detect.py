"""PV detection benchmark and quarterly application (proposal 5.5, 5.9, objective 2, RQ1).

Building-level models, all trained on the same labels and spatial splits (thesis.labels):
  LR-S2        regularised logistic regression on S2 footprint spectra, indices, context and roof size (the proposal's classifier)
  LR-S2S1      the same plus Sentinel-1 VV/VH asc/desc statistics
  XGB-S2       gradient-boosted trees, S2 features
  XGB-S2S1     gradient-boosted trees, S2 + S1 features
  (+ foundation-model embeddings when available: TESSERA / TerraMind rows are added by thesis.foundation)
Training data: positives vs presumed negatives + unlabelled (positive-unlabelled; unlabelled weighted 0.5). Threshold chosen on
the validation blocks (max F1 on positives vs presumed negatives). Test metrics on the test blocks only:
  ROC-AUC and PR-AUC (positives vs presumed negatives = the only labels that can give precision), F1/precision/recall at the
  validation threshold, recall by roof size and building density, block-bootstrap 90 % intervals (1 km blocks resampled),
  McNemar's exact test between every pair of models on the same test buildings.
The selected model is then applied to every quarterly composite 2018-2025 -> p(building, quarter), the input to dating.
"""

from __future__ import annotations

import json
import logging
from itertools import combinations
from pathlib import Path

import numpy as np
import pandas as pd
import rasterio
import shapely
from rasterio.features import rasterize
from scipy.stats import binomtest
from sklearn.linear_model import LogisticRegression
from sklearn.metrics import average_precision_score, f1_score, roc_auc_score
from sklearn.pipeline import make_pipeline
from sklearn.preprocessing import StandardScaler
from sqlalchemy import text

from backend.app.core.db import get_engine
from geospatial.detection.building_classifier import features as s2_features
from thesis.study import BBOX, OUT, QUARTERS

log = logging.getLogger("detect")
DIR = OUT / "detect"
DIR.mkdir(parents=True, exist_ok=True)
REF_Q = "2025Q4"          # OSM outlines were traced on 2025-26 imagery, so labels describe the end of 2025


def geometries() -> pd.DataFrame:
    p = DIR / "geoms.parquet"
    if p.exists():
        g = pd.read_parquet(p)
        g["geom"] = shapely.from_wkb(g.wkb)
        return g
    lab = pd.read_parquet(OUT / "building_labels.parquet")
    with get_engine().connect() as c:
        rows = c.execute(text("SELECT id, ST_AsBinary(ST_Transform(geom,32643)) FROM buildings WHERE ST_Intersects(geom, ST_MakeEnvelope(:a,:b,:c,:d,4326)) AND area_m2 >= 15"),
                         dict(zip("abcd", BBOX))).all()
    g = pd.DataFrame(rows, columns=["id", "wkb"]); g["wkb"] = g.wkb.map(bytes)
    g = lab.merge(g, on="id")
    g.drop(columns=[c for c in ["geom"] if c in g]).to_parquet(p)
    g["geom"] = shapely.from_wkb(g.wkb)
    return g


def s1_features(df: pd.DataFrame, tif: Path) -> pd.DataFrame:
    with rasterio.open(tif) as src:
        arr = src.read().astype("float32") / 100.0
        arr[arr <= -327] = np.nan
        tr = src.transform
    lab = rasterize(((g, i + 1) for i, g in enumerate(df["geom"])), out_shape=arr.shape[1:], transform=tr, all_touched=True, dtype="int32")
    n = len(df)
    m = lab > 0
    out = {}
    names = ["VV_asc", "VH_asc", "VV_desc", "VH_desc"]
    for k, nm in enumerate(names):
        v = m & np.isfinite(arr[k])
        s = np.bincount(lab[v], weights=arr[k][v], minlength=n + 1)[1:]
        c = np.bincount(lab[v], minlength=n + 1)[1:]
        out[nm] = np.divide(s, c, out=np.full(n, np.nan), where=c > 0)
    f = pd.DataFrame(out)
    f["VVVH_asc"] = f.VV_asc - f.VH_asc
    f["VVVH_desc"] = f.VV_desc - f.VH_desc
    f["asym_VV"] = f.VV_asc - f.VV_desc            # look-direction asymmetry (east vs west looking)
    f["asym_VH"] = f.VH_asc - f.VH_desc
    return f


def quarter_features(q: str, g: pd.DataFrame) -> pd.DataFrame | None:
    p = DIR / f"feat_{q}.parquet"
    if p.exists():
        return pd.read_parquet(p)
    s2 = OUT / "s2" / f"s2_{q}.tif"
    s1 = OUT / "s1" / f"s1_{q}.tif"
    if not s2.exists():
        return None
    F = s2_features(g, s2)
    if s1.exists():
        F = pd.concat([F.reset_index(drop=True), s1_features(g, s1).add_prefix("s1_")], axis=1)
    F.insert(0, "id", g.id.to_numpy())
    F.to_parquet(p)
    return F


S2_EXCL = {"id", "n_px", "_bx", "_by"}


def cols(F: pd.DataFrame, s1: bool) -> list[str]:
    return [c for c in F.columns if c not in S2_EXCL and (s1 or not c.startswith("s1_"))]


def make_model(kind: str):
    if kind == "LR":
        return make_pipeline(StandardScaler(), LogisticRegression(C=0.3, penalty="l2", max_iter=2000, class_weight="balanced"))
    import xgboost as xgb
    return xgb.XGBClassifier(n_estimators=500, max_depth=6, learning_rate=0.05, subsample=0.8, colsample_bytree=0.8, tree_method="hist",
                             device="cuda", eval_metric="aucpr", min_child_weight=3)


def _prep(F: pd.DataFrame, g: pd.DataFrame, c: list[str]):
    X = F[c].to_numpy("float32")
    med = np.nanmedian(X, axis=0)
    X = np.where(np.isfinite(X), X, med)
    return X


def benchmark(extra: dict[str, pd.DataFrame] | None = None, n_boot: int = 300, seed: int = 0) -> dict:
    """extra: name -> feature frame (id + columns), e.g. foundation-model embeddings."""
    g = geometries()
    F = quarter_features(REF_Q, g)
    d = g[["id", "label", "split", "size_class", "density_class", "bx1k", "by1k", "area_m2"]].merge(F, on="id")
    d = d[d.n_px > 0].reset_index(drop=True)
    y_pos = (d.label == "positive").to_numpy()
    lab_known = d.label.isin(["positive", "presumed_negative"]).to_numpy()
    w = np.where(d.label == "unlabelled", 0.5, 1.0)
    specs = {"LR-S2": ("LR", cols(F, False), None), "LR-S2S1": ("LR", cols(F, True), None),
             "XGB-S2": ("XGB", cols(F, False), None), "XGB-S2S1": ("XGB", cols(F, True), None)}
    for nm, E in (extra or {}).items():
        dd = d[["id"]].merge(E, on="id", how="left")
        for c in E.columns:
            if c != "id":
                d[f"emb_{nm}_{c}"] = dd[c].to_numpy()
        ec = [f"emb_{nm}_{c}" for c in E.columns if c != "id"]
        specs[f"LR-{nm}"] = ("LR", ec + ["log_area"], None)
        specs[f"XGB-{nm}"] = ("XGB", ec + ["log_area"], None)
    tr, va, te = (d.split == "train").to_numpy(), (d.split == "val").to_numpy(), (d.split == "test").to_numpy()
    preds, res = {}, {}
    for nm, (kind, c, _) in specs.items():
        X = _prep(d, g, c)
        m = make_model(kind)
        if kind == "LR":
            m.fit(X[tr], y_pos[tr], logisticregression__sample_weight=w[tr])
        else:
            spw = (tr & ~y_pos).sum() / max((tr & y_pos).sum(), 1)
            m.set_params(scale_pos_weight=min(spw, 25.0))
            m.fit(X[tr], y_pos[tr], sample_weight=w[tr])
        p = m.predict_proba(X)[:, 1]
        vk = va & lab_known
        ths = np.quantile(p[vk], np.linspace(0.5, 0.995, 120))
        f1s = [f1_score(y_pos[vk], p[vk] >= t) for t in ths]
        thr = float(ths[int(np.argmax(f1s))])
        tk = te & lab_known
        yhat = p >= thr
        r = {"features": len(c), "threshold": thr, "roc_auc": float(roc_auc_score(y_pos[tk], p[tk])), "pr_auc": float(average_precision_score(y_pos[tk], p[tk])),
             "f1": float(f1_score(y_pos[tk], yhat[tk])), "precision": float((y_pos[tk] & yhat[tk]).sum() / max(yhat[tk].sum(), 1)),
             "recall": float((y_pos[tk] & yhat[tk]).sum() / max(y_pos[tk].sum(), 1)),
             "flag_rate_unlabelled_test": float(yhat[te & (d.label == "unlabelled").to_numpy()].mean())}
        r["recall_by_size"] = {s: float(yhat[te & y_pos & (d.size_class == s).to_numpy()].mean()) for s in ["<50", "50-200", "200-1000", ">=1000"] if (te & y_pos & (d.size_class == s).to_numpy()).sum() >= 5}
        r["recall_by_density"] = {s: float(yhat[te & y_pos & (d.density_class == s).to_numpy()].mean()) for s in ["low", "medium", "high"] if (te & y_pos & (d.density_class == s).to_numpy()).sum() >= 5}
        # block bootstrap over 1 km test blocks
        rng = np.random.default_rng(seed)
        blocks = (d.bx1k.astype(str) + "_" + d.by1k.astype(str)).to_numpy()
        ub = np.unique(blocks[tk])
        idx_by = {b: np.where(tk & (blocks == b))[0] for b in ub}
        aucs, f1b = [], []
        for _ in range(n_boot):
            ii = np.concatenate([idx_by[b] for b in rng.choice(ub, len(ub))])
            if y_pos[ii].all() or not y_pos[ii].any():
                continue
            aucs.append(roc_auc_score(y_pos[ii], p[ii])); f1b.append(f1_score(y_pos[ii], yhat[ii]))
        r["roc_auc_ci90"] = [float(np.quantile(aucs, .05)), float(np.quantile(aucs, .95))]
        r["f1_ci90"] = [float(np.quantile(f1b, .05)), float(np.quantile(f1b, .95))]
        res[nm] = r
        preds[nm] = (p, yhat)
        log.info("%s %s", nm, {k: v for k, v in r.items() if not isinstance(v, dict)})
    # McNemar on test buildings with known labels
    tk = te & lab_known
    mc = {}
    for a, b in combinations(res, 2):
        ca, cb = preds[a][1][tk] == y_pos[tk], preds[b][1][tk] == y_pos[tk]
        n01, n10 = int((ca & ~cb).sum()), int((~ca & cb).sum())
        mc[f"{a} vs {b}"] = {"a_right_b_wrong": n01, "a_wrong_b_right": n10, "p_value": float(binomtest(n01, n01 + n10, 0.5).pvalue) if n01 + n10 else 1.0}
    best = max(res, key=lambda k: res[k]["pr_auc"])
    out = {"reference_quarter": REF_Q, "n_train": int(tr.sum()), "n_val": int(va.sum()), "n_test": int(te.sum()), "n_test_labelled": int(tk.sum()),
           "n_test_positive": int((tk & y_pos).sum()), "models": res, "mcnemar": mc, "selected": best,
           "s1_adds_value": {k.split("-")[0]: {"delta_pr_auc": res[f"{k.split('-')[0]}-S2S1"]["pr_auc"] - res[f"{k.split('-')[0]}-S2"]["pr_auc"],
                                              "mcnemar_p": mc.get(f"{k.split('-')[0]}-S2 vs {k.split('-')[0]}-S2S1", {}).get("p_value")} for k in ["LR-S2", "XGB-S2"]}}
    (DIR / "benchmark.json").write_text(json.dumps(out, indent=1))
    pd.DataFrame({"id": d.id, **{f"p_{k}": v[0] for k, v in preds.items()}}).to_parquet(DIR / f"pred_{REF_Q}_all_models.parquet")
    return out


def apply_quarters(model_name: str | None = None) -> pd.DataFrame:
    """Fit the selected model on all labelled reference data, then score every quarter."""
    bm = json.loads((DIR / "benchmark.json").read_text())
    model_name = model_name or bm["selected"]
    if "-" in model_name and model_name.split("-")[1] not in ("S2", "S2S1"):
        model_name = "XGB-S2S1"                                 # embeddings exist only for some years; dating uses the spectral model
    kind, s1 = model_name.split("-")[0], model_name.endswith("S1")
    g = geometries()
    F = quarter_features(REF_Q, g)
    d = g[["id", "label"]].merge(F, on="id")
    d = d[d.n_px > 0]
    c = cols(F, s1)
    X = _prep(d, g, c)
    y = (d.label == "positive").to_numpy()
    w = np.where(d.label == "unlabelled", 0.5, 1.0)
    m = make_model(kind)
    if kind == "LR":
        m.fit(X, y, logisticregression__sample_weight=w)
    else:
        m.set_params(scale_pos_weight=min((~y).sum() / max(y.sum(), 1), 25.0)); m.fit(X, y, sample_weight=w)
    thr = bm["models"][model_name]["threshold"]
    out = {"id": g.id.to_numpy()}
    for q in QUARTERS:
        Fq = quarter_features(q, g)
        if Fq is None:
            continue
        if s1 and not any(cc.startswith("s1_") for cc in Fq.columns):
            continue
        Xq = Fq[c].to_numpy("float32")
        ok = Fq.n_px.to_numpy() > 0
        Xq = np.where(np.isfinite(Xq), Xq, np.nanmedian(X, axis=0))
        p = np.full(len(Fq), np.nan)
        p[ok] = m.predict_proba(Xq[ok])[:, 1]
        out[q] = p
    P = pd.DataFrame(out)
    P.to_parquet(DIR / "quarterly_probability.parquet")
    (DIR / "quarterly_meta.json").write_text(json.dumps({"model": model_name, "threshold": thr, "quarters": [q for q in QUARTERS if q in P]}))
    return P


if __name__ == "__main__":
    import sys
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(message)s")
    if "bench" in sys.argv:
        print(json.dumps(benchmark(), indent=1)[:4000])
    if "apply" in sys.argv:
        print(apply_quarters().describe().T.head(40))


def apply_quarters_seasonal(kind: str = "XGB", s1: bool = True) -> pd.DataFrame:
    """Season-matched scoring: quarter Qn of every year is scored by a model trained on the 2025 composite of the same season (Qn),
    with its own validation threshold. Output is p / threshold (1.0 = that season's max-F1 operating point), so quarters from
    different seasons are on one scale. This removes the seasonal spectral shift that made the single Q4 model fire early."""
    g = geometries()
    lab = g[["id", "label", "split"]]
    out = {"id": g.id.to_numpy()}
    meta = {}
    for season in (1, 2, 3, 4):
        Fr = quarter_features(f"2025Q{season}", g)
        if Fr is None:
            continue
        d = lab.merge(Fr, on="id")
        ok = d.n_px.to_numpy() > 0
        c = cols(Fr, s1 and any(cc.startswith("s1_") for cc in Fr.columns))
        X = _prep(d, g, c)
        y = (d.label == "positive").to_numpy()
        w = np.where(d.label == "unlabelled", 0.5, 1.0)
        tr = ok & (d.split == "train").to_numpy()
        va = ok & (d.split == "val").to_numpy() & d.label.isin(["positive", "presumed_negative"]).to_numpy()
        m = make_model(kind)
        if kind == "XGB":
            m.set_params(scale_pos_weight=min((~y[tr]).sum() / max(y[tr].sum(), 1), 25.0))
            m.fit(X[tr], y[tr], sample_weight=w[tr])
        else:
            m.fit(X[tr], y[tr], logisticregression__sample_weight=w[tr])
        pv = m.predict_proba(X[va])[:, 1]
        ths = np.quantile(pv, np.linspace(0.5, 0.995, 120))
        thr = float(ths[int(np.argmax([f1_score(y[va], pv >= t) for t in ths]))])
        meta[f"Q{season}"] = {"threshold": thr, "val_auc": float(roc_auc_score(y[va], pv)), "features": len(c)}
        for q in [q for q in QUARTERS if q.endswith(f"Q{season}")]:
            Fq = quarter_features(q, g)
            if Fq is None:
                continue
            Xq = Fq[c].to_numpy("float32") if all(cc in Fq.columns for cc in c) else None
            if Xq is None:
                continue
            okq = Fq.n_px.to_numpy() > 0
            Xq = np.where(np.isfinite(Xq), Xq, np.nanmedian(X, axis=0))
            p = np.full(len(Fq), np.nan)
            p[okq] = m.predict_proba(Xq[okq])[:, 1] / thr
            out[q] = p
    P = pd.DataFrame(out)
    P.to_parquet(DIR / "quarterly_probability_seasonal.parquet")
    (DIR / "quarterly_seasonal_meta.json").write_text(json.dumps({"model": f"{kind}-{'S2S1' if s1 else 'S2'} per season", "seasons": meta,
                                                                  "scale": "p / season threshold", "quarters": [q for q in QUARTERS if q in P]}, indent=1))
    return P
