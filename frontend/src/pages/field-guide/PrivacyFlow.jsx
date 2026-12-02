import { useId } from "react";
import { HoldMarks, ScorePlate, ScoreStaff } from "../../components/ScorePlate.jsx";
import TrustDiagram from "../../components/TrustDiagram.jsx";

const lanes = [
  ["Live rhythm check", "Key press and release times plus pointer events", "Check result and 24-hour replay digest", "check"],
  ["Practice and enrollment", "Timing samples. The server checks their quality.", "Encrypted rhythm profile and sample digests when you save with a passkey", "practice"],
  ["Workspace note", "Note text, sent only when you choose Save note", "Saved note, stored separately", "note"],
];

function DataRoute({ kind }) {
  const tone = kind === "note" ? "ink" : kind === "practice" ? "match" : "accent";
  const stroke = "plate-" + tone + " plate-stroke";
  return (
    <ScorePlate className="privacy-route-plate">
      {kind === "note" ? <path className="plate-ink plate-stroke" d="M17 26h45v60H17zM27 43h25M27 55h25M27 67h16" /> : <>
        <ScoreStaff from={12} to={76} top={32} gap={10} />
        <HoldMarks tone={tone} marks={[[15, 49, 11], [32, 39, 9], [45, 55, 16], [64, 45, 8]]} />
        <path className={stroke} d="M14 80q13-10 26-2t32-3" />
      </>}
      <path data-diagram-line pathLength="1" className={stroke + " plate-draw"} d="M83 55h59m-6-6 6 6-6 6" />
      <g data-diagram-cue>
        <path className="plate-strong" d="M157 29h59v60h-59zM162 24h59v60" />
        {kind === "check" && <path className={stroke} d="m168 56 6 6 10-13m8 5h13m-13 11h13" />}
        {kind === "practice" && <HoldMarks tone={tone} marks={[[166, 44, 23], [173, 55, 34], [168, 67, 28]]} />}
        {kind === "note" && <path className={stroke} d="M168 46h37m-37 12h37m-37 12h25" />}
      </g>
    </ScorePlate>
  );
}

export default function PrivacyFlow() {
  const hatch = useId();
  return (
    <TrustDiagram title="Where the data goes" description="Timing and note text take separate routes to the server.">
      <ul className="privacy-routes" role="list">
        {lanes.map(([title, input, saved, kind]) => (
          <li key={kind}>
            <h4>{title}</h4>
            <DataRoute kind={kind} />
            <dl>
              <div><dt>Sent</dt><dd>{input}</dd></div>
              <div><dt>Kept</dt><dd>{saved}</dd></div>
            </dl>
          </li>
        ))}
      </ul>
      <div className="privacy-exclusion">
        <ScorePlate viewBox="0 0 100 52">
          <defs>
            <pattern id={hatch} width="6" height="6" patternUnits="userSpaceOnUse">
              <path className="plate-strong" d="M0 6 6 0" />
            </pattern>
          </defs>
          <path className="plate-strong plate-dash" d="M3 36h94" />
          <g data-diagram-cue>
            <path className="plate-ink plate-stroke" d="M12 10h32v16H12zm43 0h32v16H55z" fill={"url(#" + hatch + ")"} />
            <path className="plate-ink plate-stroke" d="M10 45l80-40" />
          </g>
        </ScorePlate>
        <div>
          <strong>Outside the rhythm payload</strong>
          <p>Typed characters stay out. Key codes only pair events in browser memory. Password and marked private fields are skipped, as are touch pointer events.</p>
        </div>
      </div>
      <p className="diagram-boundary"><strong>Your passkey.</strong> Cadence stores its public key. The device or passkey provider manages the private key.</p>
      <p className="diagram-boundary"><strong>Delete your rhythm.</strong> A passkey authorizes deletion of your profile, checks, recording digests, study runs and saved note. Your account and passkey remain.</p>
    </TrustDiagram>
  );
}
