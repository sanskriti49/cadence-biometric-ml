import { useEffect, useRef, useState } from "react";
import Button from "../../components/Button.jsx";
import QrCode from "../../components/QrCode.jsx";
import SaveCodes, { showCode } from "../../components/SaveCodes.jsx";
import { errorMessage } from "../../lib/messages.js";
import { groupKey, newPasswordProblem, tidyCode } from "../../lib/password.js";
import "./password.css";

function Secret({ label, value, onChange, disabled, visible, autoComplete }) {
  return (
    <label className="cx-field">
      <span>{label}</span>
      <input type={visible ? "text" : "password"} value={value} required maxLength={128} disabled={disabled} autoComplete={autoComplete}
        autoCapitalize="none" autoCorrect="off" spellCheck={false} onChange={(event) => onChange(event.target.value)} />
    </label>
  );
}

/** Six digits from the app. A lost phone can use a backup code where one is accepted. */
function CodeField({ value, onChange, disabled, backups = false, onLost }) {
  const [backup, setBackup] = useState(false);
  return (
    <div className="code-field">
      <label className="cx-field">
        <span>{backup ? "Backup code" : "6-digit code from your app"}</span>
        <input key={backup} value={value} required disabled={disabled} className="code-input" maxLength={backup ? 13 : 7}
          inputMode={backup ? "text" : "numeric"} autoComplete={backup ? "off" : "one-time-code"} autoCapitalize="characters"
          autoCorrect="off" spellCheck={false} placeholder={backup ? "ABCDE-FGHJK" : "123 456"}
          onChange={(event) => onChange(backup ? event.target.value : event.target.value.replace(/[^\d ]/g, ""))} />
      </label>
      {backups && (
        <button type="button" className="cx-linkbutton" disabled={disabled} onClick={() => { setBackup(!backup); onChange(""); }}>
          {backup ? "Use my app instead" : "Lost your phone? Use a backup code"}
        </button>
      )}
      {backup && onLost && <button type="button" className="cx-linkbutton" disabled={disabled} onClick={onLost}>No backup codes either?</button>}
    </div>
  );
}

function Copy({ text, children }) {
  const [copied, setCopied] = useState(false);
  return (
    <Button onClick={() => navigator.clipboard.writeText(text).then(() => setCopied(true), () => setCopied(false))}>
      {copied ? "Copied" : children}
    </Button>
  );
}

const complete = (code) => [6, 10].includes(tidyCode(code).length);

/**
 * Change the password, or add or replace the authenticator app that confirms it.
 * Without an app yet, adding one comes first and leads straight on to the change.
 * With the phone and backup codes both lost, "rescue" starts the wait that takes the old app off.
 */
export default function PasswordDialog({ goal, username, hasPassword, hasAuthenticator, removalAt, onStartApp, onConfirmApp, onChangePassword, onRescue, onClose }) {
  const dialog = useRef(null), heading = useRef(null);
  const [step, setStep] = useState(goal === "rescue" ? "rescue" : goal === "change" && hasAuthenticator ? "change" : "prove");
  // Fixed at the start: the account gains an app half way through the guided steps.
  const [guided] = useState(goal === "change" && !hasAuthenticator);
  const [current, setCurrent] = useState("");
  const [proven, setProven] = useState(false);
  const [next, setNext] = useState("");
  const [repeat, setRepeat] = useState("");
  const [code, setCode] = useState("");
  const [app, setApp] = useState(null);
  const [backups, setBackups] = useState([]);
  const [saved, setSaved] = useState(false);
  const [visible, setVisible] = useState(false);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  useEffect(() => dialog.current.showModal(), []);
  useEffect(() => {
    if (step === "scan" || step === "backup" || (step === "rescue" && goal !== "rescue") || (step === "change" && guided)) heading.current?.focus();
  }, [step, guided, goal]);

  const askCurrent = hasPassword && !proven;
  const stage = { prove: 1, scan: 1, backup: 2, change: 3 }[step];

  function go(to) {
    setCode("");
    setError("");
    setStep(to);
  }

  async function submit(event) {
    event.preventDefault();
    if (busy) return;
    const problem = step === "change" ? newPasswordProblem({ current, next, repeat }) : "";
    setError(problem);
    if (problem) return;
    setBusy(true);
    const password = hasPassword ? current : undefined;
    try {
      if (step === "prove") {
        setApp(await onStartApp({ password, code: hasAuthenticator ? tidyCode(code) : undefined }));
        setProven(true);
        go("scan");
      } else if (step === "scan") {
        setBackups(await onConfirmApp(code));
        setApp(null);
        go("backup");
      } else if (step === "rescue") {
        await onRescue({ password });
        return;
      } else {
        await onChangePassword({ password, code, newPassword: next });
        return;
      }
    } catch (reason) {
      setError(errorMessage(reason));
      if (reason.code === "invalid_confirmation_password") {
        setCurrent("");
        setProven(false);
      }
      if (["invalid_authenticator_code", "authenticator_code_used"].includes(reason.code)) setCode("");
      if (reason.code === "authenticator_setup_expired") {
        setApp(null);
        setStep("prove");
      }
    }
    setBusy(false);
  }

  const problem = error && <p role="alert" className="cx-notice cx-notice--warn">{error}</p>;
  const close = (label) => <Button disabled={busy} onClick={() => dialog.current.close()}>{label}</Button>;
  const lost = removalAt ? undefined : () => go("rescue");
  const holdsCodes = step === "backup" && !saved;

  return (
    <dialog ref={dialog} className="sheet report" aria-labelledby="password-title" data-cadence-private
      onCancel={(event) => { if (busy || holdsCodes) event.preventDefault(); }} onClose={onClose}>
      <form onSubmit={submit} aria-busy={busy}>
        {guided && stage && <p className="sheet-note password-stage">Step {stage} of 3</p>}
        <input className="sr-only" type="text" autoComplete="username" value={username} readOnly tabIndex={-1} aria-hidden="true" />

        {step === "prove" && <>
          <h2 id="password-title">{hasAuthenticator ? "Replace your authenticator" : "Add an authenticator app"}</h2>
          <p>{hasAuthenticator
            ? "Your new app takes over once it gives its first code. Until then the old one keeps working."
            : "It’s a free app on your phone that makes a new 6-digit code every 30 seconds. Google Authenticator and Microsoft Authenticator both work."}</p>
          {hasPassword && <Secret label="Your password" value={current} onChange={setCurrent} disabled={busy} autoComplete="current-password" />}
          {hasAuthenticator && <CodeField value={code} onChange={setCode} disabled={busy} backups onLost={lost} />}
          <p className="sheet-note">Your device will ask for your passkey next.</p>
          {problem}
          <div className="cx-actions">
            <Button type="submit" variant="primary" disabled={busy || (hasPassword && !current) || (hasAuthenticator && !complete(code))}>
              {busy ? "Waiting for your passkey" : "Continue"}
            </Button>
            {close("Cancel")}
          </div>
        </>}

        {step === "scan" && app && <>
          <h2 id="password-title" ref={heading} tabIndex={-1}>Scan this with your app</h2>
          <div className="scan">
            <QrCode text={app.uri} label="QR code for your authenticator app" />
            <div className="scan-other">
              <a className="cx-button scan-open" href={app.uri}>Open in my app</a>
              <p>Can’t scan it? Type this key into the app:</p>
              <code className="scan-key">{groupKey(app.key)}</code>
              <Copy text={app.key}>Copy key</Copy>
            </div>
          </div>
          <CodeField value={code} onChange={setCode} disabled={busy} />
          {problem}
          <div className="cx-actions">
            <Button type="submit" variant="primary" disabled={busy || tidyCode(code).length !== 6}>{busy ? "Checking" : "Check code"}</Button>
            {close("Cancel")}
          </div>
        </>}

        {step === "backup" && <>
          <h2 id="password-title" ref={heading} tabIndex={-1}>Save your backup codes</h2>
          <p>If you lose your phone, one of these works in place of the app. Each works once, and you won’t see them again. They’re separate from your passkey’s recovery codes.</p>
          <ol className="cx-code-list">
            {backups.map((item) => <li key={item}><code>{showCode(item)}</code></li>)}
          </ol>
          <SaveCodes file="cadence-authenticator-backup-codes.txt" title="Cadence authenticator backup codes" codes={backups} username={username}
            use="Lost the phone with your authenticator app? Use one of these in place of its 6-digit code. Each works once." onSaved={() => setSaved(true)} />
          <label className="cx-check">
            <input type="checkbox" checked={saved} onChange={(event) => setSaved(event.target.checked)} />
            <span>I saved these codes somewhere safe</span>
          </label>
          <div className="cx-actions">
            {goal === "change"
              ? <Button variant="primary" disabled={!saved} onClick={() => go("change")}>Now change my password</Button>
              : <Button variant="primary" disabled={!saved} onClick={() => dialog.current.close()}>Done</Button>}
          </div>
        </>}

        {step === "rescue" && <>
          <h2 id="password-title" ref={heading} tabIndex={-1}>Lost your phone and codes?</h2>
          <p>Cadence can take the old app off, but not right away. It waits <b>3 days</b>, and every device you’re signed in on shows a warning with a Cancel button. If someone else is asking, you’ll have time to stop them.</p>
          <p>You can keep using Cadence while you wait. Found your phone? Use a code from it and the removal is called off.</p>
          {askCurrent && <Secret label="Your password" value={current} onChange={setCurrent} disabled={busy} autoComplete="current-password" />}
          <p className="sheet-note">Your device will ask for your passkey next.</p>
          {problem}
          <div className="cx-actions">
            <Button type="submit" variant="primary" disabled={busy || (askCurrent && !current)}>{busy ? "Waiting for your passkey" : "Start the 3-day wait"}</Button>
            {close("Cancel")}
          </div>
        </>}

        {step === "change" && <>
          <h2 id="password-title" ref={heading} tabIndex={-1}>{hasPassword ? "Change your password" : "Add a password"}</h2>
          {askCurrent && <Secret label="Current password" value={current} onChange={setCurrent} disabled={busy} autoComplete="current-password" />}
          <Secret label="New password" value={next} onChange={setNext} disabled={busy} visible={visible} autoComplete="new-password" />
          <Secret label="New password again" value={repeat} onChange={setRepeat} disabled={busy} visible={visible} autoComplete="new-password" />
          <label className="cx-check">
            <input type="checkbox" checked={visible} onChange={(event) => setVisible(event.target.checked)} />
            <span>Show new password</span>
          </label>
          <CodeField value={code} onChange={setCode} disabled={busy} backups onLost={lost} />
          <p className="sheet-note">Your device will ask for your passkey last. Every other browser and device gets signed out.</p>
          {problem}
          <div className="cx-actions">
            <Button type="submit" variant="primary" disabled={busy || (askCurrent && !current) || !next || !repeat || !complete(code)}>
              {busy ? "Waiting for your passkey" : hasPassword ? "Change password" : "Add password"}
            </Button>
            {close("Cancel")}
          </div>
        </>}
      </form>
    </dialog>
  );
}
