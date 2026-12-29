# Cadence

A password proves who signed in, not who is using the session ten minutes later. Cadence keeps checking. It learns the rhythm of a person's typing and mouse movement, scores every 15 seconds of activity against it, and asks for that person's passkey when the rhythm stops matching or the session sits idle.

- **Protected saves require your passkey.** Every changed note needs a one-time confirmation tied to its exact text. Rhythm monitoring runs while you edit.
- **Spoofed input is checked, not trusted.** The server restricts on replayed windows (including shifted, rescaled, spliced or lightly jittered copies) and machine-regular timing, and only the passkey can commit changes to a learned rhythm, within a fixed bound. See [anti-spoofing](docs/ANTI_SPOOFING.md) for what this stops and what it does not.
- **Fails closed.** Protection cannot be paused. An idle session is restricted, and working slowly does not let an intruder outwait earlier low scores. Restrictions stay with the affected session. A new login has its own checks.
- **A copied token is useless elsewhere.** Every session is bound to a non-extractable key in the browser (DPoP, RFC 9449), and every request is signed with it. This stops token theft. It does not stop someone at the owner's own keyboard (that is what the behavioral check is for) or malicious code running inside the page.
- **Private by design.** Only key-down/up times and pointer positions are used, never which keys or what was typed, and never anything from a password field.
- **Measured honestly.** On a previously tested public cohort, 14 of 16 people enrolled. Cadence restricted 0 of 14 owner sessions and 152 of 182 simulated takeovers (84%, median 60 seconds among detections). Including the two people who could not enroll as possible intruders gives 169 of 210 (80%). Across all three groups the model was not trained on, 1 of 38 owners was wrongly restricted. Browser accuracy with real users is not yet established. See [ML evaluation](docs/ML_EVALUATION.md).

Read [the threat model](docs/THREAT_MODEL.md) for what Cadence does and does not protect against, [anti-spoofing](docs/ANTI_SPOOFING.md) for the attack evaluation, and [the architecture](docs/ARCHITECTURE.md) for how the parts fit.

## Run it locally

You need Python 3.12+, Node.js 20+, PostgreSQL installed (it doesn't need to be running), and a browser with passkey support.

```bash
python -m venv .venv
source .venv/bin/activate          # Windows Git Bash: source .venv/Scripts/activate
python -m pip install --index-url https://download.pytorch.org/whl/cpu torch
python -m pip install -r requirements.txt
python scripts/start_cadence.py
```

The launcher creates a private local database under `study-private/local-runtime/`, applies migrations, installs frontend packages, and starts the API and web app. Open <http://localhost:5193>, create an account, create a passkey, write for about two minutes, and you're protected. Set `CADENCE_PG_BIN` if PostgreSQL isn't found automatically.

Use `localhost` (or HTTPS): browsers only offer Web Crypto and passkeys in a secure context. If you run the API yourself on another address, set `BBA_API_ORIGIN` to the exact origin the browser calls (for example `http://127.0.0.1:8019`). DPoP proofs are checked against it.

After upgrading to the DPoP version, existing sessions are signed out once: tokens issued before it have no key binding and are refused.

## Deploy with Docker

For a real server, follow the [deployment guide](docs/DEPLOYMENT.md). To try the production stack on your own computer:

```bash
cp .env.example .env            # fill in the three secrets and your HTTPS origin
scripts/generate_dev_certs.sh   # or point BBA_TLS_CERT_PATH/BBA_TLS_KEY_PATH at real certificates
docker compose up --build -d
```

Only the TLS proxy publishes ports. It sends a strict Content Security Policy, and migrations run before the API starts. The app and API share one origin, so `BBA_API_ORIGIN` stays empty. Set `BBA_ORIGIN` and `BBA_CORS_ORIGINS` to the exact public HTTPS origin. For example, with `HTTPS_PORT=8443`, use `https://localhost:8443` for both. The HTTP listener redirects to that origin and preserves the request path and query.

The `prune` service sweeps expired tickets, sessions, timing sketches and used DPoP proofs every hour. Outside Docker, schedule `python scripts/prune_expired.py` with `BBA_DATABASE_URL` set.

## Tests

```bash
python -m pytest -q                                                  # unit + research tests
TEST_DATABASE_URL=postgresql://…/disposable python -m pytest -q      # also the PostgreSQL API tests
npm --prefix frontend test && npm --prefix frontend run build
python scripts/e2e_smoke.py                                          # full journey in Chromium, app running
python scripts/e2e_dpop.py                                           # stolen token in a second browser, app running
```

`scripts/e2e_smoke.py` signs up, creates a passkey with a virtual authenticator, enrolls, works, hands the session to scripted "someone else" behavior, checks that a save without authorization fails, unlocks with a passkey if restricted, then signs out and back in. `scripts/e2e_dpop.py` copies the owner's token into a second, isolated browser and a plain HTTP client, checks every use of it is refused, and checks the owner's session keeps working through reloads, concurrent calls, a second tab, sign-out and key loss.

## Evaluate on your own

See the [solo check](docs/ML_EVALUATION.md#solo-check) to measure how often Cadence interrupts your own work across days.

## Reproduce the evaluation

Download the 88 `raw_kmt_user_*.json` files of the [KMT dataset](https://doi.org/10.17632/fnf8b85kr6.1) into `data/raw/kmt/`, install `requirements-research.txt`, then:

```bash
python -m research.compare_history --output history.json
python -m research.evaluate_kmt_liveness --data data/raw/kmt --split test --output history-liveness.json
```

Attack evaluation (simulated behavior; mechanics, not real-world accuracy) and the API attack matrix (real API and PostgreSQL, run from any checkout):

```bash
python -m research.evaluate_attacks --output research/evidence/attack-evaluation.json
TEST_DATABASE_URL=postgresql://…/disposable python research/attack_matrix.py
```

## Layout

| Path | Contents |
|---|---|
| `frontend/` | React app: setup, protected workspace, lock and settings screens |
| `backend/` | FastAPI service: accounts, passkeys, live checks, restrictions |
| `ml/cadence/` | Runtime ML: feature extraction, encoders, scoring, session policy |
| `models/browser-human-kmt/` | The shipped encoder weights and calibration (checksummed) |
| `db/migrations/` | PostgreSQL schema, idempotent |
| `research/` | KMT training, earlier browser research, evaluation scripts and evidence |
| `docs/` | Threat model, architecture, ML evaluation |
