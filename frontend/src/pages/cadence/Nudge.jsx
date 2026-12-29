import { useEffect, useState } from "react";

/** One short question or heads-up at the bottom of the screen, with its answers beside it. */
export function Nudge({ children, actions }) {
  return (
    <div className="nudge" role="status">
      <p>{children}</p>
      <div className="cx-actions">{actions}</div>
    </div>
  );
}

/** Seconds until a moment on this browser's clock, or null while it is further away than `within`. */
export function useCountdown(deadline, within) {
  const [left, setLeft] = useState(null);
  useEffect(() => {
    if (!deadline) {
      setLeft(null);
      return undefined;
    }
    const tick = () => {
      const seconds = Math.max(0, Math.round((deadline - Date.now()) / 1000));
      setLeft(seconds <= within ? seconds : null);
    };
    tick();
    const timer = setInterval(tick, 1000);
    return () => clearInterval(timer);
  }, [deadline, within]);
  return left;
}
