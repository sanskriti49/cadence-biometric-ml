import TrustDiagram, { DiagramArrow } from "../../components/TrustDiagram.jsx";

export default function PasskeyHandoff({ setup = false, screenTitle }) {
  return (
    <TrustDiagram title="What happens when you continue"
      description={setup
        ? "After Cadence accepts your account password, your device handles passkey creation. Cadence verifies the result before showing recovery codes."
        : "Cadence stays paused until it verifies the result from your device. Closing the prompt leaves the session paused."}>
      <div className="diagram-row">
        <div className="diagram-node">
          <span data-diagram-cue aria-hidden="true" />
          <span className="diagram-screen-label">Cadence screen</span>
          <strong>{screenTitle}</strong>
          <span className="diagram-control-label">{setup ? "Create passkey" : "Use my passkey"}</span>
        </div>
        <DiagramArrow />
        <div className="diagram-node diagram-node--device">
          <span data-diagram-cue aria-hidden="true" />
          <strong>Your device’s passkey prompt</strong>
          <p>{setup ? "Create the passkey on your device." : "Confirm with your saved passkey."}</p>
        </div>
        <DiagramArrow />
        <div className="diagram-node">
          <span data-diagram-cue aria-hidden="true" />
          <span className="diagram-screen-label">Back in Cadence</span>
          <strong>{setup ? "Save your recovery codes" : "Your session desk"}</strong>
          <p>{setup ? "Shown when passkey registration succeeds." : "Available after Cadence verifies your passkey."}</p>
        </div>
      </div>
    </TrustDiagram>
  );
}
