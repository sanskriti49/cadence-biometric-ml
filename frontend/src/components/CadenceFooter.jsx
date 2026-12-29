import { useAuth } from "../auth.js";
import CadenceWordmark from "./CadenceWordmark.jsx";
import { Link } from "react-router";

export default function CadenceFooter({ workspace = false, compact = workspace }) {
  const session = useAuth();
  const linkProps = workspace ? { target: "_blank", rel: "noopener", "aria-label": "Cadence home (opens in a new tab)" } : { "aria-label": "Cadence home" };
  return (
    <footer className={compact ? "site-footer site-footer--compact" : "site-footer"}>
      <div className="site-footer-inner">
        <div className="site-footer-identity">
          <Link className="site-footer-brand" to="/" {...linkProps}><CadenceWordmark /></Link>

          {!compact && <p>Session protection that checks your typing and mouse rhythm.</p>}

        </div>

        <nav className="site-footer-nav" aria-label="Footer">
          <Link to="/guide" target={workspace ? "_blank" : undefined} rel={workspace ? "noopener" : undefined}
            aria-label={workspace ? "Rhythm guide (opens in a new tab)" : undefined}>Rhythm guide</Link>

          <Link to="/privacy" target={workspace ? "_blank" : undefined} rel={workspace ? "noopener" : undefined}
            aria-label={workspace ? "Privacy (opens in a new tab)" : undefined}>Privacy</Link>

          {!compact && <Link to={session ? "/app" : "/register"}>{session ? "Open Cadence" : "Create an account"}</Link>}

        </nav>

      </div>

    </footer>

  );
}
