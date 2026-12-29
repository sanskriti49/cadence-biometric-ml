import { useState } from "react";
import Button from "./Button.jsx";
import SaveCodes, { showCode } from "./SaveCodes.jsx";
import Critter from "../critters/Critter.jsx";


export default function RecoveryCodes({ codes, username, onDone }) {
  const [saved, setSaved] = useState(false);
  return (
    <section className="setup cx-codes" aria-labelledby="codes-title">
      <header className="hero">
        <h1 id="codes-title">Save your recovery codes</h1>
        <p>Lost your passkey one day? One of these gets you back in. Each works once, and you won’t see them again.</p>
      </header>

      <div className="sheet">
      <Critter who="latch" extra="key" className="sheet-critter" />
      <ol className="cx-code-list" data-cadence-private>
        {codes.map((code) => <li key={code}><code>{showCode(code)}</code></li>)}
      </ol>

      <SaveCodes file="cadence-recovery-codes.txt" title="Cadence recovery codes" codes={codes} username={username}
        use="Lost your passkey? Sign in, then use one of these. Each works once." onSaved={() => setSaved(true)} />

      <label className="cx-check">
        <input type="checkbox" checked={saved} onChange={(event) => setSaved(event.target.checked)} />

        <span>I saved these codes somewhere safe</span>

      </label>

      <div className="cx-actions">
        <Button variant="primary" disabled={!saved} onClick={onDone}>Continue</Button>

      </div>

      </div>
    </section>

  );
}
