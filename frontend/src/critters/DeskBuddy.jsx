import { useEffect, useRef, useState } from "react";
import Critter from "./Critter.jsx";

const NAP_MS = 45_000;

/**
 * Tap sits on the note and mirrors what the monitor already says: it types when you type, naps when you
 * stop, and looks worried after a check that didn't match. It only counts key presses, never which keys.
 */
export default function DeskBuddy({ phase, observation }) {
  const [presses, setPresses] = useState(0);
  const [resting, setResting] = useState(true);
  const [napping, setNapping] = useState(false);
  const timers = useRef([]);

  useEffect(() => {
    function settle() {
      timers.current.forEach(clearTimeout);
      timers.current = [setTimeout(() => setResting(true), 500), setTimeout(() => setNapping(true), NAP_MS)];
    }
    function wake() {
      setNapping(false);
      settle();
    }
    function press(event) {
      if (event.repeat || event.target?.id !== "cadence-note") return;
      setPresses((count) => count + 1);
      setResting(false);
      wake();
    }
    settle();
    document.addEventListener("keydown", press);
    document.addEventListener("pointermove", wake);
    return () => {
      timers.current.forEach(clearTimeout);
      document.removeEventListener("keydown", press);
      document.removeEventListener("pointermove", wake);
    };
  }, []);

  const asleep = phase === "hidden" || (napping && resting);
  const worried = observation === "suspicious";
  const mood = asleep ? "asleep" : worried ? "worried" : observation === "genuine_like" ? "happy" : "calm";
  return (
    <Critter who="tap" className="desk-buddy" typing up={resting ? null : presses % 2} mood={mood}
      extra={asleep ? "snooze" : worried ? "alarm" : null} />
  );
}
