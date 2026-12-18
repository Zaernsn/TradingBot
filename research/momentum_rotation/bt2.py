exec(open('/tmp/research/bt.py').read().split("cands={")[0])
import pandas as pd
def xs_off(look,k,reg,off,rebal=7):
    ret=D.pct_change(look); regs=D['BTC']>D['BTC'].rolling(reg).mean()
    W=pd.DataFrame(np.nan,index=D.index,columns=D.columns)
    for i,t in enumerate(D.index):
        if (i-off)%rebal: continue
        W.loc[t]=0.
        if not regs.loc[t]: continue
        r=ret.loc[t][avail.loc[t]].dropna(); top=r[r>0].nlargest(k).index
        if len(top): W.loc[t,top]=1/k
    return W.ffill().fillna(0)
print('rebalance-day robustness L14 K3 R100 (test, taker):')
for off in range(7):
    print(off,{k:round(v,2) for k,v in run(xs_off(14,3,100,off),COST_TAKER,TEST).items()})
W=xs_off(14,3,100,0)
print('maker test',{k:round(v,2) for k,v in run(W,COST_MAKER,TEST).items()})
for y in range(2020,2027):
    a=run(W,COST_TAKER,(f'{y}-01-01' if y>2020 else '2020-06-01',f'{y}-12-31'))
    b=run(bh_btc(),COST_TAKER,(f'{y}-01-01' if y>2020 else '2020-06-01',f'{y}-12-31'))
    print(y,'strat',round(a['cagr'],2),round(a['maxdd'],2),' btc',round(b['cagr'],2),round(b['maxdd'],2))
# without PEPE and SOL (survivorship check)
cols=[c for c in D.columns if c not in ('PEPE','SOL')]
avail2=avail.copy(); avail2[['PEPE','SOL']]=False
avail_bak=avail; avail=avail2
print('without PEPE/SOL test',{k:round(v,2) for k,v in run(xs_off(14,3,100,0),COST_TAKER,TEST).items()})
print('without PEPE/SOL train',{k:round(v,2) for k,v in run(xs_off(14,3,100,0),COST_TAKER,TRAIN).items()})
