import numpy as np, rasterio, time, pandas as pd, gc
from scipy import ndimage as ndi
t0=time.time(); res=1/3600
M=np.full((3*3600,4*3600),np.nan,dtype='float32')
for r_i,lat0 in enumerate((27,26,25)):
    for c_i,lon0 in enumerate((80,81,82,83)):
        with rasterio.open(f'C:/Users/KARTHI/Documents/DEM_CORRECTION_reorganized/data/raw/dem/cartodem_tiles/P5_PAN_CD_N{lat0}_000_E{lon0:03d}_000_DEM_30m.tif') as d:
            a=d.read(1).astype('float32'); a[a==d.nodata]=np.nan
        M[r_i*3600:(r_i+1)*3600, c_i*3600:(c_i+1)*3600]=a
df=pd.read_parquet('C:/Users/KARTHI/Documents/DEM_CORRECTION_reorganized/data/final/golden_dataset.parquet',columns=['latitude','longitude'])
rows=np.clip(((28-df.latitude.values)/res).astype(int),0,M.shape[0]-1); cols=np.clip(((df.longitude.values-80)/res).astype(int),0,M.shape[1]-1)
samp=lambda a:a[rows,cols]; out={}
for w in (161,321):
    mu=ndi.uniform_filter(M,size=w,mode='nearest'); out[f'rel_h_{w}']=samp(M-mu)
    mu2=ndi.uniform_filter(M*M,size=w,mode='nearest'); out[f'sd_{w}']=samp(np.sqrt(np.maximum(mu2-mu*mu,0))); del mu,mu2; gc.collect(); print(w,time.time()-t0,flush=True)
for w in (161,):
    mn=ndi.minimum_filter(M,size=w,mode='nearest'); mx=ndi.maximum_filter(M,size=w,mode='nearest')
    out[f'h_above_min_{w}']=samp(M-mn); out[f'h_below_max_{w}']=samp(mx-M); del mn,mx; gc.collect()
# local-minimum-filtered smooth terrain for drainage-level proxy: elevation above 5th percentile approx via min filter then mean
mn=ndi.minimum_filter(M,size=41,mode='nearest'); mnm=ndi.uniform_filter(mn,size=41,mode='nearest'); out['h_above_valley_41']=samp(M-mnm); del mn,mnm
# sampled raw value at offsets (anisotropy: east/west/north/south neighbours at 150m, 600m)
for off in (5,20):
    for nm,(dr,dc) in dict(n=(-off,0),s=(off,0),e=(0,off),w=(0,-off)).items():
        r2=np.clip(rows+dr,0,M.shape[0]-1); c2=np.clip(cols+dc,0,M.shape[1]-1); out[f'd_{nm}_{off}']=M[r2,c2]-samp(M)
pd.DataFrame({k:v.astype('float32') for k,v in out.items()}).to_parquet('ms2_feats.parquet'); print('saved',len(out),time.time()-t0)
