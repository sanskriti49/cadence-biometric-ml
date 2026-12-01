# Cadence

A password proves who signed in, not who is using the session ten minutes later. Cadence keeps checking. It learns the rhythm of a person's typing and mouse movement, scores every 15 seconds of activity against it, and asks for that person's passkey when the rhythm stops matching or the session sits idle.

- **Behavior is the trigger, the passkey is the proof.** No score unlocks anything on its own.
- **Fails closed.** Protection cannot be paused. An idle session is restricted. Saving needs a recent check or a passkey. Signing in again does not clear a restriction.
- **Private by design.** Only key-down/up times and pointer positions are used, never which keys or what was typed, and never anything from a password field.
- **Measured honestly.** On 16 held-out people from a public dataset: 0 of 14 genuine sessions wrongly restricted, 74% of takeovers restricted, median 45 seconds. Browser accuracy with real users is not yet established. See [ML evaluation](docs/ML_EVALUATION.md).

Read [the threat model](docs/THREAT_MODEL.md) for what Cadence does and does not protect against, and [the architecture](docs/ARCHITECTURE.md) for how the parts fit.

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

## Deploy with Docker

```bash
cp .env.example .env            # fill in the three secrets and your HTTPS origin
scripts/generate_dev_certs.sh   # or point BBA_TLS_CERT_PATH/BBA_TLS_KEY_PATH at real certificates
docker compose up --build -d
```

Only the TLS proxy publishes ports. It sends a strict Content Security Policy, and migrations run before the API starts.

## Tests

```bash
python -m pytest -q                                                  # unit + research tests
TEST_DATABASE_URL=postgresql://…/disposable python -m pytest -q      # also the PostgreSQL API tests
npm --prefix frontend test && npm --prefix frontend run build
python scripts/e2e_smoke.py                                          # full journey in Chromium, app running
```

`scripts/e2e_smoke.py` signs up, creates a passkey with a virtual authenticator, enrolls, works, hands the session to scripted "someone else" behavior, then checks the restriction survives a new sign-in and the passkey unlocks it.

## Reproduce the evaluation

Download the 88 `raw_kmt_user_*.json` files of the [KMT dataset](https://doi.org/10.17632/fnf8b85kr6.1) into `data/raw/kmt/`, install `requirements-research.txt`, then:

```bash
python -m research.evaluate_live_pipeline --output research/evidence/live-pipeline.json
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
