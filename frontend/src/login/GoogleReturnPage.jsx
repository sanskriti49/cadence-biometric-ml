import { useEffect, useState } from "react";
import { Link } from "react-router";
import { finishGoogleSignIn } from "../api.js";
import { logIn } from "../auth.js";
import Critter from "../critters/Critter.jsx";
import { AccountShell, accountError } from "../components/AccountAccess.jsx";

// Google's code works once, so a repeated render must share the same attempt.
let attempt = null;
function finishOnce() {
  if (!attempt) {
    const answer = new URLSearchParams(window.location.search);
    window.history.replaceState(window.history.state, "", window.location.pathname);
    const code = answer.get("code"), state = answer.get("state");
    attempt = (code && state ? finishGoogleSignIn({ code, state })
      : Promise.resolve({ ok: false, code: answer.has("error") ? "google_cancelled" : "google_sign_in_failed" }))
      .finally(() => { attempt = null; });
  }
  return attempt;
}

export default function GoogleReturnPage() {
  const [error, setError] = useState("");
  useEffect(() => {
    let current = true;
    finishOnce().then((result) => {
      if (!current) return;
      if (result.ok) logIn({ token: result.token, username: result.username });
      else setError(accountError(result, false));
    });
    return () => { current = false; };
  }, []);
  return error ? (
    <AccountShell title="Not signed in" lead={<span role="alert">{error}</span>} stage={(
      <>
        <div className="access-stage access-stage--still"><Critter who="copycat" mood="worried" /></div>
        <Link className="public-button public-button-primary access-continue" to="/login">Try again</Link>
      </>
    )} />
  ) : (
    <AccountShell title="Signing you in" lead={<span role="status">Finishing up with Google.</span>}
      stage={<div className="access-stage access-stage--still"><Critter who="tap" busy typing /></div>} />
  );
}
