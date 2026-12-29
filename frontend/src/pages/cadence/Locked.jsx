import { useEffect, useRef, useState } from "react";
import Button from "../../components/Button.jsx";
import { RESTRICTIONS } from "../../lib/messages.js";
import { removalDay } from "../../lib/password.js";
import Critter from "../../critters/Critter.jsx";
import CreatePasskey from "./CreatePasskey.jsx";

export default function Locked({ status, busy, onVerify, onRecover, onCreatePasskey, onDispute }) {
  const [recovering, setRecovering] = useState(false);
  const [password, setPassword] = useState("");
  const [code, setCode] = useState("");
  const heading = useRef(null);
  const recoveryHeading = useRef(null);
  const recoveryTrigger = useRef(null);
  const copy = RESTRICTIONS[status.restriction_reason] ?? RESTRICTIONS.behavior;
  useEffect(() => heading.current?.focus(), []);
  useEffect(() => {
    if (recovering) recoveryHeading.current?.focus();
  }, [recovering]);
  const needsPassword = status.has_password !== false;
  if (!status.has_passkey) {
    return (
      <CreatePasskey busy={busy} onCreate={onCreatePasskey} needsPassword={needsPassword} title="Create a new passkey"
        intro="Your old passkey was removed with a recovery code. Create a new one, then use it to continue." />
    );
  }
  return (
    <section className="lock" aria-labelledby="lock-title">
      <Critter who="latch" extra="key" className="lock-critter" />
      <header className="hero">
        <h1 id="lock-title" ref={heading} tabIndex={-1}>{copy.title}</h1>
        <p>{copy.body}</p>
      </header>

      <div className="cx-actions">
        <Button variant="primary" disabled={busy} onClick={onVerify}>
          {busy ? "Waiting for your passkey" : "Use my passkey"}
        </Button>
      </div>
      <p className="sheet-note">Your work is hidden until then. Anything unsaved stays in this tab.</p>

      {status.has_authenticator && status.authenticator_removal_at && (
        <p className="sheet-note">Someone asked to take your authenticator app off on {removalDay(status.authenticator_removal_at)}. Wasn’t you? Unlock to cancel it.</p>
      )}

      {!recovering ? (
        <div className="lock-links">
          {onDispute && <button type="button" className="cx-linkbutton" onClick={onDispute}>This lock is a mistake</button>}
          <button type="button" ref={recoveryTrigger} className="cx-linkbutton" onClick={() => setRecovering(true)}>
            Lost your passkey?
          </button>
        </div>

      ) : (
        <form className="sheet setup-recover" onSubmit={async (event) => {
          event.preventDefault();
          if (await onRecover(needsPassword ? password : undefined, code)) {
            setPassword("");
            setCode("");
            setRecovering(false);
          }
        }}>
          <h2 tabIndex={-1} ref={recoveryHeading}>Recover access</h2>

          <p>Enter {needsPassword ? "your password and " : ""}one of the recovery codes you saved when you created the passkey.</p>

          {needsPassword && <label className="cx-field">
            <span>Password</span>

            <input type="password" autoComplete="current-password" value={password} required
              disabled={busy} onChange={(event) => setPassword(event.target.value)} />

          </label>}

          <label className="cx-field">
            <span>Recovery code</span>

            <input data-cadence-private value={code} required autoComplete="off" spellCheck={false}
              placeholder="ABCDE-12345" disabled={busy} onChange={(event) => setCode(event.target.value)} />

          </label>

          <div className="cx-actions">
            <Button type="submit" disabled={busy || (needsPassword && !password) || !code}>Remove lost passkey</Button>

            <Button disabled={busy} onClick={() => {
              setRecovering(false);
              requestAnimationFrame(() => recoveryTrigger.current?.focus());
            }}>Cancel</Button>

          </div>

        </form>

      )}

    </section>

  );
}
