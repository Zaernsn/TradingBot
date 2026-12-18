exec(open('/tmp/research/bt2.py').read().split("print('rebalance-day")[0])
Wx=pd.read_pickle('/tmp/research/W_best.pkl'); Wd=donchian(20,10)
for a in [0,0.5,1]:
    W=a*Wx+(1-a)*Wd
    for per,lab in [(TRAIN,'train'),(TEST,'test')]:
        r=run(W,COST_TAKER,per); print(a,lab,{k:round(v,2) for k,v in r.items()})
W=.5*Wx+.5*Wd
for y in range(2021,2027):
    r=run(W,COST_TAKER,(f'{y}-01-01',f'{y}-12-31')); b=run(bh_btc(),COST_TAKER,(f'{y}-01-01',f'{y}-12-31'))
    print(y,round(r['cagr'],2),round(r['maxdd'],2),'btc',round(b['cagr'],2))
