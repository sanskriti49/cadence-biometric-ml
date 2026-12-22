import { Link } from "react-router";
import OutcomeBadge from "../components/OutcomeBadge.jsx";
import EditorialArt from "../components/EditorialArt.jsx";
import { ScorePlate } from "../components/ScorePlate.jsx";
import TrustDiagram from "../components/TrustDiagram.jsx";
import "./landing-chapters.css";

const reasons = [
  ["After sign-in", "Sign-in is one moment. Sessions last longer.",
    "The password prompt is over, but the tab is still open. Cadence compares active windows with the rhythm you taught it."],
  ["In the background", "Keep working.",
    "Ordinary typing and movement supply the signal. The passkey comes out when the session needs a closer look."],
  ["Your data", "Keep control of your reference.",
    "Your rhythm profile is encrypted. Teach it again if your setup changes, or remove it from Settings."],
  ["At the handover", "An unlocked tab can ask again.",
    "When someone else takes over, a sustained shift in the rhythm can pause the session. So can a long idle stretch."],
  ["In the browser", "Use the browser you work in.",
    "There’s no desktop agent to install. Set up Cadence in a supported browser with a compatible passkey."],
  ["On record", "Review what changed.",
    "Activity keeps a history across sign-ins so you can revisit a check after the moment has passed."],
];

const applications = [
  "Banking and payments", "Health records", "Remote teams", "Admin consoles",
  "Online assessments", "Shared devices",
];

const threatRows = [
  {
    name: "Unattended or shared device", scope: "direct",
    event: "Someone continues in an unlocked, signed-in tab.",
    response: "Cadence can restrict the session after sustained rhythm changes or inactivity. The passkey lets the owner resume.",
  },
  {
    name: "Stolen credentials", scope: "limited",
    event: "A valid password gets someone into the account.",
    response: "An enrolled rhythm can give a second signal when a person uses the monitored tab. Protecting credentials remains a sign-in concern.",
  },
  {
    name: "Session hijacking or cookie theft", scope: "outside",
    event: "A stolen session is reused away from the monitored tab.",
    response: "Use session expiry and revocation for stolen sessions. Cadence’s live comparisons cover activity in the monitored tab.",
  },
  {
    name: "MFA approval fatigue", scope: "outside",
    event: "Repeated approval requests wear down the person receiving them.",
    response: "Routine rhythm checks run quietly. If the session calls for a passkey, the person using it still has to verify.",
  },
  {
    name: "Insider misuse", scope: "limited",
    event: "Someone misuses authorized access or shares a login.",
    response: "A different person at a shared login may produce a different rhythm. Permissions and audit logs address misuse by an authorized user.",
  },
  {
    name: "Scripted or bot input", scope: "outside",
    event: "Automation sends events or requests in place of a person.",
    response: "The browser supplies the timing signal. Use separate anti-abuse controls for automation.",
  },
];

const threatScopes = {
  direct: { label: "In scope", observation: "genuine_like" },
  limited: { label: "Limited signal", observation: "uncertain" },
  outside: { label: "Outside scope", observation: "insufficient" },
};

function SessionScore() {
  return (
    <figure className="chapter-score">
      <EditorialArt scene="why" />
      <figcaption><span>Same signed-in tab</span><span>Different person at the keyboard</span></figcaption>

    </figure>

  );
}

function WhyCadence({ sessionDeskPath }) {
  return (
    <section id="why-cadence" className="public-wrap landing-chapter why-chapter" aria-labelledby="why-title">
      <div className="why-overview">
        <div className="why-lead">
          <SessionScore />
          <header>
            <p className="chapter-tag">Why Cadence</p>

            <h2 id="why-title" className="chapter-title">
              A password gets you in. <em>The rhythm keeps going.</em>

            </h2>

            <p className="chapter-intro">
              A shared laptop can stay signed in when the person using it changes. Cadence gives that session a reason to check again.
            </p>

          </header>

        </div>

        <ol className="chapter-reasons" role="list">
          {reasons.map(([tag, heading, body], index) => (
            <li key={tag}>
              <span className="chapter-number" aria-hidden="true">{String(index + 1).padStart(2, "0")}</span>

              <div>
                <p className="chapter-tag">{tag}</p>

                <h3>{heading}</h3>

                <p>{body}</p>

              </div>

            </li>

          ))}
        </ol>

      </div>

      <div className="chapter-applications">
        <h3 className="chapter-tag">Where this could matter</h3>

        <ul role="list">{applications.map((name) => <li key={name}>{name}</li>)}</ul>
      </div>

      <aside className="why-claims" aria-labelledby="why-boundary">
        <h3 id="why-boundary">What Cadence won’t claim</h3>

        <div>
          <p>A match means the timing looked familiar. An unclear result means the comparison didn’t point either way. Your passkey handles verification.</p>

          <Link className="public-text-link" to="/privacy#data-and-storage">
            Read what Cadence stores <span aria-hidden="true">↗</span>

          </Link>

        </div>

      </aside>

      <div className="chapter-close">
        <p>Sign-in opens the door. <em>Cadence keeps watch on the room.</em></p>
        <div className="public-actions chapter-actions">
          <Link className="public-button public-button-primary" to={sessionDeskPath}>Try the session desk</Link>

          <Link className="public-text-link" to="/guide">Read the rhythm guide <span aria-hidden="true">↗</span></Link>
        </div>

      </div>

    </section>

  );
}

function ThreatResponse({ scope, children }) {
  const { label, observation } = threatScopes[scope];
  return (
    <div className="threat-response">
      <p className="chapter-tag">
        <span aria-hidden="true"><OutcomeBadge observation={observation} iconOnly /></span>{label}

      </p>

      <p>{children}</p>

    </div>

  );
}

function ThreatMap() {
  return (
    <div className="threat-map">
      <h3>Threat map</h3>

      <table className="threat-table" aria-label="Threat map">
        <thead><tr><th scope="col">Threat</th><th scope="col">What happens</th><th scope="col">What Cadence adds</th></tr></thead>

        <tbody>{threatRows.map(({ name, scope, event, response }) => (
          <tr key={name}>
            <th scope="row">{name}</th>

            <td>{event}</td>

            <td><ThreatResponse scope={scope}>{response}</ThreatResponse></td>
          </tr>

        ))}</tbody>

      </table>

      <ul className="threat-list" aria-label="Threat map" role="list">
        {threatRows.map(({ name, scope, event, response }) => (
          <li key={name}>
            <h4>{name}</h4>

            <p>{event}</p>

            <details>
              <summary>What Cadence adds <span className="sr-only">for {name}</span></summary>
              <ThreatResponse scope={scope}>{response}</ThreatResponse>

            </details>

          </li>

        ))}
      </ul>

    </div>

  );
}

const handover = [
  ["Someone takes over the tab", "The rhythm can change as someone else types or moves the pointer.", "handover"],
  ["Low scores repeat", "One unusual check alone won’t pause the session.", "repeat"],
  ["Session pauses", <>Choose <b>Use my passkey</b> to open the device prompt.</>, "verify"],
];

function HandoverPlate({ stage }) {
  return <EditorialArt className="security-handover-plate" scene={stage} animated />;
}

function SecurityChapter({ playing, onPlay }) {
  return (
    <section id="security" className="landing-chapter security-chapter" aria-labelledby="security-title">
      <div className="public-wrap security-inner">
        <header>
          <p className="chapter-tag">Security <span aria-hidden="true">/</span> Built for security teams</p>

          <h2 id="security-title" className="chapter-title">
            The session is still valid. <em>The person at the keyboard may have changed.</em>

          </h2>

          <p className="chapter-intro">
            In the Session Desk, Cadence can ask for passkey verification before a note is saved.
          </p>

        </header>

        <TrustDiagram title="From a handover to verification"
          description="A possible handover in an enrolled tab."
          active={playing} onPlay={onPlay}>
          <ol className="security-score-labels" role="list">
            {handover.map(([title, explanation, stage]) => (
              <li key={stage}>
                <HandoverPlate stage={stage} />

                <div><strong>{title}</strong><span>{explanation}</span></div>

              </li>

            ))}
          </ol>

          <div className="security-outside">
            <ScorePlate viewBox="0 0 102 35">
              <path className="plate-strong plate-dash" d="M3 18h32m35 0h29" />
              <path className="plate-ink plate-stroke" d="M43 5v26M62 5v26" />
            </ScorePlate>

            <p><strong>Outside the monitored tab.</strong> Rhythm checks can’t see a stolen token used elsewhere or activity in other tabs and apps.</p>
          </div>

        </TrustDiagram>

        <ThreatMap />
        <div className="security-notes">
          <section aria-labelledby="security-fit">
            <h3 id="security-fit">How it fits</h3>

            <ol className="security-sequence" role="list">
              <li>Sign-in controls</li><li>Rhythm checks</li><li>Passkey if needed</li><li>Activity review</li>
            </ol>

            <p>Use this signal alongside passkeys, MFA, and session expiry. Each handles a different part of the session.</p>

          </section>

          <section aria-labelledby="security-review">
            <h3 id="security-review">Built to be reviewed</h3>

            <ul className="security-review">
              <li><strong>Evidence on the check.</strong> See whether typing, pointer movement, or both supplied a comparison.</li>
              <li><strong>History across sign-ins.</strong> Filter retained checks by time, outcome, or the current session.</li>
              <li><strong>A next step.</strong> A difference asks you to review the session. It can have everyday causes.</li>
            </ul>

          </section>

        </div>

        <aside className="chapter-boundary" aria-labelledby="security-limits">
          <h3 id="security-limits">Limits, stated plainly</h3>

          <p>Fatigue, an injury, a different keyboard, or a touchscreen can change your rhythm.
            Someone can also try to imitate it. Cadence uses the result to decide when a passkey check is worth asking for.
            The current evaluation replays public typing and mouse data. Accuracy in everyday browser use still needs a dedicated study.</p>

        </aside>

        <div className="chapter-close">
          <p>Let rhythm raise the question. <em>Let the passkey answer it.</em></p>
          <div className="public-actions chapter-actions">
            <Link className="public-button public-button-secondary" to="/privacy#the-boundary">See the threat model</Link>

            <Link className="public-text-link" to="/guide#the-evidence">Read the evaluation <span aria-hidden="true">↗</span></Link>
          </div>

        </div>

      </div>

    </section>

  );
}

export default function LandingChapters({ sessionDeskPath, playingSecurity, onPlaySecurity }) {
  return <><WhyCadence sessionDeskPath={sessionDeskPath} /><SecurityChapter playing={playingSecurity} onPlay={onPlaySecurity} /></>;

}
