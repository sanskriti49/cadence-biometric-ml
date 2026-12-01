import { useEffect, useRef, useState } from "react";
import Button from "../../components/Button.jsx";
import { RESTRICTIONS } from "../../lib/messages.js";
import CreatePasskey from "./CreatePasskey.jsx";

export default function Locked({ status, busy, onVerify, onRecover, onCreatePasskey }) {
  const [recovering, setRecovering] = useState(false);
  const [password, setPassword] = useState("");
  const [code, setCode] = useState("");
  const heading = useRef(null);
  const copy = RESTRICTIONS[status.restriction_reason] ?? RESTRICTIONS.behavior;
  // Move focus to the message, never to the button: keystrokes in flight (a space bar) must not open the prompt.
  useEffect(() => heading.current?.focus(), []);
  if (!status.has_passkey) {
    return (
      <CreatePasskey busy={busy} onCreate={onCreatePasskey} title="Create a new passkey"
        intro="Your old passkey was removed with a recovery code. Create a new one, then use it to continue." />
    );
  }
  return (
    <section className="cx-lock" aria-labelledby="lock-title">
      <h2 id="lock-title" ref={heading} tabIndex={-1}>{copy.title}</h2>
      <p>{copy.body}</p>
      <div className="cx-actions">
        <Button variant="primary" disabled={busy} onClick={onVerify}>
          {busy ? "Waiting for your passkey" : "Use my passkey"}
        </Button>
      </div>
      <p className="cx-fine">Your saved note is safe and comes back after you verify.</p>
      {!recovering ? (
        <button type="button" className="cx-linkbutton" onClick={() => setRecovering(true)}>
          Lost your passkey?
        </button>
      ) : (
        <form className="cx-recover" onSubmit={async (event) => {
          event.preventDefault();
          if (await onRecover(password, code)) {
            setPassword("");
            setCode("");
            setRecovering(false);
          }
        }}>
          <p>Enter your password and one of the recovery codes you saved when you created the passkey.</p>
          <label className="cx-field">
            <span>Password</span>
            <input type="password" autoComplete="current-password" value={password} required
              onChange={(event) => setPassword(event.target.value)} />
          </label>
          <label className="cx-field">
            <span>Recovery code</span>
            <input data-cadence-private value={code} required autoComplete="off" spellCheck={false}
              placeholder="ABCDE-12345" onChange={(event) => setCode(event.target.value)} />
          </label>
          <div className="cx-actions">
            <Button type="submit" disabled={busy || !password || !code}>Remove lost passkey</Button>
            <Button onClick={() => setRecovering(false)}>Cancel</Button>
          </div>
        </form>
      )}
    </section>
  );
}
