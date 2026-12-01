import { useEffect, useState } from "react";
import { cadence } from "../../api.js";
import Button from "../../components/Button.jsx";
import { CHECKS, PASSKEY_EVENTS } from "../../lib/messages.js";

function when(value) {
  return new Date(value).toLocaleTimeString([], { hour: "2-digit", minute: "2-digit" });
}

export default function Settings({ token, status, busy, onReplacePasskey, onTeachAgain, onDelete }) {
  const [activity, setActivity] = useState(null);
  const [confirmDelete, setConfirmDelete] = useState(false);
  useEffect(() => {
    const controller = new AbortController();
    cadence(token, "/activity", { signal: controller.signal }).then(setActivity).catch(() => {});
    return () => controller.abort();
  }, [token]);
  return (
    <>
      <section className="cx-panel" aria-labelledby="settings-passkey">
        <h2 id="settings-passkey">Your passkey</h2>
        <p>
          {status.recovery_codes_left
            ? `You have ${status.recovery_codes_left} unused recovery code${status.recovery_codes_left === 1 ? "" : "s"}.`
            : "You have no recovery codes left. Replace your passkey to get new ones."}
        </p>
        <Button disabled={busy} onClick={onReplacePasskey}>Replace passkey</Button>
      </section>
      <section className="cx-panel" aria-labelledby="settings-rhythm">
        <h2 id="settings-rhythm">Your saved rhythm</h2>
        <p>
          Teach Cadence again if you changed keyboard or mouse, or if it asks for your passkey too often.
        </p>
        <div className="cx-actions">
          <Button disabled={busy} onClick={onTeachAgain}>Teach again</Button>
          {!confirmDelete ? (
            <Button variant="danger" disabled={busy} onClick={() => setConfirmDelete(true)}>Delete my rhythm</Button>
          ) : (
            <>
              <Button variant="danger" disabled={busy} onClick={onDelete}>Delete with passkey</Button>
              <Button onClick={() => setConfirmDelete(false)}>Keep it</Button>
            </>
          )}
        </div>
        {confirmDelete && (
          <p className="cx-muted">This deletes your rhythm, your note and your check history. Protection stops until you set it up again.</p>
        )}
      </section>
      <section className="cx-panel" aria-labelledby="settings-activity">
        <h2 id="settings-activity">This session</h2>
        {!activity ? <p className="cx-muted">Loading</p> : (
          <ul className="cx-recent-list">
            {activity.checks.map((row) => (
              <li key={row.recorded_at}>
                <span>{(CHECKS[row.observation] ?? CHECKS.insufficient).text}</span>
                <time dateTime={row.recorded_at}>{when(row.recorded_at)}</time>
              </li>
            ))}
            {activity.passkey_checks.map((row) => (
              <li key={"p" + row.recorded_at}>
                <span>{PASSKEY_EVENTS[row.outcome] ?? row.outcome}</span>
                <time dateTime={row.recorded_at}>{when(row.recorded_at)}</time>
              </li>
            ))}
            {!activity.checks.length && !activity.passkey_checks.length && <li>No checks yet in this session.</li>}
          </ul>
        )}
      </section>
      <section className="cx-panel" aria-labelledby="settings-privacy">
        <h2 id="settings-privacy">What Cadence collects</h2>
        <ul>
          <li>When each key goes down and up, and where the mouse pointer is. Never which key, and never what you write.</li>
          <li>Nothing from password fields.</li>
          <li>Your saved rhythm is a short list of numbers, encrypted on the server.</li>
          <li>Recent check results for this session, so you can see what Cadence decided.</li>
        </ul>
      </section>
    </>
  );
}
