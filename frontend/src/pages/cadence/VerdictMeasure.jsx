import { StaffRules } from "../../components/RhythmPlot.jsx";
import { comparedSignals } from "../../lib/signalEvidence.js";

export default function VerdictMeasure({ verdict, compact = false }) {
  const signals = comparedSignals(verdict).map((entry) => ({
    ...entry, x: entry.key === "keyboard" ? 132 : 348, met: entry.score >= .5,
  }));
  if (!signals.length) return null;
  return (
    <figure className="verdict-measure">
      <figcaption>Signals behind this check</figcaption>

      <div className="verdict-legend"><span>Personal threshold (0.50) ━</span><span>This window ◆</span></div>

      <svg viewBox="0 0 480 72" width="480" height="72" aria-hidden="true">
        <StaffRules />
        {signals.map(({ key, x, score, met }) => (
          <g key={key} className={met ? "measure-match" : "measure-drift"}>
            <path className="measure-reference" d={`M${x - 34} 39h68`} />

            <path className="measure-distance" d={`M${x} 39V${39 - (score - .5) * 44}`} />

            <path className="measure-diamond" transform={`translate(${x} ${39 - (score - .5) * 44})`} d="M0 -5 6 0 0 5 -6 0Z" />
          </g>

        ))}
      </svg>

      <ul>{signals.map(({ key, label, score, met }) => (
        <li key={key}><strong>{label}</strong> {met ? "Met reference threshold" : "Below reference threshold"} · {score.toFixed(2)}</li>
      ))}</ul>

      {!compact && <p className="verdict-context">These are individual signal scores. The check outcome comes from the combined score.</p>}

    </figure>

  );
}
