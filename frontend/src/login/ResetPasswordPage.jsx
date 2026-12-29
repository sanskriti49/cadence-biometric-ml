import { useEffect, useRef, useState } from "react";
import { Link } from "react-router";
import { finishPasswordReset, loginAccount, startPasswordReset } from "../api.js";
import { logIn } from "../auth.js";
import { AccountField, AccountShell, accountError, validate } from "../components/AccountAccess.jsx";
import Critter from "../critters/Critter.jsx";
import { errorMessage } from "../lib/messages.js";
import { askPasskey, passkeysSupported } from "../lib/passkey.js";
import { tidyCode } from "../lib/password.js";

const CODE_PROBLEMS = ["authenticator_required", "invalid_authenticator_code", "authenticator_code_used"];

function resetError(result) {
  if (result.code === "authenticator_required") return "Your passkey is right. This account also needs a code from your authenticator app.";
  if (CODE_PROBLEMS.includes(result.code)) return errorMessage(result);
  if (result.code === "invalid_passkey" || result.code === "fresh_proof_required" || result.name === "NotAllowedError") {
    return "Your passkey wasn’t confirmed, so nothing changed. Check the username, then use the passkey you made for Cadence.";
  }
  if (result.name) return "This browser can’t use that passkey here. Try the device or browser where you created it.";
  return accountError(result, true);
}

export default function ResetPasswordPage() {
  const [values, setValues] = useState({ username: "", password: "", confirm: "", code: "" });
  const [fieldErrors, setFieldErrors] = useState({});
  const [error, setError] = useState("");
  const [busy, setBusy] = useState(false);
  const [done, setDone] = useState(false);
  const [needsCode, setNeedsCode] = useState(false);
  const codeField = useRef(null);
  const active = useRef(null), errorTarget = useRef(null), heading = useRef(null);
  const supported = passkeysSupported();

  useEffect(() => () => active.current?.abort(), []);
  useEffect(() => {
    errorTarget.current?.focus();
    errorTarget.current = null;
  }, [fieldErrors]);
  useEffect(() => { if (done) heading.current?.focus(); }, [done]);
  useEffect(() => { if (needsCode && !busy) codeField.current?.querySelector("input")?.focus(); }, [needsCode, busy]);

  function update(name, value) {
    setValues((current) => ({ ...current, [name]: value }));
    if (fieldErrors[name]) setFieldErrors((current) => ({ ...current, [name]: "" }));
  }

  async function submit(event) {
    event.preventDefault();
    if (active.current) return;
    const username = values.username.trim();
    const errors = validate({ ...values, username }, true, true);
    if (needsCode && ![6, 10].includes(tidyCode(values.code).length)) errors.code = "Enter the 6-digit code, or a backup code.";
    setError("");
    setFieldErrors(errors);
    if (Object.keys(errors).length) {
      errorTarget.current = event.currentTarget.elements.namedItem(Object.keys(errors)[0]);
      return;
    }
    const controller = new AbortController();
    const { signal } = controller;
    active.current = controller;
    setBusy(true);
    try {
      const start = await startPasswordReset(username, { signal });
      if (!start.ok) throw start;
      const credential = await askPasskey(start.data.options, { signal });
      const finish = await finishPasswordReset(
        { ticket: start.data.ticket, credential: credential.toJSON(), password: values.password,
          ...(needsCode ? { code: tidyCode(values.code) } : {}) }, { signal });
      if (!finish.ok) throw finish;
      const signIn = await loginAccount({ username, password: values.password }, { signal });
      if (signal.aborted) return;
      setValues({ username: "", password: "", confirm: "", code: "" });
      if (signIn.ok) logIn({ token: signIn.token, username });
      else setDone(true);
    } catch (reason) {
      if (signal.aborted) return;
      setError(resetError(reason));
      if (CODE_PROBLEMS.includes(reason.code)) {
        setNeedsCode(true);
        update("code", "");
      }
    } finally {
      active.current = null;
      if (!signal.aborted) setBusy(false);
    }
  }

  if (done) {
    return (
      <AccountShell title="Password changed" headingRef={heading} lead="Sign in with your new password to continue."
        stage={<Link className="public-button public-button-primary access-continue" to="/login">Sign in</Link>} />
    );
  }

  return (
    <AccountShell title="Reset your password" lead="Choose a new password, then confirm with your passkey."
      stage={<div className="access-stage access-stage--latch"><Critter who="latch" extra="key" /></div>} points={[
        ["Why no email?", "Cadence doesn’t keep your address. Your passkey already proves it’s you."],
        ["No passkey?", "Then the password can’t be reset. If you joined with Google, sign in with that instead."],
      ]}>
      {!supported && <p className="access-notice access-notice--error" role="alert">This browser can’t use passkeys here. Use an up-to-date Chrome, Edge, Safari or Firefox.</p>}
      {error && <p className="access-notice access-notice--error" role="alert">{error}</p>}
      <form onSubmit={submit} noValidate aria-busy={busy}>
        <AccountField id="rst-username" name="username" label="Username" value={values.username} onChange={update}
          error={fieldErrors.username} autoComplete="username" disabled={busy} />
        <AccountField id="rst-password" name="password" label="New password" value={values.password} onChange={update}
          error={fieldErrors.password} autoComplete="new-password" disabled={busy} masked />
        <AccountField id="rst-confirm" name="confirm" label="Confirm new password" value={values.confirm} onChange={update}
          error={fieldErrors.confirm} autoComplete="new-password" disabled={busy} masked />
        {needsCode && <div ref={codeField}>
          <AccountField id="rst-code" name="code" label="Authenticator code" value={values.code} onChange={update} error={fieldErrors.code}
            help="The 6 digits in your app now, or one of your backup codes." autoComplete="one-time-code" disabled={busy} />
        </div>}
        <button type="submit" className="public-button public-button-primary" disabled={busy || !supported}>
          {busy ? "Waiting for your passkey" : "Confirm with passkey"}
        </button>
      </form>
      <p className="access-alternative">You’ll be signed out everywhere else. <Link to="/login">Back to sign in</Link></p>
    </AccountShell>
  );
}
