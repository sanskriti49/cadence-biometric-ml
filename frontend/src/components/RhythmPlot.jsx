export const TRACE_LENGTH = 48;

export default function RhythmPlot({ keyboard = [], pointer = [], progress, replaying = false, className = "" }) {
  const lanes = [
    { label: "Keys", values: keyboard, kind: "keyboard", full: 3 },
    { label: "Pointer", values: pointer, kind: "pointer", full: 9 },
  ];
  return (
    <div className={`rhythm-plot ${replaying ? "rhythm-plot--playback" : ""} ${className}`} aria-hidden="true">
      {lanes.map(({ label, values, kind, full }) => (
        <div className="rhythm-lane" key={kind} data-kind={kind}>
          <span className="rhythm-lane-label">{label}</span>
          <div className="rhythm-track"><div className="rhythm-slots">
            {Array.from({ length: TRACE_LENGTH }, (_, slot) => {
              const intensity = Math.min(1, (values[slot] ?? 0) / full);
              return <i key={slot} className={intensity ? "has-input" : undefined}
                style={{ "--amplitude": intensity ? .22 + .78 * intensity : 0 }} />;
            })}
          </div></div>
        </div>
      ))}
      {replaying && <i className="rhythm-sweep" />}
      {progress !== undefined &&
        <i className="rhythm-sweep" style={{ left: `calc(var(--plot-gutter) + (100% - var(--plot-gutter)) * ${progress})` }} />}
    </div>
  );
}
