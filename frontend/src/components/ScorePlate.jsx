import "./score-plate.css";

export function ScoreStaff({ from = 14, to = 226, top = 26, gap = 14 }) {
  return <path className="plate-rule" d={Array.from({ length: 5 }, (_, i) => (
    "M" + from + " " + (top + i * gap) + "H" + to
  )).join(" ")} />;

}

export function HoldMarks({ marks, tone = "accent" }) {
  return <g className={"plate-marks plate-" + tone}>
    {marks.map(([x, y, width]) => <rect key={x} x={x} y={y} width={width} height="6" rx="2" />)}
  </g>;

}

export function DeviceCue() {
  return <>
    <path className="plate-strong" d="M82 37V26h14m48 0h14v11m0 38v11h-14m-48 0H82V75" />
    <path className="plate-accent plate-stroke" d="m120 38 18 18-18 18-18-18Z" />
    <path className="plate-accent plate-stroke" d="m114 56 4 4 8-9" />
  </>;

}

export function ScorePlate({ children, label, className = "", viewBox = "0 0 240 112" }) {
  return <svg className={"score-plate " + className} viewBox={viewBox}
    role={label ? "img" : undefined} aria-label={label} aria-hidden={label ? undefined : true}
    fill="none" focusable="false">
    {children}
  </svg>;

}
