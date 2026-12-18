exec(open('/tmp/research/bt2.py').read().split("print('rebalance-day")[0])
W=pd.read_pickle('/tmp/research/W_best.pkl')
for y in range(2021,2027):
    r=run(W,COST_TAKER,(f'{y}-01-01',f'{y}-12-31')); print(y,round(r['cagr'],2),round(r['maxdd'],2))
