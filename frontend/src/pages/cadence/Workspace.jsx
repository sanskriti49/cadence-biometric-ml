import { useEffect, useState } from "react";
import { Link } from "react-router";
import { cadence } from "../../api.js";
import Button from "../../components/Button.jsx";
import SignalBoard from "../../components/SignalBoard.jsx";
import { CHECKS, PHASES, errorMessage } from "../../lib/messages.js";
import SessionLog from "./SessionLog.jsx";
import VerdictMeasure from "./VerdictMeasure.jsx";

const NOTE_LIMIT = 2000;
const phaseNotes = {
  ready: "Type or move your pointer to start a window.",
  collecting: "The trace shows activity captured in this tab.",
  checking: "Waiting for the server to compare this window with your saved rhythm.",
  hidden: "Capture resumes when you return to this tab.",
  retrying: "Cadence will retry when you use the page again.",
  off: "Open your session to start recording rhythm.",
};

function comparedSignals(check) {
  if (!check?.modalities) return "";
  return [["keyboard", "typing"], ["pointer", "pointer"]]
    .filter(([key]) => Object.hasOwn(check.modalities, key))
    .map(([, label]) => label)
    .join(" and ");
}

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
        if (controller.signal.aborted) return;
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
  const phase = monitor.phase;
  const evidence = lastCheck?.quality;
  const compared = comparedSignals(lastCheck);
  return (
    <>
      <div className="cx-workbench">
        <section className="cx-status" data-phase={phase} aria-labelledby="status-title">
          <header className="cx-monitor-heading">
            <p className="cx-monitor-label">Rhythm monitor</p>
            <div role="status">
              <div className="cx-status-state">
                <span className="cx-phase-light" aria-hidden="true" />
                <h2 id="status-title">{PHASES[phase] ?? PHASES.ready}</h2>
              </div>
              <p className="cx-monitor-detail">{phaseNotes[phase]}</p>
            </div>
          </header>
          <SignalBoard phase={phase} signal={monitor.signal} />
          <div className="cx-status-last" data-tone={check?.tone} role="status">
            <p className="cx-check-title">
              {check ? <><strong>Last check:</strong> {check.text}</> : "The next comparison will appear here."}
            </p>
            {evidence && (
              <p className="cx-check-inputs">
                {evidence.key_pairs} key pairs · {evidence.pointer_moves} pointer moves
              </p>
            )}
            {compared && <p className="cx-check-inputs">Compared {compared} with your saved rhythm.</p>}
            {lastCheck && <VerdictMeasure verdict={lastCheck} />}
            {lastCheck?.observation === "insufficient" && (
              <p className="cx-check-inputs">Try typing a few lines or using your pointer normally for another window.</p>
            )}
          </div>
        </section>

        <section className="cx-note" aria-labelledby="note-title">
          <div className="cx-note-heading">
            <h2 id="note-title"><label htmlFor="cadence-note">Your note</label></h2>
            <span className="cx-note-count">{draft.length.toLocaleString()} / {NOTE_LIMIT.toLocaleString()}</span>
          </div>
          <textarea id="cadence-note" rows={8} maxLength={NOTE_LIMIT} autoComplete="off" value={draft}
            disabled={!loaded || busy} placeholder="What are you working on today?" aria-describedby="cadence-note-help"
            onChange={(event) => {
              setSaved(false);
              const text = event.target.value;
              pendingNote.current = text === savedNote ? null : { base: savedNote, text };
              setDraft(text);
            }} />
          <div className="cx-note-footer">
            <span className="cx-note-feedback" role="status">
              {saved ? "Saved." : loaded && draft !== savedNote ? "Unsaved changes" : !loaded && !error ? "Opening your note…" : ""}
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
          <p id="cadence-note-help" className="cx-note-help">Your note is saved separately from rhythm checks. Saving may ask for your passkey.</p>
          {error && <p role="alert" className="cx-notice cx-notice--warn">{error}</p>}
        </section>
      </div>
      <SessionLog token={token} lastCheck={lastCheck} />
      <p className="cx-session-guide">
        <Link to="/guide" target="_blank" rel="noopener" aria-label="How to read a rhythm check (opens in a new tab)">
          How to read a rhythm check <span aria-hidden="true">↗</span>
        </Link>
      </p>
    </>
  );
}
