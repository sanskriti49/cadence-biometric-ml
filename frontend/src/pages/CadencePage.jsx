import { lazy, Suspense, useCallback, useEffect, useRef, useState } from "react";
import { Link, useNavigate } from "react-router";
import { cadence, endSessions } from "../api.js";
import { logOut, useAuth } from "../auth.js";
import AuthenticatedHeader from "../components/AuthenticatedHeader.jsx";
import NavSwitch from "../components/NavSwitch.jsx";
import CadenceFooter from "../components/CadenceFooter.jsx";
import Button from "../components/Button.jsx";
import RecoveryCodes from "../components/RecoveryCodes.jsx";
import { useHoldCurtain } from "../transition/PageTransition.jsx";
import useMonitor from "../hooks/useMonitor.js";
import { errorMessage } from "../lib/messages.js";
import { canDispute } from "../lib/reports.js";
import { DELETED_NOTICE, deleteAccount, grantFor, operationDigest, passkeyCeremony, sessionCheck } from "../lib/passkey.js";
import {
  cancelRemoval, changePassword, confirmAuthenticator, markRemovalSeen, removalDay, removalSeen, requestRemoval, startAuthenticator,
} from "../lib/password.js";
import CreatePasskey from "./cadence/CreatePasskey.jsx";
import DeleteAccountDialog from "./cadence/DeleteAccountDialog.jsx";
import Locked from "./cadence/Locked.jsx";
import MyReports from "./cadence/MyReports.jsx";
import { Nudge, useCountdown } from "./cadence/Nudge.jsx";
import PasswordDialog from "./cadence/PasswordDialog.jsx";
import ReportDialog from "./cadence/ReportDialog.jsx";
import Research from "./cadence/Research.jsx";
import Settings from "./cadence/Settings.jsx";
import Teach from "./cadence/Teach.jsx";
import Workspace from "./cadence/Workspace.jsx";
import "./cadence.css";
import "./cadence/shell.css";
import "./cadence/reports.css";

const STATUS_POLL_MS = 15_000, GOOD_NEWS_MS = 6000;
// A check needs about 15 seconds of typing, so this leaves time to notice and answer.
const IDLE_WARNING_SECONDS = 120;
const Activity = lazy(() => import("./cadence/ActivityPage.jsx"));
const Inbox = lazy(() => import("./cadence/InboxPage.jsx"));

function Steps({ status }) {
  const steps = [["Create a passkey", status.has_passkey], ["Teach your rhythm", Boolean(status.revision)], ["Start working", false]];
  const current = steps.findIndex(([, done]) => !done);
  return (
    <ol className="steps" aria-label="Setup progress">
      {steps.map(([label, done], index) => (
        <li key={label} data-done={done || undefined} aria-current={index === current ? "step" : undefined}>{label}</li>
      ))}
    </ol>
  );
}

export default function CadencePage({ view }) {
  const { token, user } = useAuth();
  const [status, setStatus] = useState(null);
  const [loadError, setLoadError] = useState("");
  const [busy, setBusy] = useState(false);
  const [notice, setNotice] = useState(null);
  const [codes, setCodes] = useState(null);
  const navigate = useNavigate();
  const pendingNote = useRef(null);
  const statusRequest = useRef(null);

  useEffect(() => {
    if (status && !status.revision) pendingNote.current = null;
    // A lock cancels an account deletion or password change. It must not reopen for whoever unlocks.
    if (status?.restricted) {
      setLeaving(false);
      setPasswordGoal(null);
    }
  }, [status]);
  const [lastCheck, setLastCheck] = useState(null);
  const action = useRef(false);
  const [reporting, setReporting] = useState(null);
  const [leaving, setLeaving] = useState(false);
  const [passwordGoal, setPasswordGoal] = useState(null);
  const [reportsSent, setReportsSent] = useState(0);
  const alreadyReported = useRef(false);
  const [disputable, setDisputable] = useState(false);
  const [repliesLater, setRepliesLater] = useState(false);
  const [quietDeadline, setQuietDeadline] = useState(null);

  const refresh = useCallback(async (quiet = false) => {
    if (quiet === true && statusRequest.current) return null;
    statusRequest.current?.abort();
    const request = new AbortController();
    statusRequest.current = request;
    try {
      const next = await cadence(token, "/status", { signal: request.signal });
      if (request.signal.aborted) return null;
      setStatus(next);
      setQuietDeadline(next.idle_lock_in_seconds == null ? null : Date.now() + next.idle_lock_in_seconds * 1000);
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

  const inbox = view === "inbox";
  // The inbox shows other people's reports, so the admin's rhythm is checked there too.
  const protecting = Boolean(status?.revision && !status.restricted && (view === "session" || inbox) && !codes);
  const monitor = useMonitor({
    enabled: protecting,
    durationMs: status ? status.window_seconds * 1000 : 0,
    submitOnHide: true,
    requestTicket: async (signal) => (await cadence(token, "/window/options", { method: "POST", signal })).ticket,
    submit: (ticket, recording, signal) => cadence(token, "/window", { body: { ticket, recording, consent: true }, signal }),
    onResult: (result) => {
      setLastCheck(result);
      if (result.restricted) {
        setQuietDeadline(null);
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
      if (["session_step_up_required", "profile_changed", "passkey_changed", "password_required"].includes(error.code)) await refresh();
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

  const verify = async () => {
    const ask = Boolean(status.restricted && status.reports && canDispute(status.restriction_reason)
      && status.restriction_reason !== "idle" && !alreadyReported.current);
    const opened = await perform(async () => {
      await sessionCheck(token);
      setLastCheck(null);
      await refresh();
    }, ask ? null : "Thanks, you’re verified.");
    if (!opened) return;
    alreadyReported.current = false;
    setDisputable(ask);
  };

  const lock = () => perform(async () => {
    await cadence(token, "/session/lock", { method: "POST" });
    navigate("/app");
    await refresh();
  });

  // Errors go back to the dialog, which sits on top of the page's own notices.
  async function fromDialog(operation) {
    if (action.current) throw Object.assign(new Error("Cadence is still finishing something else. Try again."), { code: null });
    action.current = true;
    statusRequest.current?.abort();
    try {
      return await operation();
    } catch (error) {
      if (["session_step_up_required", "passkey_changed"].includes(error.code)) refresh();
      throw error;
    } finally {
      action.current = false;
    }
  }

  const removeAccount = (answers) => fromDialog(async () => {
    await deleteAccount(token, { ...answers, hasPasskey: status.has_passkey });
    pendingNote.current = null;
    logOut({ reason: DELETED_NOTICE });
  });

  const confirmApp = (code) => fromDialog(async () => {
    const backups = await confirmAuthenticator(token, code);
    refresh();
    return backups;
  });

  const savePassword = (answers) => fromDialog(async () => {
    if (!await changePassword(token, user, answers)) return;
    setPasswordGoal(null);
    setNotice({ kind: "ok", text: "Your password is changed. Everywhere else is signed out." });
  });

  const removalAt = status?.authenticator_removal_at ?? null;
  const removalKey = removalAt && `${removalAt}|${status.has_authenticator ? "coming" : "gone"}`;
  const [answeredRemoval, setAnsweredRemoval] = useState(null);
  const answerRemoval = (key) => {
    markRemovalSeen(key);
    setAnsweredRemoval(key);
  };

  const rescue = (answers) => fromDialog(async () => {
    const at = await requestRemoval(token, answers);
    answerRemoval(`${at}|coming`);
    setPasswordGoal(null);
    setNotice({ kind: "ok", text: `Your old app comes off on ${removalDay(at)}.` });
    refresh();
  });

  const keepApp = () => perform(async () => {
    await cancelRemoval(token);
    await refresh();
  }, "Cancelled. If you didn’t ask for it, change your password and replace your passkey now.");

  const signOutEverywhere = () => perform(async () => {
    const result = await endSessions({ token });
    if (!result.ok) throw Object.assign(new Error(result.message || ""), result);
    logOut();
  });

  const recover = (password, code) => perform(async () => {
    await cadence(token, "/passkey/recover", { body: { password, code } });
    await refresh();
  }, "Your lost passkey was removed. Create a new one to continue.");

  const saveNote = (note) => perform(async () => {
    const grant = await grantFor(token, "note_write", undefined, await operationDigest(note));
    await cadence(token, "/note", { body: { note, grant } });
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

  useEffect(() => {
    if (notice?.kind !== "ok") return;
    const timer = setTimeout(() => setNotice(null), GOOD_NEWS_MS);
    return () => clearTimeout(timer);
  }, [notice]);

  const activity = view === "activity";
  useHoldCurtain(!status && !loadError && !activity);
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
    body = <RecoveryCodes codes={codes} username={user} onDone={() => setCodes(null)} />;

  } else if (status.restricted) {
    body = <Locked status={status} busy={busy} onVerify={verify} onRecover={recover} onCreatePasskey={createPasskey}
      onDispute={status.reports && canDispute(status.restriction_reason) ? () => setReporting({ about: "wrong_lock" }) : undefined} />;

  } else if (!status.has_passkey) {
    body = <><Steps status={status} /><CreatePasskey busy={busy} onCreate={createPasskey}
      needsPassword={status.needs_password ?? status.has_password !== false} /></>;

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
      onTeachAgain={() => navigate("/app/teach")} onDelete={deleteRhythm} onSignOutEverywhere={signOutEverywhere}
      onDeleteAccount={() => setLeaving(true)} onPassword={setPasswordGoal} onKeepApp={keepApp}>
      {status.reports && <MyReports token={token} version={reportsSent} onReport={() => setReporting({})} onSeen={refresh} />}
    </Settings>;

  } else if (inbox) {
    body = status.reports?.admin
      ? <Suspense fallback={<p role="status" className="cx-muted">Opening your inbox…</p>}><Inbox token={token} onChange={refresh} /></Suspense>
      : <header className="hero"><h1>Admins only</h1><p>This page is for the person who runs Cadence. <Link to="/app">Go to your desk</Link></p></header>;

  } else {
    body = (
      <>
        <Workspace token={token} seconds={status.window_seconds} pendingNote={pendingNote} monitor={monitor} lastCheck={lastCheck} busy={busy} onSave={saveNote}
          onRestricted={refresh} />

        {status.research_mode && <Research token={token} lastCheck={lastCheck} />}

      </>

    );
  }

  const settingUp = Boolean(status && !status.revision && !status.restricted && !codes && !activity);
  const tabs = Boolean(status?.revision && !status.restricted && !codes);
  const desk = tabs && view === "session";
  // Colour says who's here, as on the home page: yellow is you, pink is someone else, blue is the passkey.
  const field = activity || (tabs && (view === "settings" || inbox)) ? "plain" : status?.restricted && !codes ? "key"
    : desk && lastCheck?.observation === "suspicious" ? "other" : "you";
  const quietLeft = useCountdown(tabs ? quietDeadline : null, IDLE_WARNING_SECONDS);
  const replies = status?.reports?.replies ?? 0;
  const waiting = status?.reports?.waiting ?? 0;
  let nudge = null;
  if (quietLeft !== null) {
    nudge = (
      <Nudge actions={<Button variant="primary" disabled={busy} onClick={verify}>Stay unlocked</Button>}>
        Still there? It’s been quiet, so Cadence locks in {quietLeft > 60 ? "2 minutes" : "less than a minute"}. Type a little or use your passkey to stay.
      </Nudge>
    );
  } else if (tabs && removalKey && answeredRemoval !== removalKey && !removalSeen(removalKey)) {
    nudge = status.has_authenticator ? (
      <Nudge actions={<>
        <Button variant="primary" disabled={busy} onClick={keepApp}>Wasn’t me, cancel it</Button>
        <Button onClick={() => answerRemoval(removalKey)}>It was me</Button>
      </>}>Someone asked to take your authenticator app off. It happens on {removalDay(removalAt)}.</Nudge>
    ) : (
      <Nudge actions={<>
        <Button variant="primary" onClick={() => { answerRemoval(removalKey); navigate("/app/settings"); setPasswordGoal("app"); }}>Add a new app</Button>
        <Button onClick={() => answerRemoval(removalKey)}>Later</Button>
      </>}>Your authenticator app came off on {removalDay(removalAt)}. Didn’t ask for that? Change your password.</Nudge>
    );
  } else if (tabs && disputable) {
    nudge = (
      <Nudge actions={<>
        <Button variant="primary" onClick={() => setReporting({ about: "wrong_lock" })}>Yes, tell the admin</Button>
        <Button onClick={() => setDisputable(false)}>No</Button>
      </>}>You’re back in. Was that lock a mistake?</Nudge>
    );
  } else if (tabs && replies > 0 && view !== "settings" && !repliesLater) {
    nudge = (
      <Nudge actions={<>
        <Button variant="primary" onClick={() => navigate("/app/settings#reports")}>Read it</Button>
        <Button onClick={() => setRepliesLater(true)}>Later</Button>
      </>}>The admin answered your report.</Nudge>
    );
  }
  return (
    <div className="app-shell" data-field={field}>
      <AuthenticatedHeader onLock={tabs ? lock : undefined}>
        {!codes && (
          <NavSwitch className="workspace-nav" aria-label="Sections">
            <Link to="/app" aria-current={view === "session" ? "page" : undefined}>{status && !tabs ? status.restricted ? "Locked" : "Setup" : "Desk"}</Link>
            <Link to="/activity" aria-current={activity ? "page" : undefined}>Activity</Link>
            {tabs && status.reports?.admin && <Link to="/app/inbox" aria-current={inbox ? "page" : undefined}>Inbox
              {waiting > 0 && <span className="nav-count">{waiting}<span className="sr-only"> waiting</span></span>}</Link>}
            {tabs && <Link to="/app/settings" aria-current={view === "settings" || view === "teach" ? "page" : undefined}>Settings
              {replies > 0 && <span className="nav-count">{replies}<span className="sr-only"> new</span></span>}</Link>}
          </NavSwitch>
        )}
      </AuthenticatedHeader>

      <main id="main-content" tabIndex={-1}
        className={activity ? "cx-app cx-app--activity" : desk || (!status && view === "session") ? "cx-app cx-app--session" : "cx-app"}>
        {tabs && view === "settings" && <header className="hero"><h1>Settings</h1></header>}

        {notice && !activity && (
          <p className={notice.kind === "ok" ? "toast" : "cx-notice cx-notice--warn"}
            role={notice.kind === "ok" ? "status" : "alert"}>{notice.text}</p>
        )}
        {body}
        {settingUp && !status.reports?.admin && (
          <p className="setup-leave">Changed your mind? <button type="button" className="cx-linkbutton" disabled={busy}
            onClick={() => setLeaving(true)}>Delete this account</button></p>
        )}
      </main>

      {(status || activity) && <CadenceFooter workspace />}
      {notice?.kind !== "ok" && nudge}
      {leaving && (tabs || settingUp) && <DeleteAccountDialog username={user} hasPassword={status.has_password !== false}
        hasPasskey={status.has_passkey} onDelete={removeAccount} onClose={() => setLeaving(false)} />}
      {passwordGoal && tabs && <PasswordDialog goal={passwordGoal} username={user} hasPassword={status.has_password !== false}
        hasAuthenticator={Boolean(status.has_authenticator)} onStartApp={(answers) => fromDialog(() => startAuthenticator(token, answers))}
        removalAt={removalAt} onRescue={rescue} onConfirmApp={confirmApp} onChangePassword={savePassword} onClose={() => setPasswordGoal(null)} />}
      {reporting && <ReportDialog token={token} about={reporting.about} locked={Boolean(status?.restricted)}
        onClose={() => setReporting(null)}
        onSent={() => {
          setDisputable(false);
          alreadyReported.current = Boolean(status?.restricted);
          setReportsSent((count) => count + 1);
        }} />}
    </div>
  );
}
