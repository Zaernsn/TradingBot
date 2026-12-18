import { useEffect, useState } from 'react';
import { Outlet, Link, useNavigate, useLocation } from 'react-router-dom';
import { LayoutDashboard, Settings, LogOut, Radar, FlaskConical, AlertTriangle } from 'lucide-react';
import EmergencyStopDialog from './EmergencyStopDialog';
import { botApi } from '../services/api';

const links = [
  { to: '/', label: 'Overview', icon: LayoutDashboard },
  { to: '/markets', label: 'Markets', icon: Radar },
  { to: '/strategy-lab', label: 'Strategy Lab', icon: FlaskConical },
  { to: '/settings', label: 'Settings', icon: Settings },
];

export default function Layout() {
  const navigate = useNavigate();
  const location = useLocation();
  const [confirmStop, setConfirmStop] = useState(false);
  const [stopping, setStopping] = useState(false);
  const [stopResult, setStopResult] = useState<{ ok: boolean; text: string } | null>(null);

  // Load every page's code once the app is idle, so switching pages never waits on a download.
  useEffect(() => {
    const preload = () => { void import('../pages/Dashboard'); void import('../pages/Markets'); void import('../pages/StrategyLab'); void import('../pages/Settings'); };
    const timer = window.setTimeout(preload, 1500);
    return () => window.clearTimeout(timer);
  }, []);

  const logout = () => {
    localStorage.removeItem('token');
    navigate('/login');
  };

  const emergencyStop = async () => {
    setStopping(true);
    try {
      await botApi.emergencyStop();
      setStopResult({ ok: true, text: 'New orders are blocked and pending orders are being reconciled. Holdings were not sold.' });
      window.dispatchEvent(new Event('bot-state-changed'));
    } catch (err: any) {
      setStopResult({ ok: false, text: err.response?.data?.detail || 'Emergency stop failed. Try again, or stop the bot in Settings.' });
    } finally {
      setStopping(false);
      setConfirmStop(false);
    }
  };

  return (
    <div className="app">
      <nav className="nav">
        <div className="nav-inner">
          <Link to="/" className="nav-brand"><img src="/favicon.svg" alt="" width="28" height="28" />Interlock</Link>
          <div className="nav-links">
            {links.map(({ to, label, icon: Icon }) => (
              <Link key={to} to={to} className={`nav-link ${location.pathname === to ? 'active' : ''}`} aria-current={location.pathname === to ? 'page' : undefined}>
                <Icon size={16} aria-hidden="true" />
                <span>{label}</span>
              </Link>
            ))}
          </div>
          <div className="nav-actions">
            <button className="btn-ghost nav-logout" onClick={logout} aria-label="Log out" title="Log out">
              <LogOut size={16} />
              <span>Log out</span>
            </button>
            <button className="btn-halt" onClick={() => { setStopResult(null); setConfirmStop(true); }} disabled={stopping}>
              <AlertTriangle size={16} aria-hidden="true" />
              Emergency stop
            </button>
          </div>
        </div>
      </nav>
      {stopResult && <div className="container halt-result"><div className={`safety-banner ${stopResult.ok ? 'is-success' : 'is-critical'}`} role="alert"><AlertTriangle size={19} /><div><strong>{stopResult.ok ? 'Emergency stop sent' : 'Emergency stop failed'}</strong><span>{stopResult.text}</span></div></div></div>}
      <main className="container">
        <Outlet />
      </main>
      <EmergencyStopDialog open={confirmStop} busy={stopping} onCancel={() => setConfirmStop(false)} onConfirm={emergencyStop} />
    </div>
  );
}
