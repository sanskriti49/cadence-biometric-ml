import { memo, useEffect, useRef, useState } from "react";
import { HEIGHT, PALETTE, paint } from "./sprites.js";
import "./critters.css";

const painted = new Map();
function pathsFor(pose) {
  const id = JSON.stringify(pose);
  if (!painted.has(id)) painted.set(id, Object.entries(paint(pose)));
  return painted.get(id);
}

// An uneven beat, in milliseconds, like real typing.
const BEATS = [170, 120, 210, 140, 160, 260];
const still = () => matchMedia("(prefers-reduced-motion: reduce)").matches;

/**
 * A pixel character. `busy` makes it type by itself, `up` sets which paw is raised (0 or 1).
 * It is decoration, so screen readers skip it: the text next to it always says the same thing.
 */
function Critter({ who, mood = "calm", up = null, typing = false, busy = false, extra = null, className = "" }) {
  const box = useRef(null);
  const [visible, setVisible] = useState(false);
  const [blinking, setBlinking] = useState(false);
  const [beat, setBeat] = useState(0);

  useEffect(() => {
    const observer = new IntersectionObserver(([entry]) => setVisible(entry.isIntersecting));
    observer.observe(box.current);
    return () => observer.disconnect();
  }, []);

  useEffect(() => {
    if (!visible || mood !== "calm" || still()) return;
    let timer;
    const wait = () => { timer = setTimeout(() => { setBlinking(true); timer = setTimeout(() => { setBlinking(false); wait(); }, 140); }, 2200 + Math.random() * 3200); };
    wait();
    return () => { clearTimeout(timer); setBlinking(false); };
  }, [visible, mood]);

  useEffect(() => {
    if (!visible || !busy || still()) return;
    const timer = setTimeout(() => setBeat(beat + 1), BEATS[beat % BEATS.length]);
    return () => clearTimeout(timer);
  }, [visible, busy, beat]);

  const paw = busy ? beat % 2 : up;
  return (
    <svg ref={box} className={`critter ${className}`.trim()} data-who={who} data-seated={typing || busy || undefined}
      viewBox={`-1 -1 26 ${HEIGHT + 2}`}
      shapeRendering="crispEdges" aria-hidden="true" focusable="false">
      {pathsFor({ who, mood: blinking && mood === "calm" ? "blink" : mood, up: paw, typing: typing || busy, extra })
        .map(([color, d]) => <path key={color} d={d} fill={color === "edge" ? "var(--critter-edge, transparent)" : PALETTE[color]} />)}
    </svg>
  );
}

export default memo(Critter);
