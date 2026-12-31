# Development notes

How to run and test Cadence is in the [README](../README.md). This page holds the details.

## Local addresses

Use `localhost` (or HTTPS): browsers only offer Web Crypto and passkeys in a secure context. If you run the API yourself on another address, set `BBA_API_ORIGIN` to the exact origin the browser calls (for example `http://127.0.0.1:8019`). DPoP proofs are checked against it.

After upgrading to the DPoP version, existing sessions are signed out once: tokens issued before it have no key binding and are refused.

## Docker on your own computer

Only the TLS proxy publishes ports. It sends a strict Content Security Policy, and migrations run before the API starts. The app and API share one origin, so `BBA_API_ORIGIN` stays empty. Set `BBA_ORIGIN` and `BBA_CORS_ORIGINS` to the exact public HTTPS origin. For example, with `HTTPS_PORT=8443`, use `https://localhost:8443` for both. The HTTP listener redirects to that origin and preserves the request path and query.

The `prune` service sweeps expired tickets, sessions, timing sketches and used DPoP proofs every hour. Outside Docker, schedule `python scripts/prune_expired.py` with `BBA_DATABASE_URL` set.

## Changing the database

Add a new numbered file to `db/migrations`. `scripts/migrate.py` runs each file once, so editing one that has already run changes nothing on existing databases. Wrap it in `BEGIN`/`COMMIT` and keep it safe to repeat (`IF NOT EXISTS`), because a deploy that stops halfway runs its last file again. The previous version of the API keeps running while migrations apply, so don't remove anything it still uses.

A new encrypted column also belongs in the list in `backend/app/rotate_key.py`.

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

See the [solo check](ML_EVALUATION.md#solo-check) to measure how often Cadence interrupts your own work across days.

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
