import { useCallback, useEffect, useRef, useState } from "react";
import { Link, useNavigate } from "react-router";
import { cadence } from "../api.js";
import { useAuth } from "../auth.js";
import AuthenticatedHeader from "../components/AuthenticatedHeader.jsx";
import CadenceFooter from "../components/CadenceFooter.jsx";
import Button from "../components/Button.jsx";
import RecoveryCodes from "../components/RecoveryCodes.jsx";
import useMonitor from "../hooks/useMonitor.js";
import { errorMessage } from "../lib/messages.js";
import { useEntrance } from "../lib/motion.js";
import { grantFor, passkeyCeremony, sessionCheck } from "../lib/passkey.js";
import CreatePasskey from "./cadence/CreatePasskey.jsx";
import Locked from "./cadence/Locked.jsx";
import Research from "./cadence/Research.jsx";
import Settings from "./cadence/Settings.jsx";
import Teach from "./cadence/Teach.jsx";
import Workspace from "./cadence/Workspace.jsx";
import "./cadence.css";

const STATUS_POLL_MS = 15_000;

function Steps({ status }) {
  const steps = [["Create a passkey", status.has_passkey], ["Teach Cadence your rhythm", Boolean(status.revision)],
    ["Work as usual", false]];
  return (
    <ol className="cx-steps" aria-label="Setup progress">
      {steps.map(([label, done], index) => (
        <li key={label} data-done={done || undefined}
          aria-current={!done && steps.slice(0, index).every(([, prior]) => prior) ? "step" : undefined}>
          <span className="cx-step-mark" aria-hidden="true">{done ? "✓" : index + 1}</span> {label}
        </li>
      ))}
    </ol>
  );
}

export default function CadencePage({ view }) {
  const { token } = useAuth();
  const [status, setStatus] = useState(null);
  const [loadError, setLoadError] = useState("");
  const [busy, setBusy] = useState(false);
  const [notice, setNotice] = useState(null);
  const [codes, setCodes] = useState(null);
  const navigate = useNavigate();
  const scope = useRef(null);
  const pendingNote = useRef(null);
  useEntrance(scope, view, ".cx-status, .cx-note, .cx-panel");

  useEffect(() => {
    if (status?.restricted || !status?.revision) pendingNote.current = null;
  }, [status?.restricted, status?.revision]);
  const [lastCheck, setLastCheck] = useState(null);
  const action = useRef(false);

  const refresh = useCallback(async () => {
    try {
      const next = await cadence(token, "/status");
      setStatus(next);
      setLoadError("");
      return next;
    } catch (error) {
      if (error.status !== 401) setLoadError(errorMessage(error));
      return null;
    }
  }, [token]);

  useEffect(() => {
    refresh();
    const timer = setInterval(() => !document.hidden && !action.current && refresh(), STATUS_POLL_MS);
    const onFocus = () => !action.current && refresh();
    window.addEventListener("focus", onFocus);
    return () => {
      clearInterval(timer);
      window.removeEventListener("focus", onFocus);
    };
  }, [refresh]);

  const protecting = Boolean(status?.revision && !status.restricted && view === "session" && !codes);
  const monitor = useMonitor({
    enabled: protecting,
    durationMs: status ? status.window_seconds * 1000 : 0,
    requestTicket: async (signal) => (await cadence(token, "/window/options", { method: "POST", signal })).ticket,
    submit: (ticket, recording, signal) => cadence(token, "/window", { body: { ticket, recording, consent: true }, signal }),
    onResult: (result) => {
      setLastCheck(result);
      if (result.restricted || result.risk !== status?.risk) refresh();
    },
    onError: (error) => {
      if (["profile_changed", "profile_required", "session_step_up_required", "capture_stale"].includes(error.code)
          || error.status === 409) refresh();
    },
  });

  /* Run one user action at a time; show its error in plain language. Returns true on success. */
  async function perform(operation, success) {
    if (action.current) return false;
    action.current = true;
    setBusy(true);
    setNotice(null);
    try {
      await operation();
      if (success) setNotice({ kind: "ok", text: success });
      return true;
    } catch (error) {
      setNotice({ kind: "warn", text: errorMessage(error) });
      if (["session_step_up_required", "profile_changed", "passkey_changed"].includes(error.code)) await refresh();
      return false;
    } finally {
      action.current = false;
      setBusy(false);
    }
  }

  const createPasskey = (password) => perform(async () => {
    const reply = await passkeyCeremony(token, "/passkey", { body: { password }, create: true });
    setCodes(reply.recovery_codes);
    await refresh();
  });

  const saveRhythm = (recordings) => perform(async () => {
    const grant = await grantFor(token, "profile_write");
    await cadence(token, "/profile", { body: { grant, recordings, consent: true,
      expected_revision: status.revision ?? undefined } });
    pendingNote.current = null;
    if (view !== "session") navigate("/app", { replace: true });
    await refresh();
  }, "Your rhythm is saved. Protection is on.");

  const verify = () => perform(async () => {
    await sessionCheck(token);
    setLastCheck(null);
    await refresh();
  }, "Thanks, you’re verified.");

  const recover = (password, code) => perform(async () => {
    await cadence(token, "/passkey/recover", { body: { password, code } });
    await refresh();
  }, "Your lost passkey was removed. Create a new one to continue.");

  /* Saving needs a recent check. Close the current check window first; if that is not enough, ask for the passkey. */
  const saveNote = (note) => perform(async () => {
    try {
      await cadence(token, "/note", { body: { note } });
    } catch (error) {
      if (error.code !== "fresh_evidence_required") throw error;
      await monitor.flush();
      try {
        await cadence(token, "/note", { body: { note } });
      } catch (retry) {
        if (retry.code !== "fresh_evidence_required") throw retry;
        await sessionCheck(token);
        await cadence(token, "/note", { body: { note } });
      }
    }
    await refresh();
  });

  const replacePasskey = () => perform(async () => {
    const grant = await grantFor(token, "passkey_rotate");
    const reply = await passkeyCeremony(token, "/passkey/rotate", { body: { grant }, create: true });
    setCodes(reply.recovery_codes);
    await refresh();
  });

  const deleteRhythm = () => perform(async () => {
    const grant = await grantFor(token, "profile_delete");
    await cadence(token, "/profile/delete", { body: { grant } });
    pendingNote.current = null;
    if (view !== "session") navigate("/app", { replace: true });
    await refresh();
  }, "Your rhythm, note and check history were deleted.");

  let body;
  if (!status) {
    body = loadError ? (
      <div className="cx-panel" role="alert">
        <p>{loadError}</p>
        <Button onClick={refresh}>Try again</Button>
      </div>
    ) : <p role="status" className="cx-muted">Loading</p>;
  } else if (codes) {
    body = <RecoveryCodes codes={codes} onDone={() => setCodes(null)} />;
  } else if (status.restricted) {
    body = <Locked status={status} busy={busy} onVerify={verify} onRecover={recover} onCreatePasskey={createPasskey} />;
  } else if (!status.has_passkey) {
    body = <><Steps status={status} /><CreatePasskey busy={busy} onCreate={createPasskey} /></>;
  } else if (!status.revision || view === "teach") {
    body = (
      <>
        {!status.revision && <Steps status={status} />}
        <Teach token={token} status={status} busy={busy} onSave={saveRhythm}
          onCancel={status.revision ? () => navigate("/app/settings", { replace: true }) : undefined} />
      </>
    );
  } else if (view === "settings") {
    body = <Settings token={token} status={status} busy={busy} onReplacePasskey={replacePasskey}
      onTeachAgain={() => navigate("/app/teach")} onDelete={deleteRhythm} />;
  } else {
    body = (
      <>
        <Workspace token={token} pendingNote={pendingNote} monitor={monitor} lastCheck={lastCheck} busy={busy} onSave={saveNote}
          onRestricted={refresh} />
        {status.research_mode && <Research token={token} lastCheck={lastCheck} />}
      </>
    );
  }

  const tabs = status?.revision && !status.restricted && !codes;
  return (
    <>
      <AuthenticatedHeader>
        {tabs && (
          <nav className="site-nav-switch workspace-nav" aria-label="Sections">
            <Link to="/app" aria-current={view === "session" ? "page" : undefined}>
              <span className="site-nav-symbol" data-symbol="session" aria-hidden="true" />Session
            </Link>
            <Link to="/app/settings" aria-current={view !== "session" ? "page" : undefined}>
              <span className="site-nav-symbol" data-symbol="settings" aria-hidden="true" />Settings
            </Link>
          </nav>
        )}
      </AuthenticatedHeader>
      <main ref={scope} id="main-content" tabIndex={-1} className={status?.revision && !status.restricted && view !== "teach" ? "cx-app cx-app--session" : "cx-app"}>
        <header className="cx-head">
          <h1>{status?.revision ? "Your session" : "Set up Cadence"}</h1>
          {!status?.revision && <p>Create a passkey, then teach Cadence how you type and move.</p>}
        </header>

        {notice && (
          <p className={notice.kind === "ok" ? "cx-nice" : "cx-notice cx-notice--warn"}
            role={notice.kind === "ok" ? "status" : "alert"}>{notice.text}</p>
        )}
        {body}
      </main>
      <CadenceFooter workspace />
    </>
  );
}
