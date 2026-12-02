import { DeviceCue, HoldMarks, ScorePlate, ScoreStaff } from "../../components/ScorePlate.jsx";
import TrustDiagram, { DiagramArrow } from "../../components/TrustDiagram.jsx";

function HandoffPlate({ stage, setup }) {
  return (
    <ScorePlate className="setup-handoff-plate">
      {stage === "device" ? (
        <g data-diagram-cue>
          <path className="plate-rule" d="M20 56h200m-100-41v82" />
          <DeviceCue />
        </g>
      ) : (
        <>
          <path className="plate-strong" d="M33 19h174v74H33zM33 32h174M44 25h12" />
          {stage === "before" ? <g data-diagram-cue>
            <path className="plate-ink plate-stroke" d="M48 46h58m-58 11h83" />
            <path className="plate-accent plate-stroke" d="M48 69h74v14H48zm61 7h26m-5-5 5 5-5 5" />
          </g> : setup ? <g data-diagram-cue>
            <path className="plate-accent plate-stroke" d="M54 48h26m10 0h31m10 0h28m-105 13h42m10 0h25m10 0h40m-127 13h25m10 0h40m10 0h30" />
          </g> : <g data-diagram-cue>
            <ScoreStaff from={48} to={192} top={42} gap={9} />
            <HoldMarks tone="match" marks={[[52, 58, 17], [79, 49, 13], [106, 68, 24], [142, 51, 13], [163, 61, 21]]} />
          </g>}
        </>
      )}
    </ScorePlate>
  );
}

export default function PasskeyHandoff({ setup = false, screenTitle }) {
  return (
    <TrustDiagram title="What happens when you continue"
      description={setup
        ? "Cadence hands passkey creation to your device after accepting your account password."
        : "Closing the device prompt leaves the session paused."}>
      <div className="diagram-row">
        <div className="diagram-node">
          <HandoffPlate stage="before" />
          <span className="diagram-screen-label">Cadence screen</span>
          <strong>{screenTitle}</strong>
          <span className="diagram-control-label">{setup ? "Create passkey" : "Use my passkey"}</span>
        </div>
        <DiagramArrow />
        <div className="diagram-node diagram-node--device">
          <HandoffPlate stage="device" />
          <strong>Your device’s passkey prompt</strong>
          <p>{setup ? "Create the passkey on your device." : "Confirm with your saved passkey."}</p>
        </div>
        <DiagramArrow />
        <div className="diagram-node">
          <HandoffPlate stage="after" setup={setup} />
          <span className="diagram-screen-label">Back in Cadence</span>
          <strong>{setup ? "Save your recovery codes" : "Your session desk"}</strong>
          <p>{setup ? "Shown when passkey registration succeeds." : "Available after Cadence verifies your passkey."}</p>
        </div>
      </div>
    </TrustDiagram>
  );
}
