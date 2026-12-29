import { useState } from "react";
import Button from "./Button.jsx";
import Critter from "../critters/Critter.jsx";


export default function RecoveryCodes({ codes, onDone }) {
  const [saved, setSaved] = useState(false);
  const [copied, setCopied] = useState(false);
  const text = codes.join("\n");
  async function copy() {
    try {
      await navigator.clipboard.writeText(text);
      setCopied(true);
    } catch {
      setCopied(false);
    }
  }
  return (
    <section className="setup cx-codes" aria-labelledby="codes-title">
      <header className="hero">
        <h1 id="codes-title">Save your recovery codes</h1>
        <p>Lost your passkey one day? One of these gets you back in. Each works once, and you won’t see them again.</p>
      </header>

      <div className="sheet">
      <Critter who="latch" extra="key" className="sheet-critter" />
      <ol className="cx-code-list" data-cadence-private>
        {codes.map((code) => <li key={code}><code>{code.slice(0, 5)}-{code.slice(5)}</code></li>)}
      </ol>

      <div className="cx-actions">
        <Button onClick={copy}>{copied ? "Copied" : "Copy codes"}</Button>

      </div>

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
