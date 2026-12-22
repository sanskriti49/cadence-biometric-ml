import { useAuth } from "../auth.js";
import CadenceWordmark from "./CadenceWordmark.jsx";
import { Link } from "react-router";

const bars = [12, 26, 16, 36, 58, 90, 66, 42, 20, 10, 18, 28, 48, 77, 100, 62, 34, 18, 12, 22, 34, 18, 10, 5];

export default function CadenceFooter({ workspace = false }) {
  const session = useAuth();
  const linkProps = workspace ? { target: "_blank", rel: "noopener", "aria-label": "Cadence home (opens in a new tab)" } : { "aria-label": "Cadence home" };
  return (
    <footer className={workspace ? "site-footer site-footer--compact" : "site-footer"}>
      <div className="site-footer-inner">
        <div className="site-footer-identity">
          <Link className="site-footer-brand" to="/" {...linkProps}><CadenceWordmark /></Link>

          {!workspace && <p>Session protection that checks your typing and mouse rhythm.</p>}

        </div>

        {!workspace && <div className="site-footer-trace" aria-hidden="true">
          {bars.map((height, index) => <i key={index} style={{ "--bar-height": height + "%" }} />)}

        </div>}

        <nav className="site-footer-nav" aria-label="Footer">
          <Link to="/guide" target={workspace ? "_blank" : undefined} rel={workspace ? "noopener" : undefined}
            aria-label={workspace ? "Rhythm guide (opens in a new tab)" : undefined}>Rhythm guide</Link>

          <Link to="/privacy" target={workspace ? "_blank" : undefined} rel={workspace ? "noopener" : undefined}
            aria-label={workspace ? "Privacy (opens in a new tab)" : undefined}>Privacy</Link>

          {!workspace && <Link to={session ? "/app" : "/register"}>{session ? "Open Cadence" : "Create an account"}</Link>}

        </nav>

      </div>

    </footer>

  );
}
