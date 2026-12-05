import numpy as np, pandas as pd, lightgbm as lgb, time
F29 = ['raw_z','elev_mean_3x3','elev_std_3x3','slope_deg','aspect_sin','aspect_cos','slope_mean_5x5','slope_std_5x5','tri','tpi','relative_slope_position',
 'planform_curvature','profile_curvature','general_curvature','hillshade','shadow_index','ndvi','ndwi','ndsi','evi','bsi','ndvi_mean_3x3',
 'band_B02','band_B03','band_B04','band_B08','band_B11','band_B12','terrain_region_class']
P = dict(objective='regression', n_estimators=183, learning_rate=0.0206, num_leaves=30, min_child_samples=181, reg_lambda=27.13,
         colsample_bytree=0.506, subsample=0.85, subsample_freq=1, n_jobs=2, verbose=-1, random_state=42)
def load():
    cols = F29 + ['latitude','longitude','elevation_error_signed','ground_track','source_year','elevation_ref']
    df = pd.read_parquet('C:/Users/KARTHI/Documents/DEM_CORRECTION_reorganized/data/final/golden_dataset.parquet', columns=cols)
    if df['terrain_region_class'].dtype == object: df['terrain_region_class'] = df['terrain_region_class'].astype('category').cat.codes
    return df
def strips(df):
    lon = df.longitude.values
    frozen = (lon >= 82.45) & (lon <= 83.25)
    s = np.full(len(df), -1)
    rest = ~frozen
    q = np.quantile(lon[rest], [0.25, 0.5, 0.75])
    s[rest] = np.digitize(lon[rest], q)
    return s, frozen
def r2(y, p): return 1 - ((y - p) ** 2).sum() / ((y - y.mean()) ** 2).sum()
def rmse(y, p): return float(np.sqrt(((y - p) ** 2).mean()))
def cv(df, feats, params=None, buffer=0.05, sample_train=None, w=None, target='elevation_error_signed', verbose=True, ytrain=None):
    params = dict(P if params is None else params)
    s, frozen = strips(df); y = df[target].values if ytrain is None else ytrain; ytrue = df['elevation_error_signed'].values
    X = df[feats].values.astype('float32'); lon = df.longitude.values
    oof = np.full(len(df), np.nan)
    for k in range(4):
        te = s == k
        lo, hi = lon[te].min(), lon[te].max()
        tr = (~frozen) & (~te) & ((lon < lo - buffer) | (lon > hi + buffer))
        idx = np.where(tr)[0]
        if sample_train and len(idx) > sample_train:
            idx = np.random.RandomState(1).choice(idx, sample_train, replace=False)
        m = lgb.LGBMRegressor(**params)
        m.fit(X[idx], y[idx], sample_weight=None if w is None else w[idx])
        oof[te] = m.predict(X[te])
    mask = ~np.isnan(oof)
    res = dict(rmse=rmse(ytrue[mask], oof[mask]), r2=r2(ytrue[mask], oof[mask]), n=int(mask.sum()))
    if verbose: print(res, flush=True)
    return res, oof
