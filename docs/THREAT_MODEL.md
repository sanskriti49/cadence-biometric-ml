# Cadence threat model

Cadence adds a continuous check after a password sign-in. This page states what that check is meant to stop, what it cannot stop, and which design rules follow from that. Every runtime decision in the code traces back to one of the rules below.

## What Cadence protects

A signed-in browser session and the actions inside it. In this application the protected action is the user's note. Reading it is shown on screen. Saving it is the sensitive write.

## In scope: a person takes over an unlocked, signed-in session

The owner signs in, then walks away or hands over the device. Someone else then uses the same browser tab. That person:

- uses the real keyboard and pointer of the device, through the real Cadence page;
- does not know the owner's typing and pointer rhythm and cannot reproduce it on demand;
- may try the obvious workarounds: avoid typing, only use the mouse, wait, reload, sign in again with a known password, or press a "pause" button.

Cadence responds in two ways:

1. **Behavior.** Every active 15-second window is scored against the owner's enrolled rhythm. Sustained mismatch restricts the session until the owner's passkey is verified.
2. **Idleness.** A session with no behavioral evidence for the idle limit (10 minutes by default) is restricted. A walk-up after a long absence is therefore caught even if the newcomer never types.

## Out of scope, and what handles it instead

| Threat | Why Cadence cannot handle it | What handles it |
| --- | --- | --- |
| Stolen bearer token used from another machine with scripted requests | Browser telemetry is produced by the client. A script can send fake timings or none. | Short-lived tokens, HTTPS only, CSP against token-stealing XSS, sign-out revocation, idle restriction on the server. Device-bound sessions (for example DPoP) are the long-term fix. |
| Malware or a malicious extension on the owner's device | It controls the page and the input events. | Endpoint security. |
| A deliberate imitation attack by someone who has studied the owner's timing | Behavioral biometrics are a soft factor with measurable false-accept rates. | The passkey. Behavior only decides when to ask for it. |
| Password guessing | Not a session-takeover problem. | Per-username sign-in rate limiting, Argon2id hashing. |

Do not describe Cadence as protection against token theft. It is a detector for a different human at the keyboard, and it uses a passkey as the proof.

## Design rules that follow

1. **Fail closed on missing evidence.** Saving the note requires either a recent non-suspicious behavioral check or a recent passkey verification. A session cannot stay unrestricted by withholding evidence. Monitoring cannot be paused from inside the session.
2. **Restrictions survive a new sign-in.** A restriction is stored on the account, not only on the login session. Signing in again with the password does not clear it. Only a passkey verification (or account recovery with a one-time recovery code) clears it.
3. **The passkey is the proof, behavior is the trigger.** No behavioral score unlocks anything on its own.
4. **Insufficient evidence is not genuine evidence.** Windows without enough typing or pointer movement are recorded as "insufficient". They do not reset suspicion and do not count as recent evidence.
5. **Accuracy claims follow evidence.** The model's error rates come from public human data (KMT) that differs from free browser use. Browser accuracy needs the study described in [ML evaluation](ML_EVALUATION.md). Until then thresholds are documented as provisional.

## Residual risks

- False restrictions of the real owner are expected, especially with a new keyboard, an injury, or fatigue. The passkey makes them a short interruption, not a lockout.
- A takeover that happens within the idle limit and uses very little input may go undetected until the next save, which then requires fresh evidence or a passkey.
- Enrollment happens in one sitting. Gradual drift is handled by a slow, bounded profile update that only uses high-confidence windows.
- Behavioral profiles are stored encrypted with a server key. Anyone with the key and database can read the enrolled embeddings. They do not contain typed characters.
