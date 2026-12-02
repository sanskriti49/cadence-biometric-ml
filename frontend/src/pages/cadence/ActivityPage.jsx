import { useCallback, useEffect, useRef, useState } from "react";
import { Link } from "react-router";
import { cadence } from "../../api.js";
import Button from "../../components/Button.jsx";
import OutcomeBadge from "../../components/OutcomeBadge.jsx";
import { HoldMarks, ScorePlate, ScoreStaff } from "../../components/ScorePlate.jsx";
import TrustDiagram from "../../components/TrustDiagram.jsx";
import { activityPath } from "../../lib/activity.js";
import { OUTCOMES } from "../../lib/outcomes.js";
import { comparedSignals } from "../../lib/signalEvidence.js";
import VerdictMeasure from "./VerdictMeasure.jsx";
import "./activity.css";

const VERDICTS = Object.keys(OUTCOMES);
const RANGES = [["7d", "7 days"], ["30d", "30 days"], ["all", "All"]];
const SESSIONS = [["all", "All sessions"], ["current", "This session"]];
const fullDate = new Intl.DateTimeFormat(undefined, { dateStyle: "medium", timeStyle: "short" });
const dayLabel = new Intl.DateTimeFormat(undefined, { weekday: "long", month: "short", day: "numeric", year: "numeric" });
const timeLabel = new Intl.DateTimeFormat(undefined, { timeStyle: "short" });
const number = new Intl.NumberFormat();

function sessionLabel(check) {
  return check.current_session ? "This session" : "Session " + check.session_ref;
}

function Filter({ legend, options, value, onChange, className = "" }) {
  return (
    <fieldset className={"activity-filter " + className}>
      <legend>{legend}</legend>
      <div>
        {options.map(([key, label]) => (
          <button key={key} type="button" aria-pressed={key === value} onClick={() => onChange(key)}>
            {label}
          </button>
        ))}
      </div>
    </fieldset>
  );
}

function Summary({ summary, onReview }) {
  const { total, outcomes } = summary;
  const matches = outcomes.genuine_like ?? 0;
  const unclear = outcomes.uncertain ?? 0;
  const different = outcomes.suspicious ?? 0;
  const sentence = total
    ? number.format(matches) + " of " + number.format(total) + " checks matched your rhythm. "
        + number.format(unclear) + (unclear === 1 ? " was unclear." : " were unclear.")
    : "Cadence has no checks in this time range yet.";
  return (
    <section className="activity-summary" aria-labelledby="activity-summary-heading">
      <div className={"activity-summary-copy" + (different ? " activity-attention" : "")}>
        <div aria-live="polite">
          <p className="activity-caption">Across all sessions in this range</p>
          <h2 id="activity-summary-heading">{different ? "Needs your attention" : "Nothing needs your attention."}</h2>
          <p>{sentence}</p>
          {different > 0 && <p className="activity-attention-count">
            <OutcomeBadge observation="suspicious" iconOnly />{" "}
            {number.format(different)} {different === 1 ? "check differed" : "checks differed"} from your usual rhythm.
          </p>}
        </div>
        {different > 0 && <Button onClick={onReview}>Review {different === 1 ? "check" : "checks"}</Button>}
      </div>
      <dl className="activity-counts">
        <div className="activity-total">
          <dt>Total checks</dt>
          <dd>{number.format(total)}</dd>
        </div>
        {VERDICTS.map((observation) => (
          <div key={observation} data-empty={!outcomes[observation] || undefined}>
            <dt><OutcomeBadge observation={observation} /></dt>
            <dd>{number.format(outcomes[observation] ?? 0)}</dd>
          </div>
        ))}
      </dl>
    </section>
  );
}

function SignalMarks({ check }) {
  const signals = comparedSignals(check).map(({ key }) => key);
  return (
    <svg className="activity-signal-marks" viewBox="0 0 32 12" width="32" height="12" aria-hidden="true">
      <rect x="1" y="3" width="12" height="6" rx="2" data-scored={signals.includes("keyboard")} />
      <circle cx="25" cy="6" r="4" data-scored={signals.includes("pointer")} />
    </svg>
  );
}

function Timeline({ checks, onOpen }) {
  const days = new Map();
  for (const check of checks) {
    const day = dayLabel.format(new Date(check.recorded_at));
    if (!days.has(day)) days.set(day, []);
    days.get(day).push(check);
  }
  return (
    <section className="activity-timeline" aria-labelledby="activity-timeline-heading">
      <header className="activity-section-head">
        <h2 id="activity-timeline-heading">Timeline</h2>
        <p aria-live="polite">{number.format(checks.length)} shown · Newest first</p>
      </header>
      <div className="activity-signal-key">
        <span><i aria-hidden="true" /> Typing</span>
        <span><i aria-hidden="true" /> Pointer</span>
        <span>Filled marks show the signals compared.</span>
      </div>
      <ol className="activity-days" role="list">
        {Array.from(days, ([day, entries]) => (
          <li key={day}>
            <h3>{day}</h3>
            <div className="activity-marks">
              {entries.map((check) => {
                const dateTime = fullDate.format(new Date(check.recorded_at));
                return (
                  <button key={check.id} type="button" title={OUTCOMES[check.observation].label + " · " + dateTime}
                    onClick={() => onOpen(check)}>
                    <OutcomeBadge observation={check.observation} iconOnly />
                    <SignalMarks check={check} />
                    <span className="sr-only"> at {dateTime}. {signalSummary(check)}</span>
                  </button>
                );
              })}
            </div>
          </li>
        ))}
      </ol>
    </section>
  );
}

export function ActivityStatus({ phase, total, retainedTotal, unfiltered, onRetry }) {
  if (phase === "error") return (
    <div className="activity-state" role="alert">
      <h3>Activity couldn’t load</h3>
      <p>Cadence couldn’t get your check history. Try loading it again.</p>
      <Button onClick={onRetry}>Try again</Button>
    </div>
  );
  if (phase === "loading") return <p className="activity-state" role="status">Loading your check history…</p>;
  return (
    <div className="activity-state" role="status">
      {retainedTotal !== 0 && <ScorePlate viewBox="0 0 240 58" className="activity-quiet-plate">
        <ScoreStaff top={12} gap={8} />
        <path className="plate-strong plate-dash" d="M34 6v46m172-46v46" />
        <path className="plate-ink plate-stroke" d="M109 28h22" />
      </ScorePlate>}
      <h3>{total ? "No checks fit these filters" : retainedTotal === 0 ? "No retained rhythm checks"
        : unfiltered ? "No checks in this time range" : "No rhythm checks yet"}</h3>
      <p>{total
        ? "Change the outcome or session filter to see more checks."
        : retainedTotal === 0
          ? "Checks appear here after the server records a result from the Session Desk."
          : "Checks appear here after Cadence receives activity from the Session Desk. You can also choose a wider time range."}</p>
    </div>
  );
}

const firstUse = [
  ["Use the Session Desk", "Type or move your pointer.", "input"],
  ["Window closes", "Cadence submits the timing.", "window"],
  ["Result in Activity", "See which signals were compared.", "result"],
];

function FirstCheckPlate({ stage }) {
  return (
    <ScorePlate className="activity-first-plate">
      <ScoreStaff />
      {stage === "input" && <>
        <path className="plate-match plate-stroke plate-draw" pathLength="1" data-diagram-line d="M22 84c18 20 42-21 65-8s40 24 63 5 45-13 67 0" />
        <g data-diagram-cue><HoldMarks marks={[[25, 43, 18], [56, 31, 12], [82, 57, 23], [123, 44, 14], [146, 50, 22], [183, 34, 29]]} /></g>
      </>}
      {stage === "window" && <>
        <path className="plate-strong plate-dash" d="M53 19v76m105-76v76" />
        <g data-diagram-cue><HoldMarks tone="ink" marks={[[62, 49, 23], [98, 34, 13], [121, 58, 29]]} /></g>
        <path className="plate-accent plate-stroke plate-draw" pathLength="1" data-diagram-line d="M172 55h46m-7-6 7 6-7 6" />
      </>}
      {stage === "result" && <g data-diagram-cue>
        <path className="plate-strong" d="M85 22h70v68H85zM96 67h48" />
        <path className="plate-accent plate-stroke" d="m120 34 11 11-11 11-11-11Z" />
        <rect className="plate-marks plate-ink" x="101" y="74" width="15" height="5" rx="2" />
        <circle className="plate-marks plate-match" cx="134" cy="76" r="3" />
      </g>}
    </ScorePlate>
  );
}

function FirstCheckPath() {
  return (
    <TrustDiagram title="How a check reaches Activity"
      description="After setup, even a window with too little input to compare can leave a result.">
      <ol className="activity-first-path" role="list">
        {firstUse.map(([title, text, stage]) => (
          <li key={stage}>
            <FirstCheckPlate stage={stage} />
            <strong>{title}</strong>
            <p>{text}</p>
          </li>
        ))}
      </ol>
      <Link className="public-text-link" to="/app">Open Session Desk</Link>
    </TrustDiagram>
  );
}

function signalSummary(check) {
  const signals = comparedSignals(check).map(({ label }) => label.toLowerCase());
  if (signals.length) return `Compared ${signals.join(" and ")}`;
  return check.observation === "insufficient" ? "Comparison skipped" : "Signal details unavailable";
}

function CheckDetail({ check, onClose }) {
  const dialog = useRef(null);
  useEffect(() => {
    dialog.current.showModal();
  }, []);
  const outcome = OUTCOMES[check.observation];
  const signals = comparedSignals(check).map(({ label }) => label);
  return (
    <dialog ref={dialog} className="activity-detail" aria-labelledby="check-detail-title" onClose={onClose}>
      <header>
        <div>
          <p className="activity-caption">{fullDate.format(new Date(check.recorded_at))}</p>
          <h2 id="check-detail-title">Check details</h2>
        </div>
        <Button onClick={() => dialog.current.close()}>Close</Button>
      </header>
      <OutcomeBadge observation={check.observation} />
      <p>{outcome.meaning}</p>
      <dl>
        <div><dt>Session</dt><dd>{sessionLabel(check)}</dd></div>
        <div><dt>Signals compared</dt><dd>{signals.join(" and ") || signalSummary(check)}</dd></div>
        <div><dt>Confidence range</dt><dd>Unavailable for this check</dd></div>
        <div><dt>Device and browser</dt><dd>Unavailable for this check</dd></div>
      </dl>
      <VerdictMeasure verdict={check} />
      <div className="activity-detail-next">
        <h3>What to do</h3>
        <p>{outcome.action ?? "No action needed."}</p>
      </div>
    </dialog>
  );
}

export default function ActivityPage({ token }) {
  const [filters, setFilters] = useState({ range: "7d", session: "all", outcome: "" });
  const [feed, setFeed] = useState(null);
  const [selected, setSelected] = useState(null);
  const request = useRef(null);
  const results = useRef(null);
  const query = activityPath(filters);

  const load = useCallback(async (cursor = null) => {
    request.current?.abort();
    const controller = new AbortController();
    request.current = controller;
    setFeed((previous) => cursor ? { ...previous, phase: "more" } : {
      query,
      range: filters.range,
      phase: "loading",
      summary: previous?.range === filters.range ? previous.summary : undefined,
    });
    try {
      const data = await cadence(token, activityPath(filters, cursor),
        { signal: controller.signal, timeoutMs: 10_000 });
      if (controller.signal.aborted) return;
      if (!data?.summary || !Array.isArray(data.checks)) throw new Error("Invalid history response");
      let retainedTotal;
      if (!cursor && data.summary.total === 0 && filters.session === "all" && !filters.outcome) {
        const retained = filters.range === "all" ? data : await cadence(token,
          activityPath({ range: "all", session: "all" }) + "&limit=1",
          { signal: controller.signal, timeoutMs: 2_500 }).catch(() => null);
        if (controller.signal.aborted) return;
        retainedTotal = retained?.summary?.total;
      }
      setFeed((previous) => ({
        query,
        range: filters.range,
        phase: "ready",
        summary: data.summary,
        checks: cursor ? [...previous.checks, ...data.checks] : data.checks,
        next: data.next_cursor,
        retainedTotal,
      }));
    } catch (error) {
      if (controller.signal.aborted) return;
      setFeed((previous) => cursor ? { ...previous, phase: "more-error",
        cursorExpired: error.code === "activity_cursor_unavailable" } : { ...previous, phase: "error" });
    }
  }, [token, filters, query]);

  useEffect(() => {
    load();
    return () => request.current?.abort();
  }, [load]);

  const current = feed?.query === query ? feed : null;
  const summary = feed?.range === filters.range ? feed.summary : null;
  const checks = current?.checks ?? [];
  const phase = current?.phase ?? "loading";
  const updateFilter = (key) => (value) => setFilters((previous) =>
    previous[key] === value ? previous : { ...previous, [key]: value });
  const review = () => {
    setFilters((previous) => previous.outcome === "suspicious" && previous.session === "all"
      ? previous : { ...previous, outcome: "suspicious", session: "all" });
    results.current.focus();
  };

  return (
    <div className="activity">
      <header className="cx-head activity-head">
        <div>
          <h1>Activity</h1>
          <p>Review rhythm checks from your signed-in sessions.</p>
        </div>
        <Filter legend="Time range" options={RANGES} value={filters.range} onChange={updateFilter("range")} />
      </header>
      {summary && <Summary summary={summary} onReview={review} />}
      {checks.length > 0 && <Timeline checks={checks} onOpen={setSelected} />}
      <section className="activity-history" aria-labelledby="activity-list-heading" tabIndex={-1} ref={results}>
        <header className="activity-section-head">
          <h2 id="activity-list-heading">Rhythm checks</h2>
          <p>Shows retained history. Older checks may have expired.</p>
        </header>
        <div className="activity-filters">
          <Filter legend="Outcome" value={filters.outcome} onChange={updateFilter("outcome")}
            options={[["", "All outcomes"], ...VERDICTS.map((verdict) => [verdict, OUTCOMES[verdict].label])]} />
          <Filter legend="Session" options={SESSIONS} value={filters.session} onChange={updateFilter("session")} />
        </div>
        {checks.length > 0 ? (
          <ol className="activity-rows" role="list">
            {checks.map((check) => (
              <li key={check.id}>
                <button className="activity-row" type="button" onClick={() => setSelected(check)}>
                  <time dateTime={check.recorded_at}>
                    {fullDate.format(new Date(check.recorded_at))}
                  </time>
                  <OutcomeBadge observation={check.observation} />
                  <span className="activity-row-meaning">{signalSummary(check)}</span>
                  <span className="activity-session-label">{sessionLabel(check)}</span>
                  <span className="activity-row-arrow" aria-hidden="true">→</span>
                </button>
              </li>
            ))}
          </ol>
        ) : <ActivityStatus phase={phase} total={current?.summary?.total} retainedTotal={current?.retainedTotal}
          unfiltered={filters.session === "all" && !filters.outcome} onRetry={() => load()} />}
        {phase === "ready" && checks.length === 0 && current?.retainedTotal === 0 && <FirstCheckPath />}
        {phase === "more-error" && (
          <p className="activity-more-message" role="alert">{current.cursorExpired
            ? "Some older checks expired. Reload the list to keep browsing."
            : "Cadence couldn’t load the older checks. Try again."}</p>
        )}
        {current?.next && (
          <Button className="activity-more" disabled={phase === "more"}
            onClick={() => load(current.cursorExpired ? null : current.next)}>
            {phase === "more" ? "Loading older checks…" : current.cursorExpired ? "Reload list" : "Load more"}
          </Button>
        )}
      </section>
      <details className="activity-legend">
        <summary>What these mean</summary>
        <dl>
          {VERDICTS.map((observation) => (
            <div key={observation}>
              <dt><OutcomeBadge observation={observation} /></dt>
              <dd>{OUTCOMES[observation].meaning}</dd>
            </div>
          ))}
        </dl>
      </details>
      {selected && <CheckDetail check={selected} onClose={() => setSelected(null)} />}
    </div>
  );
}
