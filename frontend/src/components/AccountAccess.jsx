import { useEffect, useRef, useState } from "react";
import { loginAccount, registerAccount } from "../api.js";
import { logIn } from "../auth.js";
import { Link } from "react-router";
import PublicHeader from "./PublicHeader.jsx";
import CadenceFooter from "./CadenceFooter.jsx";

function validate({ username, password, confirm }, registering) {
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
  if (registering && (!confirm || confirm !== password)) {
    errors.confirm = confirm ? "The passwords don’t match." : "Re-enter your password.";
  }
  return errors;
}

function accountError({ status, code }, registering) {
  if (code === "dpop_unavailable") {
    return "This browser can’t keep Cadence’s session key. Allow site storage and try again.";
  }
  if (status === 401 && !registering) return "Username or password is incorrect.";
  if (status === 409 && registering) return "That username is taken. Choose another and try again.";
  if (status === 422) return "Check your details and try again.";
  if (code === "too_many_attempts") return "Too many sign-in attempts. Wait a few minutes and try again.";
  if (code === "auth_busy" || status === 429) return "The account service is busy. Wait a moment and try again.";
  if (code === "timeout") return "The request took too long. Try again.";
  if (status === 0 || status >= 500) return "The account service is unavailable. Try again shortly.";
  return registering ? "The account could not be created. Try again." : "Sign-in failed. Try again.";
}

function AccountField({ id, name, label, value, onChange, error, help, autoComplete, disabled, masked = false }) {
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

export default function AccountAccess({ registering = false, sessionNotice }) {
  const [values, setValues] = useState({ username: "", password: "", confirm: "" });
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
        // Sign straight in after creating the account; fall back to the sign-in page if that fails.
        const signIn = await loginAccount({ username, password: values.password }, { signal: controller.signal });
        setValues({ username: "", password: "", confirm: "" });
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

  return (
    <div className="public-page">
      <PublicHeader />
      <main id="main-content" className="public-wrap access-layout" tabIndex={-1}>
        <section className="access-panel" data-route-reveal aria-labelledby="access-title">
          <Link className="access-back" to="/">
            <span aria-hidden="true">←</span> Back to home
          </Link>
          {created ? (
            <div className="access-success">
              <span className="access-success-badge" aria-hidden="true">✓</span>
              <h1 id="access-title" ref={successHeading} tabIndex={-1}>Account created</h1>
              <p>Sign in as <strong>{created}</strong> to open your security workspace.</p>
              <div className="access-success-actions">
                <Link className="public-button public-button-primary" to="/login">Continue to sign in</Link>
                <Link className="public-button public-button-secondary" to="/">Back to home</Link>
              </div>
            </div>
          ) : (
            <>
              <h1 id="access-title">{registering ? "Create an account" : "Sign in"}</h1>
              <p>{registering ? "Choose a username and password. You’ll set up your passkey next." : "Welcome back."}</p>
              {sessionNotice && <p className="access-notice" role="status">{sessionNotice}</p>}
              {error && <p className="access-request-error" role="alert">{error}</p>}
              <form onSubmit={submit} noValidate aria-busy={loading}>
                <AccountField id={prefix + "-username"} name="username" label="Username" value={values.username}
                  onChange={update} error={fieldErrors.username} autoComplete="username" disabled={loading}
                  help={registering ? "3 to 64 characters. Use letters, numbers, periods, underscores, or hyphens." : undefined} />
                <AccountField id={prefix + "-password"} name="password" label="Password" value={values.password}
                  onChange={update} error={fieldErrors.password} autoComplete={registering ? "new-password" : "current-password"}
                  disabled={loading} masked help={registering ? "Use 8 to 128 characters and choose a password you don’t use elsewhere." : undefined} />
                {registering && (
                  <AccountField id="reg-confirm" name="confirm" label="Confirm password" value={values.confirm}
                    onChange={update} error={fieldErrors.confirm} autoComplete="new-password" disabled={loading} masked />
                )}
                <button type="submit" className="public-button public-button-primary" disabled={loading}>
                  {loading ? (registering ? "Creating account" : "Signing in") : (registering ? "Create account" : "Sign in")}
                </button>
              </form>
              <p className="access-alternative">
                {registering ? "Already have an account? " : "New to Cadence? "}
                <Link className="public-text-link" to={registering ? "/login" : "/register"}>
                  {registering ? "Sign in" : "Create an account"}
                </Link>
              </p>
            </>
          )}
        </section>
        <aside className="access-context" data-route-reveal aria-labelledby="access-context-title">
          <h2 id="access-context-title">What happens next</h2>
          <ul className="access-context-list">
            <li>
              <strong>Create a passkey</strong>
              <span>Your fingerprint, face, PIN or security key. It is how you prove it’s you if Cadence asks.</span>
            </li>
            <li>
              <strong>Write for two minutes</strong>
              <span>Cadence learns the timing of your typing and mouse. It never records what you write.</span>
            </li>
          </ul>
          {!registering && <p className="access-recovery">Forgot your password? Password reset isn’t available yet.</p>}
        </aside>
      </main>
      <CadenceFooter />
    </div>
  );
}
