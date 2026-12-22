import EditorialArt from "../../components/EditorialArt.jsx";
import TrustDiagram, { DiagramArrow } from "../../components/TrustDiagram.jsx";

function HandoffPlate({ stage, setup }) {
  const scene = stage === "device" ? "verify" : stage === "after" ? (setup ? "codes" : "home-check") : "before";
  return <EditorialArt className="setup-handoff-plate" scene={scene} animated />;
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
