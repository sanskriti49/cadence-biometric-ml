import { createTimingCapture, isTypingEvent } from "./browserTiming.js";

export const MIN_FLUSH_MS = 2500;

/* Fields whose keystroke timing must never be captured. */
export function isPrivateTarget(target) {
  return Boolean(target?.closest?.('input[type="password"], [data-cadence-private]'));
}

export function viewportPoint(event, view = globalThis) {
  const scale = Math.max(view.innerWidth || 0, view.innerHeight || 0);
  if (!scale) return null;
  return { x: event.clientX / scale, y: event.clientY / scale };
}

/*
 * Page-wide behavioral windows, the same way during enrollment and monitoring.
 * A window starts at the first input event, asks the server for a single-use
 * ticket, and closes after `durationMs` (or earlier via flush()). Only key
 * down/up times and pointer positions are kept; never which key was pressed.
 */
export function createMonitor({ durationMs, requestTicket, submit, onPhase = () => {}, onResult = () => {},
  onError = () => {}, target = globalThis.document, view = globalThis }) {
  let active = null;
  let enabled = false;
  let phase = "off";
  let retryUntil = 0;

  const setPhase = (next) => {
    if (next !== phase) {
      phase = next;
      onPhase(next);
    }
  };

  function discard() {
    if (!active) return;
    clearTimeout(active.timer);
    active.abort.abort();
    active = null;
  }

  function begin() {
    if (!enabled || active || target.hidden || Date.now() < retryUntil) return null;
    const started = performance.now();
    const frame = { capture: createTimingCapture(started, durationMs), started, abort: new AbortController(),
      collecting: true, ticket: null, untrusted: 0 };
    active = frame;
    frame.ticket = requestTicket(frame.abort.signal).catch((error) => {
      if (active === frame) {
        discard();
        retryUntil = Date.now() + 5000;
        setPhase("retrying");
        onError(error);
      }
      return null;
    });
    frame.timer = setTimeout(() => close(frame), durationMs);
    setPhase("collecting");
    return frame;
  }

  async function close(frame) {
    if (active !== frame || !frame.collecting) return null;
    frame.collecting = false;
    frame.closedAt = performance.now();
    clearTimeout(frame.timer);
    setPhase("checking");
    // Script-dispatched input is never recorded, only counted. The server treats a non-zero
    // count as suspicious; a zero count proves nothing, since any client can send it.
    const recording = { ...frame.capture.finish(), untrusted_events: frame.untrusted };
    try {
      const ticket = await frame.ticket;
      if (!ticket || active !== frame) return null;
      const result = await submit(ticket, recording, frame.abort.signal);
      if (active === frame) onResult(result);
      return result;
    } catch (error) {
      if (active === frame && error?.name !== "AbortError" && error?.code !== "cancelled") onError(error);
      return null;
    } finally {
      if (active === frame) {
        active = null;
        setPhase(enabled ? (target.hidden ? "hidden" : "ready") : "off");
      }
    }
  }

  function current() {
    if (active?.collecting) return active;
    return begin();
  }

  function untrusted(event) {
    if (event.isTrusted === false && active?.collecting) active.untrusted += 1;
  }

  function keyDown(event) {
    untrusted(event);
    if (!isTypingEvent(event) || isPrivateTarget(event.target)) return;
    current()?.capture.keyDown(event.code, performance.now());
  }

  function keyUp(event) {
    untrusted(event);
    if (!isTypingEvent(event) || isPrivateTarget(event.target)) return;
    if (active?.collecting) active.capture.keyUp(event.code, performance.now());
  }

  function pointer(event) {
    untrusted(event);
    if (!event.isTrusted || event.pointerType === "touch") return;
    const point = viewportPoint(event, view);
    if (!point) return;
    current()?.capture.pointer(event.type === "pointerdown" ? "press" : "move", point.x, point.y, performance.now());
  }

  function visibility() {
    if (target.hidden) {
      discard();
      if (enabled) setPhase("hidden");
    } else if (enabled && !active) setPhase("ready");
  }

  function blur() {
    active?.capture.clearHeld();
  }

  const listeners = [["keydown", keyDown], ["keyup", keyUp], ["pointermove", pointer], ["pointerdown", pointer],
    ["visibilitychange", visibility]];
  for (const [name, handler] of listeners) target.addEventListener(name, handler, true);
  view.addEventListener?.("blur", blur);

  return {
    start() {
      enabled = true;
      setPhase(target.hidden ? "hidden" : "ready");
    },
    stop() {
      enabled = false;
      discard();
      setPhase("off");
    },
    /* Close the current window early (for example before saving). Returns the check result or null. */
    flush() {
      if (!active?.collecting || performance.now() - active.started < MIN_FLUSH_MS) return Promise.resolve(null);
      return close(active);
    },
    signal() {
      if (!active) return null;
      const elapsedMs = Math.min(durationMs, (active.closedAt ?? performance.now()) - active.started);
      return { ...active.capture.signalProgress(), ...active.capture.visualSample(), windowStart: active.started, elapsedMs, durationMs,
        secondsLeft: Math.ceil((durationMs - elapsedMs) / 1000) };
    },
    phase: () => phase,
    destroy() {
      enabled = false;
      discard();
      for (const [name, handler] of listeners) target.removeEventListener(name, handler, true);
      view.removeEventListener?.("blur", blur);
    },
  };
}
