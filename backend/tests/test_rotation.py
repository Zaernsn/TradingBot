"""Momentum rotation: target math, exit overrides and paper rebalancing."""
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace
from unittest.mock import AsyncMock
import pytest
from app.ml.rotation import rotation_targets, RotationParameters, ROTATION_UNIVERSE
from app.models.portfolio import Position, Trade
from app.services.risk_service import risk_manager_from_config, ROTATION_STOP_LOSS_PCT
from app.services.momentum_policy import rotation_preset
from app.services import execution_lease as lease
from tests.test_autonomous import setup_bot


def series(daily_return, days=130, start=100.):
    today=datetime.now(timezone.utc).replace(hour=0,minute=0,second=0,microsecond=0)
    out=[]; price=start
    for i in range(days):
        price*=1+daily_return
        out.append(SimpleNamespace(timestamp=today-timedelta(days=days-i),close=price))
    return out


def market(btc=.01):
    return {'BTC/EUR':series(btc),'ETH/EUR':series(.02),'SOL/EUR':series(.03),
            'XRP/EUR':series(.005),'ADA/EUR':series(-.01),'DOGE/EUR':series(.04)}


def test_targets_pick_top_three_positive_momentum():
    weights,info=rotation_targets(market())
    assert weights==pytest.approx({'DOGE/EUR':1/3,'SOL/EUR':1/3,'ETH/EUR':1/3})
    assert info['regime_on'] is True and len(info['selections'])==7


def test_btc_below_its_mean_keeps_everything_in_cash():
    weights,info=rotation_targets(market(btc=-.01))
    assert weights=={} and info['regime_on'] is False


def test_short_history_is_an_error_not_a_cash_signal():
    data={symbol:rows[-50:] for symbol,rows in market().items()}
    with pytest.raises(ValueError,match='BTC/EUR'):
        rotation_targets(data)


def test_fewer_positive_coins_leave_the_rest_in_cash():
    data={'BTC/EUR':series(.01),'ETH/EUR':series(-.02),'SOL/EUR':series(-.03)}
    weights,_=rotation_targets(data,RotationParameters())
    assert weights==pytest.approx({'BTC/EUR':1/3})


def test_rotation_disables_take_profit_and_widens_stop(setup_bot):
    c=setup_bot
    rotation_preset(c.risk); c.db.commit()
    risk=risk_manager_from_config(c.risk)
    assert risk.entry_strategy=='rotation'
    assert risk.stop_loss_pct==ROTATION_STOP_LOSS_PCT and risk.take_profit_pct>=10
    assert c.risk.max_position_pct>=.34 and c.risk.max_total_exposure_pct==1.


@pytest.mark.asyncio
async def test_paper_cycle_buys_targets_sells_dropped_coin_and_runs_once_per_day(setup_bot,monkeypatch):
    c=setup_bot
    rotation_preset(c.risk); c.db.commit()
    c.db.add(Position(portfolio_id=c.portfolio.id,symbol='ADA/EUR',quantity=1.,avg_entry_price=50.,current_price=50.))
    c.portfolio.cash=450.; c.db.commit()
    data=market()
    async def history(db,exchange,symbol,timeframe='1h',limit=200,**kwargs):
        return data.get(symbol,[])
    monkeypatch.setattr('app.services.bot_service.load_history',history)
    monkeypatch.setattr('app.services.bot_service.check_liquidity',AsyncMock())
    exchange=SimpleNamespace(get_ticker=AsyncMock(return_value=SimpleNamespace(
        bid=50.,ask=50.,last=50.,timestamp=datetime.now(timezone.utc))))
    token=lease.acquire(c.db,c.user.id)
    if token is None:
        c.state.lock_token='t'; c.state.lock_until=datetime.now(timezone.utc)+timedelta(minutes=5); c.db.commit(); token='t'
    risk=risk_manager_from_config(c.risk); decisions={}; errors=[]
    explain=lambda symbol,code,message: decisions.__setitem__(symbol,code)
    async def protect(): pass
    await c.bot._rotation_cycle(c.db,c.state,c.portfolio,c.user,exchange,risk,token,False,set(),
                                explain,errors,protect,True)
    assert not errors, errors
    held={p.symbol:p.quantity for p in c.db.query(Position).filter(Position.quantity>0)}
    assert 'ADA/EUR' not in held
    assert set(held)=={'ETH/EUR','SOL/EUR','DOGE/EUR'}
    values={symbol:quantity*50. for symbol,quantity in held.items()}
    assert values['DOGE/EUR']<=.34*500+1  # memecoins may hold a full third
    assert c.state.discovery_stats['rotation']['executed_day']
    trades=c.db.query(Trade).count()
    await c.bot._rotation_cycle(c.db,c.state,c.portfolio,c.user,exchange,risk,token,False,set(),
                                explain,errors,protect,True)
    assert c.db.query(Trade).count()==trades


@pytest.mark.asyncio
async def test_per_trade_cap_buys_in_capped_steps(setup_bot,monkeypatch):
    c=setup_bot
    rotation_preset(c.risk); c.risk.max_invest_per_trade_eur=25.; c.db.commit()
    data=market()
    async def history(db,exchange,symbol,timeframe='1h',limit=200,**kwargs):
        return data.get(symbol,[])
    monkeypatch.setattr('app.services.bot_service.load_history',history)
    monkeypatch.setattr('app.services.bot_service.check_liquidity',AsyncMock())
    exchange=SimpleNamespace(get_ticker=AsyncMock(return_value=SimpleNamespace(
        bid=50.,ask=50.,last=50.,timestamp=datetime.now(timezone.utc))))
    token=lease.acquire(c.db,c.user.id)
    errors=[]
    async def protect(): pass
    await c.bot._rotation_cycle(c.db,c.state,c.portfolio,c.user,exchange,risk_manager_from_config(c.risk),
                                token,False,set(),lambda *a: None,errors,protect,True)
    assert not errors, errors
    spent=sum(t.quantity*t.price for t in c.db.query(Trade).filter(Trade.side=='BUY'))
    assert c.db.query(Trade).count()==3 and spent<=3*25
