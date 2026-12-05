# R2 boost kit (5 Dec 2026)
Run order (edit the /mnt/user-data/uploads paths at the top of each file to your own folders):
1. python feats.py     -> ms_feats.parquet   (21 multi-scale terrain features from the CartoDEM tiles)
2. python feats2.py    -> ms2_feats.parquet  (15 more: 5 and 10 km relief, valley height, directional offsets)
3. python final.py     -> trains LightGBM v2 on F29 + 36 new features, scores the frozen strip once
Needs: pandas, pyarrow, lightgbm, scipy, rasterio. Feature order and parameters are in common.py.
Rules kept: no coordinates, no date proxies, buffered 5 km spatial split, frozen strip untouched until the last step.
