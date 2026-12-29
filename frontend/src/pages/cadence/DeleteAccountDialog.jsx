import { useEffect, useRef, useState } from "react";
import Button from "../../components/Button.jsx";
import { errorMessage } from "../../lib/messages.js";

/** The last stop before an account is gone: type the name, give the password, then the passkey. */
export default function DeleteAccountDialog({ username, hasPassword, hasPasskey, onDelete, onClose }) {
  const dialog = useRef(null);
  const [typed, setTyped] = useState("");
  const [password, setPassword] = useState("");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  useEffect(() => dialog.current.showModal(), []);
  const matches = typed.trim() === username;

  async function remove(event) {
    event.preventDefault();
    if (busy || !matches) return;
    setBusy(true);
    setError("");
    try {
      await onDelete({ username: typed.trim(), ...(hasPassword ? { password } : {}) });
    } catch (reason) {
      setError(errorMessage(reason));
      setPassword("");
      setBusy(false);
    }
  }

  return (
    <dialog ref={dialog} className="sheet report" aria-labelledby="remove-title" data-cadence-private
      onCancel={(event) => { if (busy) event.preventDefault(); }} onClose={onClose}>
      <form onSubmit={remove} aria-busy={busy}>
        <h2 id="remove-title">Delete your account?</h2>
        <p>Your rhythm, note, check history, reports and sign-in all go, on every device. This can’t be undone.</p>
        <label className="cx-field">
          <span>Type <b className="remove-name">{username}</b> to confirm</span>
          <input value={typed} required disabled={busy} autoComplete="off" autoCapitalize="none" autoCorrect="off" spellCheck={false}
            onChange={(event) => setTyped(event.target.value)} />
        </label>
        {hasPassword && (
          <label className="cx-field">
            <span>Your password</span>
            <input type="password" value={password} required maxLength={128} disabled={busy} autoComplete="current-password"
              onChange={(event) => setPassword(event.target.value)} />
          </label>
        )}
        <p className="sheet-note">{[
          !hasPassword && "If you signed in with Google more than 10 minutes ago, sign in again first.",
          hasPasskey && "Your device will ask for your passkey last.",
        ].filter(Boolean).join(" ")}</p>
        {error && <p role="alert" className="cx-notice cx-notice--warn">{error}</p>}
        <div className="cx-actions">
          <Button type="submit" variant="danger" disabled={busy || !matches || (hasPassword && !password)}>
            {busy ? "Deleting" : "Delete forever"}
          </Button>
          <Button disabled={busy} onClick={() => dialog.current.close()}>Keep my account</Button>
        </div>
      </form>
    </dialog>
  );
}
