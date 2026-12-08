# Cadence

A password proves who signed in, not who is using the session ten minutes later. Cadence keeps checking. It learns the rhythm of a person's typing and mouse movement, scores every 15 seconds of activity against it, and asks for that person's passkey when the rhythm stops matching or the session sits idle.

- **Behavior is the trigger, the passkey is the proof.** No score unlocks anything on its own. Saving needs a passkey check in this session within 10 minutes, or a one-time confirmation bound to the exact text.
- **Spoofed input is checked, not trusted.** The server restricts on replayed windows (including shifted, rescaled, spliced or lightly jittered copies) and machine-regular timing, and only the passkey can commit changes to a learned rhythm, within a fixed bound. See [anti-spoofing](docs/ANTI_SPOOFING.md) for what this stops and what it does not.
- **Fails closed.** Protection cannot be paused. An idle session is restricted. Saving needs a recent check or a passkey. Signing in again does not clear a restriction.
- **A copied token is useless elsewhere.** Every session is bound to a non-extractable key in the browser (DPoP, RFC 9449), and every request is signed with it. This stops token theft. It does not stop someone at the owner's own keyboard (that is what the behavioral check is for) or malicious code running inside the page.
- **Private by design.** Only key-down/up times and pointer positions are used, never which keys or what was typed, and never anything from a password field.
- **Measured honestly.** On 16 held-out people from a public dataset: 0 of 14 genuine sessions wrongly restricted, 74% of takeovers restricted, median 45 seconds. Browser accuracy with real users is not yet established. See [ML evaluation](docs/ML_EVALUATION.md).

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

```bash
cp .env.example .env            # fill in the three secrets and your HTTPS origin
scripts/generate_dev_certs.sh   # or point BBA_TLS_CERT_PATH/BBA_TLS_KEY_PATH at real certificates
docker compose up --build -d
```

Only the TLS proxy publishes ports. It sends a strict Content Security Policy, and migrations run before the API starts. The app and API share one origin, so `BBA_API_ORIGIN` stays empty. Set `BBA_ORIGIN` and `BBA_CORS_ORIGINS` to the exact public HTTPS origin. For example, with `HTTPS_PORT=8443`, use `https://localhost:8443` for both. The HTTP listener redirects to that origin and preserves the request path and query.

From an environment with access to PostgreSQL, schedule `python scripts/prune_expired.py` with `BBA_DATABASE_URL` set to sweep expired tickets, sessions and used DPoP proofs.

## Tests

```bash
python -m pytest -q                                                  # unit + research tests
TEST_DATABASE_URL=postgresql://…/disposable python -m pytest -q      # also the PostgreSQL API tests
npm --prefix frontend test && npm --prefix frontend run build
python scripts/e2e_smoke.py                                          # full journey in Chromium, app running
python scripts/e2e_dpop.py                                           # stolen token in a second browser, app running
```

`scripts/e2e_smoke.py` signs up, creates a passkey with a virtual authenticator, enrolls, works, hands the session to scripted "someone else" behavior, then checks the restriction survives a new sign-in and the passkey unlocks it. `scripts/e2e_dpop.py` copies the owner's token into a second, isolated browser and a plain HTTP client, checks every use of it is refused, and checks the owner's session keeps working through reloads, concurrent calls, a second tab, sign-out and key loss.

## Reproduce the evaluation

Download the 88 `raw_kmt_user_*.json` files of the [KMT dataset](https://doi.org/10.17632/fnf8b85kr6.1) into `data/raw/kmt/`, install `requirements-research.txt`, then:

```bash
python -m research.evaluate_live_pipeline --output research/evidence/live-pipeline.json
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
