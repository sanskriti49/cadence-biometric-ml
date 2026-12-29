import { Component, lazy, Suspense, useLayoutEffect, useRef } from "react";
import { Navigate, Route, Routes, useLocation, useParams } from "react-router";
import { getSessionNotice, useAuth } from "./auth.js";
import PageTransition, { PageLoading } from "./transition/PageTransition.jsx";
import CadenceWordmark from "./components/CadenceWordmark.jsx";
import ErrorScene from "./error/ErrorScene.jsx";
import "./pages/cadence-app.css";

const Landing = lazy(() => import("./landing/LandingPage.jsx"));
const Register = lazy(() => import("./registration/RegistrationPage.jsx"));
const Login = lazy(() => import("./login/LoginPage.jsx"));
const ResetPassword = lazy(() => import("./login/ResetPasswordPage.jsx"));
const GoogleReturn = lazy(() => import("./login/GoogleReturnPage.jsx"));
const Cadence = lazy(() => import("./pages/CadencePage.jsx"));
const NotFound = lazy(() => import("./error/NotFoundPage.jsx"));
const FieldGuide = lazy(() => import("./pages/field-guide/FieldGuidePage.jsx"));

class PageBoundary extends Component {
  state = { failed: false };

  static getDerivedStateFromError() {
    return { failed: true };
  }

  componentDidCatch() {
    document.title = "Cadence | Something broke";
  }

  render() {
    if (!this.state.failed) return this.props.children;
    return (
      <ErrorScene word="OOPS" round={1} title="Something broke." alert
        header={<a className="lost-brand" href="/" aria-label="Cadence home"><CadenceWordmark /></a>}>
        <p className="lost-lead">It’s us, not you. Reload to try again. Anything you hadn’t saved may be gone.</p>
        <div className="lost-actions">
          <button type="button" className="cx-button cx-button--primary" onClick={() => window.location.reload()}>Reload page</button>
          <a className="cx-button" href="/">Go home</a>
        </div>
      </ErrorScene>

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

function AccountRoute({ page: Page, title }) {
  const session = useAuth();
  const { state } = useLocation();
  // After signing in here, the form stays until the next page covers it.
  const arrivedSignedIn = useRef(Boolean(session));
  let redirect = null;
  if (session) {
    const returnTo = ["/app", "/app/settings", "/app/teach", "/app/inbox", "/activity", "/risk-pilot", "/dashboard"].includes(state?.returnTo)
      ? state.returnTo : "/app";
    redirect = <Navigate to={returnTo} replace />;
    if (arrivedSignedIn.current) return redirect;
  }
  return (
    <PageFrame title={title} page={title}>
      {redirect}
      <Page sessionNotice={getSessionNotice()} />

    </PageFrame>

  );
}

// Local development only: open /crash-test to see the crash screen. Production builds leave this out.
function CrashTest() {
  throw new Error("Crash test");
}

function MissingPage() {
  return <PageFrame title="Page not found" page="missing"><NotFound /></PageFrame>;
}

const SECTIONS = { settings: "Settings", teach: "Practice", inbox: "Inbox" };

function WorkspaceRoute({ activity = false }) {
  const session = useAuth();
  const { pathname } = useLocation();
  const { section } = useParams();
  if (section && !SECTIONS[section]) return <MissingPage />;
  if (!session) return <Navigate to="/login" replace state={{ returnTo: pathname }} />;

  return (
    <PageFrame title={activity ? "Activity" : SECTIONS[section] ?? "Desk"} page="workspace">
      <Cadence view={activity ? "activity" : section ?? "session"} />

    </PageFrame>

  );
}

/** Every signed-in screen counts as one page, so moving between them doesn't reload the workspace. */
const pageOf = (pathname) => /^\/(?:app(?:\/(?:settings|teach|inbox))?|activity|risk-pilot|dashboard)\/?$/i.test(pathname)
  ? "/app" : pathname;

function renderPage(pathname) {
  return (
      <PageBoundary key={pageOf(pathname)}>
        <Suspense fallback={<PageLoading />}>

          <Routes>
            <Route path="/" element={<PageFrame title="Continuous sign-in protection" page="landing"><Landing /></PageFrame>} />
            <Route path="/guide" element={<PageFrame title="Rhythm guide" page="guide"><FieldGuide /></PageFrame>} />
            <Route path="/privacy" element={<PageFrame title="Privacy and security" page="privacy"><FieldGuide view="privacy" /></PageFrame>} />
            <Route path="/register" element={<AccountRoute page={Register} title="Create an account" />} />

            <Route path="/login" element={<AccountRoute page={Login} title="Sign in" />} />

            <Route path="/reset-password" element={<AccountRoute page={ResetPassword} title="Reset password" />} />

            <Route path="/login/google" element={<AccountRoute page={GoogleReturn} title="Google sign-in" />} />

            <Route path="/app/:section?" element={<WorkspaceRoute />} />

            <Route path="/activity" element={<WorkspaceRoute activity />} />

            <Route path="/risk-pilot" element={<WorkspaceRoute />} />

            <Route path="/dashboard" element={<WorkspaceRoute />} />

            {import.meta.env.DEV && <Route path="/crash-test" element={<CrashTest />} />}
          <Route path="*" element={<MissingPage />} />

          </Routes>

        </Suspense>

      </PageBoundary>
  );
}

export default function App() {
  return (
    <>
      <a className="skip-to-content" href="#main-content">Skip to content</a>
      <PageTransition groupOf={pageOf}>{renderPage}</PageTransition>
    </>
  );
}
