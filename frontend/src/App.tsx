import { BrowserRouter, Routes, Route, Navigate } from 'react-router-dom';
import { lazy, Suspense } from 'react';

const Login = lazy(() => import('./pages/Login'));
const ResetPassword = lazy(() => import('./pages/ResetPassword'));
const Register = lazy(() => import('./pages/Register'));
const OAuthCallback = lazy(() => import('./pages/OAuthCallback'));
const Dashboard = lazy(() => import('./pages/Dashboard'));
const Markets = lazy(() => import('./pages/Markets'));
const StrategyLab = lazy(() => import('./pages/StrategyLab'));
const Settings = lazy(() => import('./pages/Settings'));
const Layout = lazy(() => import('./components/Layout'));

function RouteLoading() {
  return <div className="route-loading" role="status" aria-label="Loading page"><span className="skeleton skeleton-line" /><span className="skeleton skeleton-value" /><span className="skeleton skeleton-chart" /></div>;
}

function PrivateRoute({ children }: { children: JSX.Element }) {
  const token = localStorage.getItem('token');
  return token ? children : <Navigate to="/login" />;
}

function App() {
  return (
    <BrowserRouter future={{ v7_startTransition: true, v7_relativeSplatPath: true }}>
      <Suspense fallback={<RouteLoading />}><Routes>
        <Route path="/forgot-password" element={<ResetPassword />} />
        <Route path="/reset-password" element={<ResetPassword />} />
        <Route path="/login" element={<Login />} />
        <Route path="/register" element={<Register />} />
        <Route path="/oauth/callback" element={<OAuthCallback />} />
        <Route
          path="/"
          element={
            <PrivateRoute>
              <Layout />
            </PrivateRoute>
          }
        >
          <Route index element={<Dashboard />} />
          <Route path="markets" element={<Markets />} />
          <Route path="strategy-lab" element={<StrategyLab />} />
          <Route path="settings" element={<Settings />} />
        </Route>
      </Routes></Suspense>
    </BrowserRouter>
  );
}

export default App;
