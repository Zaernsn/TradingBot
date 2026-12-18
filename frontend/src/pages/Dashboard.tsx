import { useEffect, useMemo, useRef, useState } from 'react';
import { Link } from 'react-router-dom';
import { AlertTriangle, Play, Square } from 'lucide-react';
import KrakenOverview from '../components/KrakenOverview';
import LiveReadiness from '../components/LiveReadiness';
import { botApi, portfolioApi } from '../services/api';
import type { BotState, Portfolio, Position, ResearchStatus, Signal, Trade } from '../types';

const euro = (value: number) => value.toLocaleString('de-AT', { style: 'currency', currency: 'EUR', maximumFractionDigits: 2 });
const signedEuro = (value: number) => `${value >= 0 ? '+' : '−'} ${euro(Math.abs(value))}`;
const parseTime = (value: string) => new Date(/(?:Z|[+-]\d{2}:\d{2})$/.test(value) ? value : `${value}Z`);
const date = (value: string) => parseTime(value).toLocaleString('de-AT', { day: '2-digit', month: 'short', hour: '2-digit', minute: '2-digit' });
const clock = (value: string) => {
  const time = parseTime(value);
  return time.toDateString() === new Date().toDateString()
    ? time.toLocaleTimeString('de-AT', { hour: '2-digit', minute: '2-digit' })
    : time.toLocaleDateString('de-AT', { day: '2-digit', month: 'short' });
};

type LogItem = { time: string; kind: 'trade' | 'signal' | 'hold'; title: string; detail: string };

export default function Dashboard() {
  const [portfolio, setPortfolio] = useState<Portfolio | null>(null);
  const [positions, setPositions] = useState<Position[]>([]);
  const [trades, setTrades] = useState<Trade[]>([]);
  const [signals, setSignals] = useState<Signal[]>([]);
  const [bot, setBot] = useState<BotState | null>(null);
  const [research, setResearch] = useState<ResearchStatus | null>(null);
  const [loading, setLoading] = useState(true);
  const [refreshing, setRefreshing] = useState(false);
  const [error, setError] = useState('');
  const [toggling, setToggling] = useState(false);
  const [tradesOnly, setTradesOnly] = useState(false);
  const fetching = useRef(false);

  const load = async () => {
    if (fetching.current) return;
    fetching.current = true; setRefreshing(true);
    try {
      const [portfolioRes, positionsRes, tradesRes, signalsRes, botRes, researchRes] = await Promise.all([
        portfolioApi.getPortfolio(), portfolioApi.getPositions(), portfolioApi.getTrades(), portfolioApi.getSignals(), botApi.getState(), botApi.getResearchStatus(),
      ]);
      setPortfolio(portfolioRes.data); setPositions(positionsRes.data); setTrades(tradesRes.data); setSignals(signalsRes.data); setBot(botRes.data); setResearch(researchRes.data); setError('');
    } catch (err: any) { setError(err.response?.data?.detail || 'Could not load the current operating state.'); }
    finally { fetching.current = false; setLoading(false); setRefreshing(false); }
  };

  useEffect(() => {
    void load();
    const interval = setInterval(load, 30000);
    const onChange = () => { void load(); };
    window.addEventListener('bot-state-changed', onChange);
    return () => { clearInterval(interval); window.removeEventListener('bot-state-changed', onChange); };
  }, []);

  const toggleBot = async () => {
    setToggling(true);
    try { if (bot?.is_running) await botApi.stop(); else await botApi.start(); await load(); }
    catch (err: any) { setError(err.response?.data?.detail || 'Bot action failed.'); }
    finally { setToggling(false); }
  };

  const pnl = portfolio ? portfolio.equity - portfolio.initial_equity : 0;
  const pnlPct = portfolio && portfolio.initial_equity > 0 ? (pnl / portfolio.initial_equity) * 100 : null;
  const invested = positions.reduce((sum, position) => sum + position.current_price * position.quantity, 0);
  const log = useMemo<LogItem[]>(() => [
    ...trades.slice(0, 10).map(item => ({ time: item.created_at, kind: 'trade' as const, title: `${item.side === 'BUY' ? 'Bought' : 'Sold'} ${item.symbol}`, detail: `${item.quantity.toLocaleString('de-AT', { maximumFractionDigits: 7 })} at ${euro(item.price)}${item.reason ? `, ${item.reason}` : ''}` })),
    ...signals.slice(0, 10).map(item => ({ time: item.created_at, kind: item.action === 'HOLD' ? 'hold' as const : 'signal' as const, title: `${item.symbol}: ${item.action === 'BUY' ? 'buy signal' : item.action === 'SELL' ? 'sell signal' : 'hold'}`, detail: item.explanation || `${item.model} model` })),
  ].sort((a, b) => parseTime(b.time).getTime() - parseTime(a.time).getTime()), [trades, signals]);
  const shownLog = (tradesOnly ? log.filter(item => item.kind === 'trade') : log).slice(0, 10);

  const protectionCritical = bot?.protection_status && (bot.protection_status.status !== 'HEALTHY' || Object.keys(bot.protection_status.failures || {}).length > 0);
  const modeLabel = portfolio?.mode === 'LIVE' ? 'Live' : portfolio?.mode === 'LIVE_DISABLED' ? 'Live unavailable' : portfolio ? 'Paper' : '…';
  return <div aria-busy={loading} className="overview">
    {refreshing && !loading && <div className="refresh-progress" role="progressbar" aria-label="Refreshing overview" />}

    <div className="operating-line">
      <span className={`mode-chip${portfolio?.mode === 'LIVE' ? ' is-live' : ''}`}>{modeLabel}</span>
      <span className="run-state"><span className={`state-dot ${bot?.is_running ? 'is-running' : ''}`} />{loading ? 'Loading' : bot?.is_running ? 'Bot running' : 'Bot stopped'}</span>
      <button className="btn-ghost" onClick={toggleBot} disabled={loading || toggling}>{bot?.is_running ? <Square size={15} /> : <Play size={15} />}{toggling ? 'Working…' : bot?.is_running ? 'Stop bot' : 'Start bot'}</button>
      <span className={`sync-state ${refreshing ? 'is-syncing' : ''}`}><span className="sync-dot" />{loading ? 'Loading' : refreshing ? 'Refreshing' : 'Updated every 30 s'}</span>
    </div>

    {error && <div className="safety-banner is-critical" role="alert"><AlertTriangle size={19} /><div><strong>Current data needs attention</strong><span>{error}</span></div></div>}
    {(bot?.entry_halt?.halted || portfolio?.risk_halted || protectionCritical) && <div className="safety-banner is-critical" role="alert"><AlertTriangle size={19} /><div><strong>New buys are paused</strong><span>{bot?.entry_halt?.reasons?.join('; ') || (portfolio?.risk_halted ? 'Portfolio drawdown protection is active.' : 'Position protection checks are delayed or failing.')} Protective exits remain available while the bot is running. <Link to="/settings#recovery">Review recovery</Link>.</span></div></div>}

    <LiveReadiness portfolio={portfolio} bot={bot} research={research} busy={toggling} onStartBot={bot?.is_running ? undefined : toggleBot} />

    <div className="overview-lower">
      <div>
        <section aria-labelledby="portfolio-title">
          <h2 id="portfolio-title">Bot portfolio</h2>
          <div className="equity-figure">{portfolio ? euro(portfolio.equity) : '—'}</div>
          {portfolio && <p className={`equity-delta ${pnl >= 0 ? 'text-success' : 'text-danger'}`}>{signedEuro(pnl)} since {portfolio.mode === 'LIVE' ? 'net funding' : 'start'}{pnlPct != null ? ` (${pnlPct >= 0 ? '+' : '−'}${Math.abs(pnlPct).toLocaleString('de-AT', { maximumFractionDigits: 2 })} %)` : ''}</p>}
          <p className="equity-facts">
            <span>Cash <b>{portfolio ? euro(portfolio.cash) : '—'}</b>{portfolio && portfolio.equity > 0 ? ` (${((portfolio.cash / portfolio.equity) * 100).toFixed(0)} %)` : ''}</span>
            <span>Invested <b>{euro(invested)}</b> in {positions.length} {positions.length === 1 ? 'position' : 'positions'}</span>
          </p>
        </section>
        <section className="positions" aria-labelledby="positions-title">
          <h2 id="positions-title">Open positions</h2>
          {positions.length === 0 ? <p className="empty">No open positions. The bot enters only when every signal above shows green.</p> :
            <div className="table-wrap"><table className="positions-table">
              <thead><tr><th>Market</th><th>Value</th><th>Entry</th><th>Unrealized</th></tr></thead>
              <tbody>{positions.map(position => <tr key={position.id}>
                <td><b>{position.symbol}</b><small>Opened {date(position.opened_at)}</small></td>
                <td>{euro(position.quantity * position.current_price)}</td>
                <td>{euro(position.avg_entry_price)}</td>
                <td className={position.unrealized_pnl >= 0 ? 'text-success' : 'text-danger'}>{signedEuro(position.unrealized_pnl)}</td>
              </tr>)}</tbody>
            </table></div>}
        </section>
      </div>
      <aside aria-labelledby="log-title">
        <div className="log-heading"><h2 id="log-title">Log</h2><Link to="/markets" className="text-link">View markets</Link></div>
        <div className="log-filter" role="group" aria-label="Log filter">
          <button type="button" aria-pressed={!tradesOnly} onClick={() => setTradesOnly(false)}>Trades and signals</button>
          <button type="button" aria-pressed={tradesOnly} onClick={() => setTradesOnly(true)}>Trades only</button>
        </div>
        {shownLog.length === 0 ? <p className="empty">{tradesOnly ? 'No trades yet.' : 'No decisions or trades yet.'}</p> :
          <ol className="log">{shownLog.map((item, index) => <li key={`${item.time}-${index}`} className={`is-${item.kind}`}>
            <time dateTime={parseTime(item.time).toISOString()} title={date(item.time)}>{clock(item.time)}</time>
            <div><b>{item.title}</b><p>{item.detail}</p></div>
          </li>)}</ol>}
      </aside>
    </div>

    <KrakenOverview />
  </div>;
}
