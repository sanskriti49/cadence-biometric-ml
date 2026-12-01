import { useEffect, useState } from "react";
import RhythmPlot, { TRACE_LENGTH } from "./RhythmPlot.jsx";

function recordSample(previous, sample) {
  const sameWindow = previous?.windowStart === sample.windowStart;
  const keyboard = sameWindow ? [...previous.keyboard] : Array(TRACE_LENGTH).fill(0);
  const pointer = sameWindow ? [...previous.pointer] : Array(TRACE_LENGTH).fill(0);
  const progress = Math.min(1, sample.elapsedMs / sample.durationMs);
  const slot = Math.min(TRACE_LENGTH - 1, Math.floor(progress * TRACE_LENGTH));
  keyboard[slot] += sample.keyPairs - (sameWindow ? previous.keyPairs : 0);
  pointer[slot] += sample.pointerMoves - (sameWindow ? previous.pointerMoves : 0);
  return { ...sample, keyboard, pointer, progress };
}

const labels = {
  ready: "Waiting for activity",
  collecting: "Recording activity",
  checking: "Analyzing window",
  hidden: "Tab in background",
  retrying: "Reconnecting",
  off: "Waiting for activity",
};

function Meter({ label, value, count, unit, kind }) {
  return (
    <div className="cx-signal-meter" data-kind={kind}>
      <div><strong>{label}</strong><span>{count} {unit}{count === 1 ? "" : "s"}</span></div>
      <progress aria-label={`Usable ${label.toLowerCase()} activity`} max={100} value={value} />
    </div>
  );
}

export default function SignalBoard({ phase, signal }) {
  const [snapshot, setSnapshot] = useState(null);
  useEffect(() => {
    if (phase === "off" || phase === "hidden") {
      setSnapshot(null);
      return undefined;
    }
    if (phase !== "collecting" && phase !== "checking") return undefined;
    const sample = () => {
      const current = signal();
      if (current) setSnapshot((previous) => recordSample(previous, current));
    };
    sample();
    if (phase === "checking") return undefined;
    const timer = setInterval(sample, 120);
    return () => clearInterval(timer);
  }, [phase, signal]);

  const active = phase === "collecting" || phase === "checking";
  const countdown = phase === "collecting" && snapshot ? `${snapshot.secondsLeft}s left` : null;

  return (
    <div className="cx-signal-board" data-phase={phase}>
      <div className="cx-signal-heading">
        <strong>{active || !snapshot ? "Activity trace" : "Last activity trace"}</strong>
        <span className="cx-signal-timer" aria-live="off">{countdown ?? labels[phase]}</span>
      </div>
      <RhythmPlot keyboard={snapshot?.keyboard} pointer={snapshot?.pointer} progress={active ? snapshot?.progress : undefined} />
      <div className="cx-signal-meters" aria-live="off">
        <Meter label="Typing" kind="keyboard" value={snapshot?.typing ?? 0} count={snapshot?.keyPairs ?? 0} unit="keystroke" />
        <Meter label="Pointer" kind="pointer" value={snapshot?.movement ?? 0} count={snapshot?.pointerMoves ?? 0} unit="movement" />
      </div>
    </div>
  );
}
