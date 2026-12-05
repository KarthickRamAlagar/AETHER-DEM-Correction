"""
terrain_ms.py - the 36 multi-scale terrain-context features, ONE implementation for training AND serving.

Input  : CartoDEM 30 m tiles P5_PAN_CD_N{25,26,27}_000_E{080..083}_000_DEM_30m.tif (lat 25-28 N, lon 80-84 E).
Output : 36 float32 columns (NEW_FEATURES) = how high a point sits relative to its surroundings at
         150 m ... 10 km, local relief, multi-scale slope, regional tilt, height above valley, directional offsets.

Parity rule: features_for_points() (whole mosaic, used for training) and features_for_point() (a 401x401 crop,
used per request) call the same compute_on_array(). The crop margin (200 px) is larger than the biggest filter
radius (160 px), so both give the same numbers - tests/test_terrain_ms_parity.py checks this.
"""
from pathlib import Path
import gc
import numpy as np
from scipy import ndimage as ndi

RES = 1 / 3600
LAT_TOP, LON_LEFT = 28.0, 80.0
LAT_ROWS, LON_COLS = (27, 26, 25), (80, 81, 82, 83)      # mosaic layout: 3 x 4 tiles of 3600 px
H, W = 3 * 3600, 4 * 3600
MARGIN = 200                                              # px; > 160 (largest filter radius)

NEW_FEATURES = (
    [f"{k}_{w}" for w in (5, 11, 21, 41, 81) for k in ("rel_h", "sd")]
    + [f"{k}_{w}" for w in (11, 41, 81) for k in ("h_above_min", "h_below_max")]
    + [f"slope_mean_{w}" for w in (11, 21, 41)] + ["tilt_21", "tilt_61"]
    + ["rel_h_161", "sd_161", "rel_h_321", "sd_321", "h_above_min_161", "h_below_max_161", "h_above_valley_41"]
    + [f"d_{n}_{o}" for o in (5, 20) for n in ("n", "s", "e", "w")]
)
assert len(NEW_FEATURES) == 36


def build_mosaic(tiles_dir):
    import rasterio
    M = np.full((H, W), np.nan, dtype="float32")
    for r_i, lat0 in enumerate(LAT_ROWS):
        for c_i, lon0 in enumerate(LON_COLS):
            f = Path(tiles_dir) / f"P5_PAN_CD_N{lat0}_000_E{lon0:03d}_000_DEM_30m.tif"
            with rasterio.open(f) as d:
                a = d.read(1).astype("float32")
                if d.nodata is not None:
                    a[a == d.nodata] = np.nan
            M[r_i * 3600:(r_i + 1) * 3600, c_i * 3600:(c_i + 1) * 3600] = a
    return M


def save_mosaic_cache(tiles_dir, cache_path):
    """One-off: writes mosaic.npy (~620 MB). The server memory-maps it, so a request reads only its 401x401 crop."""
    np.save(cache_path, build_mosaic(tiles_dir))


def open_mosaic(cache_path):
    return np.load(cache_path, mmap_mode="r")


def in_coverage(lat, lon):
    return (25.0 <= lat < 28.0) and (80.0 <= lon < 84.0)


def rowcol(lat, lon):
    rows = np.clip(((LAT_TOP - np.asarray(lat, dtype="float64")) / RES).astype(int), 0, H - 1)
    cols = np.clip(((np.asarray(lon, dtype="float64") - LON_LEFT) / RES).astype(int), 0, W - 1)
    return rows, cols


def _slope(A):
    gy, gx = np.gradient(A)
    gx /= np.float32(30 * np.cos(np.radians(27)))
    gy /= np.float32(30)
    np.hypot(gx, gy, out=gx)
    return gx


def compute_on_array(A, rows, cols):
    """A: 2-D float32 elevation array. rows/cols: pixel indices into A. Returns {name: float32 array}."""
    A = np.asarray(A, dtype="float32")
    rows = np.asarray(rows); cols = np.asarray(cols)
    samp = lambda a: a[rows, cols]
    out = {}
    z0 = samp(A)
    for w in (5, 11, 21, 41, 81, 161, 321):
        mu = ndi.uniform_filter(A, size=w, mode="nearest")
        mu2 = ndi.uniform_filter(A * A, size=w, mode="nearest")
        out[f"rel_h_{w}"] = samp(A - mu)
        out[f"sd_{w}"] = samp(np.sqrt(np.maximum(mu2 - mu * mu, 0)))
        del mu, mu2; gc.collect()
    for w in (11, 41, 81, 161):
        mn = ndi.minimum_filter(A, size=w, mode="nearest")
        mx = ndi.maximum_filter(A, size=w, mode="nearest")
        out[f"h_above_min_{w}"] = samp(A - mn)
        out[f"h_below_max_{w}"] = samp(mx - A)
        del mn, mx; gc.collect()
    mn = ndi.minimum_filter(A, size=41, mode="nearest")
    out["h_above_valley_41"] = samp(A - ndi.uniform_filter(mn, size=41, mode="nearest")); del mn
    sl = _slope(A)
    for w in (11, 21, 41):
        out[f"slope_mean_{w}"] = samp(ndi.uniform_filter(sl, size=w, mode="nearest"))
    del sl; gc.collect()
    for w in (21, 61):
        out[f"tilt_{w}"] = samp(_slope(ndi.uniform_filter(A, size=w, mode="nearest")))
    for off in (5, 20):
        for nm, (dr, dc) in dict(n=(-off, 0), s=(off, 0), e=(0, off), w=(0, -off)).items():
            r2 = np.clip(rows + dr, 0, A.shape[0] - 1); c2 = np.clip(cols + dc, 0, A.shape[1] - 1)
            out[f"d_{nm}_{off}"] = A[r2, c2] - z0
    return {k: np.asarray(out[k], dtype="float32") for k in NEW_FEATURES}


def features_for_points(M, lat, lon):
    """TRAINING path: whole mosaic in memory, many points. Returns a DataFrame with NEW_FEATURES."""
    import pandas as pd
    rows, cols = rowcol(lat, lon)
    return pd.DataFrame(compute_on_array(np.asarray(M), rows, cols))


def features_for_point_crop(M, lat, lon):
    """SERVING path: one point, 401x401 crop. Returns {name: float} or None when outside the 12-tile area
    or when the crop has gaps (caller must then fall back to the 29-feature model)."""
    if not in_coverage(lat, lon):
        return None
    rows, cols = rowcol([lat], [lon]); r, c = int(rows[0]), int(cols[0])
    r0, r1 = max(0, r - MARGIN), min(H, r + MARGIN + 1)
    c0, c1 = max(0, c - MARGIN), min(W, c + MARGIN + 1)
    A = np.array(M[r0:r1, c0:c1], dtype="float32")
    if np.isnan(A).any():
        return None
    f = compute_on_array(A, [r - r0], [c - c0])
    return {k: float(v[0]) for k, v in f.items()}


def features_for_point(M, lat, lon):
    """SERVING path (fast, ~ms): every feature computed only at the centre pixel from a 341x341 patch.
    Near the mosaic border the exact crop path is used. Returns {name: float} or None (-> fall back to 29-feature model)."""
    if not in_coverage(lat, lon):
        return None
    rows, cols = rowcol([lat], [lon]); r, c = int(rows[0]), int(cols[0])
    if not (60 <= r < H - 60 and 60 <= c < W - 60):
        return features_for_point_crop(M, lat, lon)
    R = 170
    rr = np.clip(np.arange(r - R, r + R + 1), 0, H - 1); cc = np.clip(np.arange(c - R, c + R + 1), 0, W - 1)
    P = np.asarray(M[np.ix_(rr, cc)], dtype="float32")
    if np.isnan(P).any():
        return None
    f32 = np.float32
    z0 = P[R, R]; out = {}
    win = lambda w, dr=0, dc=0: P[R + dr - w // 2:R + dr + w // 2 + 1, R + dc - w // 2:R + dc + w // 2 + 1]
    for w in (5, 11, 21, 41, 81, 161, 321):
        a = win(w)
        mu = f32(a.mean(dtype="float64")); mu2 = f32((a * a).mean(dtype="float64"))
        out[f"rel_h_{w}"] = z0 - mu
        out[f"sd_{w}"] = np.sqrt(max(mu2 - mu * mu, f32(0)))
    for w in (11, 41, 81, 161):
        a = win(w); out[f"h_above_min_{w}"] = z0 - a.min(); out[f"h_below_max_{w}"] = a.max() - z0
    mn = ndi.minimum_filter(P[R - 40:R + 41, R - 40:R + 41], size=41, mode="nearest")[20:61, 20:61]
    out["h_above_valley_41"] = z0 - f32(mn.mean(dtype="float64"))
    k = f32(30 * np.cos(np.radians(27)))
    for w in (11, 21, 41):
        h = w // 2
        sl = _slope(P[R - h - 1:R + h + 2, R - h - 1:R + h + 2].copy())[1:-1, 1:-1]
        out[f"slope_mean_{w}"] = f32(sl.mean(dtype="float64"))
    for w in (21, 61):
        S = lambda dr, dc: f32(win(w, dr, dc).mean(dtype="float64"))
        gx = (S(0, 1) - S(0, -1)) / f32(2) / k; gy = (S(1, 0) - S(-1, 0)) / f32(2) / f32(30)
        out[f"tilt_{w}"] = np.hypot(gx, gy)
    for off in (5, 20):
        for nm, (dr, dc) in dict(n=(-off, 0), s=(off, 0), e=(0, off), w=(0, -off)).items():
            out[f"d_{nm}_{off}"] = P[R + dr, R + dc] - z0
    return {k_: float(out[k_]) for k_ in NEW_FEATURES}
