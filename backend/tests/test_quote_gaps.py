"""Watched markets without a last trade must not degrade the bot."""
from datetime import datetime, timezone
from types import SimpleNamespace
import pytest
from app.services.bot_service import quote_price
from tests.test_autonomous import setup_bot, run


def test_quote_price_rejects_missing_last_with_clear_message():
    with pytest.raises(ValueError,match='No recent trade'):
        quote_price(SimpleNamespace(last=None))
    with pytest.raises(ValueError,match='Invalid'):
        quote_price(SimpleNamespace(last=0.))
    assert quote_price(SimpleNamespace(last='1.5'))==1.5


@pytest.mark.asyncio
async def test_watched_market_without_last_price_stays_healthy(setup_bot):
    c=setup_bot
    async def ticker(symbol):
        if symbol == 'ADA/EUR': return SimpleNamespace(last=None,bid=None,ask=None)
        return SimpleNamespace(last=100.0,bid=100.,ask=100.)
    c.exchange.get_ticker.side_effect=ticker
    await run(c)
    assert c.state.health == 'HEALTHY', c.state.last_error


@pytest.mark.asyncio
async def test_rotation_skips_held_coin_without_tradable_price(setup_bot,monkeypatch):
    """A held non-universe coin with no bid/last (REKT/EUR) is skipped, not an error."""
    from datetime import timedelta
    from unittest.mock import AsyncMock
    from app.models.portfolio import Position, Trade
    from app.services.momentum_policy import rotation_preset
    from app.services.risk_service import risk_manager_from_config
    from app.services import execution_lease as lease
    from tests.test_rotation import market
    c=setup_bot
    rotation_preset(c.risk); c.db.commit()
    c.db.add(Position(portfolio_id=c.portfolio.id,symbol='REKT/EUR',quantity=1000.,avg_entry_price=.01,current_price=.01))
    c.portfolio.cash=490.; c.db.commit()
    data=market()
    async def history(db,exchange,symbol,timeframe='1h',limit=200,**kwargs):
        return data.get(symbol,[])
    monkeypatch.setattr('app.services.bot_service.load_history',history)
    monkeypatch.setattr('app.services.bot_service.check_liquidity',AsyncMock())
    async def ticker(symbol):
        if symbol=='REKT/EUR':
            return SimpleNamespace(bid=None,ask=None,last=None,timestamp=datetime.now(timezone.utc))
        return SimpleNamespace(bid=50.,ask=50.,last=50.,timestamp=datetime.now(timezone.utc))
    exchange=SimpleNamespace(get_ticker=AsyncMock(side_effect=ticker))
    token=lease.acquire(c.db,c.user.id)
    if token is None:
        c.state.lock_token='t'; c.state.lock_until=datetime.now(timezone.utc)+timedelta(minutes=5); c.db.commit(); token='t'
    decisions={}; errors=[]
    explain=lambda symbol,code,message: decisions.__setitem__(symbol,code)
    async def protect(): pass
    await c.bot._rotation_cycle(c.db,c.state,c.portfolio,c.user,exchange,risk_manager_from_config(c.risk),token,
                                False,set(),explain,errors,protect,True)
    assert not errors, errors
    assert decisions['REKT/EUR']=='rotation_no_price'
    assert 'REKT/EUR' in c.state.discovery_stats['rotation']['sell_skipped']
    held={p.symbol for p in c.db.query(Position).filter(Position.quantity>0)}
    assert {'ETH/EUR','SOL/EUR','DOGE/EUR'}<=held and 'REKT/EUR' in held
    assert c.db.query(Trade).filter(Trade.symbol=='REKT/EUR').count()==0
