import { useAuth } from "../auth.js";
import Emblem from "../landing/Emblem.jsx";
import { Link, useLocation } from "react-router";
import ThemeToggle from "./ThemeToggle.jsx";
import "./public-access.css";

export default function PublicHeader() {
  const session = useAuth();
  const { pathname } = useLocation();

  return (
    <header className="public-header site-nav">
      <div className="public-wrap site-nav-inner">
        <Link className="site-nav-brand" to="/" aria-label="Cadence home">
          <Emblem size={34} /><span>Cadence</span>
        </Link>
        <nav className="site-nav-switch public-nav-switch" aria-label="Primary">
          <Link to="/guide" aria-current={pathname === "/guide" ? "page" : undefined}>Rhythm guide</Link>
          <Link to="/privacy" aria-current={pathname === "/privacy" ? "page" : undefined}>Privacy</Link>
        </nav>
        <div className="site-nav-actions">
          <ThemeToggle />
          <Link className="site-nav-action site-nav-action--accent" to={session ? "/app" : "/login"}
            aria-current={!session && pathname === "/login" ? "page" : undefined}>
            {session ? "Open Cadence" : "Sign in"}
          </Link>
        </div>
      </div>
    </header>
  );
}
