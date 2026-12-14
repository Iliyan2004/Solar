"""Train and validate the Sentinel-2 per-building PV-likeness classifier and store scores (rooftop_predictions) and metrics."""
import json, sys
from datetime import date
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import numpy as np
from psycopg2.extras import execute_values
from sqlalchemy import text
from backend.app.core.db import get_engine
from geospatial.detection.building_classifier import evaluate_and_fit, features, load_buildings

TIF = Path("C:/sgai/data/s2/islamabad_2025q4_median.tif")
META = json.loads(TIF.with_suffix(".json").read_text())
df = load_buildings()
print("buildings", len(df), "positives", int(df.pos.sum()))
F = features(df, TIF)
model, score, res = evaluate_and_fit(df, F)
res["imagery"] = {k: META[k] for k in ("n_scenes", "date_range", "bands", "median_valid_obs", "source")}
print(json.dumps({k: v for k, v in res.items() if k != "top_features"}, indent=1))
thr = res["threshold_flag_same_rate_as_osm"]
with get_engine().begin() as c:
    mv = c.execute(text(
        "INSERT INTO model_versions (name, task, source, license, params) VALUES ('s2_building_xgb_pu_v1', 'rooftop_pv_likeness', 'trained locally on Sentinel-2 median + OSM PU labels', "
        "'model: project; data: Sentinel-2 (free), OSM ODbL', CAST(:p AS jsonb)) ON CONFLICT (name, task) DO UPDATE SET params = EXCLUDED.params, created_at = now() RETURNING id"),
        {"p": json.dumps(res)}).scalar_one()
    c.execute(text("DELETE FROM rooftop_predictions WHERE model_version_id = :m"), {"m": mv})
    rows = []
    for i, bid in enumerate(df["id"]):
        if np.isnan(score[i]):
            continue
        rows.append((int(bid), float(score[i]), "pv_like" if score[i] >= thr else "not_flagged", mv, date(2025, 12, 31),
                     json.dumps({"labelled_osm_positive": bool(df["pos"].iloc[i]), "score_is": "out-of-block prediction", "threshold": thr}), "detected" if score[i] >= thr else "uncertain"))
    raw = c.connection.cursor()
    execute_values(raw, "INSERT INTO rooftop_predictions (building_id, pv_probability, predicted_class, model_version_id, imagery_date, confidence_info, verification_status) VALUES %s", rows,
                   template="(%s,%s,%s,%s,%s,CAST(%s AS jsonb),%s)", page_size=2000)
    c.execute(text("DELETE FROM regional_summaries WHERE key='building_pv_classifier'"))
    c.execute(text("INSERT INTO regional_summaries (key, payload, provenance) VALUES ('building_pv_classifier', CAST(:p AS jsonb), CAST(:v AS jsonb))"),
              {"p": json.dumps(res), "v": json.dumps({"model_version_id": mv})})
print("stored", len(rows))
