import { Link } from "react-router";

const questions = [
  {
    question: "What do I need to get started?",
    answer: "Use a browser and device that support passkeys. Create a passkey, then practice typing and moving your pointer so Cadence can learn your usual rhythm.",
  },
  {
    question: "Does Cadence read what I type?",
    answer: "Rhythm checks use key timing and pointer movement. They leave out the words you type and input in password fields. Your workspace note is saved separately when you choose Save note.",
    link: ["/privacy#data-and-storage", "See what gets stored"],
  },
  {
    question: "When will it ask for my passkey?",
    answer: "A sustained change in rhythm or a long idle period can pause the session. Saving a note always asks for your passkey.",
  },
  {
    question: "What should I do if a check is unclear?",
    answer: "Usually you can keep working. An unclear result means the comparison didn’t point either way. If prompts become frequent after switching keyboards or pointing devices, practice again in Settings.",
    link: ["/guide#read-a-check", "See example results"],
  },
  {
    question: "Does it watch other tabs or apps?",
    answer: "During protection, Cadence checks activity in its own Session Desk. It’s designed to notice when someone else takes over that browser session while it’s signed in.",
    link: ["/privacy#the-boundary", "See what protection covers"],
  },
  {
    question: "Where can I review or delete my check history?",
    answer: "After signing in, open Activity to review retained checks across sessions. In Settings, Delete your rhythm removes your saved rhythm, note, and rhythm check history together. Cadence asks for your passkey before deleting them.",
    link: ["/activity", "Open Activity"],
  },
];

export default function LandingFaq() {
  return (
    <section id="faq" className="faq" aria-labelledby="faq-title">
      <div className="wrap faq-grid">
        <h2 id="faq-title">Questions people ask</h2>
        <div>
          {questions.map(({ question, answer, link }) => (
            <details key={question} name="landing-faq">
              <summary>{question}</summary>
              <p>{answer} {link && <Link className="public-text-link" to={link[0]}>{link[1]}</Link>}</p>
            </details>
          ))}
        </div>
      </div>
    </section>
  );
}
