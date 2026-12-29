import { lazy, Suspense, useEffect, useRef, useState } from "react";
import { Link } from "react-router";
import { useAuth } from "../../auth.js";
import CadenceFooter from "../../components/CadenceFooter.jsx";
import PublicHeader from "../../components/PublicHeader.jsx";
import { HoldMarks, ScorePlate, ScoreStaff } from "../../components/ScorePlate.jsx";
import RhythmPlot from "../../components/RhythmPlot.jsx";
import OutcomeBadge from "../../components/OutcomeBadge.jsx";
import { OUTCOMES } from "../../lib/outcomes.js";
import "./field-guide.css";
import PrivacyFlow from "./PrivacyFlow.jsx";

const source = "https://github.com/sanskriti49/cadence-biometric-ml/blob/main/docs/";
function StaticPlayback({ onPosition, onFinish }) {
  useEffect(() => {
    onPosition(15);
    onFinish();
  }, [onPosition, onFinish]);
  return null;
}

const TimingPlayback = lazy(() => import("../../components/diagramMotion.jsx").then((module) => {
  module.registerDiagramMotion();
  return { default: module.TimingPlayback };
}, () => ({ default: StaticPlayback })));

const familiarKeys = [
  0, 0, 1.4, 2, 0, 1.7, 2.4, 0, .9, 2.3, 2, 0, 0, 1.5, 1.9, 0, 2, 1.6, 0, 2.4, 2, 0, 0, 1.1,
  1.8, 2.5, 0, 1.7, 1.4, 0, 2.2, 2.1, 0, 0, 1.9, 1.5, 0, 2, 2.3, 0, 1, 2.1, 1.9, 0, 2, 1.6, 0, 0,
];
const familiarPointer = [
  0, 0, 0, 1, 2, 3, 5, 7, 8, 7, 6, 4, 2, 0, 0, 0, 1, 3, 4, 5, 7, 7, 5, 3,
  0, 0, 0, 0, 0, 1, 3, 5, 7, 8, 8, 6, 3, 2, 0, 0, 0, 1, 3, 4, 5, 3, 1, 0,
];
const examples = [
  {
    observation: "genuine_like",
    keyboard: familiarKeys,
    pointer: familiarPointer,
    signals: "Typing and pointer both contribute in this example.",
    consequence: "Keep working. Cadence will compare the next window as activity comes in.",
  },
  {
    observation: "uncertain",
    keyboard: familiarKeys.map((value, index) => index > 22 && index < 37 ? value * .48 : value),
    pointer: familiarPointer.map((value, index) => index < 13 ? value * .42 : value),
    signals: "Typing and pointer both contribute in this example.",
    consequence: "Keep typing or moving as you normally would. The next window provides another comparison.",
  },
  {
    observation: "suspicious",
    keyboard: [
      0, 0, 3, 0, 0, 0, .8, 0, 0, 2.7, 0, 0, .8, 0, 0, 0, 0, 2.9, 0, 0, 0, 1.2, 1.8, 0,
      2.8, 0, 0, 0, 0, 0, 2.6, 0, 1.1, 0, 2.9, 0, 0, 0, 0, 0, 0, 2.8, 0, 1.2, 0, 0, 2.5, 0,
    ],
    pointer: familiarPointer.map((value, index) => index % 4 === 0 ? 8 : value * .24),
    signals: "Typing and pointer both contribute in this example.",
    consequence: "A new keyboard, fatigue, or another user can change the pattern. Cadence looks for sustained differences across recent checks.",
  },
  {
    observation: "insufficient",
    keyboard: familiarKeys.map((value, index) => index < 5 ? value : 0),
    pointer: familiarPointer.map((value, index) => index > 40 && index < 44 ? value : 0),
    signals: "Neither signal has enough usable timing in this example.",
    consequence: "Cadence skips the score. Continue normally to make a fresh sample available.",
  },
];

const stages = [
  ["It listens for 15 seconds", "Cadence collects the timing of your keys and mouse in stretches of about 15 seconds.", "capture"],
  ["It compares that with you", "Typing and mouse are each compared with the rhythm you taught it. One of them can be enough.", "compare"],
  ["It waits before locking", "One odd check does nothing. Three out of six lock the session, and so does a long quiet spell.", "decide"],
];

function ModelPlate({ kind }) {
  return (
    <ScorePlate className="guide-model-plate">
      <ScoreStaff />
      {kind === "capture" && <>
        <path className="plate-strong plate-dash" d="M20 15v82m200-82v82" />
        <HoldMarks marks={[[23, 44, 15], [48, 29, 24], [85, 56, 18], [116, 39, 16], [156, 51, 12], [181, 33, 20]]} />

        <path className="plate-match plate-stroke" d="M23 81c29-19 55 15 86 6s34-14 54-8 33 8 54-5" />
      </>}

      {kind === "compare" && <>
        <HoldMarks tone="ink" marks={[[24, 31, 24], [63, 41, 15], [90, 29, 18], [124, 44, 24], [159, 32, 12], [184, 37, 29]]} />

        <HoldMarks tone="match" marks={[[28, 65, 18], [65, 76, 18], [90, 63, 16], [131, 77, 14], [160, 67, 12], [183, 70, 29]]} />

        <path className="plate-strong plate-dash" d="M37 39v24m38-10v21m23-38v25m39-9v24m26-35v24m37-20v23" />
      </>}

      {kind === "decide" && <>
        <path className="plate-strong plate-dash" d="M29 20v72m44-72v72m44-72v72m44-72v72m50-72v72" />
        <path className="plate-match plate-stroke" d="m44 53 6 6 10-13" />
        <path className="plate-drift plate-stroke" d="m95 45 8 14H87Zm43 0 8 14h-16Zm43 0 8 14h-16Z" />
        <path className="plate-drift plate-stroke" d="M83 69v7h111v-7" />
      </>}

    </ScorePlate>

  );
}

function ReplayRate({ label, total, count }) {
  return <div>
    <dt>{label}</dt>

    <dd>
      {count} <small>of {total}</small>

      <ScorePlate viewBox="0 0 240 24" className="guide-replay-meter">
        <path className="plate-strong" d="M1 12h238" />
        {count > 0 && <rect className="plate-marks plate-accent" x="1" y="8" width={238 * count / total} height="8" />}
        <path className="plate-ink plate-stroke" d="M1 5v14m238-14v14" />
      </ScorePlate>

    </dd>

  </div>;

}

const controls = [
  {
    title: "Teach it again",
    text: "Do this from Settings if you change keyboard or mouse, or if Cadence locks too often.",
  },
  {
    title: "Delete your rhythm",
    text: "Use Settings and confirm with your passkey. You can set up a new rhythm afterward.",
  },
  {
    title: "Change your password",
    text: "In Settings. You need your password, a code from an authenticator app and your passkey. Everywhere else gets signed out.",
  },
  {
    title: "Delete your account",
    text: "It’s at the end of Settings. You type your username and password, then confirm with your passkey. There’s no way back.",
  },
  {
    title: "Lock it before you leave",
    text: "Press Lock at the top of the page. Only your passkey opens it again, so nobody gets those first few minutes.",
  },
  {
    title: "Report a wrong lock",
    text: "Use the link on the lock screen, or Settings. The admin sees why it locked and can answer you. A report never unlocks anything.",
  },
  {
    title: "Keep a recovery code",
    text: "Store your one-time recovery codes somewhere separate from this browser. If you lose your passkey, use your usual sign-in and a code to remove it, then create a new passkey.",
  },
  {
    title: "Forgot your password",
    text: "Set a new one from the sign-in page and confirm it with your passkey. Every open session is signed out.",
  },
  {
    title: "If you use Google",
    text: "Cadence keeps Google’s ID for your account. It uses your email address once, to suggest a username, and doesn’t store the address. Google sign-in still needs your passkey once you’ve created one.",
  },
];

const navigation = {
  guide: [
    ["read-a-check", "Read a check"],
    ["the-model", "How the model works"],
    ["the-evidence", "What we measured"],
  ],
  privacy: [
    ["data-and-storage", "What gets used and stored"],
    ["your-controls", "Your data controls"],
    ["the-boundary", "What protection covers"],
  ],
};

function ChapterIndex({ view }) {
  const path = view === "privacy" ? "/privacy" : "/guide";
  return (
    <nav className="field-guide-index" aria-label="On this page">
      <p>On this page</p>

      <ul role="list">
        {navigation[view].map(([id, label]) => (
          <li key={id}><Link to={path + "#" + id}>{label}<span aria-hidden="true">↘</span></Link></li>

        ))}
      </ul>

    </nav>

  );
}

function ExampleReader() {
  const [observation, setObservation] = useState(examples[0].observation);
  const [position, setPosition] = useState(15);
  const [playing, setPlaying] = useState(false);
  const [played, setPlayed] = useState(false);
  const scope = useRef(null);
  const active = examples.find((example) => example.observation === observation);
  const closed = position >= 15;
  return (
    <div className="field-guide-reader" ref={scope}>
      <fieldset className="field-guide-selector">
        <legend>Choose an example window</legend>

        <div>
          {examples.map(({ observation: value }) => (
            <label key={value}>
              <input className="sr-only" type="radio" name="cadence-example" value={value}
                checked={observation === value} onChange={() => { setObservation(value); setPosition(15); setPlaying(false); }} />

              <span>{OUTCOMES[value].label}</span>

            </label>

          ))}
        </div>

      </fieldset>

      <div className="field-guide-example">
        <figure className="field-guide-figure">
          <figcaption>Illustrative timing trace · one window</figcaption>

          <RhythmPlot keyboard={active.keyboard} pointer={active.pointer} revealed={position / 15} progress={position / 15} />

          <div className="field-guide-axis" aria-hidden="true"><span>0 s</span><span>5 s</span><span>10 s</span><span>15 s</span></div>

          <div className="recording-controls">
            <button type="button" className="guide-play" disabled={played && !playing} onClick={() => {
              if (playing) { setPlaying(false); return; }
              setPlayed(true);
              setPosition(0);
              setPlaying(true);
            }}>{playing ? "Stop example" : "Play example"}</button>

            <label>Position <input type="range" min="0" max="15" step=".1" value={position}
              aria-valuetext={position.toFixed(1) + " seconds"} onChange={(event) => {
                setPlaying(false);
                setPosition(Number(event.target.value));
              }} /></label>
            <span aria-hidden="true">{position.toFixed(1)} / 15 s</span>
          </div>

          <div className="guide-window-marker" data-closed={closed}>
            <span aria-hidden="true" />
            <p>{closed ? "Window closed. See which inputs contributed." : "Window open. Input accumulates before a result is available."}</p>

          </div>

        </figure>

        <div className="field-guide-reading" aria-live="polite">
          <div className="guide-reading-result" aria-hidden={closed ? undefined : true}>
            <h3><OutcomeBadge observation={observation} /></h3>
            <p><strong>{observation === "insufficient" ? "Comparison skipped" : "Signals compared"}</strong> {active.signals}</p>
            <p><strong>What follows</strong> {active.consequence}</p>
          </div>

          {!closed && <p className="guide-reading-pending">Move to the end of the example to read its result.</p>}

        </div>

      </div>

      {playing && <Suspense fallback={null}>
        <TimingPlayback scope={scope} onPosition={setPosition} onFinish={() => setPlaying(false)} />

      </Suspense>}

    </div>

  );
}

function EntryList({ entries }) {
  return (
    <ul className="field-guide-list" role="list">
      {entries.map(({ title, text }) => <li key={title}><h3>{title}</h3><p>{text}</p></li>)}

    </ul>

  );
}

function GuideContent() {
  return (
    <>
      <section id="read-a-check" className="field-guide-section" aria-labelledby="reader-title">
        <div className="field-guide-heading">
          <h2 id="reader-title">Read a check</h2>

          <p>Four results you might see while you work.</p>

        </div>

        <ExampleReader />
      </section>

      <section id="the-model" className="field-guide-section" aria-labelledby="model-title">
        <div className="field-guide-heading">
          <h2 id="model-title">How Cadence decides</h2>

          <p>It only ever compares you with yourself, using what you taught it during setup.</p>

        </div>

        <ol className="guide-model-steps" role="list">
          {stages.map(([title, text, kind]) => <li key={kind}>
            <ModelPlate kind={kind} />

            <h3>{title}</h3>

            <p>{text}</p>

          </li>)}

        </ol>

      </section>

      <section id="the-evidence" className="field-guide-section field-guide-evidence" aria-labelledby="evidence-title">
        <div className="field-guide-heading">
          <h2 id="evidence-title">What we measured</h2>

          <p>A replay of the scoring and session logic on public KMT typing and mouse data. The study used held-out people and constructed handovers. Across all three groups the model wasn’t trained on, it restricted 368 of 446 handovers and wrongly restricted 1 of 38 owners.</p>

        </div>

        <dl className="field-guide-metrics">
          <ReplayRate label="Takeover replays restricted" count={152} total={182} />

          <ReplayRate label="Genuine sessions restricted" count={0} total={14} />

          <div><dt>Median time among detected replays</dt><dd>60 <small>sec</small></dd></div>
        </dl>

        <p className="field-guide-method">
          The genuine sample was small and participants worked on a card-entry task. Accuracy during everyday browser use still needs a separate study.
          {" "}<a href={source + "ML_EVALUATION.md"}>Read the evaluation methods</a>

        </p>

      </section>

    </>

  );
}

function PrivacyContent() {
  return (
    <>
      <section id="data-and-storage" className="field-guide-section" aria-labelledby="data-title">
        <div className="field-guide-heading">
          <h2 id="data-title">What gets used and stored</h2>

        </div>

        <PrivacyFlow />
      </section>

      <section id="your-controls" className="field-guide-section field-guide-split" aria-labelledby="controls-title">
        <div className="field-guide-heading">
          <h2 id="controls-title">Your data controls</h2>

          <p>Use Settings to teach Cadence again or remove your saved rhythm.</p>

        </div>

        <EntryList entries={controls} />

      </section>

      <section id="the-boundary" className="field-guide-section field-guide-split field-guide-evidence" aria-labelledby="protection-title">
        <div className="field-guide-heading">
          <h2 id="protection-title">What protection covers</h2>

        </div>

        <div className="field-guide-boundary">
          <p>Cadence is for one moment: someone else sits down at your open, signed-in browser. If the rhythm stays different, or nobody types for a while, it locks. Your passkey opens it again.</p>

          <p>It can’t help much if the device itself is hacked. The threat model lists what it can and can’t stop.</p>

          <a href={source + "THREAT_MODEL.md"}>Read the threat model</a>

        </div>

      </section>

    </>

  );
}

export default function FieldGuidePage({ view = "guide" }) {
  const session = useAuth();
  const privacy = view === "privacy";
  const destination = session ? (privacy ? "/app/settings" : "/app") : "/register";
  const action = session ? (privacy ? "Open Settings" : "Open Cadence") : "Set up Cadence";
  return (
    <div className="public-page field-guide">
      <PublicHeader />
      <main id="main-content" tabIndex={-1} className="field-guide-main">
        <header className="field-guide-hero">
          <div>
            <p className="field-guide-topic">{privacy ? "Privacy & security" : "How it works"}</p>

            <h1>{privacy ? <>What stays <em>yours.</em></> : <>A session has a <em>rhythm.</em></>}</h1>

            <p className="field-guide-lede">
              {privacy
                ? "What Cadence uses, what it keeps, and how to delete it."
                : "Cadence learns how you type and move the mouse, then notices when that changes."}
            </p>

          </div>

          <ChapterIndex view={privacy ? "privacy" : "guide"} />

        </header>

        {privacy ? <PrivacyContent /> : <GuideContent />}
        <nav className="field-guide-next" aria-label="Continue">
          <Link to={privacy ? "/guide" : "/privacy"} className="public-button public-button-secondary">
            {privacy ? "Read the rhythm guide" : "Explore privacy and security"}<span aria-hidden="true">↗</span>

          </Link>

          <Link to={destination} className="public-button public-button-primary">
            {action}<span aria-hidden="true">→</span>

          </Link>

        </nav>

      </main>

      <CadenceFooter />
    </div>

  );
}
