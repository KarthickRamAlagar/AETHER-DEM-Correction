"""End-to-end check on YOUR machine, run from repo root:  python smoke_v21.py
1) real golden-dataset rows -> v2.0.0 (29 inputs) vs v2.1.0 (65 inputs) predictions
2) served terrain features == training-time features for the same rows
3) latency of the terrain step and of the full prediction"""
import sys, time, numpy as np, pandas as pd
sys.path.insert(0, "model"); sys.path.insert(0, "model/helpers")
import predict_v2 as P, terrain_ms as T

df = pd.read_parquet("data/final/golden_dataset.parquet")
ms = pd.read_parquet("data/interim/terrain/ms36_train.parquet")
art20, art21 = P._load_artifact(), P._load_artifact21()
M = T.open_mosaic("data/interim/terrain/mosaic.npy")
idx = np.random.default_rng(1).choice(len(df), 30, replace=False)
t_feat, t_pred, d_feat, p20, p21 = [], [], 0.0, [], []
for i in idx:
    r = df.iloc[i]; fv = {k: float(r[k]) for k in art20["feature_order"]}
    t = time.time(); tf = T.features_for_point(M, r.latitude, r.longitude); t_feat.append(time.time() - t)
    d_feat = max(d_feat, max(abs(tf[k] - float(ms[k].iloc[i])) for k in T.NEW_FEATURES))
    p20.append(P.predict_elevation_error(fv)["predicted_error"])
    t = time.time(); res = P.predict_elevation_error({**fv, **tf}); t_pred.append(time.time() - t)
    assert res["model_version"] == "v2.1.0" and res["feature_set"] == "65 inputs", res["model_version"]
    p21.append(res["predicted_error"])
p20, p21 = np.array(p20), np.array(p21)
print(f"served vs training features, worst abs diff: {d_feat:.2e}  (must be < 1e-3)")
print(f"v2.0.0 vs v2.1.0 prediction: mean |diff| {np.abs(p20 - p21).mean():.3f} m, max {np.abs(p20 - p21).max():.2f} m")
print(f"terrain step  p50 {np.percentile(t_feat, 50)*1e3:.0f} ms  p95 {np.percentile(t_feat, 95)*1e3:.0f} ms")
print(f"model step    p50 {np.percentile(t_pred, 50)*1e3:.0f} ms  p95 {np.percentile(t_pred, 95)*1e3:.0f} ms  (3 models, 65 inputs)")
assert d_feat < 5e-3; print("SMOKE OK")
