import { useState } from "react";
import Button from "../../components/Button.jsx";
import Critter from "../../critters/Critter.jsx";
import { passkeysSupported } from "../../lib/passkey.js";

export default function CreatePasskey({ busy, onCreate, needsPassword = true, title = "Create your passkey", intro }) {
  const [password, setPassword] = useState("");
  const supported = passkeysSupported();
  return (
    <section className="setup" aria-labelledby="passkey-title">
      <header className="hero">
        <h1 id="passkey-title">{title}</h1>
        <p>{intro ?? "If Cadence ever locks your session, this opens it again. It’s your fingerprint, face, PIN or security key."}</p>
      </header>

      <div className="sheet">
        <Critter who="latch" extra="key" className="sheet-critter" />
        {!supported && (
          <p className="cx-notice cx-notice--warn" role="alert">
            This browser can’t create passkeys here. Use an up-to-date Chrome, Edge, Safari or Firefox.
          </p>
        )}
        <form onSubmit={async (event) => {
          event.preventDefault();
          if (await onCreate(needsPassword ? password : undefined)) setPassword("");
        }}>
          {needsPassword && (
            <label className="cx-field">
              <span>Your account password</span>
              <input type="password" autoComplete="current-password" value={password} required maxLength={128}
                onChange={(event) => setPassword(event.target.value)} disabled={busy} aria-describedby="passkey-next" />
            </label>
          )}
          <Button type="submit" variant="primary" disabled={busy || !supported || (needsPassword && !password)}>
            {busy ? "Waiting for your device" : "Create passkey"}
          </Button>
        </form>
        <p id="passkey-next" className="sheet-note">Your device will ask you to confirm. After that, you’ll get recovery codes to keep.</p>
      </div>
    </section>
  );
}
