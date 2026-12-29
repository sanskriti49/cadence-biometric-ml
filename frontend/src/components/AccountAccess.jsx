import { useEffect, useRef, useState } from "react";
import AccessStage from "./AccessStage.jsx";
import GoogleButton from "./GoogleButton.jsx";
import { loginAccount, registerAccount } from "../api.js";
import { logIn } from "../auth.js";
import { Link } from "react-router";
import PublicHeader from "./PublicHeader.jsx";
import CadenceFooter from "./CadenceFooter.jsx";
import "../pages/cadence/shell.css";

export function validate({ username, password, confirm }, registering, confirming = false) {
  const errors = {};
  if (!username) errors.username = "Enter your username.";
  else if (username.length > 64 || (registering && username.length < 3)) {
    errors.username = registering ? "Use 3 to 64 characters." : "Use 64 characters or fewer.";
  } else if (registering && !/^[A-Za-z0-9._-]+$/.test(username)) {
    errors.username = "Use letters, numbers, periods, underscores, or hyphens.";
  }
  const passwordLength = [...password].length;
  if (!passwordLength) errors.password = "Enter your password.";
  else if (passwordLength > 128 || (registering && passwordLength < 8)) {
    errors.password = registering ? "Use 8 to 128 characters." : "Use 128 characters or fewer.";
  }
  if (confirming && (!confirm || confirm !== password)) {
    errors.confirm = confirm ? "The passwords don’t match." : "Re-enter your password.";
  }
  return errors;
}

export function accountError({ status, code }, registering) {
  if (code === "dpop_unavailable") {
    return "This browser can’t keep Cadence’s session key. Allow site storage and try again.";
  }
  if (code === "google_cancelled") return "Google sign-in was cancelled.";
  if (code === "google_unavailable") return "Google could not be reached. Try again in a moment.";
  if (code?.startsWith("google_") || code === "fresh_proof_required") return "Google sign-in didn’t finish. Please try again.";
  if (status === 401 && !registering) return "Username or password is incorrect.";
  if (status === 409 && registering) return "That username is taken. Choose another and try again.";
  if (status === 422) return "Check your details and try again.";
  if (code === "too_many_attempts") return "Too many sign-in attempts. Wait a few minutes and try again.";
  if (code === "auth_busy" || status === 429) return "The account service is busy. Wait a moment and try again.";
  if (code === "timeout") return "The request took too long. Try again.";
  if (status === 0 || status >= 500) return "The account service is unavailable. Try again shortly.";
  return registering ? "The account could not be created. Try again." : "Sign-in failed. Try again.";
}

export function AccountField({ id, name, label, value, onChange, error, help, autoComplete, disabled, masked = false }) {
  const [visible, setVisible] = useState(false);
  const describedBy = [error && id + "-error", help && id + "-help"].filter(Boolean).join(" ");

  return (
    <div className="access-field">
      <label htmlFor={id}>{label}</label>

      <div className={masked ? "access-password" : undefined}>
        <input
          id={id}
          name={name}
          type={masked && !visible ? "password" : "text"}
          autoComplete={autoComplete}
          autoCapitalize="none"
          spellCheck={false}
          value={value}
          onChange={(event) => onChange(name, event.target.value)}
          aria-invalid={error ? true : undefined}
          aria-describedby={describedBy || undefined}
          disabled={disabled}
          required
        />
        {masked && (
          <button
            type="button"
            className="access-toggle"
            aria-label={`${visible ? "Hide" : "Show"} ${label.toLowerCase()}`}
            aria-controls={id}
            disabled={disabled}
            onClick={() => setVisible((current) => !current)}
          >
            {visible ? "Hide" : "Show"}
          </button>

        )}
      </div>

      {error && <p className="access-field-error" id={id + "-error"}>{error}</p>}

      {help && <p className="access-field-help" id={id + "-help"}>{help}</p>}

    </div>

  );
}

/** The story sits on the page and the form on its own sheet, the same two parts as every step inside the app. */
export function AccountShell({ title, lead, headingRef, stage, points, children }) {
  return (
    <div className="public-page app-shell" data-field="you">
      <PublicHeader />
      <main id="main-content" className="access" tabIndex={-1} data-alone={children ? undefined : ""}>
        <header className="hero access-story" data-route-reveal>
          <h1 id="access-title" ref={headingRef} tabIndex={-1}>{title}</h1>
          {lead && <p>{lead}</p>}
          {stage}
        </header>
        {children && <section className="sheet access-sheet" data-route-reveal aria-labelledby="access-title">{children}</section>}
        {points && (
          <ol className="access-points" data-route-reveal>
            {points.map(([name, text]) => <li key={name}><strong>{name}</strong><span>{text}</span></li>)}
          </ol>
        )}
      </main>
      <CadenceFooter compact />
    </div>
  );
}

const NEXT_STEPS = [
  ["Create a passkey", "Your fingerprint, face or PIN. It opens Cadence again if it ever locks."],
  ["Type for two minutes", "Cadence learns your timing, never your words."],
];
const HELP = [
  ["On a new keyboard?", "Your rhythm may look different. If Cadence locks, your passkey opens it."],
  ["Lost your passkey?", "Sign in first, then use one of your recovery codes."],
];

/** A new account goes straight into the app, so one hiccup on the way shouldn't send anyone to a second form. */
async function signInNewAccount(account, signal) {
  const first = await loginAccount(account, { signal });
  if (first.ok || signal.aborted || first.code === "dpop_unavailable") return first;
  await new Promise((resolve) => setTimeout(resolve, 800));
  return signal.aborted ? first : loginAccount(account, { signal });
}

export default function AccountAccess({ registering = false, sessionNotice }) {
  const [values, setValues] = useState({ username: "", password: "" });
  const [fieldErrors, setFieldErrors] = useState({});
  const [error, setError] = useState("");
  const [loading, setLoading] = useState(false);
  const [created, setCreated] = useState("");
  const activeRequest = useRef(null);
  const errorTarget = useRef(null);
  const successHeading = useRef(null);
  const prefix = registering ? "reg" : "lgn";

  useEffect(() => () => activeRequest.current?.abort(), []);
  useEffect(() => {
    errorTarget.current?.focus();
    errorTarget.current = null;
  }, [fieldErrors]);
  useEffect(() => {
    if (created) successHeading.current?.focus();
  }, [created]);

  function update(name, value) {
    setValues((current) => ({ ...current, [name]: value }));
    if (fieldErrors[name]) setFieldErrors((current) => ({ ...current, [name]: "" }));
  }

  async function submit(event) {
    event.preventDefault();
    if (activeRequest.current) return;
    const username = values.username.trim();
    const errors = validate({ ...values, username }, registering);
    const firstInvalid = Object.keys(errors)[0];
    setError("");
    setFieldErrors(errors);
    if (firstInvalid) {
      errorTarget.current = event.currentTarget.elements.namedItem(firstInvalid);
      return;
    }

    const controller = new AbortController();
    activeRequest.current = controller;
    setLoading(true);
    try {
      const request = registering ? registerAccount : loginAccount;
      const result = await request({ username, password: values.password }, { signal: controller.signal });
      if (controller.signal.aborted) return;
      if (!result.ok) setError(accountError(result, registering));
      else if (registering) {
        const signIn = await signInNewAccount({ username, password: values.password }, controller.signal);
        if (controller.signal.aborted) return;
        setValues({ username: "", password: "" });
        if (signIn.ok) logIn({ token: signIn.token, username });
        else setCreated(result.user?.username || username);
      } else {
        logIn({ token: result.token, username });
      }
    } catch {
      if (!controller.signal.aborted) setError(accountError({ status: 0 }, registering));
    } finally {
      activeRequest.current = null;
      if (!controller.signal.aborted) setLoading(false);
    }
  }

  if (created) {
    return (
      <AccountShell title="Your account is ready" headingRef={successHeading}
        lead={<>We couldn’t sign you in just now. Sign in as <strong>{created}</strong> to carry on.</>}
        stage={<Link className="public-button public-button-primary access-continue" to="/login">Sign in</Link>} />
    );
  }

  return (
    <AccountShell title={registering ? "Create your account" : "Welcome back"}
      lead={registering ? "Pick a name and password, and you’re in." : "Sign in and pick up where you left off."}
      stage={<AccessStage busy={loading} />} points={registering ? NEXT_STEPS : HELP}>
      {sessionNotice && <p className="access-notice" role="status">{sessionNotice}</p>}
      {error && <p className="access-notice access-notice--error" role="alert">{error}</p>}

      <form onSubmit={submit} noValidate aria-busy={loading}>
        <AccountField id={prefix + "-username"} name="username" label="Username" value={values.username}
          onChange={update} error={fieldErrors.username} autoComplete="username" disabled={loading} />
        <AccountField id={prefix + "-password"} name="password" label="Password" value={values.password}
          onChange={update} error={fieldErrors.password} autoComplete={registering ? "new-password" : "current-password"}
          disabled={loading} masked />
        {!registering && <Link className="access-forgot" to="/reset-password">Forgot your password?</Link>}
        <button type="submit" className="public-button public-button-primary" disabled={loading}>
          {loading ? (registering ? "Creating account" : "Signing in") : (registering ? "Create account" : "Sign in")}
        </button>
      </form>

      <GoogleButton disabled={loading} onError={(result) => setError(result ? accountError(result, registering) : "")} />

      <p className="access-alternative">
        {registering ? "Already have an account? " : "New to Cadence? "}
        <Link to={registering ? "/login" : "/register"}>{registering ? "Sign in" : "Create an account"}</Link>
      </p>
    </AccountShell>
  );
}
