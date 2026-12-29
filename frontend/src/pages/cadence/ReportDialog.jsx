import { useEffect, useRef, useState } from "react";
import { Link } from "react-router";
import Button from "../../components/Button.jsx";
import { errorMessage } from "../../lib/messages.js";
import { CAUSES, KINDS, sendReport } from "../../lib/reports.js";

function Choices({ legend, name, options, value, onChange }) {
  return (
    <fieldset className="choices">
      <legend>{legend}</legend>
      {Object.entries(options).map(([key, label]) => (
        <label key={key}>
          <input type="radio" name={name} value={key} checked={value === key} onChange={() => onChange(key)} />
          <span>{label}</span>
        </label>
      ))}
    </fieldset>
  );
}

/** Tell the admin. `about` fixes the subject when the person came from a lock. */
export default function ReportDialog({ token, about, locked, onClose, onSent }) {
  const dialog = useRef(null);
  const [kind, setKind] = useState(about ?? "wrong_lock");
  const [cause, setCause] = useState(null);
  const [message, setMessage] = useState("");
  const [phase, setPhase] = useState("writing");
  const [error, setError] = useState("");
  useEffect(() => dialog.current.showModal(), []);
  const close = () => dialog.current.close();

  async function send(event) {
    event.preventDefault();
    setPhase("sending");
    setError("");
    try {
      await sendReport(token, { kind, message, ...(kind === "wrong_lock" && cause ? { cause } : {}) });
      setPhase("sent");
      onSent();
    } catch (reason) {
      setError(errorMessage(reason));
      setPhase("writing");
    }
  }

  const hardware = kind === "wrong_lock" && (cause === "keyboard" || cause === "mouse");
  return (
    <dialog ref={dialog} className="sheet report" aria-labelledby="report-title" onClose={onClose} data-cadence-private>
      {phase === "sent" ? (
        <>
          <h2 id="report-title">Sent. Thank you.</h2>
          <p role="status">The admin’s answer will show up in Settings.</p>
          {hardware && <p>A new {cause} changes your rhythm. Teaching Cadence again usually stops the wrong locks.</p>}
          {locked && <p>Your passkey still opens this session.</p>}
          <div className="cx-actions">
            {hardware && !locked && <Link className="cx-button cx-button--primary" to="/app/teach" onClick={close}>Teach it again</Link>}
            <Button variant={hardware && !locked ? "secondary" : "primary"} onClick={close}>Done</Button>
          </div>
        </>
      ) : (
        <form onSubmit={send}>
          <h2 id="report-title">{about ? "Was this lock a mistake?" : "What went wrong?"}</h2>
          {!about && <Choices legend="Pick the closest" name="report-kind" options={KINDS} value={kind} onChange={setKind} />}
          {kind === "wrong_lock" && (
            <Choices legend="Anything different this time?" name="report-cause" options={CAUSES} value={cause} onChange={setCause} />
          )}
          <label className="cx-field">
            <span>{kind === "other" ? "What happened?" : "Anything to add? (optional)"}</span>
            <textarea rows={3} maxLength={1000} value={message} required={kind === "other"}
              onChange={(event) => setMessage(event.target.value)} />
          </label>
          <p className="sheet-note">Your username, your browser and this session’s last few check results go with it. Your note doesn’t.</p>
          {error && <p role="alert" className="cx-notice cx-notice--warn">{error}</p>}
          <div className="cx-actions">
            <Button type="submit" variant="primary" disabled={phase === "sending"}>{phase === "sending" ? "Sending" : "Send to the admin"}</Button>
            <Button onClick={close}>Cancel</Button>
          </div>
        </form>
      )}
    </dialog>
  );
}
