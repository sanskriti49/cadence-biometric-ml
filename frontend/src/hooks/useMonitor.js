import { useCallback, useEffect, useRef, useState } from "react";
import { createMonitor } from "../lib/monitor.js";

/* React wrapper around the page-wide monitor. Callbacks may change between renders. */
export default function useMonitor({ enabled, durationMs, requestTicket, submit, onResult, onError }) {
  const [phase, setPhase] = useState("off");
  const [receipt, setReceipt] = useState(null);
  const monitor = useRef(null);
  const handlers = useRef({});
  handlers.current = { requestTicket, submit, onResult, onError };

  useEffect(() => {
    if (!durationMs) return undefined;
    const instance = createMonitor({
      durationMs,
      requestTicket: (signal) => handlers.current.requestTicket(signal),
      submit: (ticket, recording, signal) => handlers.current.submit(ticket, recording, signal),
      onResult: (result) => {
        if (result) setReceipt({ quality: result.quality, observation: result.observation, modalities: result.modalities });
        handlers.current.onResult?.(result);
      },
      onError: (error) => handlers.current.onError?.(error),
      onPhase: (next) => {
        if (["collecting", "off", "hidden"].includes(next)) setReceipt(null);
        setPhase(next);
      },
    });
    monitor.current = instance;
    return () => {
      instance.destroy();
      monitor.current = null;
    };
  }, [durationMs]);

  useEffect(() => {
    const instance = monitor.current;
    if (!instance) return;
    if (enabled) instance.start();
    else instance.stop();
  }, [enabled, durationMs]);

  const signal = useCallback(() => monitor.current?.signal() ?? null, []);

  return {
    phase,
    receipt,
    flush: () => monitor.current?.flush() ?? Promise.resolve(null),
    signal,
  };
}
