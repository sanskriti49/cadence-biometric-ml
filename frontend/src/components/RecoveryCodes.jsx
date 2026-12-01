import { useState } from "react";
import Button from "./Button.jsx";

/* Shown exactly once after a passkey is created or replaced. */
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
    <section className="cx-panel cx-codes" aria-labelledby="codes-title">
      <h2 id="codes-title">Save your recovery codes</h2>
      <p>
        If you lose the device that holds your passkey, one of these codes and your password let you set up a new
        passkey. Each code works once. Cadence will not show them again.
      </p>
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
    </section>
  );
}
