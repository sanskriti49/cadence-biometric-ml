import { useEffect, useRef, useState } from "react";
import gsap from "gsap";

const you = [5, 9, 4, 6, 11, 5, 4, 8, 6, 10, 5, 7];
const other = [12, 4, 8, 13, 4, 10, 6, 14, 5, 9, 4, 12];
const turn = (values, by) => [...values.slice(by), ...values.slice(0, by)];

const windows = [
  { kind: "start", label: "Signed in" },
  { kind: "you", label: "Looks like you" }, { kind: "you", label: "Looks like you" },
  { kind: "you", label: "Looks like you" },
  { kind: "away", label: "Nobody typing" },
  { kind: "other", label: "Different, 1 of 3" }, { kind: "other", label: "Different, 2 of 3" },
  { kind: "other", label: "Different, 3 of 3" },
  { kind: "lock", label: "Locked" },
  { kind: "you", label: "Looks like you" }, { kind: "you", label: "Looks like you" },
];

const chapters = [
  { kind: "start", at: [0], title: "You sign in.", body: "Most sites stop checking right here. The tab stays open for hours." },
  { kind: "you", at: [1, 2, 3], title: "You work. Cadence listens.", body: "Every 15 seconds of activity is compared with the rhythm you taught it." },
  { kind: "away", at: [4], title: "You go for coffee.", body: "The laptop is still unlocked. After 10 quiet minutes, Cadence pauses the session by itself." },
  { kind: "other", at: [5, 6, 7], title: "Someone else sits down.", body: "One odd check could be a tired hand, so it doesn’t lock. Cadence waits for three of the last six." },
  { kind: "lock", at: [8], title: "The session locks.", body: "Your note is hidden. Only your passkey opens it again, with your fingerprint, face, PIN or security key." },
  { kind: "you", at: [9, 10], title: "You’re back.", body: "One touch and you carry on where you stopped." },
];

export default function SessionTape() {
  const section = useRef(null), tape = useRef(null);
  const [active, setActive] = useState(0);

  useEffect(() => {
    const glide = { position: 0 };
    const smooth = matchMedia("(pointer: fine) and (prefers-reduced-motion: no-preference)").matches;
    const place = () => tape.current?.style.setProperty("--position", glide.position.toFixed(3));
    let frame = 0;
    function draw() {
      frame = 0;
      const { top, height } = section.current.getBoundingClientRect();
      const progress = Math.min(1, Math.max(0, -top / (height - innerHeight)));
      const position = progress * (windows.length - 1);
      gsap.to(glide, { position, duration: smooth ? .45 : 0, ease: "power3.out", overwrite: true, onUpdate: place });
      setActive(Math.round(position));
    }
    const request = () => { frame ||= requestAnimationFrame(draw); };
    draw();
    addEventListener("scroll", request, { passive: true });
    addEventListener("resize", request);
    return () => {
      cancelAnimationFrame(frame);
      gsap.killTweensOf(glide);
      removeEventListener("scroll", request);
      removeEventListener("resize", request);
    };
  }, []);

  return (
    <section id="how-it-works" ref={section} className="tape-section" aria-labelledby="tape-title">
      <div className="tape-stick" data-kind={windows[active].kind}>
        <h2 id="tape-title" className="wrap tape-title">One session, start to finish</h2>
        <ol className="wrap tape-chapters" role="list">
          {chapters.map(({ title, body, at }) => (
            <li key={title} data-active={at.includes(active) || undefined}><h3>{title}</h3><p>{body}</p></li>
          ))}
        </ol>
        <div className="tape" aria-hidden="true">
          <div className="tape-track" ref={tape}>
            {windows.map(({ kind, label }, index) => (
              <div className="tape-window" key={index} data-kind={kind} data-active={index === active || undefined}>
                <div className="tape-bars">
                  {(kind === "you" || kind === "other") && turn(kind === "you" ? you : other, index * 2 % 12)
                    .map((width, i) => <i key={i} style={{ flexGrow: width }} />)}
                </div>
                <span>{label}</span>
              </div>
            ))}
          </div>
        </div>
      </div>
    </section>
  );
}
