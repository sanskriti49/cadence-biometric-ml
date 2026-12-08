import { useEffect, useState } from "react";
import { cadence } from "../../api.js";
import Button from "../../components/Button.jsx";
import SignalBoard from "../../components/SignalBoard.jsx";
import { CHECKS, PHASES, errorMessage } from "../../lib/messages.js";

/* The protected note, with the live protection status. Protection cannot be paused. */
export default function Workspace({ token, monitor, lastCheck, onSave, busy, onRestricted }) {
  const [draft, setDraft] = useState("");
  const [loaded, setLoaded] = useState(false);
  const [persistedNote, setPersistedNote] = useState(null);
  const [saved, setSaved] = useState(false);
  const [error, setError] = useState("");

  useEffect(() => {
    const controller = new AbortController();
    cadence(token, "/note", { signal: controller.signal })
      .then((reply) => {
        setDraft(reply.note);
        setPersistedNote(reply.note);
        setLoaded(true);
      })
      .catch((reason) => {
        if (controller.signal.aborted) return;
        if (reason.code === "session_step_up_required") onRestricted();
        else setError(errorMessage(reason));
      });
    return () => controller.abort();
  }, [token, onRestricted]);

  const check = lastCheck && CHECKS[lastCheck.observation];
  return (
    <>
      <section className={`cx-status cx-status--${monitor.phase}`} aria-labelledby="status-title">
        <div className="cx-status-state">
          <h2 id="status-title">{PHASES[monitor.phase] ?? PHASES.ready}</h2>
        </div>
        <p className="cx-status-detail">
          Cadence checks your typing and mouse rhythm while you work, in 15-second stretches. If it looks like someone
          else, or the session sits idle, it will ask for your passkey.
        </p>
        {check && (
          <p className="cx-status-last" data-tone={check.tone} role="status">
            <strong>Last check:</strong> {check.text}
          </p>
        )}
        <SignalBoard phase={monitor.phase} signal={monitor.signal} />
      </section>
      <section className="cx-note" aria-labelledby="note-title">
        <h2 id="note-title"><label htmlFor="cadence-note">Your note</label></h2>
        <textarea id="cadence-note" rows={8} maxLength={2000} autoComplete="off" value={draft}
          disabled={!loaded} placeholder="A to-do list, a thought, anything worth keeping"
          onChange={(event) => {
            setSaved(false);
            setDraft(event.target.value);
          }} />
        <div className="cx-actions">
          <Button variant="primary" disabled={!loaded || busy || draft === persistedNote} onClick={async () => {
            setError("");
            setSaved(false);
            if (await onSave(draft)) {
              setPersistedNote(draft);
              setSaved(true);
            }
          }}>
            {busy ? "Saving" : "Save note"}
          </Button>
          {saved && persistedNote === draft && <span role="status" className="cx-muted">Saved.</span>}
        </div>
        {error && <p role="alert" className="cx-notice cx-notice--warn">{error}</p>}
      </section>
    </>
  );
}
