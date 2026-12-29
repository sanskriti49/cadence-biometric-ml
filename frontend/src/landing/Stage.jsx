import { useEffect, useLayoutEffect, useMemo, useRef, useState } from "react";
import { Link } from "react-router";
import {
  LINES, PHRASE, averageDifference, bars, exampleKeys, letterTimes, letterWidths, longestLine, summary, usesHolds,
} from "../lib/rhythmPrint.js";
import Critter from "../critters/Critter.jsx";

const examples = {
  you: exampleKeys(
    [82, 148, 74, 96, 170, 88, 60, 78, 132, 92, 160, 76, 58, 90, 126, 84, 152, 62, 96, 176, 104],
    [70, 40, 110, 55, 85, 130, 60]),
  other: exampleKeys(
    [150, 70, 112, 164, 66, 128, 90, 154, 72, 140, 64, 146, 84, 60, 158, 134, 70, 88, 166, 76, 62],
    [120, 90, 45, 160, 70, 105]),
};
const blank = Array(PHRASE.length).fill(100);
const exampleLine = Math.max(...[...Object.values(examples).map((keys) => letterWidths(letterTimes(keys))), blank].map(longestLine)) * 1.03;
const reducedMotion = () => matchMedia("(prefers-reduced-motion: reduce)").matches;

/** Bars drawn to the same time scale: one bar per key, as long as the key was held. */
export function RhythmStrip({ keys, span, label }) {
  const origin = keys[0]?.start ?? 0;
  return (
    <svg className="strip" viewBox="0 0 1000 60" preserveAspectRatio="none" role="img" aria-label={label}>
      {keys.map(({ start, end }) => (
        <rect key={start} x={(start - origin) / span * 1000} width={Math.max(3, (end - start) / span * 1000)} height="60" />
      ))}
    </svg>
  );
}

/** The example keeps one size throughout, so nothing below the headline moves while it plays. */
function useFit(box, widths) {
  const [room, setRoom] = useState(null);
  useLayoutEffect(() => {
    const read = () => setRoom({ width: box.current.clientWidth, height: innerHeight });
    read();
    const observer = new ResizeObserver(read);
    observer.observe(box.current);
    return () => observer.disconnect();
  }, [box]);
  if (!room) return {};
  const fit = (line) => Math.floor(room.width / (line * 1.015));
  const steady = Math.min(fit(exampleLine), Math.max(96, Math.floor((room.height - 60) * .215)));
  return { fontSize: Math.min(steady, fit(longestLine(widths))), "--steady": steady + "px" };
}

function savePicture(recording) {
  const keys = bars(recording);
  const canvas = Object.assign(document.createElement("canvas"), { width: 1080, height: 1350 });
  const paint = canvas.getContext("2d");
  const css = getComputedStyle(document.documentElement);
  paint.fillStyle = css.getPropertyValue("--you");
  paint.fillRect(0, 0, 1080, 1350);
  paint.fillStyle = css.getPropertyValue("--ink");
  const origin = keys[0].start, span = keys.at(-1).end - origin;
  for (const { start, end } of keys) {
    paint.fillRect(80 + (start - origin) / span * 920, 80, Math.max(4, (end - start) / span * 920), 940);
  }
  paint.font = '900 74px "Anybody", sans-serif';
  paint.fillText(PHRASE, 80, 1150, 920);
  paint.font = '500 34px "Instrument Sans", sans-serif';
  paint.fillText("My typing rhythm, drawn by Cadence", 80, 1220);
  const link = Object.assign(document.createElement("a"), { href: canvas.toDataURL("image/png"), download: "my-typing-rhythm.png" });
  link.click();
}

export default function Stage({ session }) {
  const box = useRef(null), input = useRef(null), next = useRef(null);
  const [mode, setMode] = useState("example");
  const [hand, setHand] = useState("you");
  const [count, setCount] = useState(PHRASE.length);
  const [paused, setPaused] = useState(reducedMotion);
  const [prints, setPrints] = useState({});
  const [widths, setWidths] = useState(() => letterWidths(letterTimes(examples.you)));
  const [missed, setMissed] = useState(false);
  const keys = useRef([]), held = useRef(new Map());
  const typing = mode === "typing";
  const size = useFit(box, widths);

  useEffect(() => {
    if (mode !== "example" || paused) return;
    const timers = [];
    let turn = hand === "you" ? "other" : "you", visible = true;
    function play() {
      const recording = examples[turn];
      const target = letterWidths(letterTimes(recording));
      setHand(turn);
      setCount(0);
      recording.forEach(({ start }, index) => timers.push(setTimeout(() => {
        setCount(index + 1);
        setWidths((current) => current.map((width, i) => i === index ? target[i] : width));
      }, 350 + start)));
      turn = turn === "you" ? "other" : "you";
      timers.push(setTimeout(play, 350 + recording.at(-1).end + 2600));
    }
    const observer = new IntersectionObserver(([entry]) => {
      if (entry.isIntersecting === visible && timers.length) return;
      visible = entry.isIntersecting;
      timers.splice(0).forEach(clearTimeout);
      if (visible) timers.push(setTimeout(play, 1600));
    });
    observer.observe(box.current);
    return () => { observer.disconnect(); timers.forEach(clearTimeout); };
  }, [mode, paused]);

  useEffect(() => {
    if (typing) input.current?.focus();
    else if (mode === "result") next.current?.focus({ preventScroll: true });
  }, [typing, mode, hand]);

  function begin(who) {
    keys.current = [];
    held.current.clear();
    setHand(who);
    setCount(0);
    setWidths(blank);
    setMissed(false);
    if (who === "you") setPrints({});
    setMode("typing");
  }

  function press(letter, at) {
    const index = keys.current.length;
    if (index >= PHRASE.length) return -1;
    if (letter.toLowerCase() !== PHRASE[index]) { setMissed(true); return -1; }
    keys.current.push({ start: at, end: null });
    setMissed(false);
    setCount(index + 1);
    return index;
  }

  function release(index, at) {
    keys.current[index].end = Math.max(at, keys.current[index].start);
    const done = keys.current.filter((key) => key.end !== null);
    const live = letterWidths(letterTimes(done));
    const order = keys.current.flatMap((key, i) => key.end === null ? [] : [i]);
    setWidths(blank.map((width, i) => order.includes(i) ? live[order.indexOf(i)] : width));
    if (done.length < PHRASE.length) return;
    setPrints((current) => ({ ...current, [hand]: [...keys.current] }));
    setMode("result");
  }

  const span = useMemo(() => Math.max(...Object.values(prints).map(bars).map((print) => print.at(-1).end - print[0].start), 1), [prints]);
  const mine = prints.you && summary(prints.you);
  let index = -1;

  return (
    <section className="stage" data-hand={hand} aria-labelledby="landing-title">
      <div className="wrap">
        <h1 id="landing-title" className="stage-phrase" ref={box} aria-label="Nobody types like you"
          style={size}>
          {LINES.map((line) => {
            const letters = [...line].map((letter) => {
              index += 1;
              const position = index;
              return (
                <span key={position} data-typed={position < count || undefined}
                  data-next={typing && position === count || undefined}
                  style={{ fontStretch: widths[position] + "%" }}>{letter === " " ? "\u00a0" : letter}</span>
              );
            });
            index += 1;
            return <span className="stage-line" key={line} aria-hidden="true">{letters}</span>;
          })}
        </h1>

        <div className="stage-foot">
          <div className="stage-copy">
            <p className="stage-lede">Cadence learns the rhythm of your typing and mouse. If someone else takes over your open session, it can lock it and ask for your passkey.</p>
            <div className="public-actions">
              <Link className="public-button public-button-primary" to={session ? "/app" : "/register"}>
                {session ? "Open Cadence" : "Protect a session"}
              </Link>
              {mode === "example" && (
                <button type="button" className="public-button public-button-secondary" onClick={() => begin("you")}>Type it yourself</button>
              )}
            </div>
          </div>

          <div id="rhythm-demo" className="stage-panel" tabIndex={-1}>
            <Critter who="tap" className="stage-critter" typing mood={hand === "other" ? "worried" : mode === "result" ? "happy" : "calm"}
              up={hand === "you" && count > 0 && count < PHRASE.length ? count % 2 : null} />
            {mode === "example" && (
              <>
                <p className="stage-caption">{hand === "you" ? <><strong>You</strong> typing four words</> : <><strong>Someone else</strong> typing the same words</>}</p>
                <RhythmStrip keys={examples[hand].slice(0, count)} span={4200} label="Example key timing. Longer bars are longer key presses." />
                <p className="stage-note">An example. Letters stretch with how long each key is held.{" "}
                  <button type="button" className="text-button" onClick={() => setPaused(!paused)}>{paused ? "Play" : "Pause"} example</button>
                </p>
              </>
            )}

            {typing && (
              <>
                <label className="stage-caption" htmlFor="stage-input">
                  <strong>{hand === "you" ? "Your turn." : "Now the other person."}</strong> Type “{PHRASE}”
                </label>
                <input id="stage-input" ref={input} type="text" value={PHRASE.slice(0, count)}
                  autoComplete="off" autoCapitalize="none" autoCorrect="off" spellCheck={false}
                  aria-describedby="stage-hint" data-missed={missed || undefined}
                  onKeyDown={(event) => {
                    if (event.repeat || event.nativeEvent.isComposing || event.ctrlKey || event.metaKey || event.altKey
                      || event.key.length !== 1) return;
                    event.preventDefault();
                    const pressed = press(event.key, event.timeStamp);
                    if (pressed >= 0) held.current.set(event.code || event.key, pressed);
                  }}
                  onKeyUp={(event) => {
                    const code = event.code || event.key;
                    if (!held.current.has(code)) return;
                    const pressed = held.current.get(code);
                    held.current.delete(code);
                    release(pressed, event.timeStamp);
                  }}
                  onChange={(event) => {
                    const letter = event.nativeEvent.data?.at(-1);
                    const at = event.timeStamp;
                    const pressed = letter ? press(letter, at) : -1;
                    if (pressed >= 0) release(pressed, at);
                  }}
                  onBlur={(event) => {
                    for (const pressed of held.current.values()) release(pressed, event.timeStamp);
                    held.current.clear();
                  }} />
                <p id="stage-hint" className="stage-note" aria-live="polite">
                  {missed ? `Next letter: ${PHRASE[count] === " " ? "space" : PHRASE[count]}` : "Your usual speed. This stays in your browser."}{" "}
                  <button type="button" className="text-button" onClick={() => { setMode("example"); setCount(PHRASE.length); }}>Stop</button>
                </p>
              </>
            )}

            {mode === "result" && (
              <>
                <p className="stage-caption" aria-live="polite">
                  {prints.other
                    ? <><strong>{averageDifference(prints.you, prints.other)} ms apart</strong> per letter, on average</>
                    : <><strong>This is you.</strong> {mine.hold ? `${mine.hold} ms per key, ` : ""}{mine.pause} ms between keys</>}
                </p>
                <div className="stage-strips">
                  <RhythmStrip keys={bars(prints.you)} span={span} label="Your key timing" />
                  {prints.other && <RhythmStrip keys={bars(prints.other)} span={span} label="The other person’s key timing" />}
                </div>
                <p className="stage-note">
                  {prints.other ? "Just a picture. A real check compares 15 seconds of activity with samples you’ve taught it."
                    : usesHolds(prints.you) ? "Wide letters are the keys you held longest." : "Wide letters are the ones you paused before."}
                </p>
                <div className="public-actions">
                  <button type="button" ref={next} className="public-button public-button-secondary"
                    onClick={() => begin(prints.other ? "you" : "other")}>{prints.other ? "Start again" : "Hand over the keyboard"}</button>
                  <button type="button" className="text-button" onClick={() => savePicture(prints.you)}>Save my rhythm</button>
                </div>
              </>
            )}
          </div>
        </div>
      </div>
    </section>
  );
}
