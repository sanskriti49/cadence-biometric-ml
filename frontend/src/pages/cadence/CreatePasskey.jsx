import { useState } from "react";
import Button from "../../components/Button.jsx";
import { passkeysSupported } from "../../lib/passkey.js";

/* Confirm the account password, then create a passkey on this device. */
export default function CreatePasskey({ busy, onCreate, title = "Create your passkey", intro }) {
  const [password, setPassword] = useState("");
  const supported = passkeysSupported();
  return (
    <section className="cx-panel" aria-labelledby="passkey-title">
      <h2 id="passkey-title">{title}</h2>
      <p>
        {intro ?? "A passkey uses your device’s fingerprint, face, PIN or security key. Cadence asks for it only " +
          "when something looks off, or before sensitive changes."}
      </p>
      {!supported && (
        <p className="cx-notice cx-notice--warn" role="alert">
          This browser can’t create passkeys here. Use an up-to-date Chrome, Edge, Safari or Firefox.
        </p>
      )}
      <form onSubmit={(event) => {
        event.preventDefault();
        onCreate(password).then((ok) => ok && setPassword(""));
      }}>
        <label className="cx-field">
          <span>Your account password</span>
          <input type="password" autoComplete="current-password" value={password} required maxLength={128}
            onChange={(event) => setPassword(event.target.value)} disabled={busy} />
        </label>
        <div className="cx-actions">
          <Button type="submit" variant="primary" disabled={busy || !supported || !password}>
            {busy ? "Waiting for your passkey" : "Create passkey"}
          </Button>
        </div>
      </form>
    </section>
  );
}
