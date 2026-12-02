import { StaffRules } from "../../components/RhythmPlot.jsx";

export default function VerdictMeasure({ verdict }) {
  const signals = [["keyboard", "Typing", 132], ["pointer", "Pointer", 348]].flatMap(([key, label, x]) => {
    const score = verdict.modalities?.[key]?.score;
    return Number.isFinite(score) ? [{ key, label, x, score, met: score >= .5 }] : [];
  });
  if (!signals.length) return null;
  return (
    <figure className="verdict-measure">
      <figcaption>Comparison measure</figcaption>
      <div className="verdict-legend"><span>Enrolled threshold ━</span><span>This session ◆</span></div>
      <svg viewBox="0 0 480 72" aria-hidden="true">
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
    </figure>
  );
}
