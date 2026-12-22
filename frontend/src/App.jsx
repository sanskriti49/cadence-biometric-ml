import { Component, lazy, Suspense, useLayoutEffect, useRef } from "react";
import { Navigate, Route, Routes, useLocation, useParams } from "react-router";
import { getSessionNotice, useAuth } from "./auth.js";
import "./pages/cadence-app.css";

const Landing = lazy(() => import("./landing/LandingPage.jsx"));
const Register = lazy(() => import("./registration/RegistrationPage.jsx"));
const Login = lazy(() => import("./login/LoginPage.jsx"));
const Cadence = lazy(() => import("./pages/CadencePage.jsx"));
const FieldGuide = lazy(() => import("./pages/field-guide/FieldGuidePage.jsx"));

class PageBoundary extends Component {
  state = { failed: false };

  static getDerivedStateFromError() {
    return { failed: true };
  }

  render() {
    if (!this.state.failed) return this.props.children;
    return (
      <main id="main-content" className="route-message" role="alert">
        <h1>The page stopped</h1>

        <p>Reload to retry. Unsaved work may be lost.</p>

        <button type="button" className="cx-button cx-button--primary" onClick={() => window.location.reload()}>
          Reload page
        </button>

      </main>

    );
  }
}

function PageFrame({ children, title, page }) {
  const scope = useRef(null);
  const previousLocation = useRef(null);
  const { pathname, hash } = useLocation();

  useLayoutEffect(() => {
    document.title = "Cadence | " + title;
  }, [title]);

  useLayoutEffect(() => {
    const previous = previousLocation.current;
    previousLocation.current = { pathname, hash };
    const main = scope.current?.querySelector("main");
    const anchor = hash ? document.getElementById(hash.slice(1)) : null;
    if (anchor) {
      anchor.scrollIntoView();
      if (!anchor.hasAttribute("tabindex")) anchor.tabIndex = -1;
      anchor.focus({ preventScroll: true });
    } else if (previous?.pathname !== pathname || previous?.hash) {
      window.scrollTo(0, 0);
      main?.focus({ preventScroll: true });
    }
  }, [pathname, hash]);

  return <div className="route-scope" data-page={page} ref={scope}>{children}</div>;

}

function AccountRoute({ registering = false }) {
  const session = useAuth();
  const { state } = useLocation();
  if (session) {
    const returnTo = ["/app", "/app/settings", "/app/teach", "/activity", "/risk-pilot", "/dashboard"].includes(state?.returnTo)
      ? state.returnTo : "/app";
    return <Navigate to={returnTo} replace />;
  }
  const Page = registering ? Register : Login;
  const title = registering ? "Create an account" : "Sign in";
  return (
    <PageFrame title={title} page={title}>
      <Page sessionNotice={getSessionNotice()} />

    </PageFrame>

  );
}

function WorkspaceRoute({ activity = false }) {
  const session = useAuth();
  const { pathname } = useLocation();
  const { section } = useParams();
  if (section && section !== "settings" && section !== "teach") return <Navigate to="/app" replace />;
  if (!session) return <Navigate to="/login" replace state={{ returnTo: pathname }} />;

  return (
    <PageFrame title={activity ? "Activity" : section === "settings" ? "Settings" : section === "teach" ? "Practice" : "Session desk"} page="workspace">
      <Cadence view={activity ? "activity" : section ?? "session"} />

    </PageFrame>

  );
}

export default function App() {
  const { pathname } = useLocation();
  const boundary = /^\/(?:app(?:\/(?:settings|teach))?|activity|risk-pilot|dashboard)\/?$/i.test(pathname)
    ? "/app" : pathname;
  return (
    <>
      <a className="skip-to-content" href="#main-content">Skip to content</a>

      <PageBoundary key={boundary}>
        <Suspense fallback={<main id="main-content" className="route-message" role="status">Loading</main>}>

          <Routes>
            <Route path="/" element={<PageFrame title="Continuous sign-in protection" page="landing"><Landing /></PageFrame>} />
            <Route path="/guide" element={<PageFrame title="Rhythm guide" page="guide"><FieldGuide /></PageFrame>} />
            <Route path="/privacy" element={<PageFrame title="Privacy and security" page="privacy"><FieldGuide view="privacy" /></PageFrame>} />
            <Route path="/register" element={<AccountRoute registering />} />

            <Route path="/login" element={<AccountRoute />} />

            <Route path="/app/:section?" element={<WorkspaceRoute />} />

            <Route path="/activity" element={<WorkspaceRoute activity />} />

            <Route path="/risk-pilot" element={<WorkspaceRoute />} />

            <Route path="/dashboard" element={<WorkspaceRoute />} />

            <Route path="*" element={<Navigate to="/" replace />} />

          </Routes>

        </Suspense>

      </PageBoundary>

    </>

  );
}
