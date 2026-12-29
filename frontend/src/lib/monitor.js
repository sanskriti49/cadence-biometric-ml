import { createTimingCapture, isTypingEvent } from "./browserTiming.js";

export const MIN_FLUSH_MS = 2500;


export function isPrivateTarget(target) {
  return Boolean(target?.closest?.('input[type="password"], [data-cadence-private]'));
}

export function viewportPoint(event, view = globalThis) {
  const scale = Math.max(view.innerWidth || 0, view.innerHeight || 0);
  if (!scale) return null;
  return { x: event.clientX / scale, y: event.clientY / scale };
}


export function createMonitor({ durationMs, requestTicket, submit, onPhase = () => {}, onResult = () => {},
  onError = () => {}, submitOnHide = false, target = globalThis.document, view = globalThis }) {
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
      // Switching tabs must not be a way to throw away a live check.
      if (submitOnHide && active && (!active.collecting || performance.now() - active.started >= MIN_FLUSH_MS)) {
        if (active.collecting) close(active);
      } else discard();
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
