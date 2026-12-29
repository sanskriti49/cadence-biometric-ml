import { useEffect, useRef, useState } from "react";
import { Link } from "react-router";
import Button from "../../components/Button.jsx";
import { removalDay } from "../../lib/password.js";
import { setTickEnabled, tickEnabled } from "../../components/metronomeAudio.js";
import "./settings.css";

export default function Settings({ status, busy, onReplacePasskey, onTeachAgain, onDelete, onSignOutEverywhere, onDeleteAccount, onPassword, onKeepApp, children }) {
  const [confirmDelete, setConfirmDelete] = useState(false);
  const [audible, setAudible] = useState(tickEnabled);
  const confirmation = useRef(null);
  const deleteTrigger = useRef(null);
  useEffect(() => {
    if (confirmDelete) confirmation.current?.focus();
  }, [confirmDelete]);

  return (
    <div className="settings-layout">
      <div className="settings-controls">
        <section className="cx-panel setup-card" aria-labelledby="settings-passkey">
          <header className="setup-card-heading">
            <h2 id="settings-passkey">Your passkey</h2>

            <p>Opens a locked session and approves changes.</p>

          </header>

          <div className="settings-recovery">
            <strong>Recovery codes</strong>

            <span className="settings-recovery-count">{status.recovery_codes_left ?? 0} unused</span>

            <p>A new passkey comes with new codes.</p>

          </div>

          <Button disabled={busy} onClick={onReplacePasskey}>Replace passkey</Button>

        </section>


        <section className="cx-panel setup-card" aria-labelledby="settings-password">
          <header className="setup-card-heading">
            <h2 id="settings-password">Your password</h2>
            <p>Changing it takes a code from your authenticator app, then your passkey.</p>
          </header>
          <div className="settings-factor">
            <strong>Authenticator app</strong>
            <span>{status.has_authenticator ? status.authenticator_removal_at ? "Coming off" : "On" : "Not added yet"}</span>
            <p>{status.authenticator_removal_at
              ? status.has_authenticator
                ? `It comes off on ${removalDay(status.authenticator_removal_at)}. Then you can add a new one.`
                : `Your old app came off on ${removalDay(status.authenticator_removal_at)}. You’ll add a new one before changing your password.`
              : status.has_authenticator ? `${status.backup_codes_left} backup ${status.backup_codes_left === 1 ? "code" : "codes"} left, in case you lose your phone.`
              : "You’ll add one first. It takes a minute, and you only do it once."}</p>
          </div>
          <div className="cx-actions">
            <Button disabled={busy} onClick={() => onPassword("change")}>{status.has_password === false ? "Add a password" : "Change password"}</Button>
            {status.has_authenticator && <Button disabled={busy} onClick={() => onPassword("app")}>Replace authenticator</Button>}
            {status.has_authenticator && status.authenticator_removal_at && <Button disabled={busy} onClick={onKeepApp}>Keep the old app</Button>}
          </div>
          {status.has_authenticator && !status.authenticator_removal_at && (
            <button type="button" className="cx-linkbutton settings-rescue" disabled={busy} onClick={() => onPassword("rescue")}>Lost your phone and backup codes?</button>
          )}
        </section>

        <section className="cx-panel setup-card" aria-labelledby="settings-rhythm">
          <header className="setup-card-heading">
            <h2 id="settings-rhythm">Your saved rhythm</h2>

            <p>Teach it again if you change keyboard or mouse, or if Cadence locks too often.</p>

          </header>

          <Button disabled={busy} onClick={onTeachAgain}>Teach again</Button>

          <label className="cx-check">
            <input type="checkbox" checked={audible} onChange={(event) => {
              setTickEnabled(event.target.checked);
              setAudible(tickEnabled());
            }} />

            Tick along as I type
          </label>

          <p className="cx-muted">A soft metronome that follows your typing speed.</p>

        </section>

      </div>

      <section className="cx-panel setup-card" aria-labelledby="settings-sessions">
        <header className="setup-card-heading">
          <h2 id="settings-sessions">Signed in somewhere else?</h2>

          <p>This signs you out of every browser, this one included.</p>

        </header>

        <Button disabled={busy} onClick={onSignOutEverywhere}>Sign out everywhere</Button>

      </section>

      {children}

      <section className="cx-panel setup-card settings-data" aria-labelledby="settings-privacy">
        <header className="setup-card-heading">
          <h2 id="settings-privacy">Your data</h2>

        </header>

        <dl className="settings-data-list">
          <div><dt>Rhythm profile</dt><dd>The timing of your keys and mouse, stored encrypted.</dd></div>

          <div><dt>Note</dt><dd>The note you save on your desk.</dd></div>

          <div>
            <dt>Check history</dt>

            <dd>
              Your recent checks and passkey use.{" "}
              <Link to="/activity">View all activity</Link>

            </dd>

          </div>

        </dl>

        <Link to="/privacy" className="setup-privacy-link" target="_blank" rel="noopener"
          aria-label="Read about data and privacy (opens in a new tab)">
          Read about data and privacy <span aria-hidden="true">↗</span>

        </Link>

      </section>


      <section className="cx-panel setup-card settings-delete" aria-labelledby="settings-delete">
        <header className="setup-card-heading">
          <h2 id="settings-delete">Delete your rhythm</h2>

          <p>Also deletes your note and check history. Protection stops until you teach Cadence again.</p>

        </header>

        {!confirmDelete ? (
          <Button ref={deleteTrigger} variant="danger" disabled={busy} aria-expanded={false}
            onClick={() => setConfirmDelete(true)}>Delete my rhythm</Button>

        ) : (
          <div className="settings-delete-confirm">
            <p ref={confirmation} tabIndex={-1}>Confirm with your passkey to delete this data.</p>

            <div className="cx-actions">
              <Button variant="danger" disabled={busy} onClick={onDelete}>Delete with passkey</Button>

              <Button disabled={busy} onClick={() => {
                setConfirmDelete(false);
                requestAnimationFrame(() => deleteTrigger.current?.focus());
              }}>Keep it</Button>

            </div>

          </div>

        )}
      </section>

      <section className="cx-panel setup-card" aria-labelledby="settings-account">
        <header className="setup-card-heading">
          <h2 id="settings-account">Delete your account</h2>

          <p>Removes you from Cadence completely, on every device.</p>

        </header>

        {status.reports?.admin
          ? <p>This account reads problem reports, so it can’t be deleted yet. Take it off the admin list first.</p>
          : <Button variant="danger" disabled={busy} onClick={onDeleteAccount}>Delete my account</Button>}

      </section>

    </div>

  );
}
