import { useEffect, useRef, useState } from "react";
import { Link } from "react-router";
import Button from "../../components/Button.jsx";
import { setTickEnabled, tickEnabled } from "../../components/metronomeAudio.js";
import "./setup.css";

export default function Settings({ status, busy, onReplacePasskey, onTeachAgain, onDelete }) {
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

            <p>Use this passkey to confirm sensitive changes and unlock a paused session.</p>

          </header>

          <div className="settings-recovery">
            <strong>Recovery codes</strong>

            <span className="settings-recovery-count">{status.recovery_codes_left ?? 0} unused</span>

            <p>Replacing your passkey issues a fresh set of recovery codes.</p>

          </div>

          <Button disabled={busy} onClick={onReplacePasskey}>Replace passkey</Button>

        </section>


        <section className="cx-panel setup-card" aria-labelledby="settings-rhythm">
          <header className="setup-card-heading">
            <h2 id="settings-rhythm">Your saved rhythm</h2>

            <p>Practice again after changing keyboards or pointing devices, or if Cadence asks for your passkey too often.</p>

          </header>

          <Button disabled={busy} onClick={onTeachAgain}>Teach again</Button>

          <label className="cx-check">
            <input type="checkbox" checked={audible} onChange={(event) => {
              setTickEnabled(event.target.checked);
              setAudible(tickEnabled());
            }} />

            Metronome tick sound
          </label>

          <p className="cx-muted">Plays during active typing at your captured tempo. Uses your device’s audio volume.</p>

        </section>

      </div>


      <section className="cx-panel setup-card settings-data" aria-labelledby="settings-privacy">
        <header className="setup-card-heading">
          <h2 id="settings-privacy">Your data</h2>

        </header>

        <dl className="settings-data-list">
          <div><dt>Rhythm profile</dt><dd>An encrypted reference built from the timing of your keys and the movement of your pointer.</dd></div>

          <div><dt>Note</dt><dd>The text you choose to save in your session workspace.</dd></div>

          <div>
            <dt>Check history</dt>

            <dd>
              Recent rhythm results and passkey events for this sign-in.{" "}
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

          <p>This also deletes your saved note and rhythm check history. You’ll need to complete practice again to restart protection.</p>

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

    </div>

  );
}
