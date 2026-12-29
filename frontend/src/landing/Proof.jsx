import { Link } from "react-router";

const TAKEOVERS = 446, CAUGHT = 368, OWNERS = 38;
// The order of the bars carries no meaning, so the misses are scattered with a fixed seed.
const missed = new Set();
for (let seed = 7; missed.size < TAKEOVERS - CAUGHT;) {
  seed = (seed * 48271) % 2147483647;
  missed.add(seed % TAKEOVERS);
}

const scopes = [
  { title: "This is its job", items: [
    ["An open laptop or shared computer", "Someone carries on in your signed-in tab. After repeated different checks or 10 quiet minutes, the session locks."],
  ] },
  { title: "It can help", items: [
    ["A stolen password", "The thief still has to type like you while they use the protected page. Strong sign-in comes first."],
    ["A shared login", "A second person may show a different rhythm. Permissions and audit logs still matter."],
  ] },
  { title: "Use something else", items: [
    ["Stolen cookies or tokens", "Cadence can’t see a session used outside the protected tab. Expire and revoke sessions."],
    ["Repeated sign-in prompts", "Tiring someone into approving a prompt is a sign-in problem."],
    ["Bots and scripts", "Cadence flags some machine-like input, but use proper anti-bot tools."],
  ] },
];

const sample = [["d", 7], ["e", 11], ["a", 6], ["r", 9], [" ", 5], ["d", 8], ["i", 5], ["a", 10], ["r", 7], ["y", 12]];

export default function Proof() {
  return (
    <>
      <section id="why-cadence" className="proof" aria-labelledby="proof-title">
        <div className="wrap">
          <header className="proof-head">
            <h2 id="proof-title">It catches most takeovers. Here are the ones it missed.</h2>
            <p>Each bar is one simulated takeover, replayed from recordings of real people typing. The short pink ones got through.</p>
          </header>
          <div className="proof-field" role="img" aria-label={`${CAUGHT} of ${TAKEOVERS} simulated takeovers were locked. ${TAKEOVERS - CAUGHT} were missed.`}>
            {Array.from({ length: TAKEOVERS }, (_, i) => <i key={i} data-missed={missed.has(i) || undefined} />)}
          </div>
          <dl className="proof-figures">
            <div><dt>takeovers locked</dt><dd>{CAUGHT} <small>of {TAKEOVERS}</small></dd></div>
            <div><dt>owners locked out by mistake</dt><dd>1 <small>of {OWNERS}</small></dd></div>
            <div><dt>typical time to lock, at normal pace</dt><dd>60 <small>seconds</small></dd></div>
          </dl>
          <p className="proof-caveat">From a public dataset of people filling in a form. Pauses were simulated, and the time comes from the 16-person test group. Accuracy with everyday browser use hasn’t been measured yet. <Link className="public-text-link" to="/guide#the-evidence">Read the evaluation</Link></p>
        </div>
      </section>

      <section className="sees" aria-labelledby="sees-title">
        <div className="wrap sees-grid">
          <div>
            <h2 id="sees-title">It hears the rhythm, not the words.</h2>
            <p>Rhythm checks use when keys go down and up, and how the pointer moves. The letters aren’t included. Your rhythm is stored encrypted, and you can delete it in Settings.</p>
            <p>If you save a note in Cadence, that text is stored separately. <Link className="public-text-link" to="/privacy#data-and-storage">See what gets stored</Link></p>
          </div>
          <div className="sees-demo" role="img" aria-label="You type the words dear diary. The rhythm check gets only bars showing key timing.">
            <span>You type</span>
            <div className="sees-row">{sample.map(([letter, width], i) => <b key={i} style={{ flexGrow: width }}>{letter}</b>)}</div>
            <span>The check gets</span>
            <div className="sees-row sees-row--bars">{sample.map(([, width], i) => <i key={i} style={{ flexGrow: width }} />)}</div>
          </div>
        </div>
      </section>

      <section id="security" className="scope" aria-labelledby="security-title">
        <div className="wrap">
          <h2 id="security-title">What it’s for, and what it isn’t</h2>
          <div className="scope-grid">
            {scopes.map(({ title, items }) => (
              <section key={title} aria-label={title}>
                <h3>{title}</h3>
                <dl>{items.map(([name, body]) => <div key={name}><dt>{name}</dt><dd>{body}</dd></div>)}</dl>
              </section>
            ))}
          </div>
          <p className="scope-limits">A new keyboard, an injury or a long day can change how you type, and someone could try to copy you. That’s why rhythm only raises the question. Your passkey gives the answer, and saving a note always asks for it. <Link className="public-text-link" to="/privacy#the-boundary">Read the threat model</Link></p>
        </div>
      </section>
    </>
  );
}
