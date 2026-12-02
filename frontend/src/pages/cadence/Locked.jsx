import { useEffect, useRef, useState } from "react";
import Button from "../../components/Button.jsx";
import { RESTRICTIONS } from "../../lib/messages.js";
import CreatePasskey from "./CreatePasskey.jsx";
import PasskeyHandoff from "./PasskeyHandoff.jsx";

export default function Locked({ status, busy, onVerify, onRecover, onCreatePasskey }) {
  const [recovering, setRecovering] = useState(false);
  const [password, setPassword] = useState("");
  const [code, setCode] = useState("");
  const heading = useRef(null);
  const recoveryHeading = useRef(null);
  const recoveryTrigger = useRef(null);
  const copy = RESTRICTIONS[status.restriction_reason] ?? RESTRICTIONS.behavior;
  // Move focus to the message, never to the button: keystrokes in flight (a space bar) must not open the prompt.
  useEffect(() => heading.current?.focus(), []);
  useEffect(() => {
    if (recovering) recoveryHeading.current?.focus();
  }, [recovering]);
  if (!status.has_passkey) {
    return (
      <CreatePasskey busy={busy} onCreate={onCreatePasskey} title="Create a new passkey"
        intro="Your old passkey was removed with a recovery code. Create a new one, then use it to continue." />
    );
  }
  return (
    <section className="cx-lock setup-card setup-lock" aria-labelledby="lock-title">
      <header className="setup-card-heading">
        <p className="setup-label">Session paused</p>
        <h2 id="lock-title" ref={heading} tabIndex={-1}>{copy.title}</h2>
        <p>{copy.body}</p>
      </header>
      <div className="cx-actions">
        <Button variant="primary" disabled={busy} onClick={onVerify}>
          {busy ? "Waiting for your passkey" : "Use my passkey"}
        </Button>
      </div>
      <p className="setup-footnote">Your saved note will reappear once you verify.</p>
      {!recovering ? (
        <button type="button" ref={recoveryTrigger} className="cx-linkbutton" onClick={() => setRecovering(true)}>
          Lost your passkey?
        </button>
      ) : (
        <form className="cx-recover setup-recover" onSubmit={async (event) => {
          event.preventDefault();
          if (await onRecover(password, code)) {
            setPassword("");
            setCode("");
            setRecovering(false);
          }
        }}>
          <h3 tabIndex={-1} ref={recoveryHeading}>Recover access</h3>
          <p>Enter your password and one of the recovery codes you saved when you created the passkey.</p>
          <label className="cx-field">
            <span>Password</span>
            <input type="password" autoComplete="current-password" value={password} required
              disabled={busy} onChange={(event) => setPassword(event.target.value)} />
          </label>
          <label className="cx-field">
            <span>Recovery code</span>
            <input data-cadence-private value={code} required autoComplete="off" spellCheck={false}
              placeholder="ABCDE-12345" disabled={busy} onChange={(event) => setCode(event.target.value)} />
          </label>
          <div className="cx-actions">
            <Button type="submit" disabled={busy || !password || !code}>Remove lost passkey</Button>
            <Button disabled={busy} onClick={() => {
              setRecovering(false);
              requestAnimationFrame(() => recoveryTrigger.current?.focus());
            }}>Cancel</Button>
          </div>
        </form>
      )}
      {!recovering && <PasskeyHandoff screenTitle={copy.title} />}
    </section>
  );
}
