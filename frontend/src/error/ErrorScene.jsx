import { useEffect, useRef, useState } from "react";
import Critter from "../critters/Critter.jsx";
import "./error.css";

const DUCK_MS = 420;
// Where Copycat pops up next, from the left end of its key to the right end.
const SPOTS = [.5, .12, .85, .35, 1, 0, .66];

/**
 * The word spelled in keyboard keys. Copycat has taken the round one ("0" or "O") and is pretending to be it.
 * The keys can be pressed with the mouse, by touch, or by typing them.
 */
export default function ErrorScene({ word, round, title, children, header, alert = false }) {
  const [down, setDown] = useState(null);
  const [ducks, setDucks] = useState(0);
  const [hidden, setHidden] = useState(false);
  const [found, setFound] = useState("");
  const timers = useRef({});

  function press(index) {
    const letter = word[index];
    clearTimeout(timers.current.down);
    setDown(index);
    timers.current.down = setTimeout(() => setDown(null), 130);
    if (index !== round) {
      setFound(`That’s a real ${letter}.`);
      return;
    }
    setFound(`That’s Copycat, not ${letter === "0" ? "a 0" : "an O"}.`);
    clearTimeout(timers.current.duck);
    setHidden(true);
    timers.current.duck = setTimeout(() => {
      setDucks((count) => count + 1);
      setHidden(false);
    }, DUCK_MS);
  }

  const latest = useRef(press);
  latest.current = press;
  useEffect(() => {
    const pending = timers.current;
    const seen = {};
    function type(event) {
      if (event.repeat || event.ctrlKey || event.metaKey || event.altKey) return;
      const letter = event.key.toUpperCase();
      const places = [...word].flatMap((one, index) => one === letter ? [index] : []);
      if (!places.length) return;
      // Typing the whole word walks along it, so the second 4 presses the second key.
      seen[letter] = (seen[letter] ?? -1) + 1;
      latest.current(places[seen[letter] % places.length]);
    }
    document.addEventListener("keydown", type);
    return () => {
      document.removeEventListener("keydown", type);
      clearTimeout(pending.down);
      clearTimeout(pending.duck);
    };
  }, [word]);

  return (
    <div className="lost">
      {header}
      <main id="main-content" className="lost-main" tabIndex={-1} role={alert ? "alert" : undefined}>
        <div className="lost-keys" role="group" aria-label={`Keys that spell ${word}`} style={{ "--keys": word.length }}>
          {[...word].map((letter, index) => (
            <button key={index} type="button" className={index === round ? "lost-key lost-key--round" : "lost-key"}
              data-down={down === index || undefined} style={{ "--order": index }} onClick={() => press(index)}
              aria-label={index === round ? `${letter}, with Copycat hiding inside` : letter}>
              {index === round ? (
                <span className="lost-hole">
                  <span className="lost-cat" data-hidden={hidden || undefined} style={{ "--spot": SPOTS[ducks % SPOTS.length] }}>
                    <Critter who="copycat" mood={ducks ? "worried" : "calm"} />
                  </span>
                </span>
              ) : <span className="lost-letter">{letter}</span>}
            </button>
          ))}
        </div>
        <p className="lost-hint" role="status">{found || "Press the keys. One of them is a fake."}</p>
        <h1>{title}</h1>
        {children}
      </main>
    </div>
  );
}
