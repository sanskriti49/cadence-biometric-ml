import { useEffect, useState } from "react";
import { cadence } from "../../api.js";
import Button from "../../components/Button.jsx";
import { KIND_TITLES } from "../../lib/reports.js";

const day = new Intl.DateTimeFormat(undefined, { dateStyle: "medium" });

/** Settings row: report a problem, and read what the admin said about earlier ones. */
export default function MyReports({ token, version, onReport, onSeen }) {
  const [reports, setReports] = useState([]);
  const [failed, setFailed] = useState(false);
  useEffect(() => {
    const request = new AbortController();
    cadence(token, "/reports", { signal: request.signal }).then(async (reply) => {
      if (request.signal.aborted) return;
      setReports(reply.reports);
      setFailed(false);
      if (reply.reports.some((report) => report.new)) {
        await cadence(token, "/reports/seen", { method: "POST" });
        onSeen();
      }
    }).catch(() => { if (!request.signal.aborted) setFailed(true); });
    return () => request.abort();
  }, [token, version, onSeen]);

  return (
    <section className="cx-panel setup-card" id="reports" aria-labelledby="settings-reports">
      <header className="setup-card-heading">
        <h2 id="settings-reports">Something not right?</h2>
        <p>If Cadence locked you out by mistake, or missed someone else, tell the admin.</p>
      </header>
      <Button onClick={onReport}>Report a problem</Button>
      {failed && <p className="cx-muted">Your earlier reports couldn’t load.</p>}
      {reports.length > 0 && (
        <ol className="my-reports" role="list">
          {reports.map((report) => (
            <li key={report.id}>
              <p className="my-reports-head">
                <strong>{KIND_TITLES[report.kind]}</strong>
                <span>{day.format(new Date(report.sent_at))}</span>
                <span className="my-reports-state" data-done={report.done_at ? true : undefined}>
                  {report.new ? "New answer" : report.reply ? "Answered" : report.done_at ? "Looked at" : "Waiting"}
                </span>
              </p>
              {report.message && <p>{report.message}</p>}
              {report.reply && <blockquote><b>Admin</b> {report.reply}</blockquote>}
            </li>
          ))}
        </ol>
      )}
    </section>
  );
}
