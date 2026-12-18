from datetime import datetime, timezone, timedelta
from dataclasses import replace
import asyncio
import contextlib
import math
from apscheduler.schedulers.asyncio import AsyncIOScheduler
from apscheduler.triggers.interval import IntervalTrigger
from app.models.portfolio import Portfolio, Position, BotState, Signal, ExecutionOrder, Trade, RiskConfig
from app.models.user import User
from app.exchanges.paper import PaperExchange
from app.exchanges.base import OrderSide
from app.exchanges.universe import CURATED_PAIRS, is_memecoin, WATCHLIST_LIMIT
from app.services.memecoin_service import LiquidityLimitError, eligible_universe, check_liquidity, memecoin_budget
from app.services.portfolio_service import get_or_create_portfolio, recalculate_equity, get_position
from app.services.trading_service import execute_paper_trade
from app.services.risk_service import get_risk_config, risk_manager_from_config, entry_budget, check_drawdown
from app.services.asset_selector import AssetSelector
from app.services.market_data import load_history, utc, INTERVALS
from app.services import execution_lease as lease
from app.services.live_execution import live_exchange, assert_live_enabled, reconcile_all, unresolved, verify_balances, execute_live, TERMINAL
from app.ml.models import SignalModel, apply_buy_threshold
from app.ml.strategies import (
    MomentumModel, FastMomentumModel, AdaptiveMomentumModel,
    AdaptiveParameters, MarketRegime, classify_market_regime, rank_entries,
)
from app.ml.strategy_factory import definition_from_parameters, candidate_factory, candidate_timeframe, candidate_warmup, candidate_risk
from app.services.model_recovery import ModelTrainer
from app.services.momentum_policy import depth_capacity
from app.services.preflight_errors import (
    preflight_error, retryable_preflight_error, retry_delay_seconds,
)

CANARY_MAX_POSITIONS = 1
CANARY_MAX_EXPOSURE_PCT = .05


class QuoteGap(ValueError):
    """The market has no recent trade price; a data gap, not a bot fault."""


def quote_price(ticker, field='last'):
    """Return a usable positive price from ``ticker.<field>`` or raise ValueError.

    A missing value means Kraken reports no recent trade (thin or delisted
    markets such as REKT/EUR) and raises QuoteGap so callers can skip the
    market without degrading the bot.
    """
    raw=getattr(ticker,field,None)
    if raw is None:
        raise QuoteGap(f'No recent trade price ({field}) available')
    try:
        price=float(raw)
    except (TypeError,ValueError):
        raise ValueError('Invalid quote') from None
    if not math.isfinite(price) or price<=0:
        raise ValueError('Invalid quote')
    return price


def sell_price(ticker):
    """Best usable sell price: the bid, else the last trade; QuoteGap if neither."""
    for field in ('bid','last'):
        try: return quote_price(ticker,field)
        except ValueError: continue
    raise QuoteGap('No tradable bid or last price')


def canary_entry_budget(portfolio, positions, normal_budget):
    """Apply a portfolio-wide canary ceiling without weakening normal limits."""
    exposure=sum(max(0.,float(position.quantity)*float(position.current_price)) for position in positions)
    remaining=max(0.,max(0.,float(portfolio.equity))*CANARY_MAX_EXPOSURE_PCT-exposure)
    return min(max(0.,float(normal_budget)),remaining)


def with_verified_taker_fee(risk, taker):
    """Use the higher of configured research costs and the live pair fee."""
    try:
        taker=float(taker)
    except (TypeError,ValueError):
        raise ValueError('Kraken returned no usable taker fee')
    if not math.isfinite(taker) or not 0<=taker<1:
        raise ValueError('Kraken returned no usable taker fee')
    return replace(risk,fee_pct=max(risk.fee_pct,taker))


class BotOrchestrator:
    def __init__(self):
        self.scheduler=AsyncIOScheduler()
        self.models={}
        self.selector=AssetSelector()
        self._locks={}
        self._order_locks={}
        self._monitor_locks={}
        self._cycle_exits={}
        self.monitor_interval=5
        self.trainer=ModelTrainer(lambda name: SignalModel(name=name, persist=False),
            alternate_factory=lambda name: SignalModel(name=name, persist=False, feature_schema='normalized-v1'))

    def _sync_watchlist_policy(self,db,state,portfolio,risk,held=None):
        """Drop markets disabled by current settings before any network work."""
        saved=list(state.watchlist or [])
        watchlist=[
            symbol for symbol in saved
            if symbol in CURATED_PAIRS or (risk.memecoins_enabled and is_memecoin(symbol))
        ][:min(WATCHLIST_LIMIT,risk.watchlist_limit)]
        changed=watchlist != saved
        if changed:
            positions=(held if held is not None else
                db.query(Position).filter(Position.portfolio_id==portfolio.id,Position.quantity>0).all())
            held_symbols={position.symbol for position in positions}
            state.watchlist=watchlist
            # Preserve the age of the last verified selection. The changed flag
            # already forces a refresh; clearing the timestamp made a temporary
            # refresh failure indistinguishable from never having valid data.
            state.entry_decisions={
                symbol: decision for symbol,decision in (state.entry_decisions or {}).items()
                if symbol in watchlist or symbol in held_symbols
            }
            db.commit()
        return watchlist,changed

    def _schedule(self,user_id,portfolio_id,risk_id):
        job=f'bot_{user_id}'
        if not self.scheduler.get_job(job):
            self.scheduler.add_job(self._run_iteration,IntervalTrigger(seconds=30),id=job,
                args=[user_id,portfolio_id,risk_id],max_instances=1,misfire_grace_time=30,
                next_run_time=datetime.now(timezone.utc))
        monitor_job=f'protection_{user_id}'
        if not self.scheduler.get_job(monitor_job):
            self.scheduler.add_job(self._run_monitor_iteration,IntervalTrigger(seconds=self.monitor_interval),
                id=monitor_job,args=[user_id,portfolio_id,risk_id],max_instances=1,
                misfire_grace_time=5)

    async def _run_monitor_iteration(self,user_id,portfolio_id,risk_config_id):
        """Protect between entry cycles; active entry cycles run their own monitor under the same lease."""
        from app.db.session import SessionLocal
        from app.services.position_monitor import monitor_open_positions
        lock=self._locks.setdefault(user_id,asyncio.Lock())
        if lock.locked(): return
        async with lock:
            with SessionLocal() as db: token=lease.acquire(db,user_id)
            if not token: return
            heartbeat=asyncio.create_task(self._heartbeat(user_id,token))
            try:
                await monitor_open_positions(self,user_id,token,set())
            finally:
                heartbeat.cancel()
                with contextlib.suppress(asyncio.CancelledError): await heartbeat
                with SessionLocal() as db: lease.release(db,user_id,token)

    async def restore(self):
        from app.services.market_stream import start_market_stream
        start_market_stream()
        if not self.scheduler.running: self.scheduler.start()
        self.scheduler.add_job(self.sweep,IntervalTrigger(seconds=30),id='restore_bots',replace_existing=True,max_instances=1)
        from app.services.strategy_research import RESEARCH_INTERVAL_MINUTES
        self.scheduler.add_job(self.research_strategies,IntervalTrigger(minutes=RESEARCH_INTERVAL_MINUTES),id='strategy_research',
            replace_existing=True,max_instances=1,next_run_time=datetime.now(timezone.utc)+timedelta(minutes=5))
        await self.sweep()

    async def research_strategies(self):
        from app.db.session import SessionLocal
        with SessionLocal() as db:
            users=[row[0] for row in db.query(RiskConfig.user_id).filter(RiskConfig.entry_strategy=='auto').all()]
            symbols={symbol for state in db.query(BotState).filter(BotState.user_id.in_(users)).all()
                     for symbol in (state.watchlist or [])}
        collection=None
        if users:
            from app.services.research_market_data import collect_intraday_history
            from app.services.market_observations import collect_market_observations
            public_exchange=PaperExchange()  # No account credentials or live order methods.
            try:
                try:
                    with SessionLocal() as db:
                        collection=await collect_intraday_history(db,public_exchange,symbols or CURATED_PAIRS)
                except Exception as exc:
                    collection={'timeframe':'15m','errors':{'collection':type(exc).__name__}}
                try:
                    with SessionLocal() as db:
                        collection['execution_observations']=await collect_market_observations(
                            db,public_exchange,symbols or CURATED_PAIRS)
                except Exception as exc:
                    collection['execution_observations']={'errors':{'collection':type(exc).__name__}}
            except Exception as exc:
                collection={'timeframe':'15m','errors':{'collection':type(exc).__name__}}
            finally:
                with contextlib.suppress(Exception): await public_exchange.close()
        def evaluate(user_id):
            from app.services.strategy_research import research_next_candidate, advance_shadow_candidates, review_live_canary, RESEARCH_BATCH_SIZE, research_snapshots
            with SessionLocal() as db:
                generated=[]
                snapshots=research_snapshots(db)
                benchmark_cache={}
                # Research stays in the background with bounded, non-overlapping
                # batches. Forward evidence still requires new completed candles.
                for _ in range(RESEARCH_BATCH_SIZE):
                    row=research_next_candidate(db,user_id,timeframe_snapshots=snapshots,benchmark_cache=benchmark_cache)
                    if row is None: break
                    generated.append({'candidate_id':row.candidate_id,'decision':row.status})
                shadow=advance_shadow_candidates(db,user_id,timeframe_snapshots=snapshots,benchmark_cache=benchmark_cache)
                canary=review_live_canary(db,user_id)
                return {'generated':generated,'shadow':shadow,'canary':canary}
        for user_id in users:
            try:
                result=await asyncio.to_thread(evaluate,user_id)
                research={'status':'evaluated' if result['generated'] or result['shadow'] or result['canary'] else 'waiting',**result,
                          'intraday_collection':collection}
            except Exception as exc:
                research={'status':'error','message':str(exc)[:300]}
            with SessionLocal() as db:
                state=db.query(BotState).filter(BotState.user_id==user_id).first()
                if state:
                    state.discovery_stats={**(state.discovery_stats or {}),'strategy_research':research}
                    db.commit()

    async def sweep(self):
        from app.db.session import SessionLocal
        with SessionLocal() as db:
            states=db.query(BotState).all()
            for state in states:
                book=db.query(Portfolio).filter(Portfolio.user_id==state.user_id,Portfolio.is_active.is_(True)).first()
                if not book: continue
                pending=bool(unresolved(db,book)) if book.book_type=='LIVE' else False
                if state.is_running or pending:
                    config=get_risk_config(db,state.user_id)
                    self._sync_watchlist_policy(db,state,book,config)
                    self._schedule(state.user_id,book.id,config.id)
                else:
                    for job_id in (f'bot_{state.user_id}',f'protection_{state.user_id}'):
                        if self.scheduler.get_job(job_id): self.scheduler.remove_job(job_id)

    async def shutdown(self):
        await self.trainer.close()
        if self.scheduler.running: self.scheduler.shutdown(wait=False)
        self.scheduler=AsyncIOScheduler()
        from app.services.market_stream import close_market_stream
        await close_market_stream()

    async def start(self,db,user):
        state=db.query(BotState).filter(BotState.user_id==user.id).first()
        if not state:
            state=BotState(user_id=user.id); db.add(state); db.commit()
        portfolio=get_or_create_portfolio(db,user.id)
        risk=get_risk_config(db,user.id)
        if portfolio.book_type!=portfolio.mode:
            raise ValueError('Legacy mode flag does not match its book; switch to paper, then enable the isolated live book')
        if portfolio.book_type=='LIVE':
            from app.core.config import settings
            from app.services.live_execution import fingerprint
            if not settings.ENABLE_LIVE_TRADING or fingerprint(user)!=portfolio.account_fingerprint:
                raise ValueError('Live server flag or account binding is invalid')
        state.is_running=True; state.health='HEALTHY'; state.last_error=None
        db.commit()
        if not self.scheduler.running: self.scheduler.start()
        self._schedule(user.id,portfolio.id,risk.id)
        db.refresh(state)
        return state

    async def stop(self,db,user):
        state=db.query(BotState).filter(BotState.user_id==user.id).first()
        if not state: state=BotState(user_id=user.id); db.add(state)
        state.is_running=False; state.health='STOPPED'
        db.commit(); db.refresh(state)
        # Keep reconciliation scheduled for accepted or ambiguous live orders.
        book=get_or_create_portfolio(db,user.id)
        if book.book_type=='LIVE' and unresolved(db,book):
            config=get_risk_config(db,user.id)
            if not self.scheduler.running: self.scheduler.start()
            self._schedule(user.id,book.id,config.id)
        else:
            for job_id in (f'bot_{user.id}',f'protection_{user.id}'):
                if self.scheduler.get_job(job_id): self.scheduler.remove_job(job_id)
        return state

    async def emergency_stop(self,db,user):
        state=await self.stop(db,user)
        book=get_or_create_portfolio(db,user.id)
        # Never relabel real holdings as paper assets.
        state.last_error=('Emergency stop: real holdings remain in the live book. Pending orders will be reconciled/canceled; holdings are not liquidated.'
                          if book.book_type=='LIVE' else None)
        db.commit()
        return state

    async def _heartbeat(self,user_id,token):
        from app.db.session import SessionLocal
        while True:
            await asyncio.sleep(20)
            with SessionLocal() as db:
                if not lease.renew(db,user_id,token): return

    async def _run_iteration(self,user_id,portfolio_id,risk_config_id):
        from app.db.session import SessionLocal
        lock=self._locks.setdefault(user_id,asyncio.Lock())
        if lock.locked(): return
        async with lock:
            with SessionLocal() as db: token=lease.acquire(db,user_id)
            if not token: return
            self._cycle_exits[(user_id,token)]=set()
            heartbeat=asyncio.create_task(self._heartbeat(user_id,token))
            try:
                await self._iterate(user_id,token)
            finally:
                heartbeat.cancel()
                with contextlib.suppress(asyncio.CancelledError): await heartbeat
                with SessionLocal() as db: lease.release(db,user_id,token)
                self._cycle_exits.pop((user_id,token),None)

    def _running(self,db,state,portfolio,token):
        db.refresh(state); db.refresh(portfolio)
        return state.is_running and state.lock_token==token and state.lock_until and utc(state.lock_until)>datetime.now(timezone.utc) and portfolio.is_active

    async def _await_with_protection(self, work, protect, interval=10):
        """Keep exit checks running while a slow public-data request is pending."""
        task=asyncio.create_task(work)
        try:
            while not task.done():
                done,_=await asyncio.wait({task},timeout=interval)
                if not done: await protect()
            return await task
        finally:
            if not task.done():
                task.cancel()
                with contextlib.suppress(asyncio.CancelledError): await task

    async def _execution(self,db,portfolio,user,exchange,symbol,side,quantity,price,risk,token,reason,intent_key=None,execution_context=None):
        from app.services.execution_evidence import decision_context
        execution_context=execution_context or decision_context()
        # The monitor and strategy share the lease, but serialize every ledger/order
        # operation inside that ownership. Refresh quantities after acquiring it.
        async with self._order_locks.setdefault(user.id,asyncio.Lock()):
            return await self._execute_locked(db,portfolio,user,exchange,symbol,side,quantity,price,risk,token,reason,intent_key,execution_context)

    async def _execute_locked(self,db,portfolio,user,exchange,symbol,side,quantity,price,risk,token,reason,intent_key=None,execution_context=None):
        state=db.query(BotState).filter(BotState.user_id==user.id).first()
        if not self._running(db,state,portfolio,token): return
        if side==OrderSide.SELL:
            position=db.query(Position).filter(Position.portfolio_id==portfolio.id,
                Position.symbol==symbol,Position.quantity>0).populate_existing().first()
            if not position: return
            quantity=min(quantity,position.quantity)
        if side==OrderSide.BUY:
            from app.services.entry_guards import evaluate
            guard_config=get_risk_config(db,user.id); db.refresh(guard_config)
            guard=evaluate(db,portfolio,guard_config)
            db.commit()
            if guard.get('halted'):
                raise ValueError('New entries paused: '+ '; '.join(guard['reasons']))
            if symbol in self._cycle_exits.get((user.id,token),set()):
                raise ValueError('Position exited during this cycle; waiting for a new entry evaluation')
            if portfolio.risk_halted:
                raise ValueError('Drawdown limit reached; new entries are paused')
            protection=state.protection_status or {}
            if protection.get('failures'):
                raise ValueError('New entries paused: protective monitoring needs attention')
            if protection.get('last_checked_at'):
                from app.services.position_monitor import MONITOR_TARGET_SECONDS
                age=(datetime.now(timezone.utc)-datetime.fromisoformat(protection['last_checked_at'])).total_seconds()
                if age>MONITOR_TARGET_SECONDS and db.query(Position.id).filter(
                        Position.portfolio_id==portfolio.id,Position.quantity>0).first():
                    raise ValueError('New entries paused: protective monitoring is overdue')
            latest_config=get_risk_config(db,user.id); db.refresh(latest_config)
            cap=latest_config.max_invest_per_trade_eur
            effective_fee=max(float(latest_config.fee_pct),float(risk.fee_pct))
            if cap and quantity*price*(1+latest_config.slippage_pct)*(1+effective_fee)>cap+1e-8:
                raise ValueError('Maximum investment per trade exceeded including fee and slippage reserve')
        if side==OrderSide.BUY and is_memecoin(symbol):
            latest_config=get_risk_config(db,user.id); db.refresh(latest_config)
            current_risk=risk_manager_from_config(latest_config)
            risk=replace(current_risk,fee_pct=max(current_risk.fee_pct,risk.fee_pct))
            positions=db.query(Position).filter(Position.portfolio_id==portfolio.id,Position.quantity>0).populate_existing().all()
            if quantity*price*(1+risk.slippage_pct)*(1+risk.fee_pct)>memecoin_budget(portfolio,risk,symbol,positions)+1e-7:
                raise ValueError('Memecoin allocation changed or its exposure cap was reached')
            await check_liquidity(exchange,symbol,risk)
        if portfolio.book_type=='LIVE':
            await verify_balances(db,portfolio,exchange)
            return await execute_live(db,portfolio,user,exchange,symbol,side,quantity,price,risk,token,
                               intent_key=intent_key,execution_context=execution_context)
        else:
            return execute_paper_trade(db,portfolio,exchange,symbol,side,quantity,price,risk.fee_pct,
                                slippage_pct=risk.slippage_pct,reason=reason)

    async def _iterate(self,user_id,token):
        import time
        iteration_started=time.monotonic()
        from app.db.session import SessionLocal
        db=SessionLocal(); state=None; exchange=None; portfolio=None; errors=[]; decisions={}
        monitor_task=None
        monitor_stop=asyncio.Event()
        def explain(symbol, code, message):
            decisions[symbol]={**decisions.get(symbol,{}),'code':code,'message':message,'checked_at':datetime.now(timezone.utc).isoformat()}
        def explain_retry(symbol, code, exc, signal_id):
            previous=(state.entry_decisions or {}).get(symbol,{}) if state else {}
            prior_attempts=(int(previous.get('retry_attempts',0))
                            if previous.get('retry_signal_id')==signal_id else 0)
            attempt=prior_attempts+1
            delay=retry_delay_seconds(exc,attempt)
            message=(str(exc) if isinstance(exc,ValueError) else preflight_error(exc))
            explain(symbol,code,message+f' Safe pre-submission retry {attempt} is scheduled.')
            decisions[symbol].update(retryable=True,retry_signal_id=signal_id,
                retry_attempts=attempt,
                retry_after=(datetime.now(timezone.utc)+timedelta(seconds=delay)).isoformat())
        try:
            user=db.get(User,user_id)
            portfolio=get_or_create_portfolio(db,user_id)
            state=db.query(BotState).filter(BotState.user_id==user_id).first()
            if not user or not state: return
            live=portfolio.book_type=='LIVE'
            if portfolio.mode!=portfolio.book_type: raise ValueError('Trading mode does not match the book')
            exchange=live_exchange(user) if live else self._get_exchange(portfolio.mode)
            if live:
                errors.extend(await reconcile_all(db,portfolio,exchange,cancel=not state.is_running))
                if errors: raise ValueError('; '.join(errors))
                if not state.is_running: return
                assert_live_enabled(db,portfolio,user,token)
                await exchange.validate_permissions()
                await verify_balances(db,portfolio,exchange,sync_cash=True)
                from app.services.strategy_research import review_live_canary
                review_live_canary(db,user_id)
            if not self._running(db,state,portfolio,token): return
            config=get_risk_config(db,user_id); risk=risk_manager_from_config(config)
            evaluated_strategy=risk.entry_strategy
            portfolio.target_positions=risk.max_open_positions
            now=datetime.now(timezone.utc)
            histories={}; quotes={}; exited=self._cycle_exits.setdefault((user_id,token),set()); predictions={}
            from app.services.position_monitor import monitor_loop, monitor_open_positions
            db.commit()
            await monitor_open_positions(self,user_id,token,exited)
            monitor_task=asyncio.create_task(monitor_loop(self,user_id,token,exited,monitor_stop))
            if live:
                verified_at=utc(config.verified_taker_fee_at) if config.verified_taker_fee_at else None
                try:
                    if not verified_at or now-verified_at>=timedelta(hours=1):
                        account_fee=await exchange.trading_fee('BTC/EUR')
                        verified=float(account_fee.get('taker'))
                        risk=with_verified_taker_fee(risk,verified)
                        config.verified_taker_fee_pct=verified
                        config.verified_taker_fee_at=now
                        db.commit()
                    elif config.verified_taker_fee_pct is not None:
                        risk=with_verified_taker_fee(risk,config.verified_taker_fee_pct)
                except Exception as exc:
                    # A fresh symbol-specific fee check still runs immediately
                    # before every BUY. Exits and market monitoring must continue.
                    errors.append('Kraken fee refresh: '+
                                  (str(exc).strip() if isinstance(exc,ValueError) and str(exc).strip()
                                   else preflight_error(exc)))
            selection_available=True
            held=db.query(Position).filter(Position.portfolio_id==portfolio.id,Position.quantity>0).all()
            watchlist,watchlist_policy_changed=self._sync_watchlist_policy(db,state,portfolio,risk,held)
            symbols=list(dict.fromkeys([p.symbol for p in held]+watchlist))
            async def protect():
                # The dedicated task runs during ALL awaits; no shared Session is
                # passed to it, including during history ingestion or model work.
                if not self._running(db,state,portfolio,token):
                    raise ValueError('Bot stopped or execution lease expired during data refresh')
            # Monitor every existing position before doing any CPU-heavy training.
            for symbol in symbols:
                if symbol in exited: continue
                try:
                    ticker=await asyncio.wait_for(exchange.get_ticker(symbol),timeout=10)
                    price=quote_price(ticker)
                    if not self._running(db,state,portfolio,token): return
                    quotes[symbol]=ticker
                except QuoteGap:
                    db.rollback()
                    explain(symbol,'no_recent_trade','No recent trade price on Kraken; this market is skipped until it trades again.')
                except Exception as exc:
                    db.rollback(); errors.append(f'{symbol}: {exc}')
                    explain(symbol,'market_unavailable','Market quote unavailable; entry checks are paused.')
            db.expire_all()
            recalculate_equity(db,portfolio)
            check_drawdown(portfolio,risk); db.commit()
            updated=utc(state.watchlist_updated_at) if state.watchlist_updated_at else None
            if watchlist_policy_changed or not state.watchlist or not updated or now-updated>=timedelta(minutes=5 if risk.memecoins_enabled else 1440):
                daily={}
                scan={}
                previous_watchlist=list(state.watchlist or [])
                try:
                    candidates=await self._await_with_protection(eligible_universe(exchange,risk,diagnostics=scan),protect)
                except Exception as exc:
                    candidates=list(CURATED_PAIRS)
                    errors.append(f'Memecoin eligibility unavailable: {type(exc).__name__}; new memecoin entries withheld')
                statuses=dict(scan.pop('markets',{}))
                for symbol in candidates:
                    if not self._running(db,state,portfolio,token): return
                    try:
                        rows=await self._await_with_protection(asyncio.wait_for(load_history(db,exchange,symbol,
                            '1h' if is_memecoin(symbol) else '1d',limit=8760 if is_memecoin(symbol) else 60),timeout=20),protect)
                        daily[symbol]=rows[-60:]
                        if is_memecoin(symbol):
                            histories[symbol]=rows
                            previous=(state.candidate_status or {}).get(symbol,{})
                            statuses[symbol]={**statuses.get(symbol,{}),'history_rows':len(rows),
                                'history_eligible':len(rows)>=336,
                                'model_ready':previous.get('model_ready') if previous.get('model_candle')==(rows[-1].timestamp.isoformat() if rows else None) else None}
                    except Exception as exc:
                        detail=str(exc).strip() or 'no additional detail'
                        errors.append(f'{symbol} selection: {type(exc).__name__}: {detail}')
                        statuses[symbol]={**statuses.get(symbol,{}),'history_eligible':False,'reason':'Usable history unavailable'}
                if not self._running(db,state,portfolio,token): return
                if daily:
                    state.watchlist=self.selector.select_watchlist(daily,risk.max_open_positions,risk.memecoins_enabled,
                        eligibility=statuses,previous=previous_watchlist,limit=risk.watchlist_limit,
                        monitor_all=risk.entry_strategy=='auto')
                    state.watchlist_updated_at=now
                else:
                    age=(now-utc(state.watchlist_updated_at) if state.watchlist_updated_at else None)
                    selection_available=bool(state.watchlist) and age is not None and age<=timedelta(hours=6)
                    errors.append('Selection refresh unavailable; retaining a recent verified watchlist.'
                                  if selection_available else
                                  'Selection unavailable and no recent verified watchlist exists; entries paused.')
                state.candidate_status=statuses
                refreshed=bool(daily)
                watchlist_age=(now-utc(state.watchlist_updated_at)).total_seconds() if state.watchlist_updated_at else None
                state.discovery_stats={**scan,'history_eligible':sum(s.get('history_eligible') is True for s in statuses.values()),
                    'watchlist_churn':len(set(previous_watchlist)^set(state.watchlist or [])),
                    'discovery_limit':risk.discovery_limit,'watchlist_limit':risk.watchlist_limit,
                    'selection_available':selection_available,'selection_refreshed':refreshed,
                    'watchlist_age_seconds':watchlist_age,
                    'last_successful_selection':state.watchlist_updated_at.isoformat() if state.watchlist_updated_at else None}
                db.commit()
            watchlist=[s for s in state.watchlist or [] if s in CURATED_PAIRS or (risk.memecoins_enabled and is_memecoin(s))][:risk.watchlist_limit]
            held_symbols=[row[0] for row in db.query(Position.symbol).filter(
                Position.portfolio_id==portfolio.id,Position.quantity>0).all()]
            symbols=list(dict.fromkeys(held_symbols+watchlist))
            for symbol in symbols:
                if symbol in quotes or symbol in exited: continue
                try:
                    ticker=await asyncio.wait_for(exchange.get_ticker(symbol),timeout=10)
                    quote_price(ticker)
                    quotes[symbol]=ticker
                except QuoteGap:
                    explain(symbol,'no_recent_trade','No recent trade price on Kraken; this market is skipped until it trades again.')
                except Exception as exc:
                    errors.append(f'{symbol}: {exc}')
                    explain(symbol,'market_unavailable','Market quote unavailable; entry checks are paused.')
            if risk.entry_strategy=='rotation':
                # Rotation replaces per-coin signals with daily portfolio targets.
                # Protective exits above and the monitor task keep running.
                await self._rotation_cycle(db,state,portfolio,user,exchange,risk,token,live,exited,
                                           explain,errors,protect,selection_available)
                symbols=[]; watchlist=[]
            for symbol in watchlist:
                if symbol not in decisions:
                    explain(symbol,'pending','Waiting for this cycle to evaluate the completed hourly candle.')
            # Auto mode needs a point-in-time basket view before evaluating any
            # member. Preloading also keeps strategy choice independent of loop order.
            if risk.entry_strategy=='auto':
                from app.services.strategy_research import approved_candidate
                active_candidate=approved_candidate(db,user_id,portfolio.book_type)
                auto_definition=(definition_from_parameters(active_candidate.parameters)
                                 if active_candidate else None)
                signal_timeframe=candidate_timeframe(auto_definition)
                for symbol in symbols:
                    if symbol in histories or symbol not in quotes or symbol in exited:
                        continue
                    try:
                        histories[symbol]=await self._await_with_protection(
                            asyncio.wait_for(load_history(db,exchange,symbol,timeframe=signal_timeframe,
                                refresh_if_needed=signal_timeframe=='15m'),timeout=20),protect)
                    except Exception as exc:
                        errors.append(f'{symbol} history: {exc}')
                round_trip=(1+risk.fee_pct)*(1+risk.slippage_pct)/((1-risk.fee_pct)*(1-risk.slippage_pct))-1
                regime_parameters=(auto_definition if isinstance(auto_definition,AdaptiveParameters)
                                   else AdaptiveParameters())
                auto_regime=(classify_market_regime(histories,watchlist,round_trip,regime_parameters,timeframe=signal_timeframe)
                             if auto_definition else MarketRegime('insufficient',0.,0.,0.,0,3))
            else:
                auto_regime=auto_definition=active_candidate=None
                signal_timeframe='1h'
            for symbol in symbols:
                if symbol not in quotes: continue
                try:
                    candles=histories.get(symbol)
                    if candles is None:
                        candles=await self._await_with_protection(asyncio.wait_for(load_history(db,exchange,symbol,
                            timeframe=signal_timeframe,refresh_if_needed=signal_timeframe=='15m'),timeout=20),protect)
                    histories[symbol]=candles
                    if not candles or symbol in exited:
                        explain(symbol,'history_or_exit','Waiting for usable history or the next cycle after an exit.')
                        continue
                    stamp=candles[-1].timestamp.isoformat()
                    latest=db.query(Signal).filter(Signal.portfolio_id==portfolio.id,Signal.symbol==symbol).order_by(Signal.id.desc()).first()
                    key=(user_id,symbol)
                    model=self.models.get(key)
                    reused_signal=False
                    name=f'{user_id}_{portfolio.book_type}_{symbol.replace("/","_")}_h{risk.prediction_horizon}_v2'
                    if risk.entry_strategy in {'momentum', 'fast_momentum', 'auto'}:
                        classes={'momentum':MomentumModel,'fast_momentum':FastMomentumModel,'auto':AdaptiveMomentumModel}
                        names={'momentum':'momentum-v1','fast_momentum':'fast-momentum-v1','auto':'adaptive-momentum-v1'}
                        name=names[risk.entry_strategy]
                        if signal_timeframe!='1h': name+='-'+signal_timeframe
                        model=(candidate_factory(auto_definition)(symbol) if risk.entry_strategy=='auto' and auto_definition
                               else AdaptiveMomentumModel(parameters=None) if risk.entry_strategy=='auto'
                               else classes[risk.entry_strategy]())
                        if risk.entry_strategy=='auto': model.set_regime(auto_regime)
                        model.name = name
                        if risk.entry_strategy!='auto' and latest and latest.model == name and (latest.features or {}).get('candle_timestamp') == stamp:
                            prediction = None
                        else:
                            model.fit(candles, fee_pct=risk.fee_pct, slippage_pct=risk.slippage_pct)
                            prediction = model.predict(candles)
                            move = prediction.get('momentum', 0.)
                            threshold=float(getattr(model,'threshold',getattr(getattr(model,'parameters',None),'momentum_threshold',0.)) or 0.)
                            cost=float(getattr(model,'cost',0.) or 0.)
                            explanation = prediction.get('explanation') or (
                                f'Rule strategy: observed move {move:.2%}; BUY threshold is {max(threshold,cost):.2%}.')
                            prediction.update(probability=.5, confidence=0., entry_qualified=True, status='ready',
                                diagnostics={'strategy':risk.entry_strategy,
                                             'active_strategy':prediction.get('active_strategy',risk.entry_strategy),
                                             'regime':prediction.get('regime'), 'probability_available':False,
                                             'history_rows':len(candles), 'latest_candle':stamp,
                                             'candidate_id':active_candidate.candidate_id if active_candidate else None,
                                             'signal_timeframe':signal_timeframe},
                                explanation=explanation+' Rule-based signal; no probability estimate. Final execution checks apply.')
                            if risk.entry_strategy=='auto' and latest and latest.model==name and (latest.features or {}).get('candle_timestamp')==stamp:
                                previous=(state.entry_decisions or {}).get(symbol,{})
                                retry_after=previous.get('retry_after')
                                if previous.get('retryable') and previous.get('retry_signal_id')==latest.id and retry_after:
                                    try:
                                        if utc(datetime.fromisoformat(retry_after))>datetime.now(timezone.utc):
                                            prediction=None
                                    except (TypeError,ValueError):
                                        prediction=None
                                if prediction is not None and latest.action==prediction['action'] and (latest.features or {}).get('diagnostics',{}).get('candidate_id')==prediction['diagnostics']['candidate_id']:
                                    # Recheck unchanged evidence and current execution conditions
                                    # without creating a signal row on every 30-second cycle.
                                    reused_signal=True
                                    prediction.update(_signal_id=latest.id,_candle_timestamp=stamp,_signal_timeframe=signal_timeframe)
                                    predictions[symbol]=prediction
                                    explain(symbol,'rechecking_signal','Rechecking the current automatic signal and execution conditions.')
                                    decisions[symbol].update(signal=latest.action,signal_id=latest.id,
                                        diagnostics=prediction['diagnostics'],model_status='ready')
                    elif model is None or model.name!=name:
                        model=SignalModel(name=name)
                        if hasattr(model,'load_active'): model.load_active()
                        else: model.load()
                        self.models[key]=model
                    if risk.entry_strategy not in {'momentum', 'fast_momentum', 'auto'}:
                        prediction,model=await self.trainer.evaluate(db,portfolio.id,symbol,model,risk,candles,latest)
                        prediction=apply_buy_threshold(prediction,risk.buy_probability_threshold)
                        self.models[key]=model
                    if prediction is None:
                        previous=(state.entry_decisions or {}).get(symbol,{})
                        retryable=bool(previous.get('retryable')) and previous.get('retry_signal_id')==latest.id
                        legacy_retry=(previous.get('signal')=='BUY' and previous.get('code')=='fee_check'
                            and any(marker in previous.get('message','') for marker in
                                    ('InvalidNonce','NetworkError','RateLimitExceeded','DDoSProtection','RequestTimeout','ExchangeNotAvailable')))
                        retry_after=previous.get('retry_after')
                        due=True
                        if retry_after:
                            try: due=datetime.fromisoformat(retry_after)<=datetime.now(timezone.utc)
                            except (TypeError,ValueError): due=True
                        retry_signal=(latest.action=='BUY' and not get_position(db,portfolio.id,symbol)
                                      and ((retryable and due) or legacy_retry))
                        # Model exits are also safe to reconsider while the position remains open.
                        retry_signal=retry_signal or (latest.action=='SELL' and bool(get_position(db,portfolio.id,symbol)))
                        if retry_signal:
                            reused_signal=True
                            prediction={'action':latest.action,'probability':latest.probability,
                                'confidence':latest.confidence,'entry_qualified':True,
                                'status':(latest.features or {}).get('model_status','ready'),
                                'diagnostics':(latest.features or {}).get('diagnostics',{}),
                                'explanation':latest.explanation,'_signal_id':latest.id,
                                '_candle_timestamp':stamp}
                            predictions[symbol]=prediction
                            explain(symbol,'retrying_signal','Retrying the still-current signal after a pre-submission failure.')
                            decisions[symbol].update(signal=latest.action,signal_id=latest.id,
                                diagnostics=prediction['diagnostics'],model_status=prediction['status'])
                        else:
                            explain(symbol,'retry_wait' if retryable else 'waiting_candle',
                                ('A safe pre-submission retry is waiting for its backoff period.' if retryable else
                                 f'Waiting for the next completed {signal_timeframe} candle. '+(latest.explanation or '')))
                            decisions[symbol].update(diagnostics=(latest.features or {}).get('diagnostics',{}),
                                model_status=(latest.features or {}).get('model_status','unknown'),
                                signal=latest.action,signal_id=latest.id)
                            if retryable:
                                decisions[symbol].update(retryable=True,retry_signal_id=latest.id,
                                    retry_attempts=previous.get('retry_attempts',1),retry_after=retry_after)
                            continue
                    if not self._running(db,state,portfolio,token): return
                    if not reused_signal:
                        signal=Signal(portfolio_id=portfolio.id,symbol=symbol,model=model.name,action=prediction['action'],
                                      probability=prediction['probability'],confidence=prediction['confidence'],
                                      features={**(prediction.get('features') or {}),'candle_timestamp':stamp,'signal_timeframe':signal_timeframe,
                                                'model_status':prediction.get('status','ready'), 'diagnostics':prediction.get('diagnostics',{})},
                                      explanation=prediction.get('explanation'))
                        db.add(signal); db.commit()
                        prediction.update(_signal_id=signal.id,_candle_timestamp=stamp,_signal_timeframe=signal_timeframe)
                        predictions[symbol]=prediction
                        explain(symbol,prediction.get('status','signal'),prediction.get('explanation') or f'Model signal is {prediction["action"]}; no buy entry requested.')
                        decisions[symbol].update(diagnostics=prediction.get('diagnostics',{}),model_status=prediction.get('status','ready'),
                            signal=prediction['action'],signal_id=signal.id)
                        statuses=dict(state.candidate_status or {})
                        statuses[symbol]={**statuses.get(symbol,{}),'model_ready':prediction.get('entry_qualified',False),
                            'model_candle':stamp,'history_rows':len(candles),
                            'signal_timeframe':signal_timeframe,
                            'history_eligible':len(candles)>=(candidate_warmup(auto_definition) if auto_definition else
                                30 if risk.entry_strategy in {'momentum','fast_momentum','auto'} else 336)}
                        state.candidate_status=statuses
                        db.commit()  # Subsequent lease checks refresh state from the database.
                except Exception as exc:
                    db.rollback(); errors.append(f'{symbol} model: {exc}')
                    explain(symbol,'history_unavailable','History or model evaluation unavailable. '+str(exc))
            for symbol,prediction in predictions.items():
                position=get_position(db,portfolio.id,symbol)
                if prediction['action']=='SELL' and position:
                    quantity=position.quantity
                    ticker=await exchange.get_ticker(symbol)
                    from app.services.execution_evidence import decision_context
                    await self._execution(db,portfolio,user,exchange,symbol,OrderSide.SELL,quantity,
                                          ticker.bid or ticker.last,risk,token,'Model exit',execution_context=decision_context(ticker))
            from app.services.entry_readiness import entry_readiness
            for symbol in watchlist:
                decision=decisions.get(symbol,{})
                if decision.get('model_status')=='ready' and symbol not in exited and not get_position(db,portfolio.id,symbol):
                    positions=db.query(Position).filter(Position.portfolio_id==portfolio.id,Position.quantity>0).all()
                    readiness=await self._await_with_protection(entry_readiness(exchange,portfolio,
                        candidate_risk(risk,auto_definition),symbol,positions,histories,
                        timeframe=signal_timeframe,minimum_history=candidate_warmup(auto_definition) if auto_definition else None),protect)
                    decision['eligibility']=readiness
                    # Preflight explains HOLD/SELL readiness without changing its signal.
                    if not readiness['eligible']:
                        decision['market_note']=readiness['message']
                else:
                    decision['eligibility']={'eligible':False,'checked_at':datetime.now(timezone.utc).isoformat()}
            for symbol in rank_entries(watchlist,predictions):
                if not self._running(db,state,portfolio,token): return
                db.refresh(config); risk=risk_manager_from_config(config)
                if risk.entry_strategy != evaluated_strategy:
                    explain(symbol,'strategy_changed','Entry strategy changed; waiting for a fresh evaluation.'); continue
                if get_position(db,portfolio.id,symbol):
                    explain(symbol,'held','Already held; additional entries are disabled while this position is open.'); continue
                if portfolio.risk_halted:
                    explain(symbol,'risk_halt','Drawdown limit reached; new entries are paused.'); continue
                if not selection_available or not state.watchlist_updated_at:
                    explain(symbol,'selection_unavailable','Watchlist data unavailable; new entries are paused.'); continue
                if symbol in exited:
                    explain(symbol,'just_exited','Position just exited; no re-entry in the same cycle.'); continue
                prediction = predictions.get(symbol, {})
                if not prediction:
                    # Preserve the evaluation's wait/error/backoff explanation.
                    # Ranking may include watched assets with no actionable signal.
                    continue
                if risk.entry_strategy=='auto' and prediction.get('_candle_timestamp'):
                    last_exit=db.query(Trade).filter(Trade.portfolio_id==portfolio.id,Trade.symbol==symbol,
                        Trade.side=='SELL').order_by(Trade.created_at.desc()).first()
                    evidence_end=utc(datetime.fromisoformat(prediction['_candle_timestamp']))+INTERVALS[signal_timeframe]
                    if last_exit and utc(last_exit.created_at)>=evidence_end:
                        explain(symbol,'waiting_new_evidence','Waiting for new completed market evidence after the last exit.'); continue
                execution_risk=candidate_risk(risk,auto_definition)
                action = str(prediction.get('action', 'HOLD')).upper()
                if action == 'SELL':
                    explain(symbol,'signal_sell','Signal remains negative; moving to the next candidate.'); continue
                # Runtime and backtest must agree: only an explicit BUY may enter.
                if action != 'BUY':
                    explain(symbol,'signal_waiting','Market is not yet compelling enough for a buy; continuing the search.'); continue
                active_strategy=prediction.get('active_strategy',risk.entry_strategy)
                if active_strategy == 'fast_momentum':
                    if not is_memecoin(symbol):
                        explain(symbol,'meme_focus','Fast meme momentum opens memecoin positions only.'); continue
                    last_exit=db.query(Trade).filter(Trade.portfolio_id==portfolio.id,Trade.symbol==symbol,
                        Trade.side=='SELL').order_by(Trade.created_at.desc()).first()
                    if last_exit and datetime.now(timezone.utc)-utc(last_exit.created_at)<timedelta(hours=1):
                        explain(symbol,'cooldown','Fast momentum waits one hour after a sell before re-entry.'); continue
                positions=db.query(Position).filter(Position.portfolio_id==portfolio.id,Position.quantity>0).all()
                canary=bool(live and active_candidate and active_candidate.status=='LIVE_APPROVED_CANARY')
                if len(positions)>=(CANARY_MAX_POSITIONS if canary else risk.max_open_positions):
                    explain(symbol,'position_cap','All configured position slots are occupied.'); continue
                if not risk.can_trade_today(db,portfolio.id):
                    explain(symbol,'daily_limit','Daily entry limit reached; waiting for the next UTC day.'); continue
                try:
                    liquidity=await check_liquidity(exchange,symbol,risk)
                except Exception as exc:
                    if retryable_preflight_error(exc):
                        explain_retry(symbol,'liquidity_retry',exc,prediction.get('_signal_id'))
                    else:
                        message=str(exc) if isinstance(exc,ValueError) else preflight_error(exc)
                        explain(symbol,'liquidity',message)
                    # A spread/turnover limit is a normal "wait" decision, not a bot fault.
                    # Keep it on the coin row without degrading global health or showing a red error.
                    if not isinstance(exc, LiquidityLimitError):
                        errors.append(f'{symbol}: '+(str(exc) if isinstance(exc,ValueError) else preflight_error(exc)))
                    continue
                budget=entry_budget(portfolio,execution_risk,symbol,positions,histories,timeframe=signal_timeframe)
                if canary:
                    # Canary exposure is portfolio-wide. Existing user/global
                    # limits remain in force when they are stricter.
                    budget=canary_entry_budget(portfolio,positions,budget)
                if active_strategy == 'fast_momentum' and liquidity:
                    budget=min(budget,liquidity[0]*.001)
                if budget<=.01:
                    explain(symbol,'allocation','No available allocation: cash, exposure, correlation, or risk budget is exhausted.'); continue
                ticker=await exchange.get_ticker(symbol)
                price=ticker.ask or ticker.last
                if not price or not math.isfinite(price) or price<=0: raise ValueError('Invalid execution quote')
                if live:
                    try:
                        fee=await exchange.trading_fee(symbol)
                    except Exception as exc:
                        if retryable_preflight_error(exc):
                            explain_retry(symbol,'fee_check_retry',exc,prediction.get('_signal_id'))
                        else:
                            message=str(exc) if isinstance(exc,ValueError) else preflight_error(exc)
                            explain(symbol,'fee_check',message)
                        errors.append(str(exc) if isinstance(exc,ValueError) else preflight_error(exc))
                        continue
                    taker=fee.get('taker')
                    try:
                        execution_risk=with_verified_taker_fee(execution_risk,taker)
                    except ValueError:
                        errors.append(f'{symbol}: Kraken returned no usable taker fee')
                        explain(symbol,'fee_check','Kraken returned no usable taker fee; no order was submitted.')
                        continue
                    config.verified_taker_fee_pct=float(taker)
                    config.verified_taker_fee_at=datetime.now(timezone.utc)
                    db.commit()
                    if float(taker)>risk.fee_pct:
                        decision['market_note']=(f'Live sizing uses Kraken taker fee {float(taker):.2%}, '
                                                 f'above configured reserve {risk.fee_pct:.2%}.')
                quantity=budget*(1-1e-10)/(price*(1+execution_risk.slippage_pct)*(1+execution_risk.fee_pct))
                book=None
                if live or hasattr(exchange,'market'):
                    # Skip tiny orders that cannot satisfy the exchange minimum before the bot burns a cycle.
                    adapter=exchange if live else exchange.market
                    min_viable = getattr(adapter, 'minimum_viable_quantity', lambda *args, **kwargs: 0.0)(symbol, price)
                    if min_viable and quantity < min_viable:
                        explain(symbol,'order_size',f'Projected order is below the exchange minimum for {symbol}; skipping this candidate.')
                        continue
                    # Size paper and live orders against the same exchange precision/minimums.
                    try:
                        quantity,_=await adapter.prepare_order(symbol,quantity,price)
                        book=await adapter.get_order_book(symbol)
                        levels=book.get('asks',[])
                        available=sum(float(q) for p,q,*_ in levels if float(p)<=price*(1+risk.slippage_pct))
                        if active_strategy == 'fast_momentum':
                            available=depth_capacity(book,price,float(ticker.bid or 0),risk.slippage_pct)
                        quantity=min(quantity,available)
                        quantity,_=await adapter.prepare_order(symbol,quantity,price)
                    except Exception as exc:
                        if retryable_preflight_error(exc):
                            explain_retry(symbol,'order_size_retry',exc,prediction.get('_signal_id'))
                        else:
                            message=str(exc) if isinstance(exc,ValueError) else preflight_error(exc)
                            explain(symbol,'order_size',message)
                        errors.append(f'{symbol}: '+(str(exc) if isinstance(exc,ValueError) else preflight_error(exc)))
                        continue
                if not self._running(db,state,portfolio,token): return
                # Re-check controls after quote/orderbook waits and prior exits.
                recalculate_equity(db,portfolio)
                if check_drawdown(portfolio,risk):
                    db.commit(); explain(symbol,'risk_halt','Drawdown limit reached; new entries are paused.'); continue
                try:
                    from app.services.execution_evidence import decision_context
                    entry=await self._execution(db,portfolio,user,exchange,symbol,OrderSide.BUY,quantity,price,execution_risk,token,
                        f'Cost-aware {active_strategy} entry selected by {risk.entry_strategy}',
                        intent_key=f'signal:{prediction.get("_signal_id")}:BUY',execution_context=decision_context(ticker,book))
                    if (getattr(entry,'status',None)=='CANCELED' and not (entry.filled_quantity or 0)
                            and (entry.execution_evidence or {}).get('order_style')=='maker_post_only'):
                        explain(symbol,'maker_unfilled','Maker entry at the best bid expired without a fill; no fee was paid. It may be retried on a later cycle.')
                    else:
                        explain(symbol,'submitted','Entry submitted; check holdings and order status for the confirmed fill.')
                except Exception as exc:
                    db.rollback(); errors.append(f'{symbol}: {exc}')
                    if retryable_preflight_error(exc) and not unresolved(db,portfolio):
                        explain_retry(symbol,'execution_retry',exc,prediction.get('_signal_id'))
                    else:
                        explain(symbol,'execution_error','Order could not complete: '+str(exc))
                    if live: break
            if not self._running(db,state,portfolio,token): return
            state.last_run_at=datetime.now(timezone.utc)
            for symbol,decision in decisions.items():
                decision['buy_candidate']=bool(decision.get('signal')=='BUY' and
                    decision.get('eligibility',{}).get('eligible') and decision.get('code') in {'ready','submitted'})
            state.entry_decisions=decisions
            state.discovery_stats={**(state.discovery_stats or {}),
                'model_qualified':sum(d.get('model_status')=='ready' for d in decisions.values()),
                'buy_candidates':sum(d.get('buy_candidate',False) for d in decisions.values()),
                'cycle_seconds':round(time.monotonic()-iteration_started,3)}
            state.health='RISK_HALTED' if portfolio.risk_halted else 'DEGRADED' if errors else 'HEALTHY'
            state.last_error='Drawdown limit reached; new entries paused' if portfolio.risk_halted else '; '.join(errors) or None
            db.commit()
            from app.services.research_service import record_snapshot
            record_snapshot(db,portfolio,risk,errors,time.monotonic()-iteration_started)
        except Exception as exc:
            db.rollback()
            if state:
                db.refresh(state)
                state.health='ERROR'; state.last_error=str(exc); state.last_run_at=datetime.now(timezone.utc)
                db.commit()
                if portfolio and portfolio.book_type=='LIVE' and any(marker in str(exc).lower() for marker in
                        ('balance differs','reconciliation','unmanaged exchange','unresolved live order','drawdown')):
                    from app.services.strategy_research import review_live_canary
                    review_live_canary(db,user_id,critical_reason=str(exc)[:300])
        finally:
            monitor_stop.set()
            if monitor_task:
                # Let an in-flight submission finish recording its outcome before
                # releasing the lease. Never cancel a monitor to start another owner.
                with contextlib.suppress(Exception): await monitor_task
            if exchange and portfolio and portfolio.book_type=='LIVE' and state:
                db.refresh(state)
                if not state.is_running:
                    with contextlib.suppress(Exception): await reconcile_all(db,portfolio,exchange,cancel=True)
            db.close()
            if exchange: await exchange.close()

    async def _rotation_cycle(self,db,state,portfolio,user,exchange,risk,token,live,exited,
                              explain,errors,protect,selection_available):
        """Move holdings toward the momentum-rotation targets once per completed day."""
        from app.ml.rotation import ROTATION_UNIVERSE, rotation_targets
        stats=dict(state.discovery_stats or {})
        previous=dict(stats.get('rotation') or {})
        histories={}
        held={p.symbol:p for p in db.query(Position).filter(Position.portfolio_id==portfolio.id,
              Position.quantity>0).populate_existing().all()}
        for symbol in dict.fromkeys(list(ROTATION_UNIVERSE)+list(held)):
            if not self._running(db,state,portfolio,token): return
            try:
                histories[symbol]=await self._await_with_protection(asyncio.wait_for(
                    load_history(db,exchange,symbol,'1d',limit=200),timeout=20),protect)
            except Exception as exc:
                if symbol in ROTATION_UNIVERSE:
                    explain(symbol,'rotation_history',f'Daily history unavailable: {type(exc).__name__}')
        try:
            weights,info=rotation_targets({s:h for s,h in histories.items() if s in ROTATION_UNIVERSE})
        except ValueError as exc:
            errors.append(f'Rotation: {exc}')
            stats['rotation']={**previous,'status':'waiting_history','message':str(exc)}
            state.discovery_stats=stats; db.commit()
            return
        day=info['day']
        report={**info,'targets':{s:round(w,4) for s,w in sorted(weights.items())},
                'executed_day':previous.get('executed_day'),'status':'holding'}
        if previous.get('executed_day')==day:
            stats['rotation']=report; state.discovery_stats=stats; db.commit()
            for symbol in ROTATION_UNIVERSE:
                explain(symbol,'rotation_done',f'Rotation for {day} complete; target {weights.get(symbol,0):.1%} of equity.')
            return
        recalculate_equity(db,portfolio); db.commit()
        equity=max(0.,float(portfolio.equity))
        band=max(.02*equity,5.)
        failures=0
        from app.services.execution_evidence import decision_context
        def target_value(symbol,base=None):
            cap=risk.max_position_pct
            if is_memecoin(symbol): cap=min(cap,risk.memecoin_max_position_pct)
            return min(weights.get(symbol,0.),cap)*(equity if base is None else base)
        # Sells first so their proceeds fund the buys.
        skipped=[]
        for symbol,position in held.items():
            if symbol in exited: continue
            try:
                ticker=await asyncio.wait_for(exchange.get_ticker(symbol),timeout=10)
                try:
                    price=sell_price(ticker)
                except QuoteGap:
                    # No tradable price: leave the holding for a later cycle
                    # instead of degrading the bot or blocking the other moves.
                    skipped.append(symbol)
                    explain(symbol,'rotation_no_price',f'{symbol}: no tradable price, sell skipped this cycle.')
                    continue
                current=position.quantity*price
                excess=current-target_value(symbol)
                if excess<=band and weights.get(symbol,0.)>0: continue
                if excess<=0: continue
                quantity=position.quantity if weights.get(symbol,0.)<=0 else min(position.quantity,excess/price)
                await self._execution(db,portfolio,user,exchange,symbol,OrderSide.SELL,quantity,price,risk,token,
                    f'Rotation rebalance {day}',intent_key=f'rotation:{day}:{symbol}:SELL',
                    execution_context=decision_context(ticker))
                exited.add(symbol)
                explain(symbol,'rotation_sell',f'Reduced toward the {day} rotation target of {weights.get(symbol,0):.1%}.')
            except Exception as exc:
                db.rollback(); failures+=1
                errors.append(f'{symbol} rotation sell: {exc}')
                explain(symbol,'rotation_error','Rotation sell failed: '+str(exc))
                if live: break
        if skipped:
            report['sell_skipped']={symbol:'no tradable price, sell skipped' for symbol in skipped}
        if portfolio.risk_halted:
            report['status']='risk_halted'
        else:
            for symbol,weight in sorted(weights.items(),key=lambda item:-item[1]):
                if symbol in exited or not self._running(db,state,portfolio,token): continue
                try:
                    db.refresh(portfolio)
                    recalculate_equity(db,portfolio); db.commit()
                    now_equity=max(0.,float(portfolio.equity))
                    ticker=await asyncio.wait_for(exchange.get_ticker(symbol),timeout=10)
                    price=float(ticker.ask or ticker.last)
                    if not math.isfinite(price) or price<=0: raise ValueError('Invalid execution quote')
                    position=get_position(db,portfolio.id,symbol)
                    current=(position.quantity*price) if position else 0.
                    positions=db.query(Position).filter(Position.portfolio_id==portfolio.id,Position.quantity>0).all()
                    exposure=sum(p.quantity*p.current_price for p in positions)
                    room=risk.max_total_exposure_pct*now_equity-exposure
                    # Small reserve so fee/rounding never trips the per-order caps.
                    needed=target_value(symbol,now_equity)-current
                    if needed<=band:
                        explain(symbol,'rotation_hold',f'Holding near the {day} target of {weight:.1%}.'); continue
                    buy=.995*min(needed,room,portfolio.cash)
                    cap=float(risk.max_invest_per_trade_eur or 0)
                    if cap>0:
                        # Respect the per-trade EUR cap: buy one capped step per
                        # day instead of failing the whole order every cycle.
                        buy=min(buy,.995*cap/((1+risk.slippage_pct)*(1+risk.fee_pct)))
                    if buy<5:
                        explain(symbol,'rotation_hold',f'No cash or exposure room left for the {day} target of {weight:.1%}.'); continue
                    await check_liquidity(exchange,symbol,risk)
                    quantity=buy*(1-1e-10)/(price*(1+risk.slippage_pct)*(1+risk.fee_pct))
                    adapter=exchange if live else getattr(exchange,'market',None)
                    if adapter is not None and hasattr(adapter,'prepare_order'):
                        quantity,_=await adapter.prepare_order(symbol,quantity,price)
                    await self._execution(db,portfolio,user,exchange,symbol,OrderSide.BUY,quantity,price,risk,token,
                        f'Rotation rebalance {day}',intent_key=f'rotation:{day}:{symbol}:BUY',
                        execution_context=decision_context(ticker))
                    explain(symbol,'rotation_buy',f'Bought toward the {day} rotation target of {weight:.1%}.')
                except Exception as exc:
                    db.rollback(); failures+=1
                    errors.append(f'{symbol} rotation buy: {exc}')
                    explain(symbol,'rotation_error','Rotation buy failed: '+str(exc))
                    if live: break
        if not failures and report['status']=='holding':
            report['executed_day']=day
        stats=dict(state.discovery_stats or {})
        stats['rotation']=report
        state.discovery_stats=stats
        db.commit()

    def _get_exchange(self,mode):
        return PaperExchange()


bot_orchestrator=BotOrchestrator()
