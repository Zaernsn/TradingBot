import zipfile,glob,io,pandas as pd,numpy as np
frames={}
for f in sorted(glob.glob('/tmp/bdata/*.zip')):
    sym=f.split('/')[-1].split('-')[0]
    with zipfile.ZipFile(f) as z:
        df=pd.read_csv(z.open(z.namelist()[0]),header=None,usecols=[0,1,2,3,4,5,7])
    if str(df.iloc[0,0]).startswith('open'): df=df.iloc[1:].astype(float)
    t=df[0].astype('int64'); t=np.where(t>1e14,t//1000,t)
    df.index=pd.to_datetime(t,unit='ms',utc=True)
    df=df.drop(columns=[0]); df.columns=['open','high','low','close','volume','quote_volume']
    frames.setdefault(sym,[]).append(df)
data={s:pd.concat(v).sort_index() for s,v in frames.items()}
data={s:d[~d.index.duplicated()] for s,d in data.items()}
pd.to_pickle(data,'/tmp/research/hourly.pkl')
for s,d in data.items(): print(s,d.index[0].date(),d.index[-1].date(),len(d))
