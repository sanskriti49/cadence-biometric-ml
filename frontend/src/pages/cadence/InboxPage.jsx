import { useCallback, useEffect, useRef, useState } from "react";
import { cadence } from "../../api.js";
import Button from "../../components/Button.jsx";
import Filter from "../../components/Filter.jsx";
import { errorMessage } from "../../lib/messages.js";
import { CAUSES, describeChecks, explain, KIND_TITLES, LOCK_REASONS } from "../../lib/reports.js";
import "./activity.css";
import "./inbox.css";

const when = new Intl.DateTimeFormat(undefined, { dateStyle: "medium", timeStyle: "short" });

/** The checks before the lock, oldest first: taller is closer to their rhythm, pink didn't match, blue is the lock. */
function LeadUp({ facts }) {
  return (
    <figure className="lead-up">
      {facts.checks?.length > 0 && (
        <div aria-hidden="true">
          {facts.checks.map((check, index) => (
            <i key={index} data-observation={check.observation} style={{ "--fit": check.score ?? .12 }} />
          ))}
          {facts.lock && <i data-observation="lock" />}
        </div>
      )}
      <figcaption>{describeChecks(facts)}</figcaption>
    </figure>
  );
}

function ReportCard({ report, token, onAnswered }) {
  const [reply, setReply] = useState("");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const { facts } = report;
  const likely = explain(report);
  const details = [
    ["Why it locked", facts.lock && LOCK_REASONS[facts.lock.reason]],
    ["What changed", CAUSES[report.cause]],
    ["Browser", facts.browser],
    ["Rhythm saved", facts.rhythm && (facts.rhythm.days_old ? `${facts.rhythm.days_old} day${facts.rhythm.days_old === 1 ? "" : "s"} ago` : "Today")],
  ].filter(([, value]) => value);

  async function answer(event) {
    event.preventDefault();
    setBusy(true);
    setError("");
    try {
      await cadence(token, `/reports/${report.id}/answer`, { body: { reply } });
      onAnswered(report.id);
    } catch (reason) {
      setError(errorMessage(reason));
      setBusy(false);
    }
  }

  return (
    <li className="inbox-report">
      <header>
        <h2>{KIND_TITLES[report.kind]}</h2>
        <p><b>{report.username}</b> · {when.format(new Date(report.sent_at))}</p>
        {!report.confirmed && <p className="inbox-unsure">Sent without a passkey check, so it may not be the account’s owner.</p>}
      </header>
      <div className="inbox-body">
        {report.message && <blockquote>{report.message}</blockquote>}
        <LeadUp facts={facts} />
        {likely && <p><b>Likely reason:</b> {likely.why}</p>}
        {details.length > 0 && <dl>{details.map(([label, value]) => <div key={label}><dt>{label}</dt><dd>{value}</dd></div>)}</dl>}
        {report.done_at ? (
          <p className="inbox-answer">{report.reply ? <><b>You said:</b> {report.reply}</> : "Closed without an answer."}</p>
        ) : (
          <form onSubmit={answer}>
            <label className="cx-field">
              <span>Your answer to {report.username}</span>
              <textarea rows={2} maxLength={1000} value={reply} disabled={busy} onChange={(event) => setReply(event.target.value)} />
            </label>
            {error && <p role="alert" className="cx-notice cx-notice--warn">{error}</p>}
            <div className="cx-actions">
              <Button type="submit" variant={reply.trim() ? "primary" : "secondary"} disabled={busy}>{reply.trim() ? "Send answer" : "Close without answer"}</Button>
              {likely && !reply && <Button disabled={busy} variant="primary" onClick={() => setReply(likely.reply)}>Suggest an answer</Button>}
            </div>
          </form>
        )}
      </div>
    </li>
  );
}

export default function InboxPage({ token, onChange }) {
  const [state, setState] = useState("open");
  const [inbox, setInbox] = useState(null);
  const [error, setError] = useState("");
  const request = useRef(null);

  const load = useCallback(async (before) => {
    request.current?.abort();
    const controller = new AbortController();
    request.current = controller;
    setError("");
    if (!before) setInbox((previous) => previous && { ...previous, reports: null });
    try {
      const next = await cadence(token, `/reports/inbox?state=${state}${before ? "&before=" + before : ""}`, { signal: controller.signal });
      if (controller.signal.aborted) return;
      setInbox((previous) => before ? { ...next, reports: [...previous.reports, ...next.reports] } : next);
    } catch (reason) {
      if (controller.signal.aborted) return;
      setError(errorMessage(reason));
      if (reason.code === "session_step_up_required") onChange();
    }
  }, [token, state, onChange]);

  useEffect(() => {
    load();
    return () => request.current?.abort();
  }, [load]);

  const answered = (id) => {
    setInbox((previous) => ({ ...previous, waiting: Math.max(0, previous.waiting - 1),
      reports: previous.reports.filter((report) => report.id !== id) }));
    onChange();
  };

  const top = Object.entries(inbox?.causes ?? {}).filter(([cause]) => cause !== "nothing").sort((a, b) => b[1] - a[1])[0];
  return (
    <div className="inbox">
      <header className="hero inbox-hero">
        <h1>{!inbox ? "Inbox" : inbox.waiting ? `${inbox.waiting} waiting for you` : "All caught up."}</h1>
        {inbox && <p>{inbox.wrong_locks
          ? `${inbox.wrong_locks} wrong lock${inbox.wrong_locks === 1 ? "" : "s"} reported in the last 30 days.${top ? ` Most common change: ${CAUSES[top[0]].toLowerCase()}.` : ""}`
          : "No wrong locks reported in the last 30 days."}</p>}
      </header>
      <Filter legend="Show" options={[["open", "Waiting"], ["done", "Done"]]} value={state} onChange={setState} />
      {error && <div role="alert" className="cx-notice cx-notice--warn">{error} <button type="button" className="cx-linkbutton" onClick={() => load()}>Try again</button></div>}
      {!error && !inbox?.reports && <p role="status" className="cx-muted">Loading reports…</p>}
      {inbox?.reports?.length === 0 && (
        <p className="cx-muted">{state === "open" ? "When someone reports a wrong lock, it shows up here." : "Reports you’ve answered or closed show up here."}</p>
      )}
      {inbox?.reports?.length > 0 && (
        <ol className="inbox-list" role="list">
          {inbox.reports.map((report) => <ReportCard key={report.id} report={report} token={token} onAnswered={answered} />)}
        </ol>
      )}
      {inbox?.reports && inbox.next_cursor && <Button onClick={() => load(inbox.next_cursor)}>Load older</Button>}
    </div>
  );
}
