import { lazy, Suspense, useEffect, useRef, useState } from "react";
import { Link } from "react-router";
import { useAuth } from "../../auth.js";
import CadenceFooter from "../../components/CadenceFooter.jsx";
import PublicHeader from "../../components/PublicHeader.jsx";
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
    explanation: "The usable timing in this window was close to the reference from enrollment.",
    consequence: "Keep working. Cadence will compare the next window as activity comes in.",
  },
  {
    observation: "uncertain",
    keyboard: familiarKeys.map((value, index) => index > 22 && index < 37 ? value * .48 : value),
    pointer: familiarPointer.map((value, index) => index < 13 ? value * .42 : value),
    signals: "Typing and pointer both contribute in this example.",
    explanation: "There was enough activity to score, but the rhythm fell between a familiar and a different result.",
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
    explanation: "The timing differs from your reference. A new keyboard, fatigue, or another user can all change the pattern.",
    consequence: "Cadence looks at recent scored windows. A sustained difference can trigger a passkey check.",
  },
  {
    observation: "insufficient",
    keyboard: familiarKeys.map((value, index) => index < 5 ? value : 0),
    pointer: familiarPointer.map((value, index) => index > 40 && index < 44 ? value : 0),
    signals: "Neither signal has enough usable timing in this example.",
    explanation: "The window didn’t include enough usable timing from an enrolled signal.",
    consequence: "Cadence skips the score. Continue normally to make a fresh sample available.",
  },
];

const stages = [
  {
    title: "Capture a window",
    text: "Cadence groups activity into windows of about 15 seconds. It uses when keys go down and up, along with how your pointer moves in the work session.",
  },
  {
    title: "Compare the signals",
    text: "A small neural encoder for each input stream turns the timing into a numeric pattern. Cadence compares each usable pattern with your saved reference. One stream can be enough if you enrolled it.",
  },
  {
    title: "Decide across windows",
    text: "Cadence uses recent scored windows to determine whether the change has persisted. A long idle period can also lead to a passkey prompt. Your passkey verifies you and reopens the session.",
  },
];

const dataLedger = [
  {
    title: "Used during a check",
    text: "The server compares key press and release times and pointer events. It keeps the check result and a recording digest used to detect repeats.",
    tone: "timing",
  },
  {
    title: "Stored for your account",
    text: "Your encrypted rhythm profile, check results, and passkey public key. Your note goes to the server when you choose Save note.",
    tone: "stored",
  },
  {
    title: "Left out of rhythm checks",
    text: "The letters or words you type and keystrokes in password fields. Your device or passkey provider manages the passkey’s private key.",
    tone: "excluded",
  },
];

const controls = [
  {
    title: "Refresh your reference",
    text: "Teach Cadence again from Settings if you change your keyboard or pointer, or if passkey prompts interrupt your usual work too often.",
  },
  {
    title: "Delete your rhythm",
    text: "Deleting your rhythm from Settings requires your passkey and removes your profile, saved note and behavioral check history. Your account and passkey stay available for a new setup.",
  },
  {
    title: "Keep a recovery code",
    text: "Store your one-time recovery codes somewhere separate from this browser. If you lose your passkey, use your account password and a code to remove it, then create a new passkey.",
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
            <p>{active.explanation}</p>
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
          <p>Compare four examples of what you might see while you work.</p>
        </div>
        <ExampleReader />
      </section>
      <section id="the-model" className="field-guide-section field-guide-split" aria-labelledby="model-title">
        <div className="field-guide-heading">
          <h2 id="model-title">From movement to a decision</h2>
          <p>Your reference is built from samples of your own typing and pointer rhythm during setup.</p>
        </div>
        <EntryList entries={stages} />
      </section>
      <section id="the-evidence" className="field-guide-section field-guide-evidence" aria-labelledby="evidence-title">
        <div className="field-guide-heading">
          <h2 id="evidence-title">What we measured</h2>
          <p>A replay of the scoring and session logic on public KMT typing and mouse data. The study used held-out people and constructed handovers.</p>
        </div>
        <dl className="field-guide-metrics">
          <div><dt>Takeover replays restricted</dt><dd>134 <small>of 182</small></dd></div>
          <div><dt>Genuine sessions restricted</dt><dd>0 <small>of 14</small></dd></div>
          <div><dt>Median time among detected replays</dt><dd>45 <small>sec</small></dd></div>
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
          <p>Rhythm checks and saving a note are separate operations.</p>
        </div>
        <dl className="field-guide-ledger">
          {dataLedger.map(({ title, text, tone }) => (
            <div key={title} data-tone={tone}><dt>{title}</dt><dd>{text}</dd></div>
          ))}
        </dl>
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
          <p>Cadence is designed for a handover at an unlocked, signed-in browser. Sustained changes in rhythm or a long idle period can restrict the session. A passkey confirms that you can resume.</p>
          <p>Browser monitoring has limited visibility once a device is compromised or a session token is stolen. The threat model covers those limits and how the app handles them.</p>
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
                ? "See what Cadence uses for a rhythm check, what it keeps, and how to remove your data."
                : "Cadence learns the timing of your typing and pointer movement, then checks for changes after sign-in."}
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
