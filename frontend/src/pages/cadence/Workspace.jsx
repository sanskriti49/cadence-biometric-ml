import { useEffect, useState } from "react";
import { Link } from "react-router";
import { cadence } from "../../api.js";
import Button from "../../components/Button.jsx";
import OutcomeBadge from "../../components/OutcomeBadge.jsx";
import LivePrint from "../../components/LivePrint.jsx";
import SignalBoard from "../../components/SignalBoard.jsx";
import { errorMessage } from "../../lib/messages.js";
import { OUTCOMES } from "../../lib/outcomes.js";
import DeskBuddy from "../../critters/DeskBuddy.jsx";
import VerdictMeasure from "./VerdictMeasure.jsx";

const NOTE_LIMIT = 2000;
const checkTime = new Intl.DateTimeFormat(undefined, { timeStyle: "medium" });
const USUAL = (seconds) => `Work as usual. Cadence checks your rhythm every ${seconds} seconds.`;

/** What Cadence thinks right now, in plain words. One odd check is never treated as proof. */
function verdict(phase, observation, seconds) {
  if (phase === "hidden") return ["Paused while you’re away.", "It carries on when you come back to this tab."];
  if (phase === "retrying") return ["Reconnecting.", "Your note is safe here. Cadence will try again as you work."];
  if (observation === "suspicious") return ["That one was different.", "One odd check is fine. A few more and Cadence locks until you use your passkey."];
  if (observation === "genuine_like") return ["That’s you.", USUAL(seconds)];
  if (observation === "insufficient") return ["Keep going.", "That stretch was too quiet to check."];
  if (observation === "uncertain") return ["Hard to tell.", "Nothing to worry about. The next check will help."];
  return ["Just start typing.", USUAL(seconds)];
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
        <h2 id="latest-check-title">Last check</h2>

        <Link to="/activity">All activity</Link>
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
          : "Your first check will show up here."}</p>}

      </div>

      {outcome && <VerdictMeasure verdict={latest} compact />}
    </section>

  );
}

export default function Workspace({ token, seconds, pendingNote, monitor, lastCheck, onSave, busy, onRestricted }) {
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

  const { phase } = monitor;
  const observation = lastCheck?.observation;
  const [title, detail] = verdict(phase, observation, seconds);
  return (
    <>
      <section className="desk-live" aria-labelledby="status-title">
        <header className="hero">
          <div role="status">
            <h1 id="status-title">{title}</h1>
          </div>
          <p>{detail}</p>
        </header>
        <LivePrint phase={phase} signal={monitor.signal} seconds={seconds}>
          <DeskBuddy phase={phase} observation={observation} />
        </LivePrint>
      </section>

      <div className="desk">
        <section className="cx-note" aria-labelledby="note-title">
          <h2 id="note-title"><label htmlFor="cadence-note">Your note</label></h2>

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
              {saved && savedNote === draft ? "Saved." : loaded && draft !== savedNote ? "Unsaved changes" : !loaded && !error ? "Opening your note…" : ""}
            </span>
            {draft.length > NOTE_LIMIT * .8 && <span className="cx-note-count">{(NOTE_LIMIT - draft.length).toLocaleString()} characters left</span>}

            <Button variant="primary" className="cx-button--save" disabled={!loaded || busy || draft === savedNote} onClick={async () => {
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

          <p id="cadence-note-help" className="cx-note-help">Nothing you write leaves this page until you save. Saving asks for your passkey.</p>

          {error && <p role="alert" className="cx-notice cx-notice--warn">{error}</p>}

        </section>

        <aside className="desk-side">
          <LatestCheck token={token} lastCheck={lastCheck} />
          <details className="desk-details">
            <summary>See the details</summary>
            <SignalBoard phase={phase} signal={monitor.signal} receipt={monitor.receipt} />
            <Link to="/guide" target="_blank" rel="noopener" aria-label="How to read a check (opens in a new tab)">
              How to read a check <span aria-hidden="true">↗</span>
            </Link>
          </details>
        </aside>
      </div>
    </>
  );
}
