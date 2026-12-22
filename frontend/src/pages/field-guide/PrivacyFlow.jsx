import { ScorePlate } from "../../components/ScorePlate.jsx";
import { useId } from "react";
import EditorialArt from "../../components/EditorialArt.jsx";
import TrustDiagram from "../../components/TrustDiagram.jsx";

const lanes = [
  ["Live rhythm check", "Key press and release times plus pointer events", "Check result and 24-hour replay digest", "check"],
  ["Practice and enrollment", "Timing samples. The server checks their quality.", "Encrypted rhythm profile and sample digests when you save with a passkey", "practice"],
  ["Workspace note", "Note text, sent only when you choose Save note", "Saved note, stored separately", "note"],
];

function DataRoute({ kind }) {
  return <EditorialArt className="privacy-route-plate" scene={kind} animated />;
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
