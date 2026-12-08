# Cadence threat model

Cadence adds a continuous check after a password sign-in. This page states what that check is meant to stop, what it cannot stop, and which design rules follow from that. Every runtime decision in the code traces back to one of the rules below.

## What Cadence protects

A signed-in browser session and the actions inside it. In this application the protected action is the user's note. Reading it is shown on screen. Saving it is the sensitive write.

## Two different threats, two different defences

| | Token theft | Physical session takeover |
| --- | --- | --- |
| What the attacker has | A copy of the access token (from a log, a proxy, a screenshot of dev tools, an exfiltrating script, a backup) | The owner's unlocked device, in the owner's real browser tab |
| Where they act from | Their own browser or a script, on another machine | The owner's browser, which holds the session key |
| What stops them | **DPoP session binding.** The token only works together with a proof signed by a non-extractable key that never left the owner's browser. | **Cadence.** Behavior and idleness trigger a passkey check; the passkey is the proof. |
| What does not help | Behavior: a script can send any timings it likes | DPoP: the attacker is using the browser that holds the key, so every request is correctly signed |

The two layers are independent and both are on for every authenticated request. Neither one substitutes for the other.

## In scope: a person takes over an unlocked, signed-in session

The owner signs in, then walks away or hands over the device. Someone else then uses the same browser tab. That person:

- uses the real keyboard and pointer of the device, through the real Cadence page;
- does not know the owner's typing and pointer rhythm and cannot reproduce it on demand;
- may try the obvious workarounds: avoid typing, only use the mouse, wait, reload, sign in again with a known password, or press a "pause" button.

Cadence responds in two ways:

1. **Behavior.** Every active 15-second window is scored against the owner's enrolled rhythm. Sustained mismatch restricts the session until the owner's passkey is verified.
2. **Idleness.** A session with no behavioral evidence for the idle limit (10 minutes by default) is restricted. A walk-up after a long absence is therefore caught even if the newcomer never types.

## In scope: a copied access token used from somewhere else

Every access token is bound at sign-in to an ECDSA P-256 key pair that the browser generated with Web Crypto as **non-extractable** and keeps in IndexedDB. The token's `cnf.jkt` claim is the RFC 7638 thumbprint of the public key. Every authenticated request (account, note reads and writes, behavioral telemetry, profile management, passkey ceremonies, research tools) must carry `Authorization: DPoP <token>` and a fresh proof signed by that key over the request method, the URL, a server nonce and the token's hash. See [architecture](ARCHITECTURE.md#session-binding-dpop) for the exact checks.

What that buys, and what was tested:

- A token alone is refused, whether it is sent as `Bearer`, as `DPoP` without a proof, or with a proof from any other key.
- A captured proof is single-use (atomic replay record in PostgreSQL), valid only for the one method and URL it was signed for, only with the one token whose hash it carries, and only while its server nonce is current (5 minutes).
- Tokens from before this change carry no `cnf` and are refused. No endpoint registers or replaces a key: a key is bound only at sign-in, together with the password. A lost key means signing in again, which starts a new session that inherits every account-level restriction.
- Failed attempts change no state, so a thief cannot get the owner's session revoked by sending bad proofs.

`scripts/e2e_dpop.py` demonstrates this with two isolated browsers.

## Out of scope, and what handles it instead

| Threat | Why Cadence cannot handle it | What handles it |
| --- | --- | --- |
| Malicious JavaScript running in the Cadence page (XSS, a compromised dependency, a malicious extension) | It runs inside the owner's browser, so it can ask Web Crypto to sign with the session key. It cannot export the key, but it can make correctly signed requests while the page is open, and mint proofs that stay usable until their nonce expires (about 5 minutes, one use each, one URL each). | A strict CSP (only same-origin scripts), dependency hygiene, and the passkey for sensitive actions. Sign-out ends the session. |
| Malware on the owner's device, or a full browser compromise | It controls the page, the input events and the browser process. Web Crypto keys are software keys kept in the browser profile: "non-extractable" is enforced by the browser, not by hardware, and a copied profile can carry the key with it. | Endpoint security. Cadence does not claim hardware-backed device binding. |
| A deliberate imitation attack by someone who has studied the owner's timing, or synthetic input generated from the owner's statistics | Behavioral biometrics are a soft factor. In simulation, tempo-matched imitators and statistical bots are accepted by the model most of the time ([anti-spoofing](ANTI_SPOOFING.md)). | The passkey. Behavior alone never authorizes a write: saving needs a passkey check in this session within 10 minutes, or a grant bound to the exact text. |
| Replayed or scripted behavioral input | Recorded timings can be resubmitted, shifted, rescaled or spliced; scripts produce machine-regular timing. | Server-side liveness checks (`ml/cadence/liveness.py`): scripted timing and near-duplicate replays of recent or enrollment windows restrict the session at once. Heavily noised replays and statistical generators are not detected. |
| Password guessing | Not a session-takeover problem. | Per-username sign-in rate limiting, Argon2id hashing. |

Describe the two protections separately. **DPoP** makes a copied token useless on another client. **Cadence's behavioral check** detects a different human at the keyboard of the owner's own session and asks for the passkey. Neither stops malicious code running inside the owner's browser.

## Design rules that follow

1. **Fail closed on missing evidence.** Saving the note requires either a recent non-suspicious behavioral check or a recent passkey verification. A session cannot stay unrestricted by withholding evidence. Monitoring cannot be paused from inside the session.
2. **Restrictions survive a new sign-in.** A restriction is stored on the account, not only on the login session. Signing in again with the password does not clear it. Only a passkey verification (or account recovery with a one-time recovery code) clears it.
3. **The passkey is the proof, behavior is the trigger.** No behavioral score unlocks anything on its own. Saving the note needs a passkey verification in the current session within `BBA_PASSKEY_MAX_AGE_SECONDS` (default 10 minutes) plus fresh, liveness-passing behavior since, or a single-use grant bound to the SHA-256 of the exact text. Grants are bound to the login session and its DPoP key, expire after 60 seconds, and are consumed atomically.
6. **Client behavioral data is untrusted.** Every window is checked on the server for scripted timing and for near-duplicates of the user's recent and enrollment windows. A failed check restricts the session and the account. Browser-reported signals (untrusted event counts) can only add suspicion, never remove it. Numeric scores are not returned outside research mode, so the API is not an oracle for tuning spoofed input.
7. **Only the passkey can teach the profile.** High-confidence windows are staged, not applied, and committed only when the same session later verifies the passkey without having been restricted. Candidates must also match the enrollment anchor, and centroids stay within a fixed angle of it, so gradual attacker-controlled drift is bounded.
4. **Insufficient evidence is not genuine evidence.** Windows without enough typing or pointer movement are recorded as "insufficient". They do not reset suspicion and do not count as recent evidence.
5. **Accuracy claims follow evidence.** The model's error rates come from public human data (KMT) that differs from free browser use. Browser accuracy needs the study described in [ML evaluation](ML_EVALUATION.md). Until then thresholds are documented as provisional.

## Residual risks

- **Session riding by in-page script.** See the table above: DPoP stops token theft, not code that runs in the page and uses the key where it is.
- **Not hardware-bound.** Keys are non-extractable Web Crypto keys, not TPM, Secure Enclave or passkey-backed keys. Malware or a copied browser profile can defeat them.
- **Not full OAuth DPoP.** Cadence follows RFC 9449 for proof syntax, validation and the `DPoP` authorization scheme between its own web app and its own API. It is not an OAuth authorization server or resource server: the sign-in endpoint takes a password, tokens are HS256 JWTs, there are no refresh tokens, error bodies use Cadence's `{"error": {"code": ...}}` envelope, and the server requires a nonce on every proof and accepts only ES256 keys with exactly `kty`, `crv`, `x`, `y`.
- **Client clocks.** Proofs are fresh by the server's nonce, but `iat` must still be within 5 minutes of the server clock. A device whose clock is further off cannot sign in until its clock is corrected.
- **Database dependency.** Every authenticated request records its proof in PostgreSQL. If the database is unavailable, requests fail closed with 503.
- **Each tab is its own session.** The token lives in `sessionStorage`, so a new tab signs in with a new key. A duplicated tab shares the original tab's session and key.

- False restrictions of the real owner are expected, especially with a new keyboard, an injury, or fatigue. The passkey makes them a short interruption, not a lockout.
- A takeover that happens within the idle limit and uses very little input may go undetected until the next save, which then requires fresh evidence or a passkey.
- Enrollment happens in one sitting. Gradual drift is handled by a slow, bounded, passkey-committed profile update ([anti-spoofing](ANTI_SPOOFING.md)).
- **Walk-up within the passkey window.** Someone at the owner's unlocked session within 10 minutes of the owner's last passkey check, whose behavior is not flagged, can save until that window ends.
- **Replay sketches.** To recognize modified replays, encrypted timing sketches (no key identities, no positions) are kept for 24 hours and with the profile.
- **Liveness false positives on real users are unmeasured.** Assistive input tools may trigger a `liveness` restriction; it costs one passkey check.
- Behavioral profiles are stored encrypted with a server key. Anyone with the key and database can read the enrolled embeddings. They do not contain typed characters.

## Local performance measurements

On Windows with an Intel i5-1135G7 and PostgreSQL 18.4, the benchmark alternated requests to `GET /api/v1/auth/me` on the pre-DPoP bearer checkout (`c3f3d581`) and the corrected DPoP checkout. Both used the same PostgreSQL database, Python environment, one Uvicorn worker each, and persistent HTTP connections over loopback. Each arm had 100 warm-up requests and 1,500 measured requests at concurrency 1.

| Measurement | p50 | p95 |
|---|---:|---:|
| Bearer HTTP round trip | 7.713 ms | 9.349 ms |
| DPoP with the proof already signed | 10.681 ms | 13.030 ms |
| DPoP including proof signing in the Python client | 11.200 ms | 13.588 ms |

On a synthetic table with 500,000 unexpired proof rows, five warm `EXPLAIN ANALYZE` executions with a 2,000-row batch limit gave a median of 213.850 ms for the old cleanup and 0.066 ms for the corrected cleanup. PostgreSQL used the expiry index for the corrected query. These results cover one host and a bounded workload. Production network latency, sustained multi-worker load, and table bloat over longer runs remain unmeasured.
