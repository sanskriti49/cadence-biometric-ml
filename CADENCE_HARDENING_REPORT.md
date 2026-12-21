# Cadence Production Hardening Report

## 1. Executive Summary

Cadence was audited end-to-end across the FastAPI backend, authentication/DPoP layer, PostgreSQL repositories, PyTorch CNN-BiGRU inference pipeline, anti-spoofing/liveness checks, observability, and container/proxy deployment configuration. Targeted fixes were implemented and verified through regression testing, bit-for-bit ML equivalence checks, and real HTTP concurrency/soak testing against PostgreSQL 18.

Key outcomes (single uvicorn worker, 4-core / 8-thread Intel i5-1135G7 laptop, real PostgreSQL 18, real DPoP ES256 proofs, real WebAuthn P-256 passkey assertions):

- **Mature `20 sessions × 120 replay sketches` load test**: error rate dropped from **`22.99%` (`97` `503 scoring_busy` failures)** to **`0.0%`**, sustained `/window` p95 improved **`5.2×`** (`1,844.84 ms` → `355.22 ms`), `/status` p95 improved **`25.0×`** (`844.95 ms` → `33.85 ms`), and `/activity` p95 improved **`20.4×`** (`541.20 ms` → `26.59 ms`).
- **40 concurrent sessions** sustained **`52.23 RPS`** with **`0.0%` error rate**, **`167.28 ms`** sustained `/window` p95, and **`1,108.51 ms`** simultaneous burst p95.
- **180-second sustained soak** (`20 sessions × 60 mature sketches`, `3.3s` interval, `3,291` client requests, `985` live windows): **`0.0%` error rate**, client `/window` p95 **`798.30 ms`**, server `inference` p95 **`242.22 ms`**, **`97.4%`** sketch-cache hit rate, peak RSS **`237.62 MB`** (ended at `168.54 MB`), zero memory growth, and zero unexpected restrictions.
- **ML and security parity**: encoder fast-path max absolute diff **`0.00e+00`**; all 11 genuine/attack liveness equivalence checks and dense 132-history checks were bit-for-bit identical; no model weights, thresholds, DPoP protections, nonce checks, rate limits, or privacy boundaries were weakened.

---

## 2. Root Causes Identified

Profiling before editing revealed that PyTorch inference was **not** the primary bottleneck—anti-spoofing replay history processing and repeated Fernet decryption dominated CPU and memory:

| Component (dense window, 132 sketches, idle single core) | Baseline avg | Peak alloc | Share of `/window` CPU |
|---|---:|---:|---:|
| `liveness.assess(probe, 132 hist)` | `549.40 ms` | `21.40 MB` | `66.7%` |
| — `liveness.replay_coverage(132 hist)` | `273.00 ms` | `21.34 MB` | `33.1%` |
| — `liveness.matches_keyboard_seq(132)` | `157.72 ms` | `0.07 MB` | `19.1%` |
| `vault.open(132 sketches)` | `219.51 ms` | `3.09 MB` | `26.6%` |
| `score(model, profile, probe)` (PyTorch CNN-BiGRU) | `24.53 ms` | `0.04 MB` | `3.0%` |
| `dpop.verify_proof(ES256)` | `1.16 ms` | — | `0.1%` |
| `Recording.model_validate_json` | `1.52 ms` | — | `0.2%` |
| **Full `/window` CPU (cold)** | **`824.22 ms`** | **`24.52 MB`** | **`100%`** |

Additional architectural and operational gaps found during inspection:

1. **Instant `503 scoring_busy` cliff**: `ScoringService` defaulted to `inference_slots=2` with non-blocking `BoundedSemaphore.acquire(blocking=False)` and no bounded queue, dropping the 3rd concurrent request immediately (causing 90% burst failures at 20 sessions).
2. **Instant `503 auth_busy` on passkey setup**: `password_slots` used non-blocking `acquire(blocking=False)` with no wait or `Retry-After` header.
3. **Database pool limits & extra round trips**:
   - Hardcoded pool sizes (`CadenceRepository`: `max_size=6`, `timeout=3`; `PostgresUserRepository`: `max_pool_size=4`, no `statement_timeout`/`lock_timeout`/`idle_in_transaction_session_timeout`).
   - `user_repository.close()` was never called during FastAPI `lifespan` shutdown.
   - `GET /health/ready` opened a fresh raw `psycopg.connect()` on every probe.
   - `get_current_user()` did two separate pool checkouts per authenticated request (session lookup + DPoP proof claim).
   - `claim_dpop_proof()` ran periodic batch deletion in a second pool checkout before claiming the proof.
   - `CadenceRepository.status()` fetched `_session` twice and executed 8 separate queries per poll.
   - `CadenceRepository.observe()` locked `browser_profiles` with `FOR UPDATE`, unnecessarily serializing concurrent sessions belonging to the same user.
   - Missing composite/partial indexes for replay sketch lookups and account-wide activity history pagination.
4. **Middleware & body-size protections**:
   - `RequestIdMiddleware` used Starlette's `BaseHTTPMiddleware` (extra task/stream wrapper per request).
   - `BoundedBody` did not reject oversized `Content-Length` upfront and did not cover `/api/v1/auth/` POST endpoints.
5. **Lifecycle & observability gaps**:
   - Lazy model loading shifted cold-start import/kernel warmup onto the first live request.
   - No bounded operational metrics for request/window/inference latencies, queue depth, cache hit rate, auth/DPoP failures, restriction events, or DB pool health.
6. **Deployment config**:
   - `backend/Dockerfile` ran a single default uvicorn process without BLAS/OpenMP single-thread pinning, concurrency caps, keep-alive, or graceful shutdown timeouts.
   - `proxy/nginx.conf` had no upstream keepalive pool, proxy timeouts, or `client_max_body_size`.

---

## 3. Implemented Improvements

| Area | Files changed | Summary of fix |
|---|---|---|
| Liveness & replay anti-spoofing | `ml/cadence/liveness.py` | Replaced dense `(P, H)` broadcasting with batched `argsort` + `searchsorted` sparse range matching (exact float64 re-check & exact NaN handling), single-key `int64` sort in `_runs_sparse`, modulo-free wrapped turn angle checks, `cumsum` + Jensen lower-bound filter in `matches_keyboard_sequence`, and `parse_sketch` / `prepare_parsed_history` to avoid re-parsing cached sketches. Reuses computed timing series across `scripted_flags`, `sketch`, and `assess`. |
| PyTorch inference | `ml/cadence/encoder.py`, `ml/cadence/model.py`, `ml/cadence/scoring.py` | Added unpadded `batch_size == 1` fast path in `TemporalEncoder.forward` and `embed()` (eliminating `pack_padded_sequence`/`pad_sequence` overhead); reused centroid/anchor tensors via `torch.as_tensor`. |
| Sketch decryption cache | `backend/app/routes/cadence.py` | Added bounded, lock-safe LRU `_SketchCache` scoped by `(user.id, key_fingerprint, sha256(ciphertext))` caching pre-parsed compact NumPy arrays (`parse_sketch`). Invalidated automatically on key rotation and explicitly evicted on `POST /profile/delete`. Reuses the single `sketch(recording)` between `assess()` and `seal_sketch()`. |
| Bounded inference queue & warmup | `backend/app/services/scoring.py`, `backend/app/main.py` | Replaced instant-fail semaphore with bounded admission queue (`inference_slots` + `inference_queue_size`), returning `503 scoring_busy` / `503 scoring_timeout` with `Retry-After: 1` when saturated or timed out (never auto-approves). Added startup `warmup()` (sets `torch.set_num_threads(1)` and `set_num_interop_threads(1)` safely, runs dummy forward pass). |
| Configuration & lifecycle | `backend/app/config.py`, `backend/app/main.py`, `backend/app/routes/auth.py`, `backend/app/routes/cadence.py` | Added validated settings for DB pools, inference queue/slots, eager model loading, sketch cache size, and opt-in metrics. Rejected `debug=True` in production. Added `user_repository.close()` on shutdown. Added short bounded wait (`1.5s`) + `Retry-After: 1` on `password_slots`. Added upfront `Content-Length` check and `/api/v1/auth` 16 KB body cap in `BoundedBody`. |
| Database pooling & queries | `backend/app/repositories/postgres_user_repository.py`, `backend/app/repositories/cadence.py`, `backend/app/auth/dependencies.py`, `db/migrations/012_replay_sketches_index.sql` | Configurable pools with `statement_timeout=3000`, `lock_timeout=2000`, and `idle_in_transaction_session_timeout=5000`. Combined active-session check + DPoP proof claim into one checkout (`get_session_user_and_claim_dpop`). Moved periodic DPoP purge after claim on the same connection. Added pool-reusing `ping()` and `pool_stats()`. Consolidated `status()` queries (eliminated duplicate `_session` read). Changed `observe()` profile lock from `FOR UPDATE` to `FOR SHARE` so concurrent sessions of the same user do not serialize. Added partial/composite indexes for replay sketches and activity history. |
| Observability & pure ASGI middleware | `backend/app/observability.py`, `backend/app/routes/health.py` | Converted `RequestIdMiddleware` to pure ASGI. Added bounded-memory, zero-PII `MetricsRegistry` (ring buffers of 1,024 samples; aggregate counts only). Exposed opt-in `GET /health/metrics` (404 unless `BBA_METRICS_ENABLED=true`, not proxied publicly). Reused DB pool for `GET /health/ready`. |
| Deployment configuration | `backend/Dockerfile`, `proxy/nginx.conf`, `compose.yaml`, `.env.example` | Pinned `OMP_NUM_THREADS=1`, `OPENBLAS_NUM_THREADS=1`, `MKL_NUM_THREADS=1`. Configured uvicorn `--workers ${UVICORN_WORKERS:-2}`, `--timeout-keep-alive 30`, `--timeout-graceful-shutdown 15`, `--limit-concurrency 200`, `--backlog 256`, `--no-access-log`. Added nginx `keepalive 32` upstream, explicit proxy timeouts, and `client_max_body_size 2m`. |
| Existing local edits preserved | `backend/app/repositories/cadence.py`, `backend/app/routes/cadence.py` | Preserved the existing uncommitted fixes (`purpose.startswith("webauthn:") and purpose != "webauthn:session"` restriction guard and `model_ready: cadence.scoring.loaded`). |

---

## 4. Security and Privacy Guarantees Preserved

- **No authentication weakening**: JWT HS256 validation, `cnf.jkt` binding, stateless HMAC `DPoP-Nonce`, ES256 proof verification, atomic PostgreSQL replay prevention, and logout revocation remain enforced on every protected route.
- **No behavioral or anti-spoofing weakening**: trained weights (`models/browser-human-kmt`), personal threshold formulas, 5-window enrollment rule, risk policy (`suspicious_below`, `genuine_at`, `low_votes`, `history_size`, `horizon_seconds`), idle restriction, liveness replay/scripted checks, and passkey-gated adaptation/recovery are unchanged.
- **Fail-closed on overload/failure**: `scoring_busy`, `scoring_timeout`, and `database_unavailable` all return HTTP `503` with `Retry-After: 1` and never silently drop or auto-approve behavioral windows.
- **Zero-PII observability**: `MetricsRegistry` and structured JSON access logs contain no user IDs, session IDs, JWTs, private keys, raw timings, or typed content.
- **Cache isolation**: `_SketchCache` keys every entry by `(user.id, key_fingerprint, sha256(ciphertext))`, so cross-user reuse and post-rotation stale hits are impossible; `delete_profiles()` explicitly evicts user entries.
- **Rate limits preserved**: per-session `capture-ticket` (`20/60s`) and all other rate limits remain unchanged.

---

## 5. Verification Summary

- **Pre-edit baseline**:
  - Unit tests (no DB): `347 passed, 69 skipped`
  - PostgreSQL integration tests: `80 passed`
- **Equivalence verification** (against `git HEAD`):
  - `TemporalEncoder` fast path vs packed path: `max_abs_diff = 0.00e+00` (keyboard and pointer)
  - `liveness.assess()` (raw, prepared, and dense 132-history): bit-for-bit identical across all 11 attack/genuine scenarios and dense history cases
- **Post-edit full regression suite** (before Iteration 3 cache refactor):
  - Backend + PostgreSQL + ML + security/hardening tests: `431 passed` (after fixing `SimpleNamespace` stub compatibility for `.warmup()` in `backend/app/main.py`)
  - Frontend unit tests: `41 passed`
- **Final regression tests after Iteration 3 cache refactor**:
  - `test_anti_spoof_api.py`, `test_cadence_api.py`, `test_dpop_postgres.py`, `test_production_hardening.py`, `test_liveness.py`, `test_cadence_scoring.py`, `test_cadence_policy.py`: **`104 passed`** in `166.26s`
  - Startup/shutdown lifecycle smoke verified directly via real uvicorn process runs (`/health`, `/health/ready` with `model: "loaded"` and `database: "ok"`, `/health/metrics`, clean termination) and `test_lifespan_closes_user_repository`.

See `CADENCE_LOAD_TEST_REPORT.md` for full before-and-after benchmark tables, sustained soak results, remaining limitations, production-readiness classification, and interview-ready answers.
