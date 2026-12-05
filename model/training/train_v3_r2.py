"""
Train + register DEM-correction model v2.1.0 = v2.0.0 recipe + 36 multi-scale terrain features (65 inputs).
ADDITIVE: model/saved/registry.json and dem_correction_model_v2.pkl are NOT touched. Writes
  model/saved/registry_v2_1.json, model/saved/dem_correction_model_v2_1.pkl, outputs/v3_r2_results.json

Uses the project's own splitter (spatial_split_v2: 10 km blocks, 5 km buffer, 5 strips, strip 3 frozen).
Rules: hyper-parameters are v2.0.0's (outputs/optuna_best_params.json) - nothing is tuned here;
       the frozen strip is scored ONCE (a flag file blocks a second scoring unless --rescore).

Run from repo root (put this file in model/training/):
  python model/training/train_v3_r2.py --cv-only     # safe check: CV only, frozen strip untouched
  python model/training/train_v3_r2.py               # full run: CV + frozen (once) + final artifact
"""
import sys, json, hashlib, datetime, argparse
from pathlib import Path
import numpy as np, pandas as pd, joblib
from lightgbm import LGBMRegressor
from catboost import CatBoostRegressor
from sklearn.linear_model import Ridge

HERE = Path(__file__).parent; MODEL_DIR = HERE.parent; ROOT = MODEL_DIR.parent
sys.path.insert(0, str(MODEL_DIR / "evaluation")); sys.path.insert(0, str(MODEL_DIR / "helpers"))
from data_v2 import load, dataset_path
from features_v2 import TARGET, feature_sets
from spatial_split_v2 import assign_folds, cv_masks, frozen_masks, CV_FOLDS
import terrain_ms as T

ap = argparse.ArgumentParser()
ap.add_argument("--cv-only", action="store_true"); ap.add_argument("--rescore", action="store_true")
args = ap.parse_args()

SEED = 42
OUT = ROOT / "outputs"; SAVED = MODEL_DIR / "saved"
MOSAIC = ROOT / "data" / "interim" / "terrain" / "mosaic.npy"
MS_CACHE = ROOT / "data" / "interim" / "terrain" / "ms36_train.parquet"
FLAG = OUT / "frozen_v3_scored.flag"
if not args.cv_only and FLAG.exists() and not args.rescore:
    sys.exit(f"STOP: frozen strip was already scored for v2.1.0 ({FLAG.read_text().strip()}). Re-scoring would be tuning on it. Use --rescore only if you accept that.")

def r2(y, p): return float(1 - ((y - p) ** 2).sum() / ((y - y.mean()) ** 2).sum())
def rmse(y, p): return float(np.sqrt(np.mean((y - p) ** 2)))
def metrics(y, p, df_sub=None):
    e = y - p; m = dict(n=int(len(y)), RMSE=rmse(y, p), R2=r2(y, p), MAE=float(np.mean(np.abs(e))),
                        MedAE=float(np.median(np.abs(e))), LE90=float(np.quantile(np.abs(e), 0.9)), Bias=float(np.mean(-e)))
    if df_sub is not None:
        if "is_void_flag" in df_sub: nv = (df_sub["is_void_flag"].values == 0); m["RMSE_nonvoid"] = rmse(y[nv], p[nv])
        rc = df_sub["terrain_region_class"].values
        m["RMSE_plains"] = rmse(y[rc == 0], p[rc == 0]); m["RMSE_foothill"] = rmse(y[rc == 1], p[rc == 1])
    return m

# ---------------------------------------------------------------- data + the 36 new features
df = load(); y = df[TARGET].values.astype(np.float64)
feats29 = feature_sets(df.columns)["F29_parity_safe"]; feats65 = feats29 + T.NEW_FEATURES
lat, lon = df["latitude"].values, df["longitude"].values
assert ((lat >= 25) & (lat < 28) & (lon >= 80) & (lon < 84)).all(), "points outside the 12-tile area"
if MS_CACHE.exists() and len(pd.read_parquet(MS_CACHE, columns=[T.NEW_FEATURES[0]])) == len(df):
    ms = pd.read_parquet(MS_CACHE)
else:
    print("computing 36 terrain features from the mosaic (several minutes) ...", flush=True)
    ms = T.features_for_points(T.open_mosaic(MOSAIC), lat, lon); ms.to_parquet(MS_CACHE)
ms.index = df.index
assert list(ms.columns) == T.NEW_FEATURES and ms.isna().mean().max() < 1e-3
X29 = df[feats29].astype(np.float32); X65 = pd.concat([df[feats29], ms], axis=1)[feats65].astype(np.float32)
params = json.load(open(OUT / "optuna_best_params.json"))["lgbm_l2"]
P = lambda: LGBMRegressor(**params, verbose=-1, n_jobs=2)
fold, block_s, uniq, block_fold = assign_folds(df)

# ---------------------------------------------------------------- 4-strip spatial CV, F29 vs F65 on the SAME rows
print("4-strip spatial CV (300k-row training subsample per fold, as in v2.0.0) ...", flush=True)
oof29 = np.full(len(df), np.nan); oof65 = np.full(len(df), np.nan); per_fold = []
for f in CV_FOLDS:
    tr, te = cv_masks(fold, block_s, uniq, block_fold, f)
    idx = np.where(tr)[0]
    if len(idx) > 300_000: idx = np.random.RandomState(SEED).choice(idx, 300_000, replace=False)
    oof29[te] = P().fit(X29.values[idx], y[idx]).predict(X29.values[te])
    oof65[te] = P().fit(X65.values[idx], y[idx]).predict(X65.values[te])
    per_fold.append(dict(fold=f, n=int(te.sum()), RMSE_F29=rmse(y[te], oof29[te]), R2_F29=r2(y[te], oof29[te]),
                         RMSE_F65=rmse(y[te], oof65[te]), R2_F65=r2(y[te], oof65[te])))
    print("  fold", f, {k: round(v, 3) for k, v in per_fold[-1].items()}, flush=True)
cvm = ~np.isnan(oof65)
cv29, cv65 = metrics(y[cvm], oof29[cvm], df[cvm]), metrics(y[cvm], oof65[cvm], df[cvm])
print(f"CV pooled  F29: RMSE {cv29['RMSE']:.4f} R2 {cv29['R2']:.3f} | F65: RMSE {cv65['RMSE']:.4f} R2 {cv65['R2']:.3f}")
if args.cv_only:
    print("--cv-only: stopping before the frozen strip. If F65 > F29 here, run again without --cv-only."); sys.exit(0)

# ---------------------------------------------------------------- frozen strip: scored ONCE
tr, te = frozen_masks(fold, block_s, uniq, block_fold)
print(f"frozen strip: train {tr.sum():,} / test {te.sum():,}  - scoring once", flush=True)
m65 = P().fit(X65.values[tr], y[tr]); pf = m65.predict(X65.values[te])
fz = metrics(y[te], pf, df[te]); fz_var = float(np.var(y[te]))
v200 = json.load(open(SAVED / "registry.json"))["validation"]
base_rmse = v200["frozen_strip"]["RMSE"]; base_r2 = float(1 - base_rmse ** 2 / fz_var)      # from the stored v2.0.0 RMSE, no re-scoring
FLAG.write_text(datetime.datetime.utcnow().isoformat() + "Z")
print(f"frozen  v2.0.0: RMSE {base_rmse:.4f} R2 {base_r2:.3f} | v2.1.0: RMSE {fz['RMSE']:.4f} R2 {fz['R2']:.3f} (target variance {fz_var:.3f})")

# ---------------------------------------------------------------- 90% interval recalibrated on the new OOF residuals
conf_old = json.load(open(OUT / "conformal_table.json")); edges = conf_old["tri_edges"]
grp = lambda d: (d["terrain_region_class"].values.astype(int) * 3 + np.digitize(d["tri"].values, edges))
g_cv = grp(df[cvm]); res_cv = np.abs(y[cvm] - oof65[cvm]); q90 = {}
for g in range(6):
    r = np.sort(res_cv[g_cv == g]); n = len(r)
    q90[str(g)] = float(r[min(n - 1, int(np.ceil((n + 1) * 0.9)) - 1)])
g_fz = grp(df[te]); cover = float(np.mean(np.abs(y[te] - pf) <= np.array([q90[str(g)] for g in g_fz])))
conformal = {**conf_old, "q90": q90, "calibration": "out-of-fold residuals, 4 CV strips, v2.1.0 (65 features), finite-sample quantile",
             "frozen_coverage": cover}
print("interval q90 by group:", {k: round(v, 2) for k, v in q90.items()}, "| frozen coverage", round(cover, 3))

# ---------------------------------------------------------------- final artifact on all rows (as v2.0.0)
print("fitting final models on all rows ...", flush=True)
lgbm = P().fit(X65, y); medians = X65.median().fillna(0)
ridge = Ridge(alpha=10).fit(X65.fillna(medians), y)
lgbm_v1 = LGBMRegressor(n_estimators=200, num_leaves=63, learning_rate=0.05, random_state=SEED, verbose=-1, n_jobs=2).fit(X65, y)
cat = CatBoostRegressor(iterations=200, depth=10, learning_rate=0.05, random_state=SEED, verbose=False, thread_count=2).fit(X65, y)
idx = np.random.default_rng(SEED).choice(len(df), 50_000, replace=False)
contrib = lgbm.predict(X65.iloc[idx], pred_contrib=True)
shap_global = pd.Series(np.abs(contrib[:, :-1]).mean(0), index=feats65).sort_values(ascending=False)
sha = hashlib.sha256()
with open(dataset_path(), "rb") as fh:
    for chunk in iter(lambda: fh.read(1 << 24), b""): sha.update(chunk)

registry = {
  "model_version": "v2.1.0", "created_utc": datetime.datetime.utcnow().isoformat() + "Z",
  "algorithm": "LightGBM (v2.0.0 tuned params, L2) on 29 parity-safe features + 36 multi-scale terrain features (65 inputs)",
  "target": "elevation_error_signed = elevation_ref - raw_z ; corrected = raw_z + predicted_error",
  "dataset": {"file": "golden_dataset.parquet", "rows": int(len(df)), "sha256": sha.hexdigest()},
  "feature_schema": feats65, "extra_feature_source": "terrain_ms.py on CartoDEM 30 m tiles (lat 25-28N, lon 80-84E); needs data/interim/terrain/mosaic.npy at serving time",
  "hyperparameters": params,
  "validation": {
    "design": "10 km blocks, 5 km buffer, 5 longitude strips (seed 42); strip 3 frozen final test; selection by 4-strip spatial CV",
    "cv_4strip_pooled": cv65, "cv_4strip_pooled_F29_same_rows": cv29, "cv_per_fold": per_fold,
    "frozen_strip": {**fz, "target_variance": fz_var},
    "frozen_strip_v2_0_0": {"RMSE": base_rmse, "R2": base_r2, "note": "R2 derived from the stored v2.0.0 RMSE and this strip's target variance; not re-scored"},
    "frozen_strip_raw_dem": v200["frozen_strip_raw_dem"],
    "note": "Hyper-parameters not re-tuned. Features chosen on CV strips only; the frozen strip was scored once for this model. CV models use a 300k-row training subsample per fold; final artifact uses all rows."},
  "intervals": conformal, "selection_rule": "outputs/selection_rule.md",
  "known_limits": ["Study area is Gangetic Plain with Himalayan foothill margin (lat 25-28N), not high Himalaya",
                   "R2 is limited by missing canopy / building height; label noise is not the limit",
                   "Points outside the 12-tile CartoDEM area must use the 29-feature v2.0.0 model"]}
json.dump(registry, open(SAVED / "registry_v2_1.json", "w"), indent=2, default=float)
artifact = {"lgbm_model": lgbm, "ridge_model": ridge, "lgbm_v1_model": lgbm_v1, "catboost_model": cat,
            "imputation_medians": medians, "feature_order": feats65, "conformal": conformal,
            "model_version": "v2.1.0", "model_type": "LightGBM tuned (v2) + terrain-context features, Ridge/CatBoost reference check",
            "validated_rmse": round(fz["RMSE"], 4), "validated_mae": round(fz["MAE"], 4), "validated_r2": round(fz["R2"], 3),
            "shap_global": shap_global.to_dict()}
joblib.dump(artifact, SAVED / "dem_correction_model_v2_1.pkl")
json.dump({"cv_F29": cv29, "cv_F65": cv65, "frozen_v2_0_0": {"RMSE": base_rmse, "R2": base_r2}, "frozen_v2_1_0": fz,
           "q90": q90, "frozen_coverage": cover}, open(OUT / "v3_r2_results.json", "w"), indent=2, default=float)
print(shap_global.head(10).round(3).to_string()); print("DONE - activate only after reviewing outputs/v3_r2_results.json")
