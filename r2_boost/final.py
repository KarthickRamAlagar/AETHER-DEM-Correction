from common import *
df=load(); ms=pd.read_parquet('ms_feats.parquet'); ms2=pd.read_parquet('ms2_feats.parquet'); df=pd.concat([df,ms,ms2],axis=1)
FE=F29+list(ms.columns)+list(ms2.columns)
s,fz=strips(df); lon=df.longitude.values; y=df.elevation_error_signed.values
tr=(~fz)&((lon<82.45-0.05)|(lon>83.25+0.05)); te=fz
print('train',tr.sum(),'frozen',te.sum(),'raw rmse frozen',rmse(y[te],0),'raw R2 skill n/a')
res={}
for name,feats in (('F29 baseline',F29),('F29+multiscale',FE)):
    m=lgb.LGBMRegressor(**P); m.fit(df.loc[tr,feats].values.astype('float32'),y[tr]); p=m.predict(df.loc[te,feats].values.astype('float32'))
    res[name]=(rmse(y[te],p),r2(y[te],p),np.mean(np.abs(y[te]-p)),float(np.median(np.abs(y[te]-p))),float((y[te]-p).mean()))
    print(name,'RMSE %.3f R2 %.3f MAE %.3f MedAE %.3f bias %.3f'%res[name],flush=True)
    if name!='F29 baseline':
        imp=pd.Series(m.booster_.feature_importance('gain'),index=feats).sort_values(ascending=False); print((imp/imp.sum()).head(12).round(3))
        m.booster_.save_model('model_ms.txt')
