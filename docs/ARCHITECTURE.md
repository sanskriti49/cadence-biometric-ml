# Cadence architecture

```
Browser (React)                              API (FastAPI)                          PostgreSQL
─────────────────                            ─────────────────                      ──────────────
page-wide monitor ── 15 s window ──────────▶ /cadence/window ──▶ scoring service    users, revoked sessions
 (timing only, never password fields)          │                   (frozen encoders,  passkeys, recovery codes
                                               │                    thread pool,       encrypted profiles
note editor ── save ───────────────────────▶ /cadence/note         2 s deadline)     check windows
                                               │                                     session restrictions
passkey prompts (WebAuthn) ────────────────▶ /cadence/session-check, /step-up/*     account restrictions
                                               │                                     single-use tickets
                                       CadenceRepository: one transaction per action,
                                       advisory lock per login session
```

## Request lifecycle

1. **Sign-in.** Password with Argon2id, throttled per username. The server issues a JWT. The token's SHA-256 is the session id, so signing out revokes exactly that session.
2. **Setup.** The user confirms their password, creates a passkey, and receives 8 one-time recovery codes. Enrollment windows go to `/enrollment/sample` for a quality check only; nothing is stored until the user saves with a passkey grant (`/step-up/profile_write`). The profile is encrypted with Fernet and bound to the account and model id.
3. **Monitoring.** Each window asks for a single-use ticket. The server enforces the window's timing, rejects replayed recordings, scores the window, applies the session policy, and stores the score, never the raw timings.
4. **Restrictions.** A session becomes restricted when:
   - the policy reaches "suspicious" (also stored on the account, so a new password sign-in stays restricted);
   - there has been no evidence or passkey check for the idle limit (default 10 minutes);
   - or the account carries an earlier behavior restriction.

   Only `/session-check` with the passkey clears a restriction.
5. **Saving the note.** Saving requires a non-suspicious check, or a passkey check, within the last 3 minutes. The page first closes its current window early. If that is not enough, it asks for the passkey. Withholding behavior therefore never keeps a session unrestricted.

## Code map

| Path | Responsibility |
|---|---|
| `ml/cadence/events.py` | Wire format of one window (timings and pointer positions only) |
| `ml/cadence/model.py`, `encoder.py` | Feature extraction and frozen per-stream encoders. Shared with KMT training. |
| `ml/cadence/scoring.py` | Enrollment, personal thresholds, window score, adaptation |
| `ml/cadence/policy.py` | Session decision; one transition function used by the API and the offline replay |
| `backend/app/routes/cadence.py` | Cadence API, WebAuthn ceremonies, request size cap |
| `backend/app/repositories/cadence.py` | All Cadence state transitions in PostgreSQL |
| `backend/app/services/` | Scoring off the event loop with bounded concurrency; profile encryption |
| `backend/app/routes/study.py`, `repositories/study.py` | Takeover-study markers, research mode only |
| `frontend/src/lib/monitor.js` | Page-wide capture and window lifecycle |
| `frontend/src/pages/CadencePage.jsx` | The signed-in app: setup, workspace, lock, settings |
| `research/` | KMT training, browser research, the live-pipeline evaluation |

## Decisions and why

- **One scorer, not three.** The statistical model, a shadow neural model and an offline pipeline used to coexist. The statistical model made every decision, although on held-out human data it restricted almost no takeovers. Cadence now uses the KMT-pretrained neural encoders as its only scorer, with parameters chosen on calibration data ([evaluation](ML_EVALUATION.md)).
- **Enrollment matches monitoring.** The old enrollment (copy a phrase, then glide along a horizontal track) did not resemble real use, and the genuine user was restricted within a minute. Both phases now use free activity captured by the same monitor.
- **Fail closed.** Monitoring cannot be paused, idleness restricts, and saving needs recent evidence. A client that sends no behavior gains nothing ([threat model](THREAT_MODEL.md)).
- **Passkey is the proof.** Behavior only decides when to ask. Recovery codes make a lost device an inconvenience, not a lockout.
- **Small and boring.** Plain SQL in one repository class, no ORM, no message queue. PostgreSQL advisory locks serialize actions within one login session.
