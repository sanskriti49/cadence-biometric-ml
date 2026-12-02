import { memo, useId } from "react";

export const TRACE_LENGTH = 48;
const RULES = [17, 28, 39, 50, 61];
const WIDTH = 480;

function exampleNotes(values) {
  return values.flatMap((value, index) => value ? [{
    start_ms: index / TRACE_LENGTH * 15000,
    end_ms: index / TRACE_LENGTH * 15000 + value * 65,
  }] : []);
}

export function StaffRules({ top = 0 }) {
  return <g className="score-rules">{RULES.map((y) => <path key={y} d={`M0 ${y + top}H480`} />)}</g>;
}

export function ScoreNoteGlyph({ radius }) {
  return <><path d="M3 0v-13" /><ellipse rx={radius} ry="3" transform="rotate(-18)" /></>;
}

const ScoreMarks = memo(function ScoreMarks({ keyboard, pointer, notes, baton, duration }) {
  const keys = notes ?? exampleNotes(keyboard);
  const path = (baton ?? pointer.map((value, i) => ({ at_ms: i * duration / TRACE_LENGTH, x: .5, y: value / 9 })))
    .map(({ at_ms, x, y }, index) => `${index ? "L" : "M"}${(at_ms / duration * WIDTH).toFixed(1)} ${(99 - (x * .25 + y * .75) * 22).toFixed(1)}`)
    .join(" ");
  return (
    <>
      <g className="rhythm-slots">
        {keys.map(({ start_ms, end_ms }) => {
          const dwell = Math.max(0, end_ms - start_ms);
          const x = Math.min(WIDTH - 4, Math.max(4, start_ms / duration * WIDTH));
          const y = 59 - Math.min(38, dwell / 5.8);
          return <g key={start_ms} className="score-note" transform={`translate(${x} ${y})`}>
            <ScoreNoteGlyph radius={Math.min(5, 2.6 + dwell / 80)} />
            {notes && <path className="score-hold" d={`M0 6h${dwell / duration * WIDTH}`} />}
          </g>;
        })}
        {path && <path className="score-baton" pathLength="1" d={path} />}
      </g>
    </>
  );
});
const empty = [];

export default function RhythmPlot({ keyboard = empty, pointer = empty, notes, baton,
  duration = 15000, progress, replaying = false, revealed, className = "" }) {
  const clip = useId();
  const playing = replaying || revealed !== undefined;
  const cursor = Number.isFinite(progress)
    ? Math.min(1, Math.max(0, progress)) : null;
  return (
    <div className={`rhythm-plot ${playing ? "rhythm-plot--playback" : ""} ${className}`}
      style={revealed === undefined ? undefined : { "--played": revealed }} aria-hidden="true">
      <svg className="score-plot" viewBox="0 0 480 110" preserveAspectRatio="none">
        <StaffRules />
        <path className="score-lane-rule" d="M0 73H480" />
        {playing && <defs><clipPath id={clip}><rect className="score-reveal" x="0" y="0" height="110" /></clipPath></defs>}
        <g clipPath={playing ? `url(#${clip})` : undefined}>
          <ScoreMarks keyboard={keyboard} pointer={pointer} notes={notes} baton={baton} duration={duration || 15000} />
        </g>
        {(replaying || cursor !== null) && <path className="score-cursor" d="M0 8V101"
          style={cursor === null ? undefined : { "--cursor": cursor }} />}
      </svg>
      <div className="score-legend"><span>Keys · dwell</span><span>Pointer · baton</span></div>
    </div>
  );
}
