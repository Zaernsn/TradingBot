import { Link } from 'react-router-dom';
import type { BotState, Portfolio, ResearchStatus } from '../types';

type StepState = 'complete' | 'waiting' | 'blocked';
type Step = { label: string; detail: string; state: StepState };

export function readinessSteps(portfolio: Portfolio | null, bot: BotState | null, research: ResearchStatus | null): Step[] {
  const live = portfolio?.mode === 'LIVE';
  const accountReady = portfolio != null && !portfolio.risk_halted;
  const botReady = bot?.is_running === true;
  const marketReady = bot?.market_data_status?.connected !== false;
  const strategyReady = !live || research?.live_candidate != null || research == null;
  const halted = bot?.entry_halt?.halted === true || portfolio?.risk_halted === true;
  const upstream = [accountReady, botReady, marketReady, strategyReady];
  const stateFor = (ready: boolean, before: number) => ready ? 'complete' : upstream.slice(0, before).every(Boolean) ? 'blocked' : 'waiting';
  return [
    { label: 'Account', detail: portfolio ? `${portfolio.mode === 'LIVE' ? 'Live' : portfolio.mode === 'LIVE_DISABLED' ? 'Live-disabled' : 'Paper'} book active` : 'Loading account', state: portfolio ? 'complete' : 'waiting' },
    { label: 'Safety', detail: accountReady ? 'Portfolio checks clear' : 'Risk protection needs attention', state: stateFor(accountReady, 0) },
    { label: 'Bot', detail: botReady ? 'Entry loop is running' : 'Bot is stopped', state: stateFor(botReady, 1) },
    { label: 'Market data', detail: marketReady ? 'Fresh data connection available' : 'Market feed unavailable', state: stateFor(marketReady, 2) },
    { label: 'Strategy', detail: strategyReady ? 'A strategy can evaluate entries' : 'No live-approved automatic candidate', state: stateFor(strategyReady, 3) },
    { label: 'New entry', detail: halted ? 'New buys are paused' : upstream.every(Boolean) ? 'Ready to evaluate signals' : 'Waiting for earlier signals', state: halted ? 'blocked' : upstream.every(Boolean) ? 'complete' : 'waiting' },
  ];
}

type Props = { portfolio: Portfolio | null; bot: BotState | null; research: ResearchStatus | null; busy?: boolean; onStartBot?: () => void };

function NextStep({ label, busy, onStartBot }: { label: string; busy?: boolean; onStartBot?: () => void }) {
  if (label === 'Bot') return onStartBot ? <button className="btn-ghost signal-action" onClick={onStartBot} disabled={busy}>{busy ? 'Starting…' : 'Start bot'}</button> : null;
  if (label === 'Strategy') return <Link to="/strategy-lab">Open Strategy Lab to inspect the evidence</Link>;
  if (label === 'Market data') return <Link to="/settings">Check the exchange connection in Settings</Link>;
  return <Link to="/settings#recovery">Review safety and recovery in Settings</Link>;
}

export default function LiveReadiness({ portfolio, bot, research, busy, onStartBot }: Props) {
  const steps = readinessSteps(portfolio, bot, research);
  const blockedIndex = steps.findIndex(step => step.state === 'blocked');
  const blocked = blockedIndex >= 0 ? steps[blockedIndex] : null;
  const loading = portfolio == null;
  const title = loading ? 'Checking the signals…' : blocked ? `New buys stop at ${blocked.label}` : 'Route clear: the bot may open new buys';
  return <section className="signal-box" aria-labelledby="readiness-title">
    <h1 id="readiness-title">{title}</h1>
    <p className="signal-intro">Every signal must show green before the bot may open a position. Protective exits keep working either way.</p>
    <ol className="signal-track" aria-label="Entry readiness">
      {steps.map((step, index) => {
        const lit = blockedIndex < 0 ? step.state === 'complete' : index < blockedIndex;
        return <li key={step.label} className={`signal is-${step.state}${lit ? ' is-lit' : ''}`}>
          <span className="signal-head" aria-hidden="true"><span className="lamp lamp-stop" /><span className="lamp lamp-go" /></span>
          <div>
            <h3>{step.label}<span className="sr-only">: {step.state === 'complete' ? 'clear' : step.state === 'blocked' ? 'blocked' : 'waiting'}</span></h3>
            <p>{step.state === 'waiting' && index > 0 && !loading ? 'Waiting for earlier signals' : step.detail}</p>
          </div>
        </li>;
      })}
    </ol>
    {!loading && <div className={`signal-next${blocked ? '' : ' is-clear'}`} role="status">
      {blocked ? <><strong>{blocked.detail}.</strong><NextStep label={blocked.label} busy={busy} onStartBot={onStartBot} /></>
        : <><strong>All six signals are green.</strong><span>The bot checks each new signal against its strategy.</span></>}
    </div>}
  </section>;
}
