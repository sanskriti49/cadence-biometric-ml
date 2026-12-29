import { useEffect, useRef, useState } from "react";
import Critter from "../critters/Critter.jsx";

// Hold times in milliseconds, for bars nobody has typed yet.
const PATTERN = [90, 60, 130, 70, 110, 55, 150, 80, 60, 120, 75, 95, 140, 60, 85, 115, 65, 100, 135, 70, 90, 60, 125, 80];

/**
 * Tap prints a bar for each key pressed in the username field, as wide as the key was held.
 * It shuts its eyes for password fields: their keys are never timed or counted.
 */
export default function AccessStage({ busy }) {
  const [holds, setHolds] = useState([]);
  const [secret, setSecret] = useState(false);
  const [presses, setPresses] = useState(0);
  const down = useRef(new Map());

  useEffect(() => {
    const isPassword = (target) => target?.autocomplete?.includes("password") ?? false;
    const focus = (event) => setSecret(isPassword(event.target));
    const press = (event) => {
      if (event.repeat || event.target?.name !== "username" || event.key === "Tab" || event.key === "Enter") return;
      down.current.set(event.code, event.timeStamp);
      setPresses((count) => count + 1);
    };
    const release = (event) => {
      const start = down.current.get(event.code);
      if (!down.current.delete(event.code)) return;
      const held = Math.min(220, Math.max(45, event.timeStamp - start));
      setHolds((current) => [...current, held].slice(-PATTERN.length));
    };
    document.addEventListener("focusin", focus);
    document.addEventListener("keydown", press);
    document.addEventListener("keyup", release);
    return () => {
      document.removeEventListener("focusin", focus);
      document.removeEventListener("keydown", press);
      document.removeEventListener("keyup", release);
    };
  }, []);

  return (
    <figure className="access-stage">
      <div className="access-strip" aria-hidden="true">
        {PATTERN.map((width, index) => (
          <i key={index} data-typed={index < holds.length || undefined} style={{ flexGrow: holds[index] ?? width }} />
        ))}
      </div>
      <Critter who="tap" typing busy={busy} mood={secret && !busy ? "blink" : "calm"} up={presses ? presses % 2 : null} />
      <figcaption>
        {secret ? "Tap shuts its eyes for passwords."
          : holds.length ? "Your rhythm. Nobody else types quite like this." : "Type your username and watch your rhythm appear."}
      </figcaption>
    </figure>
  );
}
