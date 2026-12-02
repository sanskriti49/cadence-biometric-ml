import { useEffect, useRef, useState } from "react";
import { useAuth } from "../auth.js";
import { Link } from "react-router";
import PublicHeader from "../components/PublicHeader.jsx";
import CadenceFooter from "../components/CadenceFooter.jsx";
import RhythmPlot, { TRACE_LENGTH } from "../components/RhythmPlot.jsx";
import "./landing-studio.css";

const example = {
  keyboard: [0, 0, 1, 1.4, 0, 2, 1, 0, 2.9, 1.3, .7, 0, 0, 1.8, 1.2, 0, 1, 2, 1.6, 0, 0, 0, .7, 2.5, 1.5, 0, 2.15, .75, 1.3, 0, 0, 1.1, 2.1, 2.5, 0, 0, .8, 1.7, 2.9, 0, 1.45, 1, 0, 1, 1.4, 0, 0, .9],
  pointer: [1, 1.5, 2, 3, 4, 6, 4, 4, 2, 0, 0, 1.3, 2, 3.5, 5, 6.8, 7, 8, 9, 7, 5, 2, 1, 0, 0, 0, 2.1, 4, 5, 7, 8, 5, 4, 2, 1, 0, 0, 1.2, 2.5, 3, 5.3, 7.2, 6.6, 5, 4, 3, 1.5, 1],
};

function TimingDemo() {
  const [trace, setTrace] = useState(null);
  const [replaying, setReplaying] = useState(false);
  const scope = useRef(null);
  const keyStarts = useRef(new Map());
  const previous = useRef(null);

  useEffect(() => {
    if (!replaying) return;
    if (matchMedia("(prefers-reduced-motion: reduce)").matches) {
      setReplaying(false);
      return;
    }
    const plot = scope.current?.querySelector(".rhythm-plot");
    const start = performance.now();
    let frame;
    function draw(now) {
      const progress = Math.min(1, (now - start) / 3200);
      plot?.style.setProperty("--played", progress);
      if (progress < 1) frame = requestAnimationFrame(draw);
      else setReplaying(false);
    }
    frame = requestAnimationFrame(draw);
    return () => {
      cancelAnimationFrame(frame);
      plot?.style.removeProperty("--played");
    };
  }, [replaying]);

  function add(kind, magnitude) {
    setReplaying(false);
    setTrace((current) => {
      const next = current ?? {
        keyboard: Array(TRACE_LENGTH).fill(0),
        pointer: Array(TRACE_LENGTH).fill(0),
      };
      return {
        keyboard: [...next.keyboard.slice(1), kind === "keyboard" ? magnitude : 0],
        pointer: [...next.pointer.slice(1), kind === "pointer" ? magnitude : 0],
      };
    });
  }

  function handlePointer(event) {
    if (event.pointerType === "touch") return;
    const last = previous.current;
    if (last && event.timeStamp - last.at < 70) return;
    previous.current = { x: event.clientX, y: event.clientY, at: event.timeStamp };
    if (last) {
      const speed = Math.hypot(event.clientX - last.x, event.clientY - last.y) /
        (event.timeStamp - last.at);
      if (speed > 0) add("pointer", Math.min(9, .4 + speed * 5));
    }
  }

  return (
    <aside className="landing-capture" ref={scope} data-route-reveal aria-labelledby="capture-heading">
      <header className="capture-header">
        <h2 id="capture-heading">Try a rhythm trace</h2>
        <span className="capture-status" aria-live="polite">
          {trace ? "Live in this browser" : replaying ? "Playing example" : "Example trace"}
        </span>
      </header>
      <div className="capture-display" onPointerMove={handlePointer}
        onPointerLeave={() => { previous.current = null; }}>
        <RhythmPlot {...(trace ?? example)} replaying={replaying} />
      </div>
      <div className="capture-controls">
        <button type="button" className="capture-play" onClick={() => {
          setTrace(null);
          setReplaying((playing) => !playing);
        }}>
          <span data-playing={replaying} aria-hidden="true" />
          {replaying ? "Stop example" : "Play example"}
        </button>
        <span>This demo stays in your browser.</span>
      </div>
      <div className="capture-body">
        <label htmlFor="hero-cadence-test">Type here or move your pointer across the trace.</label>
        <input id="hero-cadence-test" type="text" placeholder="Try typing here…" autoComplete="off" spellCheck={false}
          onKeyDown={(event) => {
            if (!event.repeat && !event.nativeEvent.isComposing) keyStarts.current.set(event.code, event.timeStamp);
          }}
          onKeyUp={(event) => {
            const start = keyStarts.current.get(event.code);
            keyStarts.current.delete(event.code);
            if (start !== undefined) add("keyboard", Math.min(3, .4 + (event.timeStamp - start) / 85));
          }}
          onBlur={() => keyStarts.current.clear()} />
      </div>
    </aside>
  );
}

export default function LandingPage() {
  const session = useAuth();
  return (
    <div className="public-page">
      <PublicHeader />
      <main id="main-content" tabIndex={-1}>
        <section className="landing-stage" aria-labelledby="landing-title">
          <div className="public-wrap landing-intro">
            <div className="landing-copy">
              <h1 id="landing-title" data-route-reveal>Who’s typing <em>after sign-in?</em></h1>
              <p className="landing-lede" data-route-reveal>
                Your typing and pointer have a rhythm. Cadence learns yours and asks for your passkey
                when a session needs a closer look.
              </p>
              <div className="public-actions" data-route-reveal>
                <Link className="public-button public-button-primary" to={session ? "/app" : "/register"}>
                  {session ? "Open Cadence" : "Get started"}
                </Link>
                <Link className="public-button public-button-secondary" to="/guide">Explore the rhythm guide</Link>
              </div>
            </div>
            <TimingDemo />
          </div>
        </section>

        <section id="how-it-works" className="public-wrap landing-section" aria-labelledby="workflow-heading">
          <h2 id="workflow-heading">How it works</h2>
          <ol className="landing-steps" role="list">
            <li><h3>Create a passkey</h3><p>Use your device’s fingerprint, face, PIN or security key to verify.</p></li>
            <li><h3>Teach your rhythm</h3><p>Write freely for a few minutes and move the pointer as you normally would.</p></li>
            <li><h3>Work as usual</h3><p>Cadence checks in 15-second windows and asks for your passkey when needed.</p></li>
          </ol>
          <Link className="public-text-link landing-section-link" to="/guide">
            See what a check looks like <span aria-hidden="true">↗</span>
          </Link>
        </section>

        <section id="security" className="public-wrap landing-details" aria-labelledby="privacy-heading">
          <h2 id="privacy-heading">What your rhythm contains</h2>
          <div>
            <p>Cadence uses when keys go down and up and how the pointer moves. Key names,
              typed text, and keystrokes in password fields stay out of the rhythm check.</p>
            <p>You can replace or delete your saved rhythm in Settings. Browser accuracy is still being evaluated.</p>
            <Link className="public-text-link landing-section-link" to="/privacy">
              Read about data and passkeys <span aria-hidden="true">↗</span>
            </Link>
          </div>
        </section>
      </main>
      <CadenceFooter />
    </div>
  );
}
