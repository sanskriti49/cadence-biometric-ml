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

Every arrow above carries "Authorization: DPoP <token>" plus a one-time DPoP proof signed by a
non-extractable P-256 key in the browser's IndexedDB. get_current_user() checks the proof before
any route runs and records it in dpop_proof_jtis (replay protection).
```

## Request lifecycle

1. **Sign-in.** The browser first generates a fresh ECDSA P-256 key pair (non-extractable private key). The sign-in request carries a DPoP proof from it. The server checks the proof, then the password (Argon2id, throttled per username), and issues a JWT whose `cnf.jkt` is the key's thumbprint. The browser stores the key in IndexedDB only once the token is confirmed bound to it. The token's SHA-256 is the session id, so signing out revokes exactly that session.
   Google sign-in (optional) uses the authorization code flow with PKCE. The server ties the request to the browser's DPoP key, stores only Google's account ID, and locks the new session until the passkey is verified. A forgotten password is replaced at `/reset-password` with a passkey check; this raises `users.session_epoch`, which ends older sessions. An account with an authenticator app (`services/totp.py`, `user_authenticators`) needs a code for that too. Changing the password in Settings takes the current password, a code and the passkey (`routes/password.py`).
2. **Setup.** A new account creates its first passkey without repeating its password if it signed in within the last 10 minutes. After that, or once a rhythm exists, the password (or a recent Google sign-in) is needed. The user receives 8 one-time recovery codes. Enrollment windows go to `/enrollment/sample` for a quality check only; nothing is stored until the user saves with a passkey grant (`/step-up/profile_write`). The profile is encrypted with Fernet and bound to the account and model id.
3. **Monitoring.** Each window asks for a single-use ticket bound to the session and its DPoP key. The server enforces the window's timing, rejects byte-identical recordings, runs the liveness checks (scripted timing, near-duplicate replay against encrypted sketches of recent and enrollment windows), scores the window, applies the session policy, and stores the score and verdict. A high-confidence replay match restricts the session at once. Raw timings are not stored; short-lived encrypted timing sketches are ([anti-spoofing](ANTI_SPOOFING.md)).
4. **Restrictions.** A high-confidence replay match restricts the submitting login immediately. Scripted timing and other ambiguous signals contribute low-confidence votes to the existing session policy. Insufficient evidence and partial replay matches abstain. Idleness still restricts after the configured limit (10 minutes by default). A restriction affects only that login and is cleared with a passkey session check.
5. **Saving the note.** Each protected save requires a user-verified WebAuthn assertion for a `note_write` grant bound to the SHA-256 of the exact text. The grant expires after 60 seconds and is bound to the issuing session and DPoP key. The database consumes it in the same transaction that writes the note. The note is stored encrypted and bound to its account. The save confirmation leaves the active capture and risk history intact.
6. **Adaptation.** High-confidence, liveness-passing windows that also match the enrollment anchor are staged per verified session. A subsequent session check in that session can apply them within the existing drift bound. A restriction or a doubtful window discards that login's candidates. The unlock step never applies candidates from before a restriction.


## Session binding (DPoP)

Cadence follows RFC 9449 between its own web app and its own API (see the [threat model](THREAT_MODEL.md) for what this does and does not cover).

**Browser** (`frontend/src/lib/dpop.js`, used only by `request()` in `frontend/src/api.js`):

- One key pair per sign-in, created with `extractable: false`, stored as a `CryptoKey` in IndexedDB (`cadence-dpop/keys`) keyed by thumbprint. The token in `sessionStorage` names its own key via `cnf.jkt`, so a reload or a duplicated tab finds the key, and separately signed-in tabs never overwrite each other's keys.
- Every call with a token gets a fresh proof: `typ: dpop+jwt`, `alg: ES256`, the public JWK, a random `jti`, `htm`, `htu` (URL without query or fragment), `iat`, the latest server `nonce`, and `ath` = base64url(SHA-256(token)). Concurrent calls each sign their own proof.
- A `use_dpop_nonce` answer is re-signed with the nonce from `DPoP-Nonce` and retried once.
- An `invalid_token` response clears the local session even when tab broadcasts are unavailable. An `invalid_confirmation_password` response leaves the session active so the user can retry password confirmation.
- No fallback to bearer: if the key is missing (storage cleared, another browser), the session ends locally with a notice and nothing is sent. Sign-out deletes the key; keys of expired sessions are pruned at start-up.

**API** (`backend/app/auth/dpop.py`, `backend/app/auth/dependencies.py`). `get_current_user()` is the only authorization path and runs, in order:

1. exactly one `Authorization` header with the `DPoP` scheme (`Bearer` is refused, RFC 9449 section 7.2), at most 4 KB;
2. canonical unpadded Base64url for each JWT segment, the JWT's signature, `exp` and `sub`, and a well-formed `cnf.jkt`. A valid token has one representation for its session ID;
3. exactly one `DPoP` header, at most 2 KB, a compact JWS whose header is exactly `typ`, `alg`, `jwk`; `alg` must be `ES256`; the JWK must be exactly `kty: EC`, `crv: P-256`, `x`, `y` (no private members), a valid curve point, canonical base64url;
4. the ES256 signature (PyJWT and `cryptography`; nothing hand-rolled), then claims parsed with duplicate members rejected: `jti` (16 to 128 URL-safe characters), `htm` equal to the method, `htu` equal to the configured API origin plus the raw request path (scheme, host case and default port normalized; query and fragment ignored), integer `iat` within 5 minutes, and `ath` equal to the token's hash;
5. a current server nonce: `base64url(issued_at ‖ HMAC-SHA256(k, issued_at)[:16])`, `k` derived from the JWT secret, valid for 5 minutes. Stateless, so any worker can check it, and independent of the browser's clock. Missing or stale gives 401 `use_dpop_nonce` with a fresh `DPoP-Nonce`;
6. the proof key's thumbprint equal to `cnf.jkt` (constant-time comparison);
7. the session not revoked;
8. an atomic `INSERT … ON CONFLICT` claim of SHA-256(jkt.jti) in `dpop_proof_jtis`. The primary key makes concurrent replays lose atomically. A row is kept until its nonce has expired plus a minute. Every 256 claims the API deletes up to 2,000 expired rows using a statement-stable cutoff and the expiry index. Cleanup locks each selected row and skips rows another transaction is changing. The maintenance script uses the same query and commits each batch separately.

Any failure answers 401 with `WWW-Authenticate: DPoP algs="ES256", error="..."` and changes no session state. Database errors propagate as 503. Sign-in runs steps 3 to 5 and 8 (no `ath` allowed) and answers 400, as a token endpoint does. Every API response carries a fresh `DPoP-Nonce`.

**Origin, proxies and local development.** The expected `htu` origin is configuration, never a request header: `BBA_API_ORIGIN`, defaulting to `BBA_ORIGIN`. Behind the Docker proxy the app and API share one HTTPS origin, so nothing extra is set. `scripts/start_cadence.py` sets `BBA_API_ORIGIN=http://localhost:5193` because Vite proxies the browser’s same-origin API calls. Production requires an HTTPS API origin. `X-Forwarded-*` and `Host` cannot change what a proof must say.

## Code map

| Path | Responsibility |
|---|---|
| `ml/cadence/events.py` | Wire format of one window (timings and pointer positions only) |
| `ml/cadence/model.py`, `encoder.py` | Feature extraction and frozen per-stream encoders. Shared with KMT training. |
| `ml/cadence/scoring.py` | Enrollment, personal thresholds, window score, adaptation |
| `ml/cadence/policy.py` | Session decision; one transition function used by the API and the offline replay |
| `ml/cadence/liveness.py` | Scripted-timing checks, replay sketches and near-duplicate matching |
| `backend/app/auth/dpop.py` | DPoP proof verification, JWK thumbprints, server nonces |
| `backend/app/auth/dependencies.py` | `get_current_user()`: token, key binding, proof, revocation and replay checks |
| `backend/app/routes/cadence.py` | Cadence API, WebAuthn ceremonies, request size cap |
| `backend/app/repositories/cadence.py` | All Cadence state transitions in PostgreSQL |
| `backend/app/services/` | Scoring off the event loop with bounded concurrency; encryption; the replay sketch cache; the limit on password hashing |
| `scripts/migrate.py` | Applies each file in `db/migrations` once |
| `backend/app/routes/study.py`, `repositories/study.py` | Takeover-study markers, research mode only |
| `frontend/src/lib/dpop.js` | Session key generation and storage, proof signing |
| `frontend/src/api.js` | The one place requests are made and signed |
| `frontend/src/lib/monitor.js` | Page-wide capture and window lifecycle |
| `frontend/src/pages/CadencePage.jsx` | The signed-in app: setup, workspace, lock, settings |
| `research/` | KMT training, browser research, the live-pipeline evaluation, attack simulation and evaluation (`attack_sim.py`, `evaluate_attacks.py`, `attack_matrix.py`) |

## Decisions and why

- **One scorer, not three.** The statistical model, a shadow neural model and an offline pipeline used to coexist. The statistical model made every decision, although on held-out human data it restricted almost no takeovers. Cadence now uses the KMT-pretrained neural encoders as its only scorer, with parameters chosen on calibration data ([evaluation](ML_EVALUATION.md)).
- **Enrollment matches monitoring.** The old enrollment (copy a phrase, then glide along a horizontal track) did not resemble real use, and the genuine user was restricted within a minute. Both phases now use free activity captured by the same monitor.
- **Fail closed.** Monitoring cannot be paused, idleness restricts, and every save needs a passkey confirmation. A client that sends no behavior gains nothing ([threat model](THREAT_MODEL.md)).
- **Passkey is the proof.** Behavior only decides when to ask. Recovery codes make a lost device an inconvenience, not a lockout. Protected note writes require a new passkey confirmation bound to the exact payload.
- **Lightweight liveness, not a second model.** Replays and scripted input are caught with deterministic checks that cost about 60 ms per window. A learned spoof detector would need real attack data that does not exist yet. Imitation hard-negative training was tried in simulation and rejected ([anti-spoofing](ANTI_SPOOFING.md)).
- **Bind the token, don't replace it.** Stolen-token protection is DPoP layered onto the existing JWT, session id and revocation. Session identity, expiry, restrictions and the passkey flows are unchanged. No refresh tokens, key rotation endpoint, Redis or extra service: nonces are stateless HMACs and replay protection is one PostgreSQL table.
- **Small and boring.** Plain SQL in one repository class, no ORM, no message queue. PostgreSQL advisory locks serialize actions within one login session.
