import { useEffect, useState } from "react";
import { cadence } from "../../api.js";
import Button from "../../components/Button.jsx";
import SignalBoard from "../../components/SignalBoard.jsx";
import { CHECKS, PHASES, errorMessage } from "../../lib/messages.js";

const NOTE_LIMIT = 2000;

export default function Workspace({ token, pendingNote, monitor, lastCheck, onSave, busy, onRestricted }) {
  const [draft, setDraft] = useState("");
  const [savedNote, setSavedNote] = useState(null);
  const [saved, setSaved] = useState(false);
  const [error, setError] = useState("");
  const loaded = savedNote !== null;

  useEffect(() => {
    const controller = new AbortController();
    cadence(token, "/note", { signal: controller.signal })
      .then((reply) => {
        const pending = pendingNote.current;
        setDraft(pending?.base === reply.note ? pending.text : reply.note);
        if (pending?.base !== reply.note) pendingNote.current = null;
        setSavedNote(reply.note);
      })
      .catch((reason) => {
        if (controller.signal.aborted) return;
        if (reason.code === "session_step_up_required") onRestricted();
        else setError(errorMessage(reason));
      });
    return () => controller.abort();
  }, [token, pendingNote, onRestricted]);

  const check = lastCheck && CHECKS[lastCheck.observation];
  return (
    <div className="cx-workbench">
      <section className="cx-status" data-phase={monitor.phase} aria-labelledby="status-title">
        <div className="cx-status-state">
          <span className="cx-phase-light" aria-hidden="true" />
          <h2 id="status-title">{PHASES[monitor.phase] ?? PHASES.ready}</h2>
        </div>
        <SignalBoard phase={monitor.phase} signal={monitor.signal} />
        <p className="cx-status-last" data-tone={check?.tone} role="status">
          {check ? <><strong>Last check:</strong> {check.text}</> : "Waiting for the first result"}
        </p>
      </section>

      <section className="cx-note" aria-labelledby="note-title">
        <div className="cx-note-heading">
          <h2 id="note-title"><label htmlFor="cadence-note">Your note</label></h2>
          <span className="cx-note-count">{draft.length.toLocaleString()} / {NOTE_LIMIT.toLocaleString()}</span>
        </div>
        <textarea id="cadence-note" rows={8} maxLength={NOTE_LIMIT} autoComplete="off" value={draft}
          disabled={!loaded || busy} placeholder="A to-do list, a thought, anything worth keeping"
          onChange={(event) => {
            setSaved(false);
            const text = event.target.value;
            pendingNote.current = text === savedNote ? null : { base: savedNote, text };
            setDraft(text);
          }} />
        <div className="cx-note-footer">
          <span className="cx-note-feedback" role="status">
            {saved ? "Saved." : loaded && draft !== savedNote ? "Unsaved changes" : ""}
          </span>
          <Button variant="primary" className="cx-button--save" disabled={!loaded || busy} onClick={async () => {
            setError("");
            setSaved(false);
            if (await onSave(draft)) {
              pendingNote.current = null;
              setSavedNote(draft);
              setSaved(true);
            }
          }}>
            {busy ? "Saving" : "Save note"}
          </Button>
        </div>
        {error && <p role="alert" className="cx-notice cx-notice--warn">{error}</p>}
      </section>
    </div>
  );
}
