import { useState } from "react";
import { cadence } from "../../api.js";
import Button from "../../components/Button.jsx";
import SignalBoard from "../../components/SignalBoard.jsx";
import useMonitor from "../../hooks/useMonitor.js";
import { errorMessage } from "../../lib/messages.js";

const NEEDED = 5;

/* Learn the user's rhythm from the same kind of free writing Cadence later watches. */
export default function Teach({ token, status, busy, onSave, onCancel }) {
  const [started, setStarted] = useState(false);
  const [samples, setSamples] = useState([]);
  const [counts, setCounts] = useState({ keyboard: 0, pointer: 0 });
  const [hint, setHint] = useState("");
  const [text, setText] = useState("");
  const maximum = status.enrollment_windows.maximum;
  const enoughTyping = counts.keyboard >= NEEDED;
  const done = (enoughTyping && counts.pointer >= NEEDED) || samples.length >= maximum;
  const monitor = useMonitor({
    enabled: started && !done && !busy,
    durationMs: status.window_seconds * 1000,
    requestTicket: async () => "local",
    submit: async (_, recording, signal) => ({
      recording,
      quality: await cadence(token, "/enrollment/sample", { body: { recording, consent: true }, signal }),
    }),
    onResult: ({ recording, quality }) => {
      const adds = (quality.keyboard && counts.keyboard < NEEDED) || (quality.pointer && counts.pointer < NEEDED);
      if (!adds) {
        setHint(!quality.keyboard ? "Keep typing. That stretch had too few keystrokes to learn from."
          : "Got it. Move your mouse as you normally would, too.");
        return;
      }
      setHint("");
      setSamples((rows) => [...rows, recording]);
      setCounts((current) => ({ keyboard: current.keyboard + Number(quality.keyboard),
        pointer: current.pointer + Number(quality.pointer) }));
    },
    onError: (error) => setHint(errorMessage(error)),
  });

  return (
    <section className="cx-panel cx-teach" aria-labelledby="teach-title">
      <h2 id="teach-title">{status.revision ? "Teach Cadence your rhythm again" : "Teach Cadence your rhythm"}</h2>
      {!started ? (
        <>
          <p>
            Write about anything for two or three minutes: plans for the week, a recipe, a favourite place. Type the
            way you normally do, and use your mouse as usual: click into the text, select a word, move around.
          </p>
          <p className="cx-muted">
            Cadence records only when each key goes down and up and where the pointer moves. It never records which
            keys you press or what you write, and password fields are always ignored.
          </p>
          <div className="cx-actions">
            <Button variant="primary" onClick={() => setStarted(true)}>Agree and start</Button>
            {onCancel && <Button onClick={onCancel}>Cancel</Button>}
          </div>
        </>
      ) : (
        <>
          <label className="cx-field">
            <span>Write here (this text is not saved)</span>
            <textarea rows={7} value={text} onChange={(event) => setText(event.target.value)} autoFocus
              autoComplete="off" spellCheck={false} disabled={busy} placeholder="Start typing" />
          </label>
          <div className="cx-teach-progress">
            <div>
              <strong>Typing</strong>
              <progress max={NEEDED} value={Math.min(counts.keyboard, NEEDED)} aria-label="Typing samples" />
              <span>{Math.min(counts.keyboard, NEEDED)} of {NEEDED}</span>
            </div>
            <div>
              <strong>Mouse</strong>
              <progress max={NEEDED} value={Math.min(counts.pointer, NEEDED)} aria-label="Mouse samples" />
              <span>{Math.min(counts.pointer, NEEDED)} of {NEEDED}</span>
            </div>
          </div>
          {!done && <SignalBoard phase={monitor.phase} signal={monitor.signal} />}
          {hint && <p className="cx-muted" role="status">{hint}</p>}
          {enoughTyping && !done && (
            <p className="cx-muted">Typing is done. A little more mouse movement makes Cadence more reliable.</p>
          )}
          {done && <p className="cx-nice" role="status">That’s enough to learn your rhythm.</p>}
          <div className="cx-actions">
            <Button variant="primary" disabled={!enoughTyping || busy} onClick={() => onSave(samples)}>
              {busy ? "Waiting for your passkey" : "Save with passkey"}
            </Button>
            {onCancel && <Button disabled={busy} onClick={onCancel}>Cancel</Button>}
          </div>
        </>
      )}
    </section>
  );
}
