import { useEffect, useState } from "react";
import { cadence } from "../../api.js";
import Button from "../../components/Button.jsx";
import { errorMessage } from "../../lib/messages.js";

/* Takeover-study markers. Only rendered when the server runs with BBA_RESEARCH_MODE=true. */
export default function Research({ token, lastCheck }) {
  const [run, setRun] = useState(null);
  const [form, setForm] = useState({ owner: "", takeover_actor: "", split: "test" });
  const [error, setError] = useState("");
  useEffect(() => {
    cadence(token, "/study").then(setRun).catch(() => {});
  }, [token]);
  async function act(path, body) {
    setError("");
    try {
      return await cadence(token, "/study" + path, { method: "POST", body });
    } catch (reason) {
      setError(errorMessage(reason));
      return undefined;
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
      ) : (
        <>
          <p>Run started {new Date(run.started_at).toLocaleTimeString()}, {run.owner_windows} owner checks
            {run.handover_at && ", handed over"}{run.ended_at && ", finished"}</p>
          <div className="cx-actions">
            {!run.control && !run.handover_at && !run.ended_at &&
              <Button onClick={async () => setRun((await act("/handover")) ?? run)}>Mark handover</Button>}
            {!run.ended_at && <Button onClick={async () => setRun((await act("/finish")) ?? run)}>Finish run</Button>}
            {run.ended_at && <Button onClick={download}>Download results</Button>}
            <Button variant="danger" onClick={async () => { await act("/withdraw"); setRun(null); }}>Withdraw run</Button>
          </div>
        </>
      )}
      {error && <p role="alert" className="cx-notice cx-notice--warn">{error}</p>}
    </details>
  );
}
