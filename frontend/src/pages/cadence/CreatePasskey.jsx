import { useState } from "react";
import Button from "../../components/Button.jsx";
import { passkeysSupported } from "../../lib/passkey.js";
import PasskeyHandoff from "./PasskeyHandoff.jsx";
import "./setup.css";

/* Confirm the account password, then create a passkey on this device. */
export default function CreatePasskey({ busy, onCreate, title = "Create your passkey", intro }) {
  const [password, setPassword] = useState("");
  const supported = passkeysSupported();
  return (
    <section className="cx-panel setup-card setup-passkey" aria-labelledby="passkey-title">
      <header className="setup-card-heading">
        <h2 id="passkey-title">{title}</h2>
        <p>
          {intro ?? "Use your device’s fingerprint, face, PIN or security key to confirm it’s you when Cadence asks."}
        </p>
      </header>
      {!supported && (
        <p className="cx-notice cx-notice--warn" role="alert">
          This browser can’t create passkeys here. Use an up-to-date Chrome, Edge, Safari or Firefox.
        </p>
      )}
      <div className="setup-passkey-grid">
        <form onSubmit={async (event) => {
          event.preventDefault();
          if (await onCreate(password)) setPassword("");
        }}>
          <label className="cx-field">
            <span>Your account password</span>
            <input type="password" autoComplete="current-password" value={password} required maxLength={128}
              onChange={(event) => setPassword(event.target.value)} disabled={busy}
              aria-describedby="passkey-confirmation" />
          </label>
          <p id="passkey-confirmation" className="setup-footnote">Confirm your password to open the browser’s passkey prompt.</p>
          <div className="cx-actions">
            <Button type="submit" variant="primary" disabled={busy || !supported || !password}>
              {busy ? "Waiting for your passkey" : "Create passkey"}
            </Button>
          </div>
        </form>
        <div className="setup-aside">
          <strong>Keep your recovery codes</strong>
          <p>Cadence will show them after you create the passkey. Store them somewhere safe so you can recover your account if you lose access to the passkey.</p>
        </div>
      </div>
      {supported && <PasskeyHandoff setup screenTitle={title} />}
    </section>
  );
}
