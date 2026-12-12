import { useEffect, useState } from "react";
import { cadence } from "../../api.js";
import Button from "../../components/Button.jsx";
import { errorMessage } from "../../lib/messages.js";

/* Takeover-study markers. Only rendered when the server runs with BBA_RESEARCH_MODE=true. */
export default function Research({ token, lastCheck }) {
  const [run, setRun] = useState(null);
  const [pace, setPace] = useState("usual");
  const [task, setTask] = useState("writing");
  const [history, setHistory] = useState([]);
  const [busy, setBusy] = useState(false);
  const [form, setForm] = useState({ owner: "", takeover_actor: "", split: "test" });
  const [error, setError] = useState("");
  useEffect(() => {
    if (busy) return;
    let active = true;
    cadence(token, "/study").then(value => { if (active) setRun(value); })
      .catch(() => { if (active) setError("Couldn’t refresh the current run."); });
    return () => { active = false; };
  }, [token, lastCheck, busy]);
  useEffect(() => {
    let active = true;
    cadence(token, "/study/solo").then(rows => { if (active) setHistory(rows); })
      .catch(() => { if (active) setError("Couldn’t load your solo checks."); });
    return () => { active = false; };
  }, [token, run?.ended_at]);
  async function act(path, body) {
    setError("");
    setBusy(true);
    try {
      return await cadence(token, "/study" + path, { method: "POST", body });
    } catch (reason) {
      setError(reason.code === "fresh_study_session"
        ? "Sign out and back in, then start before your first rhythm check." : errorMessage(reason));
      return undefined;
    } finally {
      setBusy(false);
    }
  }
  async function download() {
    const data = await act("/export");
    if (!data) return;
    const link = document.createElement("a");
    link.href = URL.createObjectURL(new Blob([JSON.stringify(data, null, 1)], { type: "application/json" }));
    link.download = `cadence-run-${data.run_id}.json`;
    link.click();
    URL.revokeObjectURL(link.href);
  }
  return (
    <details className="cx-panel cx-research">
      <summary>Research tools</summary>
      {lastCheck?.score != null && <p className="cx-muted">Last check score: {lastCheck.score.toFixed(3)}</p>}
      {!run ? (
        <>
        <section className="solo-start">
          <h2>Check your rhythm</h2>
          <p>Start before your first check after signing in. Work for about 10 minutes, then finish the run. Repeat on another day with the same settings.</p>
          <div className="cx-actions">
            <label className="cx-field">Typing pace
              <select value={pace} onChange={e => setPace(e.target.value)}>
                <option value="usual">Usual</option><option value="slow">Slower</option><option value="fast">Faster</option>
              </select>
            </label>
            <label className="cx-field">Task
              <select value={task} onChange={e => setTask(e.target.value)}>
                <option value="writing">Writing</option><option value="editing">Editing</option><option value="mixed">Mixed</option>
              </select>
            </label>
          </div>
          <p className="cx-muted">Starting saves these labels with your checks. Your note text stays out of the study.</p>
          <Button variant="primary" disabled={busy} onClick={async () => {
            const next = await act("/solo", {consent: true, pace, task});
            if (next) setRun(next);
          }}>Start solo check</Button>
        </section>
        <details><summary>Participant study</summary>
        <form onSubmit={async (event) => {
          event.preventDefault();
          const started = await act("/start", { consent: true, owner: form.owner,
            takeover_actor: form.takeover_actor || null, split: form.split });
          if (started) setRun(started);
        }}>
          <label className="cx-field"><span>Owner code, for example p-ana1</span>
            <input value={form.owner} required data-cadence-private onChange={(e) => setForm({ ...form, owner: e.target.value })} /></label>
          <label className="cx-field"><span>Takeover participant code (blank for a control run)</span>
            <input value={form.takeover_actor} data-cadence-private onChange={(e) => setForm({ ...form, takeover_actor: e.target.value })} /></label>
          <label className="cx-field"><span>Split</span>
            <select value={form.split} onChange={(e) => setForm({ ...form, split: e.target.value })}>
              <option value="calibration">Calibration</option><option value="test">Held-out test</option>
            </select></label>
          <Button type="submit">Start run</Button>
        </form>
        </details>
        </>
      ) : (
        <>
          {run.solo && <strong>Solo · {run.solo.pace} pace · {run.solo.task}</strong>}
          <p>Run started {new Date(run.started_at).toLocaleTimeString()}, {run.owner_windows} owner {run.owner_windows === 1 ? "check" : "checks"}
            {run.handover_at && ", handed over"}{run.ended_at && ", finished"}</p>
          <div className="cx-actions">
            {!run.control && !run.handover_at && !run.ended_at &&
              <Button onClick={async () => setRun((await act("/handover")) ?? run)}>Mark handover</Button>}
            {!run.ended_at && <Button disabled={busy || (run.solo && !run.owner_windows)} onClick={async () => setRun((await act("/finish")) ?? run)}>Finish run</Button>}
            {run.ended_at && <Button onClick={download}>Download results</Button>}
            <Button variant="danger" disabled={busy} onClick={async () => { if (await act("/withdraw") !== undefined) setRun(null); }}>Withdraw run</Button>
          </div>
        </>
      )}
      {history.length > 0 && <section className="solo-results" aria-live="polite">
        <h2>Your last 7 days</h2>
        <p><strong>Days checked · {new Set(history.map(row => new Date(row.started_at).toDateString())).size}</strong>
          {" · "}Interrupted runs · {history.filter(row => row.restriction).length}/{history.length}</p>
        <p className="cx-muted">Only completed solo runs with your current profile and policy. Compare similar tasks first. A different check alone doesn’t mean you were locked out.</p>
        <ul>{history.map(row => <li key={row.started_at}>
          <strong>{new Date(row.started_at).toLocaleString(undefined, {month:"short",day:"numeric",hour:"numeric",minute:"2-digit"})} · {row.pace} pace · {row.task}</strong>
          <span>{row.scored} of {row.windows} scored · {row.different} different · {Math.floor(row.active_seconds / 60)}m {row.active_seconds % 60}s active</span>
          <span>{row.restriction ? "Restricted (" + row.restriction + ")" : row.scored ? "No restriction" : "Too little evidence"}</span>
        </li>)}</ul>
      </section>}
      {error && <p role="alert" className="cx-notice cx-notice--warn">{error}</p>}
    </details>
  );
}
