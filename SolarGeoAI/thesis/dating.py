"""Installation dating 2018-2025 (proposal 5.7, objective 3, RQ2).

For every building the selected detector gives p(t) for each quarterly composite. With the validation threshold h (max-F1) and a
low threshold l = h/2:
  first confident presence t_p : first quarter with p >= h that is followed by p >= h in at least 2 of the next 3 available quarters
                                 (persistence; a single bright quarter is not an installation)
  last confident absence  t_a  : last quarter before t_p with p < l
  installation interval        : (end of t_a, end of t_p]; left-censored if PV is present from the first quarter, undated if
                                 presence never persists. Quarters without a composite are skipped, which widens intervals.
Baseline (Robinson et al. 2025): first quarter with p >= h, no persistence and no lower bound.
Validation: the Wayback-interpreted reference (thesis.wayback / dated_reference.json): interval overlap rate, containment of the
reference first-present date, interval width, and first-detection lag. National-import comparison is out of scope for one city;
the quarterly curve is reported for comparison with the timing of Pakistan's panel-import surge (2023-2024).
Capacity growth: each dated building contributes p_ref * A * c * rho / r spread uniformly over its interval.
"""

from __future__ import annotations

import json
import pickle

import numpy as np
import pandas as pd

from thesis.capacity import RHO_MED, cover_dist
from thesis.study import OUT, QUARTERS, QUARTERS_EXT

DIR = OUT / "dating"
DIR.mkdir(parents=True, exist_ok=True)


def q_end(q: str) -> pd.Timestamp:
    y, n = int(q[:4]), int(q[-1])
    return pd.Timestamp(year=y, month=3 * n, day=1) + pd.offsets.MonthEnd(0)


def date_buildings() -> pd.DataFrame:
    P = pd.read_parquet(OUT / "detect" / "quarterly_probability.parquet")
    meta = json.loads((OUT / "detect" / "quarterly_meta.json").read_text())
    h = meta["threshold"]; lo = h / 2
    qs = [q for q in QUARTERS if q in P.columns]
    M = P[qs].to_numpy()
    n, T = M.shape
    t_p = np.full(n, -1); t_a = np.full(n, -2); first_det = np.full(n, -1)
    for i in range(n):
        row = M[i]
        av = np.where(np.isfinite(row))[0]
        if len(av) < 4:
            continue
        hi = row[av] >= h
        if hi.any():
            first_det[i] = av[np.argmax(hi)]
        for j, t in enumerate(av):
            if not hi[j]:
                continue
            nxt = hi[j + 1:j + 4]
            if len(nxt) == 0 or nxt.sum() >= min(2, len(nxt)):
                t_p[i] = t
                before = av[:j][row[av[:j]] < lo]
                t_a[i] = before[-1] if len(before) else -1      # -1 = present from start (left-censored)
                break
    out = pd.DataFrame({"id": P.id, "t_present": [qs[k] if k >= 0 else None for k in t_p],
                        "t_absent": [qs[k] if k >= 0 else ("before_series" if k == -1 else None) for k in t_a],
                        "first_detection": [qs[k] if k >= 0 else None for k in first_det]})
    out["status"] = np.where(t_p < 0, "undated", np.where(t_a == -1, "left_censored", "dated"))
    out["width_quarters"] = np.where(out.status == "dated", t_p - t_a, np.nan)
    out.to_parquet(DIR / "intervals.parquet")
    return out


def validate(iv: pd.DataFrame) -> dict:
    ref = json.loads((OUT / "dated_reference.json").read_text())
    rows = []
    for r in ref:
        m = iv[iv.id == r["id"]]
        if m.empty:
            continue
        e = m.iloc[0]
        ra = pd.Timestamp(r["last_absent"]) if r["last_absent"] else pd.Timestamp("2000-01-01")
        rp = pd.Timestamp(r["first_present"])
        if e.status == "undated":
            rows.append({"row": r["row"], "status": "undated", "confidence": r["confidence"]}); continue
        ep = q_end(e.t_present)
        ea = pd.Timestamp("2000-01-01") if e.t_absent == "before_series" else q_end(e.t_absent)
        fd = q_end(e.first_detection) if e.first_detection else None
        rows.append({"row": r["row"], "status": e.status, "confidence": r["confidence"], "overlap": bool(ea < rp and ra < ep),
                     "contains_ref_present": bool(ea < rp <= ep + pd.Timedelta(days=92)), "est_width_days": (ep - ea).days if e.status == "dated" else None,
                     "lag_days_present": (ep - rp).days, "lag_days_first_detection": (fd - rp).days if fd is not None else None})
    df = pd.DataFrame(rows)
    d = df[df.status != "undated"]
    s = {"n_reference": len(ref), "n_matched": int(len(df)), "n_undated": int((df.status == "undated").sum()),
         "overlap_rate": float(d.overlap.mean()) if len(d) else None, "contains_rate": float(d.contains_ref_present.mean()) if len(d) else None,
         "median_width_days": float(d.est_width_days.median()) if d.est_width_days.notna().any() else None,
         "median_lag_days_interval_end": float(d.lag_days_present.median()) if len(d) else None,
         "median_lag_days_first_detection_baseline": float(d.lag_days_first_detection.dropna().median()) if d.lag_days_first_detection.notna().any() else None,
         "high_confidence_only": {"n": int((d.confidence == "high").sum()), "overlap_rate": float(d[d.confidence == "high"].overlap.mean()) if (d.confidence == "high").any() else None},
         "rows": df.to_dict("records")}
    return s


def capacity_growth(iv: pd.DataFrame) -> dict:
    lab = pd.read_parquet(OUT / "building_labels.parquet")
    ref = json.loads((OUT / "capacity" / "reference.json").read_text())
    iso = pickle.loads((OUT / "capacity" / "calibrator.pkl").read_bytes())
    pr = pd.read_parquet(OUT / "detect" / "pred_2025Q4_all_models.parquet")
    sel = json.loads((OUT / "detect" / "benchmark.json").read_text())["selected"]
    d = lab.merge(pr[["id", f"p_{sel}"]], on="id", how="left").merge(iv, on="id", how="left")
    cov = cover_dist(lab)
    c = d.size_class.map({k: float(np.median(v)) for k, v in cov.items()}).fillna(0.3).to_numpy()
    kw = iso.predict(d[f"p_{sel}"].fillna(0).to_numpy()) * d.area_m2.to_numpy() * c * RHO_MED / ref["area_recall_point"]
    qs = [q for q in QUARTERS if (OUT / "s2" / f"s2_{q}.tif").exists()]
    idx = {q: i for i, q in enumerate(QUARTERS)}
    cum = np.zeros(len(QUARTERS)); new = np.zeros(len(QUARTERS))
    for k, st, ta, tp in zip(kw, d.status, d.t_absent, d.t_present):
        if st == "left_censored":
            cum += k; new[0] += k
        elif st == "dated":
            a = idx[ta] + 1; b = idx[tp]
            share = np.zeros(len(QUARTERS)); share[a:b + 1] = 1.0 / (b - a + 1)
            new += k * share; cum += k * np.cumsum(share)
    undated_mwp = float(kw[(d.status == "undated").to_numpy() | d.status.isna().to_numpy()].sum() / 1000)
    out = {"quarters": QUARTERS, "available_quarters": qs, "cumulative_mwp": (cum / 1000).round(2).tolist(), "new_mwp": (new / 1000).round(2).tolist(),
           "n_buildings_by_status": d.status.value_counts(dropna=False).to_dict(), "undated_capacity_mwp": undated_mwp,
           "note": "Capacity of buildings whose presence never persisted is reported separately (undated), not forced into a quarter."}
    return out


def run() -> dict:
    iv = date_buildings()
    res = {"intervals": iv.status.value_counts().to_dict(), "median_width_quarters": float(iv.width_quarters.median()),
           "validation": validate(iv), "growth": capacity_growth(iv)}
    (DIR / "dating.json").write_text(json.dumps(res, indent=1, default=str))
    return res


if __name__ == "__main__":
    r = run()
    print(json.dumps({k: v for k, v in r.items() if k != "growth"} | {"growth_cum": r["growth"]["cumulative_mwp"]}, indent=1, default=str)[:3000])


def tessera_annual() -> dict:
    """Annual dating from TESSERA embeddings 2018-2025: one XGB head trained on 2025 labels, applied to each year's embeddings
    (TESSERA embeddings are produced by one frozen encoder, so years share a representation)."""
    from thesis.detect import make_model
    fdir = OUT / "foundation"
    years = sorted(int(p.stem.split("_")[1]) for p in fdir.glob("tessera_*.parquet"))
    if 2025 not in years or len(years) < 3:
        return {"status": "not_available", "years": years}
    lab = pd.read_parquet(OUT / "building_labels.parquet")
    E = {y: pd.read_parquet(fdir / f"tessera_{y}.parquet") for y in years}
    cols = [c for c in E[2025].columns if c != "id"]
    d = lab[["id", "label", "split", "area_m2", "size_class", "pv_area_m2"]].merge(E[2025], on="id")
    ok = d[cols[0]].notna().to_numpy()
    X = np.column_stack([d[cols].to_numpy("float32"), np.log1p(d.area_m2.to_numpy())])
    y = (d.label == "positive").to_numpy()
    w = np.where(d.label == "unlabelled", 0.5, 1.0)
    m = make_model("XGB")
    m.set_params(scale_pos_weight=min((~y[ok]).sum() / max(y[ok].sum(), 1), 25.0))
    m.fit(X[ok], y[ok], sample_weight=w[ok])
    bm = json.loads((OUT / "detect" / "benchmark.json").read_text())
    h = bm["models"].get("XGB-TESSERA2025", {}).get("threshold", 0.5); lo = h / 2
    P = pd.DataFrame({"id": d.id})
    for yy in years:
        dy = d[["id", "area_m2"]].merge(E[yy], on="id", how="left")
        Xy = np.column_stack([dy[cols].to_numpy("float32"), np.log1p(dy.area_m2.to_numpy())])
        p = np.full(len(dy), np.nan)
        okk = np.isfinite(Xy[:, 0])
        p[okk] = m.predict_proba(Xy[okk])[:, 1]
        P[str(yy)] = p
    ys = [str(v) for v in years]
    M = P[ys].to_numpy()
    first = np.full(len(P), -1); last_abs = np.full(len(P), -2)
    for i, row in enumerate(M):
        hi = row >= h
        for j in range(len(ys)):
            if hi[j] and (j == len(ys) - 1 or hi[j + 1:j + 3].sum() >= min(1, len(ys) - j - 1)):
                first[i] = j
                prev = np.where(row[:j] < lo)[0]
                last_abs[i] = prev[-1] if len(prev) else -1
                break
    P["first_year"] = [ys[k] if k >= 0 else None for k in first]
    P["last_absent_year"] = [ys[k] if k >= 0 else ("before" if k == -1 else None) for k in last_abs]
    P.to_parquet(DIR / "tessera_annual.parquet")
    # validation against Wayback reference (annual resolution)
    ref = json.loads((OUT / "dated_reference.json").read_text())
    rows = []
    for r in ref:
        e = P[P.id == r["id"]]
        if e.empty or pd.isna(e.first_year.iloc[0]):
            rows.append({"row": r["row"], "status": "undated"}); continue
        fy = int(e.first_year.iloc[0]); la = e.last_absent_year.iloc[0]
        est_lo = pd.Timestamp(f"{int(la) + 1}-01-01") if not pd.isna(la) and la != "before" else pd.Timestamp("2000-01-01")
        est_hi = pd.Timestamp(f"{fy}-12-31")
        ra = pd.Timestamp(r["last_absent"]) if r["last_absent"] else pd.Timestamp("2000-01-01")
        rp = pd.Timestamp(r["first_present"])
        rows.append({"row": r["row"], "status": "dated", "confidence": r["confidence"], "overlap": bool(est_lo < rp and ra < est_hi),
                     "year_error": fy - rp.year, "ref_year": rp.year, "est_year": fy})
    V = pd.DataFrame(rows)
    Vd = V[V.status == "dated"]
    # annual capacity curve (same capacity weights as the quarterly curve)
    import pickle
    from thesis.capacity import RHO_MED, cover_dist
    ref_cap = json.loads((OUT / "capacity" / "reference.json").read_text())
    iso = pickle.loads((OUT / "capacity" / "calibrator.pkl").read_bytes())
    pr = pd.read_parquet(OUT / "detect" / "pred_2025Q4_all_models.parquet")
    sel = bm["selected"]
    dd = lab.merge(pr[["id", f"p_{sel}"]], on="id", how="left").merge(P[["id", "first_year"]], on="id", how="left")
    cov = cover_dist(lab)
    c = dd.size_class.map({k: float(np.median(v)) for k, v in cov.items()}).fillna(0.3).to_numpy()
    kw = iso.predict(dd[f"p_{sel}"].fillna(0).to_numpy()) * dd.area_m2.to_numpy() * c * RHO_MED / ref_cap["area_recall_point"]
    cum = {yy: float(kw[(dd.first_year.notna()) & (dd.first_year.astype(str) <= yy)].sum() / 1000) for yy in ys}
    out = {"years": ys, "threshold": h, "n_dated": int(P.first_year.notna().sum()), "first_year_counts": P.first_year.value_counts().sort_index().to_dict(),
           "cumulative_mwp_by_year": cum,
           "validation": {"n": int(len(V)), "n_dated": int(len(Vd)), "overlap_rate": float(Vd.overlap.mean()) if len(Vd) else None,
                          "exact_year_rate": float((Vd.year_error == 0).mean()) if len(Vd) else None,
                          "within_1yr_rate": float((Vd.year_error.abs() <= 1).mean()) if len(Vd) else None,
                          "mean_year_error": float(Vd.year_error.mean()) if len(Vd) else None, "rows": V.to_dict("records")}}
    (DIR / "tessera_annual.json").write_text(json.dumps(out, indent=1, default=str))
    return out


CHANGE_BANDS = ["B02_mean", "B03_mean", "B04_mean", "B08_mean", "B11_mean", "B12_mean", "bright_mean", "NDVI_mean"]


def quarterly_change_dating(pad: int = 1) -> dict:
    """Hybrid dating: the validated annual TESSERA year bounds the window; a per-building spectral changepoint places the installation
    quarter inside it.

    For every quarter, footprint spectra are expressed relative to the same-quarter median over all buildings (log ratio; for NDVI a
    difference), which removes season, atmosphere and sensor offsets. Each building's series is standardised by its own robust noise
    level (MAD of first differences). The changepoint t maximises the two-sample statistic n1*n2/(n1+n2) * ||mean_after - mean_before||^2
    with t restricted to the TESSERA window (last-absent year + 1 .. first-present year). The interval is the changepoint quarter; it
    widens to +/-1 quarter when the runner-up changepoint scores within 15 % of the best (ambiguous)."""
    fdir = OUT / "detect"
    qs = [q for q in QUARTERS_EXT if (fdir / f"feat_{q}.parquet").exists()]
    ta = pd.read_parquet(DIR / "tessera_annual.parquet")[["id", "first_year", "last_absent_year"]]
    F = {q: pd.read_parquet(fdir / f"feat_{q}.parquet", columns=["id", "n_px"] + CHANGE_BANDS).set_index("id") for q in qs}
    ids = ta.id.to_numpy()
    T, K = len(qs), len(CHANGE_BANDS)
    S = np.full((len(ids), T, K), np.nan, dtype="float32")
    for j, q in enumerate(qs):
        f = F[q].reindex(ids)
        v = f[CHANGE_BANDS].to_numpy("float64").copy()
        v[f.n_px.to_numpy() <= 0] = np.nan
        med = np.nanmedian(v, axis=0)
        rel = np.empty_like(v)
        for k, b in enumerate(CHANGE_BANDS):
            rel[:, k] = (v[:, k] - med[k]) if b == "NDVI_mean" else np.log(np.maximum(v[:, k], 1e-4) / max(med[k], 1e-4))
        S[:, j] = rel
    d1 = np.diff(S, axis=1)
    noise = 1.4826 * np.nanmedian(np.abs(d1 - np.nanmedian(d1, axis=1, keepdims=True)), axis=1) / np.sqrt(2) + 1e-3   # (n, K)
    Z = S / noise[:, None, :]
    year_of = np.array([int(q[:4]) for q in qs])
    rows = []
    for i in range(len(ids)):
        fy, la = ta.first_year.iloc[i], ta.last_absent_year.iloc[i]
        if pd.isna(fy):
            rows.append((None, None, "undated")); continue
        fy = int(fy)
        lo_year = 2018 if (pd.isna(la) or la == "before") else int(la) + 1
        if lo_year <= 2018 and fy == 2018:
            rows.append((None, qs[0], "left_censored")); continue
        z = Z[i]
        okt = np.isfinite(z).all(1)
        cand = [t for t in range(1, T) if lo_year <= year_of[t] <= fy and okt[:t].sum() >= 2 and okt[t:].sum() >= 2]
        if not cand:
            rows.append((f"{lo_year - 1}Q4", f"{fy}Q4", "year_only")); continue
        sc = []
        for t in cand:
            a, b = z[:t][okt[:t]], z[t:][okt[t:]]
            sc.append(len(a) * len(b) / (len(a) + len(b)) * float(((b.mean(0) - a.mean(0)) ** 2).sum()))
        sc = np.array(sc); o = np.argsort(sc)[::-1]
        tb = cand[o[0]]
        amb = len(o) > 1 and sc[o[1]] >= 0.85 * sc[o[0]]
        t_lo = max(tb - (2 if amb else 1) - pad, 0); t_hi = min(tb + (1 if amb else 0) + pad, T - 1)
        rows.append((qs[t_lo], qs[t_hi], "dated"))
    R = pd.DataFrame(rows, columns=["t_absent", "t_present", "status"]); R.insert(0, "id", ids)
    R.to_parquet(DIR / "intervals_hybrid.parquet")
    # validation against the imagery-dated reference
    ref = json.loads((OUT / "dated_reference.json").read_text())
    V = []
    for r in ref:
        e = R[R.id == r["id"]]
        if e.empty or e.status.iloc[0] == "undated":
            V.append({"row": r["row"], "status": "undated"}); continue
        e = e.iloc[0]
        ea = pd.Timestamp("2000-01-01") if e.t_absent is None else q_end(e.t_absent)
        ep = q_end(e.t_present)
        ra = pd.Timestamp(r["last_absent"]) if r["last_absent"] else pd.Timestamp("2000-01-01")
        rp = pd.Timestamp(r["first_present"])
        V.append({"row": r["row"], "status": e.status, "confidence": r["confidence"], "overlap": bool(ea < rp and ra < ep),
                  "width_days": (ep - ea).days if e.t_absent else None, "end_lag_days": (ep - rp).days})
    V = pd.DataFrame(V); Vd = V[V.status != "undated"]
    out = {"method": "hybrid: TESSERA annual window + per-building spectral changepoint (season-normalised)", "quarters": qs,
           "status_counts": R.status.value_counts().to_dict(),
           "validation": {"n": int(len(V)), "n_dated": int(len(Vd)), "overlap_rate": float(Vd.overlap.mean()) if len(Vd) else None,
                          "median_width_days": float(Vd.width_days.dropna().median()) if Vd.width_days.notna().any() else None,
                          "median_end_lag_days": float(Vd.end_lag_days.median()) if len(Vd) else None,
                          "high_conf_overlap": float(Vd[Vd.confidence == "high"].overlap.mean()) if (Vd.confidence == "high").any() else None,
                          "rows": V.to_dict("records")}}
    # quarterly capacity growth from hybrid intervals (same weights as capacity_growth)
    import pickle
    from thesis.capacity import RHO_MED, cover_dist
    lab = pd.read_parquet(OUT / "building_labels.parquet")
    capref = json.loads((OUT / "capacity" / "reference.json").read_text())
    iso = pickle.loads((OUT / "capacity" / "calibrator.pkl").read_bytes())
    sel = json.loads((OUT / "detect" / "benchmark.json").read_text())["selected"]
    pr = pd.read_parquet(OUT / "detect" / "pred_2025Q4_all_models.parquet")[["id", f"p_{sel}"]]
    dd = lab.merge(pr, on="id", how="left").merge(R, on="id", how="left")
    cov = cover_dist(lab)
    c = dd.size_class.map({k: float(np.median(v)) for k, v in cov.items()}).fillna(0.3).to_numpy()
    kw = iso.predict(dd[f"p_{sel}"].fillna(0).to_numpy()) * dd.area_m2.to_numpy() * c * RHO_MED / capref["area_recall_point"]
    idx = {q: i for i, q in enumerate(QUARTERS_EXT)}
    new = np.zeros(len(QUARTERS_EXT))
    for k_, st, a_, b_ in zip(kw, dd.status, dd.t_absent, dd.t_present):
        if st == "left_censored":
            new[0] += k_
        elif st in ("dated", "year_only") and isinstance(b_, str):
            a = idx[a_] + 1 if isinstance(a_, str) and a_ in idx else 0; b = idx[b_]
            if b >= a:
                new[a:b + 1] += k_ / (b - a + 1)
    undated = float(kw[(dd.status == "undated").to_numpy() | dd.status.isna().to_numpy()].sum() / 1000)
    # Completeness of the last TESSERA year. An installation late in year Y is often first flagged by TESSERA in Y+1 (little of Y's
    # data shows it). For 2021-2024 the next year exists, so the share of each quarter-of-year's capacity whose TESSERA first year is
    # Y+1 is measured directly; 2025 has no 2026 embedding, so its quarters are divided by the measured completeness (1 - share).
    ta2 = pd.read_parquet(DIR / "tessera_annual.parquet")[["id", "first_year"]]
    dd2 = dd.merge(ta2, on="id", how="left")
    share = {}
    for qn in (1, 2, 3, 4):
        num = den = 0.0
        for Y in range(2021, 2025):
            qq = f"{Y}Q{qn}"
            if qq not in idx:
                continue
            # capacity whose changepoint interval is centred on quarter qq
            cen = []
            for a_, b_ in zip(dd2.t_absent, dd2.t_present):
                if isinstance(b_, str) and isinstance(a_, str) and a_ in idx:
                    cen.append(QUARTERS_EXT[(idx[a_] + 1 + idx[b_]) // 2])
                else:
                    cen.append(None)
            cen = np.array(cen, dtype=object)
            m = (cen == qq) & (dd2.status == "dated").to_numpy()
            den += kw[m].sum()
            num += kw[m & (dd2.first_year.astype(str) == str(Y + 1)).to_numpy()].sum()
        share[qn] = float(num / den) if den > 0 else 0.0
    corr = new.copy()
    for qn in (1, 2, 3, 4):
        k = idx.get(f"2025Q{qn}")
        if k is not None:
            corr[k] = new[k] / max(1 - share[qn], 0.2)
    out["growth_completeness"] = {"share_flagged_next_year_by_quarter": share,
                                  "note": "2025 quarters divided by (1 - share): installations late in 2025 mostly appear only in a 2026 TESSERA year."}
    out["growth"] = {"quarters": QUARTERS_EXT, "new_mwp_corrected": (corr / 1000).round(3).tolist(), "new_mwp": (new / 1000).round(3).tolist(), "cumulative_mwp": (np.cumsum(new) / 1000).round(2).tolist(),
                     "undated_capacity_mwp": undated}
    (DIR / "hybrid.json").write_text(json.dumps(out, indent=1, default=str))
    return out
