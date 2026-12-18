exec(open('/tmp/research/bt2.py').read().split("print('rebalance-day")[0])
def xs_gen(look,k,mode,off,rebal=7,n=100):
    ret=D.pct_change(look)
    sma=D.rolling(n).mean()
    btc_on=D['BTC']>sma['BTC']
    above=(D>sma)&avail
    breadth=above.sum(axis=1)/avail.sum(axis=1)
    W=pd.DataFrame(np.nan,index=D.index,columns=D.columns)
    for i,t in enumerate(D.index):
        if (i-off)%rebal: continue
        W.loc[t]=0.
        if mode=='btc' and not btc_on.loc[t]: continue
        if mode=='breadth' and not breadth.loc[t]>=.5: continue
        r=ret.loc[t][avail.loc[t]].dropna(); r=r[r>0]
        if mode=='own': r=r[above.loc[t,r.index]]
        top=r.nlargest(k).index
        if len(top): W.loc[t,top]=1/k
    return W.ffill().fillna(0)
for mode in ['none','btc','own','breadth']:
    W=sum(xs_gen(14,3,mode,o) for o in range(7))/7
    for per,lab in [(TRAIN,'train'),(TEST,'test')]:
        r=run(W,COST_TAKER,per); print(mode,lab,{k:round(v,2) for k,v in r.items()})
