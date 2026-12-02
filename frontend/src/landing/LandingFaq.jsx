import { Link } from "react-router";

const questions = [
  {
    icon: "passkey",
    question: "What do I need to get started?",
    answer: "Use a browser and device that support passkeys. Create a passkey, then practice typing and moving your pointer so Cadence can learn your usual rhythm.",
  },
  {
    icon: "keyboard",
    question: "Does Cadence read what I type?",
    answer: "Rhythm checks use key timing and pointer movement. They leave out the words you type and input in password fields. Your workspace note is saved separately when you choose Save note.",
    link: ["/privacy#data-and-storage", "See what gets stored"],
  },
  {
    icon: "clock",
    question: "When will it ask for my passkey?",
    answer: "A sustained change in rhythm or a long idle period can pause the session. Saving a note may also ask for your passkey if Cadence needs a fresh check.",
  },
  {
    icon: "wave",
    question: "What should I do if a check is unclear?",
    answer: "Usually you can keep working. An unclear result means the comparison didn’t point either way. If prompts become frequent after switching keyboards or pointing devices, practice again in Settings.",
    link: ["/guide#read-a-check", "See example results"],
  },
  {
    icon: "window",
    question: "Does it watch other tabs or apps?",
    answer: "During protection, Cadence checks activity in its own Session Desk. It’s designed to notice when someone else takes over that browser session while it’s signed in.",
    link: ["/privacy#the-boundary", "See what protection covers"],
  },
  {
    icon: "trash",
    question: "Where can I review or delete my check history?",
    answer: "After signing in, open Activity to review retained checks across sessions. In Settings, Delete your rhythm removes your saved rhythm, note, and rhythm check history together. Cadence asks for your passkey before deleting them.",
    link: ["/activity", "Open Activity"],
  },
];

/* Small line icons, drawn on a 24px grid. They inherit colour from the tile. */
const icons = {
  passkey: (
    <>
      <circle cx="8" cy="12" r="3.5" />
      <path d="M11.5 12H21M17.5 12v3M20.5 12v2.5" />
    </>
  ),
  keyboard: (
    <>
      <rect x="3" y="6" width="18" height="12" rx="2.5" />
      <path d="M7 10h.01M11 10h.01M15 10h.01M7 14h10" />
    </>
  ),
  clock: (
    <>
      <circle cx="12" cy="12" r="8.5" />
      <path d="M12 7.5V12l3 2" />
    </>
  ),
  wave: <path d="M3 12h3l2-5 4 10 3-7 1.5 2H21" />,
  window: (
    <>
      <rect x="3" y="5" width="18" height="14" rx="2.5" />
      <path d="M3 9.5h18" />
    </>
  ),
  trash: <path d="M4.5 7h15M9.5 7V4.5h5V7M6.5 7l1 12.5h9l1-12.5M10.5 11v5M13.5 11v5" />,
};

function Icon({ name }) {
  return (
    <svg viewBox="0 0 24 24" width="22" height="22" fill="none" stroke="currentColor" strokeWidth="1.6" strokeLinecap="round" strokeLinejoin="round" aria-hidden="true">
      {icons[name]}
    </svg>
  );
}

/* [start, length] of each keypress, in timeline units. Yours repeats a steady
   beat; the other person's timing is uneven. */
const mine = [[0, 12], [26, 8], [44, 14], [74, 9], [92, 12], [122, 8], [140, 14], [170, 9], [188, 12], [218, 8], [236, 14], [266, 10]];
const other = [[0, 9], [18, 12], [48, 7], [62, 13], [96, 8], [104, 10], [142, 12], [162, 7], [200, 13], [214, 9], [258, 8], [282, 12]];
const X0 = 24;
const SCALE = 1.25;

function RhythmArt() {
  return (
    <svg
      className="faq-rhythm"
      viewBox="0 0 420 300"
      role="img"
      aria-label="Two typing traces and two pointer paths. Yours keeps a steady beat. A second person’s timing drifts, and the paths split apart at the point where Cadence asks for a passkey."
    >
      <defs>
        <pattern id="faq-rhythm-dots" width="20" height="20" patternUnits="userSpaceOnUse">
          <circle cx="2" cy="2" r="1" className="rhythm-dot" />
        </pattern>
      </defs>
      <rect width="420" height="300" fill="url(#faq-rhythm-dots)" />

      <text x="24" y="32" className="rhythm-label rhythm-label-mine">You</text>
      {mine.map(([s, l], i) => (
        <rect key={i} className="rhythm-key rhythm-key-mine" x={X0 + s * SCALE} y="40" width={l * SCALE} height="16" rx="3" />
      ))}

      <text x="24" y="82" className="rhythm-label">Someone else</text>
      {other.map(([s, l], i) => (
        <rect key={i} className="rhythm-key rhythm-key-other" style={{ "--i": i }} x={X0 + s * SCALE} y="90" width={l * SCALE} height="16" rx="3" />
      ))}

      <text x="24" y="136" className="rhythm-label">Pointer</text>
      <path className="rhythm-guide" d="M200 146V258" />
      <path className="rhythm-path rhythm-path-other" d="M24 230C80 160 130 250 200 196L222 172L240 224L266 166L288 232L316 176L342 236L366 184L396 226" />
      <path className="rhythm-path rhythm-path-mine" d="M24 230C80 160 130 250 200 196S320 150 396 186" />

      <circle cx="200" cy="196" r="11" className="rhythm-ring" />
      <circle cx="200" cy="196" r="4.5" className="rhythm-node" />

      <g transform="translate(112 258)">
        <rect width="196" height="30" rx="15" className="rhythm-pill" />
        <g transform="translate(14 5) scale(.8)" fill="none" strokeWidth="1.8" strokeLinecap="round" strokeLinejoin="round" className="rhythm-pill-icon">
          <circle cx="8" cy="12" r="3.5" />
          <path d="M11.5 12H21M17.5 12v3M20.5 12v2.5" />
        </g>
        <text x="42" y="20" className="rhythm-pill-text">Passkey asked</text>
      </g>
    </svg>
  );
}

export default function LandingFaq() {
  return (
    <section id="faq" className="public-wrap landing-chapter landing-faq" aria-labelledby="faq-title">
      <header className="landing-faq-head">
        <h2 id="faq-title" className="chapter-title">Questions about Cadence</h2>
        <p className="landing-faq-lede">How rhythm checks work, what they see, and when your passkey comes in.</p>
        <RhythmArt />
      </header>

      <div className="landing-faq-body">
        <div className="landing-faq-items">
          {questions.map(({ icon, question, answer, link }) => (
            <details key={question} name="landing-faq">
              <summary>
                <span className="faq-icon"><Icon name={icon} /></span>
                <span className="faq-question">{question}</span>
              </summary>
              <div className="landing-faq-answer">
                <p>{answer}</p>
                {link && <Link className="public-text-link" to={link[0]}>{link[1]} <span aria-hidden="true">↗</span></Link>}
              </div>
            </details>
          ))}
        </div>

        <p className="landing-faq-more">
          Want the full picture? Read the <Link className="public-text-link" to="/guide">guide</Link> or the <Link className="public-text-link" to="/privacy">privacy page</Link>.
        </p>
      </div>
    </section>
  );
}
