import { lazy, Suspense, useCallback, useEffect, useRef, useState } from "react";
import { Link, useNavigate } from "react-router";
import { cadence } from "../api.js";
import { useAuth } from "../auth.js";
import AuthenticatedHeader from "../components/AuthenticatedHeader.jsx";
import CadenceFooter from "../components/CadenceFooter.jsx";
import Button from "../components/Button.jsx";
import RecoveryCodes from "../components/RecoveryCodes.jsx";
import useMonitor from "../hooks/useMonitor.js";
import { errorMessage } from "../lib/messages.js";
import { grantFor, operationDigest, passkeyCeremony, sessionCheck } from "../lib/passkey.js";
import CreatePasskey from "./cadence/CreatePasskey.jsx";
import Locked from "./cadence/Locked.jsx";
import Research from "./cadence/Research.jsx";
import Settings from "./cadence/Settings.jsx";
import Teach from "./cadence/Teach.jsx";
import Workspace from "./cadence/Workspace.jsx";
import "./cadence.css";

const STATUS_POLL_MS = 15_000;
const Activity = lazy(() => import("./cadence/ActivityPage.jsx"));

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
  const pendingNote = useRef(null);
  const statusRequest = useRef(null);

  useEffect(() => {
    if (status?.restricted || !status?.revision) pendingNote.current = null;
  }, [status?.restricted, status?.revision]);
  const [lastCheck, setLastCheck] = useState(null);
  const action = useRef(false);

  const refresh = useCallback(async (quiet = false) => {
    if (quiet === true && statusRequest.current) return null;
    statusRequest.current?.abort();
    const request = new AbortController();
    statusRequest.current = request;
    try {
      const next = await cadence(token, "/status", { signal: request.signal });
      if (request.signal.aborted) return null;
      setStatus(next);
      setLoadError("");
      return next;
    } catch (error) {
      if (!request.signal.aborted && error.status !== 401) setLoadError(errorMessage(error));
      return null;
    } finally {
      if (statusRequest.current === request) statusRequest.current = null;
    }
  }, [token]);

  useEffect(() => {
    refresh();
    const timer = setInterval(() => !document.hidden && !action.current && refresh(true), STATUS_POLL_MS);
    const onFocus = () => !action.current && refresh(true);
    window.addEventListener("focus", onFocus);
    return () => {
      clearInterval(timer);
      window.removeEventListener("focus", onFocus);
      statusRequest.current?.abort();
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
      if (result.restricted) {
        setStatus((current) => current && {
          ...current, restricted: true, restriction_reason: result.restriction_reason, risk: result.risk,
        });
      }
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
    setLastCheck(null);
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

  /*
   * Saving needs a passkey check in this session within the last few minutes plus a recent good check.
   * Close the current check window first; if that is not enough, ask for the passkey with a grant bound
   * to exactly this text, so the confirmation cannot be reused for anything else.
   */
  const saveNote = (note) => perform(async () => {
    const needsProof = (error) => ["fresh_evidence_required", "fresh_passkey_required"].includes(error.code);
    try {
      await cadence(token, "/note", { body: { note } });
    } catch (error) {
      if (!needsProof(error)) throw error;
      let saved = false;
      if (error.code === "fresh_evidence_required") {
        await monitor.flush();
        try {
          await cadence(token, "/note", { body: { note } });
          saved = true;
        } catch (retry) {
          if (!needsProof(retry)) throw retry;
        }
      }
      if (!saved) {
        const grant = await grantFor(token, "note_write", undefined, await operationDigest(note));
        await cadence(token, "/note", { body: { note, grant } });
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
    setLastCheck(null);
    pendingNote.current = null;
    if (view !== "session") navigate("/app", { replace: true });
    await refresh();
  }, "Your rhythm, note and rhythm check history were deleted.");

  const activity = view === "activity";
  let body;
  if (activity && !codes) {
    body = <Suspense fallback={<p role="status" className="cx-muted">Opening Activity…</p>}>
      <Activity token={token} />
    </Suspense>;
  } else if (!status) {
    body = loadError ? (
      <div className="cx-panel" role="alert">
        <p>{loadError}</p>
        <Button onClick={refresh}>Try again</Button>
      </div>
    ) : <p role="status" className="cx-muted">Opening Cadence…</p>;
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
    body = <Settings status={status} busy={busy} onReplacePasskey={replacePasskey}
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
  const sessionDesk = tabs && view === "session";
  const wide = sessionDesk || (!status && view === "session");
  const title = !status ? "Cadence" : status.restricted ? "Session paused" : !status.revision ? "Set up Cadence"
    : view === "settings" ? "Settings" : view === "teach" ? "Practice room" : "Your session desk";
  return (
    <>
      <AuthenticatedHeader>
        {!codes && (
          <nav className="site-nav-switch workspace-nav" aria-label="Sections">
            <Link to="/app" aria-current={view === "session" ? "page" : undefined}>
              <span className="site-nav-symbol" data-symbol="session" aria-hidden="true" />Session
            </Link>
            <Link to="/activity" aria-current={activity ? "page" : undefined}>
              <span className="site-nav-symbol" data-symbol="activity" aria-hidden="true" />Activity
            </Link>
            {tabs && <Link to="/app/settings" aria-current={view === "settings" || view === "teach" ? "page" : undefined}>
              <span className="site-nav-symbol" data-symbol="settings" aria-hidden="true" />Settings
            </Link>}
          </nav>
        )}
      </AuthenticatedHeader>
      <main id="main-content" tabIndex={-1} className={activity ? "cx-app cx-app--activity" : wide ? "cx-app cx-app--session" : "cx-app"}>
        {status && !activity && (
          <header className="cx-head">
            <h1>{title}</h1>
            {sessionDesk && <p>Write a note as you normally would. The rhythm trace follows your typing and pointer activity in this tab.</p>}
            {!status.revision && !status.restricted && <p>Create a passkey, then give Cadence a few samples of how you type and move.</p>}
            {tabs && view === "settings" && <p>Manage your passkey, saved rhythm, and session data.</p>}
          </header>
        )}

        {notice && !activity && (
          <p className={notice.kind === "ok" ? "cx-nice" : "cx-notice cx-notice--warn"}
            role={notice.kind === "ok" ? "status" : "alert"}>{notice.text}</p>
        )}
        {body}
      </main>
      {(status || activity) && <CadenceFooter workspace />}
    </>
  );
}
