"""Maker (post-only) entries: lower fees, bounded waiting, exits stay IOC."""
from types import SimpleNamespace
from unittest.mock import AsyncMock
import pytest
from app.core.config import settings
from app.exchanges.base import OrderSide, OrderStatus, OrderResult
from app.exchanges.kraken import OrderRejected
from app.models.portfolio import ExecutionOrder, Trade
from app.services.live_execution import (execute_live, unresolved, OrderIntentAlreadyHandled,
                                         MAKER_MAX_ATTEMPTS)
from tests.test_autonomous import setup_bot
from tests.test_kraken_order_requests import adapter


@pytest.fixture
def live(setup_bot, monkeypatch):
    c=setup_bot
    monkeypatch.setattr(settings,'ENABLE_LIVE_TRADING',True)
    monkeypatch.setattr(settings,'MAKER_ENTRIES_ENABLED',True)
    monkeypatch.setattr(settings,'MAKER_ENTRY_WAIT_SECONDS',5)
    monkeypatch.setattr(settings,'MAKER_ENTRY_POLL_SECONDS',0)
    monkeypatch.setattr('app.services.live_execution.fingerprint',lambda user:'binding')
    c.portfolio.book_type=c.portfolio.mode='LIVE'; c.portfolio.account_fingerprint='binding'; c.db.commit()
    return c


def fake_exchange(statuses, bid=99.):
    """statuses: sequence of (status, filled, fee) returned by successive status polls."""
    queue=list(statuses); counter=iter(range(1,1000)); state={'last':(OrderStatus.PENDING,0,0)}
    def submit(*args):
        return OrderResult(f'O{next(counter)}',OrderStatus.PENDING,0,0,0)
    def status(order_id,symbol=None):
        if queue: state['last']=queue.pop(0)
        st,qty,fee=state['last']
        return OrderResult(order_id,st,qty,99 if qty else 0,fee,cost=99*qty)
    ex=SimpleNamespace(
        prepare_order=AsyncMock(side_effect=lambda symbol,qty,price:(qty,price)),
        get_ticker=AsyncMock(return_value=SimpleNamespace(bid=bid,ask=100.,last=100.)),
        submit_post_only=AsyncMock(side_effect=submit),
        submit_ioc=AsyncMock(side_effect=submit),
        get_order_status=AsyncMock(side_effect=status),
        cancel_order=AsyncMock(return_value=True))
    ex.queue=queue; ex.state=state
    return ex

PENDING=(OrderStatus.PENDING,0,0); CANCELED=(OrderStatus.CANCELED,0,0); FILLED=(OrderStatus.FILLED,1,.16)


@pytest.mark.asyncio
async def test_buy_rests_post_only_at_best_bid_and_books_maker_fill(live):
    c=live
    exchange=fake_exchange([PENDING,FILLED])
    order=await execute_live(c.db,c.portfolio,c.user,exchange,'BTC/EUR',OrderSide.BUY,1,100,c.risk,
                             intent_key='signal:1:BUY')
    exchange.submit_ioc.assert_not_awaited()
    args=exchange.submit_post_only.await_args.args
    assert args[3]==99 and args[5]==5  # best bid, Kraken-side expiry in seconds
    assert order.status=='FILLED' and order.execution_evidence['order_style']=='maker_post_only'
    assert c.db.query(Trade).count()==1
    assert c.portfolio.cash==pytest.approx(500-99-.16)
    exchange.cancel_order.assert_not_awaited()


@pytest.mark.asyncio
async def test_unfilled_maker_entry_is_cancelled_and_may_retry_with_new_id(live):
    c=live
    exchange=fake_exchange([PENDING])
    async def cancel(*a):
        exchange.queue.append(CANCELED); return True
    exchange.cancel_order=AsyncMock(side_effect=cancel)
    monkey_clock=iter(range(0,1000,3))
    import app.services.live_execution as le
    le.time=SimpleNamespace(monotonic=lambda: next(monkey_clock))
    try:
        order=await execute_live(c.db,c.portfolio,c.user,exchange,'BTC/EUR',OrderSide.BUY,1,100,c.risk,
                                 intent_key='signal:2:BUY')
    finally:
        import time; le.time=time
    assert order.status=='CANCELED' and order.filled_quantity==0
    exchange.cancel_order.assert_awaited_once()
    assert not unresolved(c.db,c.portfolio) and c.db.query(Trade).count()==0
    first_id=order.client_id
    exchange.queue.append(FILLED)
    second=await execute_live(c.db,c.portfolio,c.user,exchange,'BTC/EUR',OrderSide.BUY,1,100,c.risk,
                              intent_key='signal:2:BUY')
    assert second.client_id!=first_id and second.status=='FILLED'
    with pytest.raises(OrderIntentAlreadyHandled):
        await execute_live(c.db,c.portfolio,c.user,exchange,'BTC/EUR',OrderSide.BUY,1,100,c.risk,
                           intent_key='signal:2:BUY')


@pytest.mark.asyncio
async def test_maker_attempts_are_bounded(live):
    c=live
    exchange=fake_exchange([CANCELED])
    for _ in range(MAKER_MAX_ATTEMPTS):
        await execute_live(c.db,c.portfolio,c.user,exchange,'BTC/EUR',OrderSide.BUY,1,100,c.risk,
                           intent_key='signal:3:BUY')
    with pytest.raises(OrderIntentAlreadyHandled,match='exhausted'):
        await execute_live(c.db,c.portfolio,c.user,exchange,'BTC/EUR',OrderSide.BUY,1,100,c.risk,
                           intent_key='signal:3:BUY')
    assert exchange.submit_post_only.await_count==MAKER_MAX_ATTEMPTS


@pytest.mark.asyncio
async def test_post_only_rejection_is_definitive_and_ends_signal(live):
    c=live
    exchange=fake_exchange([])
    exchange.submit_post_only=AsyncMock(side_effect=OrderRejected('EOrder:Post only order'))
    with pytest.raises(OrderRejected):
        await execute_live(c.db,c.portfolio,c.user,exchange,'BTC/EUR',OrderSide.BUY,1,100,c.risk,
                           intent_key='signal:4:BUY')
    assert c.db.query(ExecutionOrder).one().status=='REJECTED'
    assert not unresolved(c.db,c.portfolio)


@pytest.mark.asyncio
async def test_sells_stay_ioc_and_missing_bid_falls_back_to_taker(live):
    c=live
    exchange=fake_exchange([CANCELED],bid=None)
    await execute_live(c.db,c.portfolio,c.user,exchange,'BTC/EUR',OrderSide.BUY,1,100,c.risk,
                       intent_key='signal:5:BUY')
    exchange.submit_post_only.assert_not_awaited(); assert exchange.submit_ioc.await_count==1
    exchange.get_ticker.return_value=SimpleNamespace(bid=99.,ask=100.,last=100.)
    await execute_live(c.db,c.portfolio,c.user,exchange,'BTC/EUR',OrderSide.SELL,1,100,c.risk)
    exchange.submit_post_only.assert_not_awaited(); assert exchange.submit_ioc.await_count==2


@pytest.mark.asyncio
async def test_disabled_setting_keeps_taker_behaviour(live,monkeypatch):
    c=live
    monkeypatch.setattr(settings,'MAKER_ENTRIES_ENABLED',False)
    exchange=fake_exchange([CANCELED])
    await execute_live(c.db,c.portfolio,c.user,exchange,'BTC/EUR',OrderSide.BUY,1,100,c.risk)
    exchange.submit_post_only.assert_not_awaited(); exchange.submit_ioc.assert_awaited_once()


@pytest.mark.asyncio
async def test_post_only_wire_payload_uses_gtd_expiry():
    exchange=adapter()
    exchange.client.request=AsyncMock(return_value={'error':[],'result':{'txid':['O-M']}})
    client_id='6d1b345e-2821-40e2-ad83-4ecb18a06876'
    try:
        result=await exchange.submit_post_only('PEPE/EUR',OrderSide.BUY,1000000,.00000123,client_id,20)
        exchange.client.request.assert_awaited_once_with('AddOrder','private','POST',{
            'pair':'PEPEEUR','type':'buy','ordertype':'limit','volume':'1000000',
            'price':'0.00000123','cl_ord_id':client_id,'timeinforce':'GTD',
            'expiretm':'+20','oflags':'post,fciq'})
        assert result.order_id=='O-M'
        with pytest.raises(ValueError,match='5 seconds'):
            await exchange.submit_post_only('PEPE/EUR',OrderSide.BUY,1000000,.00000123,client_id,3)
    finally:
        await exchange.close()


@pytest.mark.asyncio
async def test_fee_query_reports_maker_fee_when_available():
    exchange=adapter()
    exchange.client.request=AsyncMock(return_value={'error':[],'result':{
        'fees':{'PEPEEUR':{'fee':'0.4000'}},'fees_maker':{'PEPEEUR':{'fee':'0.2500'}}}})
    try:
        fee=await exchange.trading_fee('PEPE/EUR')
        assert fee['taker']==.004 and fee['maker']==.0025
    finally:
        await exchange.close()
