import { useEffect, useState } from "react";
import { cadence } from "../../api.js";
import { CHECKS, PASSKEY_EVENTS } from "../../lib/messages.js";

function mergeChecks(rows) {
  return [...new Map(rows.filter((row) => row?.recorded_at).map((row) => [row.recorded_at, row])).values()]
    .sort((a, b) => Date.parse(b.recorded_at) - Date.parse(a.recorded_at))
    .slice(0, 8);
}

const clock = new Intl.DateTimeFormat(undefined, { hour: "numeric", minute: "2-digit", second: "2-digit" });

export default function SessionLog({ token, lastCheck }) {
  const [activity, setActivity] = useState(null);
  const [receipts, setReceipts] = useState([]);
  const [failed, setFailed] = useState(false);
  const [attempt, setAttempt] = useState(0);
  const [selection, setSelection] = useState(null);

  useEffect(() => {
    const request = new AbortController();
    cadence(token, "/activity", { signal: request.signal }).then((reply) => {
      if (!request.signal.aborted) {
        setActivity(reply);
        setFailed(false);
      }
    }).catch(() => {
      if (!request.signal.aborted) setFailed(true);
    });
    return () => request.abort();
  }, [token, attempt]);

  useEffect(() => {
    if (lastCheck?.recorded_at) setReceipts((previous) => mergeChecks([lastCheck, ...previous]));
  }, [lastCheck]);

  const checks = mergeChecks([...(activity?.checks ?? []), ...receipts]);
  const events = [
    ...checks.map((row) => ({ ...row, ...CHECKS[row.observation], kind: "Rhythm" })),
    ...(activity?.passkey_checks ?? []).map((row) => ({
      ...row, text: PASSKEY_EVENTS[row.outcome] ?? "Passkey activity", kind: "Passkey", tone: "passkey",
    })),
  ].sort((a, b) => Date.parse(b.recorded_at) - Date.parse(a.recorded_at)).slice(0, 6);
  const selected = events.find((row) => row.kind + row.recorded_at === selection);

  return (
    <section className="cx-session-log" aria-labelledby="checks-title">
      <header>
        <h2 id="checks-title">Session activity</h2>
        <p>Rhythm results and passkey prompts from this sign-in.</p>
      </header>
      {failed && (
        <p className="cx-muted">
          Previous activity couldn’t load.{" "}
          <button type="button" className="cx-linkbutton" onClick={() => { setFailed(false); setAttempt((value) => value + 1); }}>
            Try again
          </button>
        </p>
      )}
      {events.length > 0 ? (
        <div className="score-history">
          <ol className="cx-session-events">
            {events.map((row) => {
              const id = row.kind + row.recorded_at;
              return <li key={id} data-tone={row.tone}>
                <button type="button" aria-expanded={selection === id} aria-controls="score-history-detail"
                  onClick={() => setSelection((current) => current === id ? null : id)}>
                  <time dateTime={row.recorded_at}>{clock.format(new Date(row.recorded_at))}</time>
                  <strong>{row.text ?? "Check received"}</strong>
                </button>
              </li>;
            })}
          </ol>
          <div id="score-history-detail" hidden={!selected}>
            {selected && <p>{selected.kind} · {selected.text}
              {selected.quality && ` · ${selected.quality.key_pairs} key pairs · ${selected.quality.pointer_moves} pointer moves`}
            </p>}
          </div>
        </div>
      ) : !failed && (
        <p className="cx-log-empty" role={activity ? undefined : "status"}>
          {activity ? "Your first result will appear here after Cadence checks a window." : "Opening your session activity…"}
        </p>
      )}
    </section>
  );
}
