import { useEffect, useState } from "react";
import { Link } from "react-router";
import { cadence } from "../../api.js";
import Button from "../../components/Button.jsx";
import OutcomeBadge from "../../components/OutcomeBadge.jsx";
import { HoldMarks, ScorePlate, ScoreStaff } from "../../components/ScorePlate.jsx";
import SignalBoard from "../../components/SignalBoard.jsx";
import { PHASES, errorMessage } from "../../lib/messages.js";
import { OUTCOMES } from "../../lib/outcomes.js";
import VerdictMeasure from "./VerdictMeasure.jsx";

const NOTE_LIMIT = 2000;
const checkTime = new Intl.DateTimeFormat(undefined, { timeStyle: "medium" });
const phaseNotes = {
  ready: "Type or move your pointer to start a window.",
  hidden: "Capture resumes when you return to this tab.",
  retrying: "Cadence will retry when you use the page again.",
  off: "Open your session to start recording rhythm.",
};

function NoteBoundary() {
  return (
    <figure className="cx-note-boundary">
      <ScorePlate viewBox="0 0 280 84">
        <path className="plate-strong plate-dash" d="M140 4v76" />
        <path className="plate-ink plate-stroke" d="M32 13h67l12 12v45H32zM99 13v12h12M44 31h42M44 43h54M44 55h33" />
        <ScoreStaff from={158} to={270} top={15} gap={10} />
        <HoldMarks marks={[[162, 31, 13], [183, 23, 17], [207, 39, 13], [228, 27, 12], [246, 35, 17]]} />
        <path className="plate-match plate-stroke" d="M159 68q14 9 28-1t29 1q15 7 26-1t26 0" />
      </ScorePlate>
      <figcaption>
        <span><strong>Note text</strong><span>Sent when you save.</span></span>
        <span><strong>Rhythm checks</strong><span>Use timing only.</span></span>
      </figcaption>
    </figure>
  );
}

function LatestCheck({ token, lastCheck }) {
  const [previous, setPrevious] = useState(null);
  const [failed, setFailed] = useState(false);
  useEffect(() => {
    if (lastCheck) return;
    const request = new AbortController();
    cadence(token, "/activity", { signal: request.signal })
      .then((history) => {
        if (!request.signal.aborted) {
          setPrevious(history?.checks?.[0] ?? null);
          setFailed(false);
        }
      })
      .catch(() => { if (!request.signal.aborted) setFailed(true); });
    return () => request.abort();
  }, [token, lastCheck]);

  const latest = lastCheck ?? previous;
  const outcome = OUTCOMES[latest?.observation];
  return (
    <section className="cx-status-last" aria-labelledby="latest-check-title">
      <div className="cx-latest-head">
        <h3 id="latest-check-title">Latest check</h3>
        <Link to="/activity">View all activity <span aria-hidden="true">↗</span></Link>
      </div>
      <div role="status" aria-live="polite">
        {outcome ? (
          <>
            <div className="cx-latest-outcome">
              <OutcomeBadge observation={latest.observation} />
              {latest.recorded_at && <time dateTime={latest.recorded_at}>
                {checkTime.format(new Date(latest.recorded_at))}
              </time>}
            </div>
            <p className="cx-check-inputs">{outcome.meaning}</p>
            {outcome.tone === "warn" && <p className="cx-check-inputs">{outcome.action}</p>}
          </>
        ) : <p className="cx-check-inputs">{failed
          ? "Couldn’t load your last check. New checks will still appear here."
          : "The next check will appear here."}</p>}
      </div>
      {outcome && <VerdictMeasure verdict={latest} compact />}
    </section>
  );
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

  const phase = monitor.phase;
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
              {phaseNotes[phase] && <p className="cx-monitor-detail">{phaseNotes[phase]}</p>}
            </div>
          </header>
          <SignalBoard phase={phase} signal={monitor.signal} receipt={monitor.receipt} />
          <LatestCheck token={token} lastCheck={lastCheck} />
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
          <NoteBoundary />
          <p id="cadence-note-help" className="cx-note-help">Saving may ask for your passkey.</p>
          {error && <p role="alert" className="cx-notice cx-notice--warn">{error}</p>}
        </section>
      </div>
      <p className="cx-session-guide">
        <Link to="/guide" target="_blank" rel="noopener" aria-label="How to read a rhythm check (opens in a new tab)">
          How to read a rhythm check <span aria-hidden="true">↗</span>
        </Link>
      </p>
    </>
  );
}
