import { useEffect, useState } from 'react';
import { Link, useNavigate, useSearchParams } from 'react-router-dom';
import { Mail, Lock, ArrowRight, AlertTriangle, Eye, EyeOff, ShieldCheck } from 'lucide-react';
import { authApi, oauthStartUrl } from '../services/api';

function AppleMark() {
  return (
    <svg width="16" height="18" viewBox="0 0 814 1000" aria-hidden="true" fill="currentColor">
      <path d="M788.1 340.9c-5.8 4.5-108.2 62.2-108.2 190.5 0 148.4 130.3 200.9 134.2 202.2-.6 3.2-20.7 71.9-68.7 141.9-42.8 61.6-87.5 123.1-155.5 123.1s-85.5-39.5-164-39.5c-76.5 0-103.7 40.8-165.9 40.8s-105.6-57-155.5-127C46.7 790.7 0 663 0 541.8c0-194.4 126.4-297.5 250.8-297.5 66.1 0 121.2 43.4 162.7 43.4 39.5 0 101.1-46 176.3-46 28.5 0 130.9 2.6 198.3 99.2zm-234-181.5c31.1-36.9 53.1-88.1 53.1-139.3 0-7.1-.6-14.3-1.9-20.1-50.6 1.9-110.8 33.7-147.1 75.8-28.5 32.4-55.1 83.6-55.1 135.5 0 7.8 1.3 15.6 1.9 18.1 3.2.6 8.4 1.3 13.6 1.3 45.4 0 102.5-30.4 135.5-71.3z" />
    </svg>
  );
}

function GoogleMark() {
  return (
    <svg width="18" height="18" viewBox="0 0 48 48" aria-hidden="true">
      <path fill="#EA4335" d="M24 9.5c3.54 0 6.71 1.22 9.21 3.6l6.85-6.85C35.9 2.38 30.47 0 24 0 14.62 0 6.51 5.38 2.56 13.22l7.98 6.19C12.43 13.72 17.74 9.5 24 9.5z" />
      <path fill="#4285F4" d="M46.98 24.55c0-1.57-.15-3.09-.38-4.55H24v9.02h12.94c-.58 2.96-2.26 5.48-4.78 7.18l7.73 6c4.51-4.18 7.09-10.36 7.09-17.65z" />
      <path fill="#FBBC05" d="M10.53 28.59c-.48-1.45-.76-2.99-.76-4.59s.27-3.14.76-4.59l-7.98-6.19C.92 16.46 0 20.12 0 24c0 3.88.92 7.54 2.56 10.78l7.97-6.19z" />
      <path fill="#34A853" d="M24 48c6.48 0 11.93-2.13 15.89-5.81l-7.73-6c-2.15 1.45-4.92 2.3-8.16 2.3-6.26 0-11.57-4.22-13.47-9.91l-7.98 6.19C6.51 42.62 14.62 48 24 48z" />
    </svg>
  );
}

export default function Login() {
  const [email, setEmail] = useState('');
  const [password, setPassword] = useState('');
  const [error, setError] = useState('');
  const [loading, setLoading] = useState(false);
  const [showPassword, setShowPassword] = useState(false);
  const navigate = useNavigate();
  const [searchParams] = useSearchParams();
  const [providers, setProviders] = useState<string[]>([]);

  useEffect(() => {
    const oauthError = searchParams.get('oauth_error');
    if (oauthError) setError(oauthError);
    authApi.oauthProviders()
      .then((res) => setProviders(res.data.providers))
      .catch(() => setProviders([]));
  }, [searchParams]);

  const submit = async (e: React.FormEvent) => {
    e.preventDefault();
    if (loading) return;
    setError('');
    setLoading(true);
    try {
      const res = await authApi.login(email, password);
      localStorage.setItem('token', res.data.access_token);
      navigate('/');
    } catch (err: any) {
      const detail = err.response?.data?.detail;
      setError(typeof detail === 'string' ? detail : Array.isArray(detail) ? detail.map((item: any) => item.msg).join('; ') : !err.response ? 'Cannot reach the backend. Please try again in a moment.' : 'Login failed');
    } finally {
      setLoading(false);
    }
  };

  return (
    <div className="auth-page login-page">
      <div className="auth-hero login-hero">
        <div style={{ maxWidth: '420px' }}>
          <div className="flex items-center gap-2 mb-3">
            <img src="/favicon.svg" alt="" width="40" height="40" />
            <span style={{ fontFamily: 'var(--font-display)', fontSize: '1.8rem', fontWeight: 700 }}>Interlock<span className="login-brand-caption">Trading bot</span></span>
          </div>
          <h1 style={{ fontSize: '3rem', lineHeight: 1.05, marginBottom: '1rem' }}>
            The market moves.<br />
            <span style={{ color: 'var(--text)' }}>Keep your perspective.</span>
          </h1>
          <p style={{ color: 'var(--muted)', fontSize: '1.1rem', lineHeight: 1.6 }}>
            Your crypto portfolio, signals and risk controls in one workspace. Follow core markets and a dedicated pool of 30 memecoin candidates.
          </p>
          <div className="login-market-panel">
            <div className="login-panel-heading"><span>MARKET FOCUS</span><span>01 / 02</span></div>
            <div className="login-market-row"><span>Core crypto</span><strong>BTC · ETH · SOL</strong></div>
            <div className="login-market-row"><span>Memecoin radar</span><strong>30 candidates</strong></div>
            <div className="login-tags"><span>DOGE</span><span>SHIB</span><span>PEPE</span><span>BONK</span><span>WIF</span></div>
            <p>Exchange availability and liquidity checks determine eligible markets.</p>
          </div>
          <div className="login-assurance"><ShieldCheck size={18} /> Paper trading first. Live trading by explicit opt-in.</div>
        </div>
      </div>

      <div className="auth-form-wrap">
        <div className="auth-card" style={{ width: '100%' }}>
          <div className="card" style={{ padding: '2rem' }}>
            <div className="login-eyebrow">Sign in to Interlock</div>
            <h2 style={{ marginBottom: '0.25rem' }}>Welcome back</h2>
            <p className="text-muted" style={{ marginBottom: '1.5rem' }}>Sign in to see your portfolio and market radar.</p>

            {error && (
              <div role="alert" className="flex items-center gap-2 text-danger" style={{ marginBottom: '1rem', padding: '0.75rem', background: 'var(--danger-dim)', borderRadius: 'var(--radius-sm)' }}>
                <AlertTriangle size={18} />
                {error}
              </div>
            )}

            {providers.length > 0 && (
              <>
                <div style={{ display: 'flex', flexDirection: 'column', gap: '0.6rem' }}>
                  {providers.includes('apple') && (
                    <a className="oauth-apple" href={oauthStartUrl('apple')} style={{ display: 'flex', alignItems: 'center', justifyContent: 'center', gap: '0.6rem', width: '100%', minHeight: '44px', borderRadius: 'var(--radius-sm)', background: '#000', color: '#fff', fontWeight: 600, textDecoration: 'none' }}>
                      <AppleMark />
                      Sign in with Apple
                    </a>
                  )}
                  {providers.includes('google') && (
                    <a className="btn-ghost oauth-google" href={oauthStartUrl('google')} style={{ display: 'flex', alignItems: 'center', justifyContent: 'center', gap: '0.6rem', width: '100%', textDecoration: 'none' }}>
                      <GoogleMark />
                      Sign in with Google
                    </a>
                  )}
                </div>
                <div className="text-muted oauth-divider" style={{ textAlign: 'center', fontSize: '0.85rem', margin: '1rem 0' }}>or use your email</div>
              </>
            )}

            <form onSubmit={submit} style={{ display: 'flex', flexDirection: 'column', gap: '1rem' }}>
              <label>
                Email
                <div style={{ position: 'relative' }}>
                  <Mail size={16} style={{ position: 'absolute', left: '0.85rem', top: '50%', transform: 'translateY(-50%)', color: 'var(--muted)' }} />
                  <input
                    type="email"
                    name="email"
                    autoComplete="username"
                    value={email}
                    onChange={(e) => setEmail(e.target.value)}
                    placeholder="you@example.com"
                    required
                    style={{ paddingLeft: '2.4rem' }}
                  />
                </div>
              </label>
              <label>
                Password
                <div style={{ position: 'relative' }}>
                  <Lock size={16} style={{ position: 'absolute', left: '0.85rem', top: '50%', transform: 'translateY(-50%)', color: 'var(--muted)' }} />
                  <input
                    type={showPassword ? "text" : "password"}
                    name="password"
                    autoComplete="current-password"
                    value={password}
                    onChange={(e) => setPassword(e.target.value)}
                    placeholder="••••••••"
                    required
                    style={{ paddingLeft: '2.4rem', paddingRight: '3rem' }}
                  />
                  <button className="login-password-toggle" type="button" onClick={() => setShowPassword(!showPassword)} aria-label={showPassword ? 'Hide password' : 'Show password'} aria-pressed={showPassword}>{showPassword ? <EyeOff size={18} /> : <Eye size={18} />}</button>
                </div>
              </label>
              <button className="btn-primary" type="submit" disabled={loading} aria-busy={loading} style={{ marginTop: '0.5rem' }}>
                {loading ? 'Signing in…' : 'Sign in to workspace'}
                <ArrowRight size={18} />
              </button>
            </form>

            <p className="text-muted" style={{ marginTop: '1.25rem', textAlign: 'center', fontSize: '0.9rem' }}>
              <Link to="/forgot-password">Forgot password?</Link><br />
              No account? <Link to="/register" style={{ color: 'var(--text)', fontWeight: 700 }}>Create one</Link>
            </p>
          </div>
        </div>
      </div>
    </div>
  );
}
