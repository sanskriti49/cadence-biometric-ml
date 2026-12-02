import { useEffect, useRef, useState } from "react";
import { cadence } from "../../api.js";
import Button from "../../components/Button.jsx";
import { ScorePlate, ScoreStaff } from "../../components/ScorePlate.jsx";
import EditorialArt from "../../components/EditorialArt.jsx";
import SignalBoard from "../../components/SignalBoard.jsx";
import useMonitor from "../../hooks/useMonitor.js";
import { errorMessage } from "../../lib/messages.js";
import "./setup.css";

const prompts = [
  "Describe a quiet place you know well.",
  "Tell someone how to make your favourite snack.",
  "Write a few lines about the best part of your week.",
  "Describe an object on your desk and where it came from.",
];

function SampleTrack({ name, kind, count, needed, description }) {
  const collected = Math.min(count, needed);
  const step = 192 / needed;

  return (
    <div className="setup-sample-track" data-kind={kind}>
      <div className="setup-sample-label">
        <strong>{name}</strong>
        <span>{collected} / {needed}</span>
      </div>
      <progress className="sr-only" max={needed} value={collected} aria-label={name + " samples"} />
      <ScorePlate viewBox="0 0 220 64" className="setup-sample-score">
        <ScoreStaff from={8} to={212} top={12} gap={10} />
        {Array.from({ length: needed }, (_, index) => {
          const x = 14 + step * index;
          const filled = index < collected;
          return kind === "keyboard"
            ? <rect key={index} className="setup-sample-note" data-filled={filled} x={x} y={17 + (index % 3) * 10}
                rx="2" width={Math.min(step * .65, 27)} height="10" />
            : <circle key={index} className="setup-sample-note" data-filled={filled} cx={x + step / 3}
                cy={index % 2 ? 25 : 38} r={Math.min(step * .3, 6)} />;
        })}
      </ScorePlate>
      <small>{description}</small>
    </div>
  );
}

/* Learn the user's rhythm from the same kind of free writing Cadence later watches. */
export default function Teach({ token, status, busy, onSave, onCancel }) {
  const [stage, setStage] = useState("intro");
  const [samples, setSamples] = useState([]);
  const [counts, setCounts] = useState({ keyboard: 0, pointer: 0 });
  const [hint, setHint] = useState("");
  const [prompt, setPrompt] = useState(0);
  const input = useRef(null);
  const { minimum_per_input: needed = 5, maximum } = status.enrollment_windows;
  const enoughTyping = counts.keyboard >= needed;
  const enoughPointer = counts.pointer >= needed;
  const done = (enoughTyping && enoughPointer) || samples.length >= maximum;
  const monitor = useMonitor({
    enabled: stage === "practicing" && !done && !busy,
    durationMs: status.window_seconds * 1000,
    requestTicket: async () => "local",
    submit: async (_, recording, signal) => ({
      recording,
      quality: await cadence(token, "/enrollment/sample", { body: { recording, consent: true }, signal }),
    }),
    onResult: ({ recording, quality }) => {
      const adds = (quality.keyboard && !enoughTyping) || (quality.pointer && !enoughPointer);
      if (!adds) {
        setHint(!enoughTyping
          ? "Keep typing at your usual pace. Cadence is waiting for a window with enough key timing."
          : "Try moving the pointer over the page the way you normally would.");
        return;
      }
      setHint("");
      setSamples((rows) => [...rows, recording]);
      setCounts((current) => ({
        keyboard: current.keyboard + Number(quality.keyboard),
        pointer: current.pointer + Number(quality.pointer),
      }));
    },
    onError: (error) => setHint(errorMessage(error)),
  });

  useEffect(() => {
    if (stage === "practicing") input.current?.focus();
  }, [stage]);

  return (
    <section className="cx-panel cx-teach setup-card" aria-labelledby="teach-title">
      <header className="setup-card-heading">
        <h2 id="teach-title">{status.revision ? "Teach Cadence your rhythm again" : "Teach Cadence your rhythm"}</h2>
        <p>Write at your usual pace. A mark fills when a practice window provides a usable sample.</p>
      </header>

      <div className="setup-sample-tracks" role="group" aria-label="Practice sample counts">
        <SampleTrack name="Typing" kind="keyboard" count={counts.keyboard} needed={needed}
          description={enoughTyping ? "Ready to save" : "Required to save your rhythm"} />
        <SampleTrack name="Pointer" kind="pointer" count={counts.pointer} needed={needed}
          description={enoughPointer ? "Ready to save" : "Optional second signal"} />
      </div>

      {stage === "intro" ? (
        <>
          <div className="setup-prompt">
            <EditorialArt className="setup-prompt-art" scene="home-learn" />
            <div>
              <p className="setup-label">Practice prompt</p>
              <p className="setup-prompt-text" aria-live="polite">{prompts[prompt]}</p>
            </div>
            <Button onClick={() => setPrompt((current) => (current + 1) % prompts.length)}>Another prompt</Button>
          </div>
          <p className="setup-footnote">
            Practice sends timing and pointer movement. Your draft stays here.
          </p>
          <div className="cx-actions">
            <Button variant="primary" disabled={busy} onClick={() => setStage("practicing")}>Agree and start</Button>
            {onCancel && <Button onClick={onCancel}>Cancel</Button>}
          </div>
        </>
      ) : (
        <div className="setup-practice">
          <label className="cx-field">
            <span>Write here (this text is not saved)</span>
            <textarea ref={input} rows={6} autoComplete="off" spellCheck={false} disabled={busy || stage === "paused"}
              placeholder={prompts[prompt]} />
          </label>
          {!done && stage === "practicing" && <SignalBoard phase={monitor.phase} signal={monitor.signal} receipt={monitor.receipt} practice />}
          {stage === "paused" && <p className="setup-footnote" role="status">Practice paused. You can resume with the samples you’ve collected.</p>}
          {hint && stage === "practicing" && !done && <p className="setup-footnote" role="status">{hint}</p>}
          {enoughTyping && !done && stage === "practicing" && (
            <p className="setup-footnote">Typing is ready. Save now, or keep moving your pointer to add a second signal.</p>
          )}
          {done && enoughTyping && (
            <p className="setup-footnote" role="status">That’s enough to learn your rhythm. Confirm with your passkey to finish.</p>
          )}
          <div className="cx-actions">
            <Button variant="primary" disabled={!enoughTyping || busy} onClick={() => onSave(samples)}>
              {busy ? "Waiting for your passkey" : "Save with passkey"}
            </Button>
            {!done && (
              <Button disabled={busy} onClick={() => setStage(stage === "paused" ? "practicing" : "paused")}>
                {stage === "paused" ? "Resume practice" : "Pause practice"}
              </Button>
            )}
            {onCancel && <Button disabled={busy} onClick={onCancel}>Cancel</Button>}
          </div>
        </div>
      )}
    </section>
  );
}
