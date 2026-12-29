import { useRef } from "react";
import { Link } from "react-router";
import { useAuth } from "../auth.js";
import PublicHeader from "../components/PublicHeader.jsx";
import CadenceFooter from "../components/CadenceFooter.jsx";
import Stage from "./Stage.jsx";
import SessionTape from "./SessionTape.jsx";
import Proof from "./Proof.jsx";
import LandingFaq from "./LandingFaq.jsx";
import "./home.css";

const resting = [62, 128, 84, 146, 70, 104, 134];

function Finale({ session }) {
  const letters = useRef([]);
  function stretch(event) {
    if (event.pointerType === "touch") return;
    letters.current.forEach((letter) => {
      const { left, width } = letter.getBoundingClientRect();
      const distance = Math.abs(event.clientX - left - width / 2) / innerWidth;
      letter.style.fontStretch = Math.round(150 - Math.min(1, distance * 2.6) * 95) + "%";
    });
  }
  return (
    <section className="finale" aria-labelledby="finale-title" onPointerMove={stretch}
      onPointerLeave={() => letters.current.forEach((letter, i) => { letter.style.fontStretch = resting[i] + "%"; })}>
      <div className="wrap finale-copy">
        <h2 id="finale-title">Teach it your rhythm in about two minutes.</h2>
        <Link className="public-button public-button-primary" to={session ? "/app" : "/register"}>
          {session ? "Open Cadence" : "Create an account"}
        </Link>
      </div>
      <p className="finale-word" aria-hidden="true">
        {[..."cadence"].map((letter, i) => (
          <span key={i} ref={(node) => { if (node) letters.current[i] = node; }} style={{ fontStretch: resting[i] + "%" }}>{letter}</span>
        ))}
      </p>
    </section>
  );
}

export default function LandingPage() {
  const session = useAuth();
  return (
    <div className="public-page home">
      <PublicHeader />
      <main id="main-content" tabIndex={-1}>
        <Stage session={session} />
        <SessionTape />
        <Proof />
        <LandingFaq />
        <Finale session={session} />
      </main>
      <CadenceFooter />
    </div>
  );
}
