import TrustDiagram, { DiagramArrow } from "../../components/TrustDiagram.jsx";

const paths = [
  ["Timing from a live window", "Key press and release times, plus pointer coordinates, timestamps and event types.",
    "Sent for comparison", "The server scores the timing against your enrolled rhythm.",
    "Check record and replay digest", "The check stores its result and signal details. The server uses a digest to detect repeats for 24 hours."],
  ["Practice samples", "Practice uses the same timing signals.",
    "Sent during practice and setup", "The server checks sample quality. Saving your rhythm sends the selected samples and requires a passkey.",
    "Encrypted rhythm profile", "The server builds and stores the reference. It also records digests for submitted enrollment samples."],
  ["Workspace note", "The text you entered in the note field.",
    "Sent on Save note", "The server checks that the session can save. You may be asked for a passkey.",
    "Saved note", "The text is stored separately from the rhythm profile and check records."],
];

export default function PrivacyFlow() {
  return (
    <TrustDiagram title="Where the data goes"
      description="The server processes timing for checks and enrollment. Saving the note is a separate request that sends its text.">
      {paths.map(([input, inputDetail, request, requestDetail, stored, storedDetail]) => (
        <div className="diagram-row" key={input}>
          <div className="diagram-node">
            <span data-diagram-cue aria-hidden="true" /><strong>{input}</strong><p>{inputDetail}</p>
          </div>
          <DiagramArrow />
          <div className="diagram-node">
            <strong>{request}</strong><p>{requestDetail}</p>
          </div>
          <DiagramArrow />
          <div className="diagram-node"><strong>{stored}</strong><p>{storedDetail}</p></div>
        </div>
      ))}
      <div className="diagram-exclusion">
        <svg className="diagram-arrow" viewBox="0 0 30 16" width="30" height="16" aria-hidden="true">
          <path pathLength="1" data-diagram-line d="M2 4h9v4h15m0-4v8" />
        </svg>
        <div className="diagram-node diagram-node--device">
          <span data-diagram-cue aria-hidden="true" />
          <strong>Kept out of the rhythm payload</strong>
          <p>Typed characters and key codes. Key codes only pair events in browser memory. Cadence skips key timing in password and marked private fields, and ignores touch pointer events.</p>
        </div>
      </div>
      <p className="diagram-boundary"><strong>Delete your rhythm.</strong> Passkey-authorized deletion removes your rhythm profile, checks, recording digests, study runs and saved note. Your passkey and account remain available for setup.</p>
    </TrustDiagram>
  );
}
