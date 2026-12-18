import { useEffect } from 'react';
import { useNavigate } from 'react-router-dom';

/**
 * Landing page after Google sign-in. The backend puts the session token in the
 * URL fragment (never sent to a server); store it, wipe it from the address bar
 * and history, then open the workspace.
 */
export default function OAuthCallback() {
  const navigate = useNavigate();

  useEffect(() => {
    const token = new URLSearchParams(window.location.hash.slice(1)).get('token');
    window.history.replaceState(null, '', window.location.pathname);
    if (token) {
      localStorage.setItem('token', token);
      navigate('/', { replace: true });
    } else {
      navigate('/login?oauth_error=' + encodeURIComponent('Google sign-in did not complete. Please try again.'), { replace: true });
    }
  }, [navigate]);

  return <div className="route-loading" role="status" aria-label="Signing you in"><span className="skeleton skeleton-line" /></div>;
}
