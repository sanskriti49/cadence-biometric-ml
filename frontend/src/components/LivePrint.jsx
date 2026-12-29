import { useEffect, useRef, useState } from "react";

const THINNEST_MS = 45, GAP_MS = 22, LIFTED_MS = 260, SHORTEST_STROKE = 4;
const at = (value) => value.toFixed(0);

// Fast typists press the next key before letting go, so a bar stops just short of the next one.
const barsFor = (notes) => notes.map(({ start_ms: start, end_ms: end }, index) => {
  const room = (notes[index + 1]?.start_ms ?? Infinity) - start - GAP_MS;
  return `M${at(start)} 0h${at(Math.max(18, Math.min(room, Math.max(THINNEST_MS, end - start))))}V100H${at(start)}z`;
}).join("");

/** The mouse as one moving line: up and down on screen is up and down here. A pause lifts the pen, and a nudge too short to read is left out. */
function trailFor(baton) {
  const strokes = [];
  baton.forEach((point, index) => {
    if (index > 0 && point.at_ms - baton[index - 1].at_ms < LIFTED_MS) strokes.at(-1).push(point);
    else strokes.push([point]);
  });
  return strokes.filter((stroke) => stroke.length >= SHORTEST_STROKE)
    .map((stroke) => `M${stroke.map(({ at_ms: time, y }) => `${at(time)} ${at(8 + y * 84)}`).join("L")}`).join("");
}

/**
 * Your rhythm as it happens. Each key press leaves a bar as wide as you held it, and the mouse draws a line.
 * A rider (Tap) crosses the strip once per check with everything printed behind it. Drawn from timing alone,
 * so it can't show which keys were pressed.
 */
export default function LivePrint({ phase, signal, seconds, countdown = "Checking in", children }) {
  const stage = useRef(null), bars = useRef(null), trail = useRef(null);
  const place = useRef(0);
  const [left, setLeft] = useState(null);
  const span = seconds * 1000;

  useEffect(() => {
    if (phase !== "collecting" && phase !== "checking") {
      setLeft(null);
      return;
    }
    const still = matchMedia("(prefers-reduced-motion: reduce)").matches;
    let frame = 0, notes, baton;
    const draw = () => {
      if (!stage.current) return;
      const now = signal();
      if (Number.isFinite(now?.windowStart)) {
        if (now.notes !== notes) bars.current.setAttribute("d", barsFor(notes = now.notes));
        if (now.baton !== baton) trail.current.setAttribute("d", trailFor(baton = now.baton));
        // The rider waits where the last check ended, then hurries back to the start of the new one.
        const goal = Math.min(1, now.elapsedMs / span), gap = goal - place.current;
        place.current = still || Math.abs(gap) < .004 ? goal : place.current + gap * .16;
        stage.current.style.setProperty("--go", place.current.toFixed(4));
        setLeft(now.secondsLeft);
      }
      if (phase === "collecting") frame = requestAnimationFrame(draw);
    };
    draw();
    return () => cancelAnimationFrame(frame);
  }, [phase, signal, span]);

  return (
    <figure className="live-print" data-phase={phase} data-ridden={children ? "" : undefined}>
      <div className="live-print-stage" ref={stage}>
        <svg viewBox={`0 0 ${span} 100`} preserveAspectRatio="none" aria-hidden="true">
          <path ref={bars} className="live-print-keys" />
          <path ref={trail} className="live-print-mouse" />
        </svg>
        <div className="live-print-rider">{children}</div>
      </div>
      <figcaption>
        <span>Bars are key presses. The line is your mouse.</span>
        {left !== null && <span role="timer" aria-live="off">{phase === "checking" ? "Checking" : `${countdown} ${left}s`}</span>}
      </figcaption>
    </figure>
  );
}
