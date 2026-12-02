import { useEffect, useRef, useState } from "react";
import RhythmPlot from "./RhythmPlot.jsx";
import { playTick, tickEnabled, unlockTick } from "./metronomeAudio.js";

const labels = { ready: "Waiting for input", collecting: "Recording", checking: "Comparing",
  hidden: "Paused in background", retrying: "Reconnecting", off: "Capture off" };

function tempo(notes) {
  const recent = (notes ?? []).slice(-9);
  const intervals = recent.slice(1).map((note, index) => note.start_ms - recent[index].start_ms)
    .filter((gap) => gap >= 70 && gap <= 1500);
  if (intervals.length < 2) return 0;
  return Math.round(60000 * intervals.length / intervals.reduce((sum, gap) => sum + gap, 0));
}

function Meter({ label, value, count, unit, kind }) {
  return <div className="cx-signal-meter" data-kind={kind}>
    <div><strong>{label}</strong><span>{count} {unit}{count === 1 ? "" : "s"}</span></div>
    <progress aria-label={`Usable ${label.toLowerCase()} activity`} max={100} value={value} />
  </div>;
}

export default function SignalBoard({ phase, signal }) {
  const [snapshot, setSnapshot] = useState(null);
  useEffect(() => {
    if (phase === "off" || phase === "hidden") {
      setSnapshot(null);
      return;
    }
    if (phase !== "collecting" && phase !== "checking") return;
    const sample = () => {
      const current = signal();
      if (Number.isFinite(current?.windowStart)) setSnapshot(current);
    };
    sample();
    if (phase === "checking") return;
    const timer = setInterval(sample, 100);
    return () => clearInterval(timer);
  }, [phase, signal]);

  const collecting = phase === "collecting";
  const bpm = collecting ? tempo(snapshot?.notes) : 0;
  const ticking = bpm > 0 && (snapshot?.elapsedMs - snapshot?.notes.at(-1)?.start_ms) < 1700;
  const period = useRef(0);
  period.current = bpm ? 60000 / bpm : 0;
  useEffect(() => {
    if (!tickEnabled()) return;
    window.addEventListener("pointerdown", unlockTick, { once: true });
    window.addEventListener("keydown", unlockTick, { once: true });
    return () => {
      window.removeEventListener("pointerdown", unlockTick);
      window.removeEventListener("keydown", unlockTick);
    };
  }, []);
  useEffect(() => {
    if (!ticking || !tickEnabled()) return;
    let timer;
    function next() {
      playTick();
      timer = setTimeout(next, Math.max(70, period.current));
    }
    next();
    return () => clearTimeout(timer);
  }, [ticking]);
  const title = collecting ? "Live staff" : phase === "checking" ? "Recorded staff"
    : snapshot ? "Previous staff" : "Live staff";
  const countdown = collecting && snapshot?.durationMs ? `${snapshot.secondsLeft}s left` : null;
  return (
    <div className="cx-signal-board" data-phase={phase}>
      <div className="cx-signal-heading">
        <strong>{title}</strong>
        <span className="cx-signal-timer" role={countdown ? "timer" : undefined}>{countdown ?? labels[phase]}</span>
      </div>
      <RhythmPlot notes={snapshot?.notes} baton={snapshot?.baton} duration={snapshot?.durationMs}
        progress={collecting ? snapshot?.elapsedMs / snapshot?.durationMs : undefined} />
      <div className="score-tempo">
        <i className="score-pendulum" data-ticking={ticking || undefined}
          style={bpm ? { "--beat": `${120000 / bpm}ms` } : undefined} aria-hidden="true" />
        <span>{ticking ? `Approx. ${bpm} keys/min` : "Tempo · waiting for a steady interval"}</span>
      </div>
      <div className="cx-signal-meters" aria-live="off">
        <Meter label="Typing" kind="keyboard" value={snapshot?.typing ?? 0} count={snapshot?.keyPairs ?? 0} unit="key pair" />
        <Meter label="Pointer" kind="pointer" value={snapshot?.movement ?? 0} count={snapshot?.pointerMoves ?? 0} unit="movement" />
      </div>
    </div>
  );
}
