exec(open('/tmp/research/bt2.py').read().split("print('rebalance-day")[0])
def tranche(look,k,reg): return sum(xs_off(look,k,reg,o) for o in range(7))/7
res={}
for look,k,reg in [(14,3,100),(14,2,100),(28,3,100),(7,3,100),(21,3,100),(14,4,100),(14,3,50),(14,3,150)]:
    W=tranche(look,k,reg)
    for per,lab in [(TRAIN,'train'),(TEST,'test')]:
        r=run(W,COST_TAKER,per); m=run(W,COST_MAKER,per)
        print(f'L{look} K{k} R{reg} {lab}: CAGR {r["cagr"]:.2f} DD {r["maxdd"]:.2f} Sharpe {r["sharpe"]:.2f} fees/yr {r["fees_yr"]:.3f} expo {r["exposure"]:.2f} | maker CAGR {m["cagr"]:.2f}')
for name,W in [('BTC',bh_btc()),('Korb',bh_eq()),('Donchian20/10',donchian(20,10))]:
    r=run(W,COST_TAKER,TEST); print(name,'test',{k:round(v,2) for k,v in r.items()})
W=tranche(14,3,100); pd.to_pickle(W,'/tmp/research/W_best.pkl')
net=None
