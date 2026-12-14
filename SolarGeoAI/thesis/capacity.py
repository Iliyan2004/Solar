"""Capacity estimation with uncertainty (proposal 5.6).

    P = sum_i p_i * A_i * c_i * rho / r

p_i  PV probability of building i, isotonic-calibrated on the validation blocks (positives vs presumed negatives) so it is a
     probability, not a ranking score.
A_i  footprint area (m2).
c_i  panel-covered share of a PV roof, drawn from the measured distribution of OSM outline area / footprint area for the roof's
     size class (bootstrap over traced arrays).
rho  module power density per traced outline area: lognormal, median 0.18 kWp/m2, 90 % range 0.12-0.27 (same assumption as the
     existing-PV module, so numbers agree across the app).
r    measured area recall of the estimator, on held-out (val + test) well-mapped blocks where OSM is taken as complete:
     r = sum_i p_i A_i c_i / sum_i PV area_i. It absorbs calibration and the systematic under-detection of small roofs.
     Caveat stated in outputs: well-mapped blocks were chosen for dense mapping, so r may be biased; the CI reflects block resampling only.
90 % intervals: 2000 draws; each draw resamples 1 km blocks (spatial bootstrap of buildings and of the recall estimate) and draws rho
and c. Results by quarter (temporal capacity) come from the same machinery once p(building, quarter) exists.
"""

from __future__ import annotations

import json

import numpy as np
import pandas as pd
from sklearn.isotonic import IsotonicRegression

from thesis.study import OUT

DIR = OUT / "capacity"
DIR.mkdir(parents=True, exist_ok=True)
RHO_MED, RHO_P05, RHO_P95 = 0.18, 0.12, 0.27
RHO_SD = float(np.log(RHO_P95 / RHO_P05) / (2 * 1.645))


def calibrator(lab: pd.DataFrame, p: np.ndarray) -> IsotonicRegression:
    v = (lab.split == "val").to_numpy() & lab.label.isin(["positive", "presumed_negative"]).to_numpy()
    iso = IsotonicRegression(out_of_bounds="clip", y_min=0, y_max=1)
    iso.fit(p[v], (lab.label == "positive").to_numpy()[v])
    return iso


def cover_dist(lab: pd.DataFrame) -> dict[str, np.ndarray]:
    pos = lab[lab.pos]
    return {s: pos[pos.size_class == s].pv_cover.clip(0, 1).to_numpy() for s in ["<50", "50-200", "200-1000", ">=1000"]}


def estimate(p_raw: np.ndarray, lab: pd.DataFrame, iso: IsotonicRegression, n_draws: int = 2000, seed: int = 1, group: np.ndarray | None = None) -> dict:
    rng = np.random.default_rng(seed)
    p = iso.predict(np.nan_to_num(p_raw, nan=0.0))
    A = lab.area_m2.to_numpy()
    cov = cover_dist(lab)
    size = lab.size_class.to_numpy()
    blocks = (lab.bx1k.astype(str) + "_" + lab.by1k.astype(str)).to_numpy()
    ub, inv = np.unique(blocks, return_inverse=True)
    ref = lab.well_mapped.to_numpy() & lab.split.isin(["val", "test"]).to_numpy()
    pv_area = lab.pv_area_m2.to_numpy()
    c_med = np.zeros(len(lab))
    for s_, v in cov.items():
        c_med[size == s_] = np.median(v) if len(v) else 0.3
    est_area = p * A * c_med
    r_point = float(est_area[ref].sum() / pv_area[ref].sum())
    point = float(est_area.sum() * RHO_MED / r_point) / 1000.0                  # MWp
    rb = np.unique(inv[ref])
    num_r = np.bincount(inv[ref], weights=est_area[ref], minlength=len(ub))
    den_r = np.bincount(inv[ref], weights=pv_area[ref], minlength=len(ub))
    per_block_size = {s_: np.bincount(inv, weights=p * A * (size == s_), minlength=len(ub)) for s_ in cov}
    draws, rs = [], []
    for _ in range(n_draws):
        w = np.bincount(rng.choice(len(ub), len(ub)), minlength=len(ub))
        rsel = rng.choice(rb, len(rb))
        r = num_r[rsel].sum() / max(den_r[rsel].sum(), 1e-9)
        rho = RHO_MED * np.exp(RHO_SD * rng.standard_normal())
        tot = sum((per_block_size[s_] * w).sum() * (rng.choice(v, len(v)).mean() if len(v) else 0.3) for s_, v in cov.items())
        draws.append(tot * rho / r / 1000.0)
        rs.append(r)
    d = np.array(draws)
    out = {"mwp_point": point, "mwp_median": float(np.median(d)), "mwp_ci90": [float(np.quantile(d, .05)), float(np.quantile(d, .95))],
           "area_recall_point": r_point, "area_recall_ci90": [float(np.quantile(rs, .05)), float(np.quantile(rs, .95))],
           "expected_pv_buildings": float(p.sum()), "rho_kwp_m2": [RHO_MED, RHO_P05, RHO_P95],
           "n_reference_blocks": int(len(rb)), "cover_median_by_size": {s: float(np.median(v)) if len(v) else None for s, v in cov.items()}}
    if group is not None:
        out["by_group_mwp_point"] = {str(k): float((p * A * c_med)[group == k].sum() * RHO_MED / r_point / 1000) for k in np.unique(group)}
    return out


def run_reference() -> dict:
    lab = pd.read_parquet(OUT / "building_labels.parquet")
    pr = pd.read_parquet(OUT / "detect" / "pred_2025Q4_all_models.parquet")
    sel = json.loads((OUT / "detect" / "benchmark.json").read_text())["selected"]
    d = lab.merge(pr[["id", f"p_{sel}"]], on="id", how="left")
    p_raw = d[f"p_{sel}"].fillna(0).to_numpy()
    iso = calibrator(d, p_raw)
    res = estimate(p_raw, d, iso, group=d.density_class.to_numpy())
    osm_mwp = float(lab.pv_area_m2.sum() * RHO_MED / 1000)
    res.update({"model": sel, "quarter": "2025Q4", "osm_mapped_floor_mwp": osm_mwp,
                "ratio_estimate_to_osm_floor": res["mwp_point"] / osm_mwp if osm_mwp else None,
                "context": {"NEPRA_net_metered_national_MW_2024_06": 2498, "note": "national registered net metering (NEPRA State of Industry 2024); "
                            "not comparable to one city box, shown for scale only"}})
    (DIR / "reference.json").write_text(json.dumps(res, indent=1))
    import pickle  # local cache of the fitted calibrator, never loaded from outside
    (DIR / "calibrator.pkl").write_bytes(pickle.dumps(iso))
    return res


if __name__ == "__main__":
    print(json.dumps(run_reference(), indent=1))
