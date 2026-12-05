import numpy as np, rasterio, glob, time, pandas as pd
from scipy import ndimage as ndi
t0=time.time()
res=1/3600
M=np.full((3*3600,4*3600),np.nan,dtype='float32')
for r_i,lat0 in enumerate((27,26,25)):
    for c_i,lon0 in enumerate((80,81,82,83)):
        f=f'C:/Users/KARTHI/Documents/DEM_CORRECTION_reorganized/data/raw/dem/cartodem_tiles/P5_PAN_CD_N{lat0}_000_E{lon0:03d}_000_DEM_30m.tif'
        with rasterio.open(f) as d:
            a=d.read(1).astype('float32'); a[a==d.nodata]=np.nan
        M[r_i*3600:(r_i+1)*3600, c_i*3600:(c_i+1)*3600]=a
print('mosaic',M.shape,'nan frac',np.isnan(M).mean(),time.time()-t0,flush=True)
df=pd.read_parquet('C:/Users/KARTHI/Documents/DEM_CORRECTION_reorganized/data/final/golden_dataset.parquet',columns=['latitude','longitude','raw_z'])
rows=np.clip(((28-df.latitude.values)/res).astype(int),0,M.shape[0]-1); cols=np.clip(((df.longitude.values-80)/res).astype(int),0,M.shape[1]-1)
v=M[rows,cols]; print('corr tile vs raw_z',np.corrcoef(np.nan_to_num(v),df.raw_z.values)[0,1],'mean abs diff',np.nanmean(np.abs(v-df.raw_z.values)),'nan at pts',np.isnan(v).mean(),flush=True)
# fill nan with local mean for filters
Mf=M; del M
out={}
def samp(a): return a[rows,cols]
for w in (5,11,21,41,81):
    mu=ndi.uniform_filter(Mf,size=w,mode='nearest'); mu2=ndi.uniform_filter(Mf*Mf,size=w,mode='nearest')
    sd=np.sqrt(np.maximum(mu2-mu*mu,0))
    out[f'rel_h_{w}']=samp(Mf-mu); out[f'sd_{w}']=samp(sd)
    del mu,mu2,sd
    print('w',w,time.time()-t0,flush=True)
for w in (11,41,81):
    mn=ndi.minimum_filter(Mf,size=w,mode='nearest'); mx=ndi.maximum_filter(Mf,size=w,mode='nearest')
    out[f'h_above_min_{w}']=samp(Mf-mn); out[f'h_below_max_{w}']=samp(mx-Mf); del mn,mx
    print('mm',w,time.time()-t0,flush=True)
# slope & curvature at several scales
import gc
gc.collect()
def slope_of(A):
    gy,gx=np.gradient(A)
    gx/=np.float32(30*np.cos(np.radians(27))); gy/=np.float32(30)
    np.hypot(gx,gy,out=gx); del gy
    return gx
sl=slope_of(Mf)
for w in (11,21,41):
    out[f'slope_mean_{w}']=samp(ndi.uniform_filter(sl,size=w,mode='nearest'))
del sl; gc.collect()
for w in (21,61):
    S=ndi.uniform_filter(Mf,size=w,mode='nearest')
    out[f'tilt_{w}']=samp(slope_of(S)); del S; gc.collect()
    print('tilt',w,time.time()-t0,flush=True)
pd.DataFrame({k:v.astype('float32') for k,v in out.items()}).to_parquet('ms_feats.parquet')
print('saved',len(out),time.time()-t0)
