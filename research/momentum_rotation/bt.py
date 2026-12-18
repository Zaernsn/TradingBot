import pandas as pd,numpy as np,itertools
H=pd.read_pickle('/tmp/research/hourly.pkl')
C=pd.DataFrame({s.replace('USDT',''):d['close'] for s,d in H.items()})
D=C.resample('1D').last()  # daily close (UTC)
R=D.pct_change()
TRAIN=('2020-06-01','2023-12-31'); TEST=('2024-01-01','2026-11-30')
COST_TAKER=0.0040+0.0005; COST_MAKER=0.0025+0.0005

def run(W,cost,period):
    W=W.fillna(0); W=W.loc[period[0]:period[1]]
    r=R.loc[W.index].fillna(0)
    gross=(W.shift(1).fillna(0)*r).sum(axis=1)
    turn=(W-W.shift(1).fillna(0)).abs().sum(axis=1)
    net=gross-turn*cost
    eq=(1+net).cumprod()
    yrs=len(net)/365
    cagr=eq.iloc[-1]**(1/yrs)-1
    dd=(eq/eq.cummax()-1).min()
    sharpe=net.mean()/net.std()*np.sqrt(365) if net.std()>0 else 0
    return dict(cagr=cagr,maxdd=dd,sharpe=sharpe,turnover_yr=turn.sum()/yrs,fees_yr=(turn*cost).sum()/yrs,exposure=W.sum(axis=1).mean())

avail=D.notna() & D.shift(30).notna()   # coin listed >=30 days
N=lambda: avail.sum(axis=1).replace(0,np.nan)

def bh_btc(): W=pd.DataFrame(0.,index=D.index,columns=D.columns); W['BTC']=1.; return W
def bh_eq(): return avail.astype(float).div(N(),axis=0)
def trend_sma(n):
    sig=(D>D.rolling(n).mean())&avail
    return sig.astype(float).div(N(),axis=0)
def donchian(n,m):
    hi=D.rolling(n).max().shift(1); lo=D.rolling(m).min().shift(1)
    pos=pd.DataFrame(np.nan,index=D.index,columns=D.columns)
    pos[D>hi]=1; pos[D<lo]=0
    pos=pos.ffill().fillna(0)*avail
    return pos.astype(float).div(N(),axis=0)
def xs_mom(look,k,regime_n,rebal=7):
    ret=D.pct_change(look)
    reg=D['BTC']>D['BTC'].rolling(regime_n).mean() if regime_n else pd.Series(True,index=D.index)
    W=pd.DataFrame(0.,index=D.index,columns=D.columns)
    for i,t in enumerate(D.index):
        if i%rebal: W.loc[t]=np.nan; continue
        if not reg.loc[t]: continue
        r=ret.loc[t][avail.loc[t]].dropna()
        top=r[r>0].nlargest(k).index
        if len(top): W.loc[t,top]=1/k
    return W.ffill().fillna(0)
def trend_vol(n,target=0.5):
    # SMA trend + inverse-vol sizing, capped
    sig=(D>D.rolling(n).mean())&avail
    vol=R.rolling(30).std()*np.sqrt(365)
    w=(target/vol).clip(upper=1)*sig
    w=w.div(N(),axis=0)
    return w

cands={'BuyHold BTC':bh_btc(),'BuyHold Korb':bh_eq()}
for n in [20,50,100,200]: cands[f'Trend SMA{n}']=trend_sma(n)
for n,m in [(20,10),(55,20),(30,15)]: cands[f'Donchian {n}/{m}']=donchian(n,m)
for look,k,reg in itertools.product([7,14,28],[1,2,3],[0,50,100]):
    cands[f'XS-Mom L{look} K{k} R{reg}']=xs_mom(look,k,reg)
for n in [50,100]: cands[f'Trend SMA{n} VolSize']=trend_vol(n)
rows=[]
for name,W in cands.items():
    for per,lab in [(TRAIN,'train'),(TEST,'test')]:
        for c,cl in [(COST_TAKER,'taker'),(COST_MAKER,'maker')]:
            rows.append(dict(name=name,period=lab,cost=cl,**run(W,c,per)))
df=pd.DataFrame(rows)
pd.to_pickle(df,'/tmp/research/results.pkl')
pd.set_option('display.width',200); pd.set_option('display.max_rows',500)
t=df[df.cost=='taker'].pivot(index='name',columns='period',values=['cagr','maxdd','sharpe'])
print(t.sort_values(('sharpe','train'),ascending=False).round(2))
