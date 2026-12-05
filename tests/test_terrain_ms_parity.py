"""Parity: per-request crop features == training (whole-mosaic) features. Run: python test_terrain_ms_parity.py TILES_DIR GOLDEN_PARQUET TRAIN_FEATS_DIR
TRAIN_FEATS_DIR holds ms_feats.parquet + ms2_feats.parquet (row-aligned with GOLDEN_PARQUET)."""
import sys, numpy as np, pandas as pd
import terrain_ms as T
tiles, gold, fdir = sys.argv[1:4]
M = T.build_mosaic(tiles)
df = pd.read_parquet(gold, columns=["latitude", "longitude"])
ref = pd.concat([pd.read_parquet(f"{fdir}/ms_feats.parquet"), pd.read_parquet(f"{fdir}/ms2_feats.parquet")], axis=1)
assert len(ref) == len(df), "feature rows not aligned with dataset"
rng = np.random.default_rng(0)
idx = np.concatenate([rng.choice(len(df), 150, replace=False),
                      np.argsort(df.latitude.values)[:10], np.argsort(-df.latitude.values)[:10],
                      np.argsort(df.longitude.values)[:10], np.argsort(-df.longitude.values)[:10]])  # incl. mosaic edges
worst = 0.0; bad = 0
for i in idx:
    f = T.features_for_point(M, df.latitude.values[i], df.longitude.values[i])
    if f is None: bad += 1; continue
    d = max(abs(f[k] - float(ref[k].values[i])) for k in T.NEW_FEATURES)
    worst = max(worst, d)
print(f"points {len(idx)}  fell back {bad}  worst abs diff over all 36 features: {worst:.2e}")
assert worst < 5e-3, "PARITY FAILED"
print("PARITY OK")
