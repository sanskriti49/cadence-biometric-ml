import { useAuth } from "../auth.js";
import CadenceWordmark from "./CadenceWordmark.jsx";
import { Link, useLocation } from "react-router";
import NavSwitch from "./NavSwitch.jsx";
import ThemeToggle from "./ThemeToggle.jsx";
import "./public-access.css";

const homeSections = [
  ["how-it-works", "How it works"], ["why-cadence", "Results"], ["security", "Limits"], ["faq", "FAQ"],
];

export default function PublicHeader() {
  const session = useAuth();
  const { pathname, hash } = useLocation();
  const home = pathname === "/";

  return (
    <header className={`public-header site-nav${home ? " site-nav--home" : ""}`}>
      <div className="public-wrap site-nav-inner">
        <Link className="site-nav-brand" to="/" aria-label="Cadence home">
          <CadenceWordmark />
        </Link>

        <NavSwitch className={`public-nav-switch${home ? " home-page-links" : ""}`} aria-label="Primary">
          {home && homeSections.map(([id, label]) => (
            <Link key={id} to={`/#${id}`} aria-current={hash === `#${id}` ? "location" : undefined}>{label}</Link>

          ))}
          <Link to="/guide" aria-current={pathname === "/guide" ? "page" : undefined}>Rhythm guide</Link>

          <Link to="/privacy" aria-current={pathname === "/privacy" ? "page" : undefined}>Privacy</Link>

        </NavSwitch>

        <div className="site-nav-actions">
          <ThemeToggle />
          <Link className="site-nav-action site-nav-action--accent" to={session ? "/app" : pathname === "/login" ? "/register" : "/login"}>
            {session ? "Open Cadence" : pathname === "/login" ? "Create account" : "Sign in"}
          </Link>

        </div>

      </div>

    </header>

  );
}
