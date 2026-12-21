# Cadence Load Test & Scalability Report

## 1. Test Environment & Methodology

- **Host hardware**: 11th Gen Intel Core i5-1135G7 @ 2.40 GHz (4 cores / 8 logical), 15.79 GB RAM, Windows.
- **Runtime**: Python 3.12.6, PyTorch `2.6.0+cpu` (`threads=1`), FastAPI `0.141.1`, psycopg `3.3.6`, PostgreSQL 18.4 (isolated disposable cluster on `127.0.0.1:55455`).
- **Server process**: single `uvicorn backend.app.main:app --no-access-log` worker with `OMP_NUM_THREADS=1`, `OPENBLAS_NUM_THREADS=1`, `MKL_NUM_THREADS=1`.
- **Load generator**: `scripts/load_test.py` (localhost-only safety guard enabled).
- **Real production code path**: every simulated session uses an independent synthetic account (Argon2id password), independent HS256 JWT bound to a fresh ECDSA P-256 DPoP key pair, real HMAC `DPoP-Nonce` challenge/retry, atomic PostgreSQL `dpop_proof_jtis` replay check, real software ECDSA P-256 WebAuthn registration/assertion, Fernet-encrypted profile & replay sketches, frozen CNN-BiGRU inference, and full anti-spoofing checks.
- **Workload per session**: `GET /cadence/status`, `POST /cadence/window/options` → wait → `POST /cadence/window` (unique synthetic keyboard+pointer timing window), periodic `GET /cadence/activity`. Each concurrency tier also runs a barrier-synchronized simultaneous `/window` burst and security checks (6-way concurrent DPoP replay, scripted-timing suspicious restriction, real WebAuthn passkey recovery, unauthorized note write block).

> **Cadence equivalence note**: Production browser monitoring submits windows every `15s`. Our load tiers used `2.2s`–`3.3s` intervals (`4.5×`–`6.8×` more aggressive per session than `15s` production cadence). The `20`-session sustained soak at `3.3s` interval produces roughly the same window rate as **`~91` concurrent real-world sessions** at `15s` cadence; `40` sessions at `2.2s` ≈ **`~270`** real-world sessions.

---

## 2. Before-and-After Comparison (Single Uvicorn Worker)

### A. Fresh-session & mature-history concurrency ramp (`duration=20s`, `interval=2.2s`, plus barrier burst)

| Scenario | Metric | Original baseline | Improved implementation | Change |
|---|---|---:|---:|---:|
| **1 session** | RPS | `1.47` | `1.47` | `0%` |
| | Sustained `/window` p95 | `100.64 ms` | `90.26 ms` | `-10.3%` |
| | Error rate | `0.0%` | `0.0%` | — |
| **5 sessions** | RPS | `7.04` | `7.16` | `+1.7%` |
| | Sustained `/window` p95 | `122.38 ms` | `105.04 ms` | `-14.2%` |
| | Burst `/window` p95 | `207.32 ms` | `173.13 ms` | `-16.5%` |
| | Error rate | `1.935%` (`3` burst 503s) | **`0.0%`** | Eliminated |
| | CPU avg (1 core eq.) | `19.3%` | `15.2%` | `-21.2%` |
| **10 sessions** | RPS | `12.75` | `13.81` | `+8.3%` |
| | Sustained `/window` p95 | `281.97 ms` | **`92.85 ms`** | **`3.0×` faster** |
| | Burst `/window` p95 | `439.36 ms` | `369.76 ms` | `-15.8%` |
| | Error rate | `7.509%` (`14` + `8` burst 503s) | **`0.0%`** | Eliminated |
| | CPU avg (1 core eq.) | `36.6%` | `26.4%` | `-27.9%` |
| **20 sessions** | RPS | `25.20` | **`26.65`** | `+5.8%` |
| | Sustained `/window` p95 | `248.28 ms` | **`55.06 ms`** | **`4.5×` faster** |
| | Burst `/window` p95 | `453.42 ms` | `583.53 ms` | Queued (0% fail vs 90% fail) |
| | Error rate | `3.436%` (`2` + `18` burst 503s) | **`0.0%`** | Eliminated |
| | CPU avg (1 core eq.) | `78.0%` | **`39.9%`** | `-48.8%` |
| | Memory (RSS end) | `190.77 MB` | `235.07 MB` | Bounded |
| **20 sessions × 120 sketches (mature)** | RPS | `16.67` | **`24.09`** | **`+44.5%`** |
| | Sustained `/window` avg | `779.12 ms` | **`121.20 ms`** | **`6.4×` faster** |
| | Sustained `/window` p95 | `1,844.84 ms` | **`355.22 ms`** | **`5.2×` faster** |
| | Sustained `/window` p99 | `2,362.25 ms` | **`521.49 ms`** | **`4.5×` faster** |
| | Burst `/window` p95 | `1,822.75 ms` | `1,827.58 ms` | Cold 20-way burst, 0% fail vs 90% fail |
| | `GET /status` p95 | `844.95 ms` | **`33.85 ms`** | **`25.0×` faster** |
| | `GET /activity` p95 | `541.20 ms` | **`26.59 ms`** | **`20.4×` faster** |
| | `POST /window/options` p95 | `865.36 ms` | **`110.91 ms`** | **`7.8×` faster** |
| | Error rate | **`22.986%` (`97` 503s)** | **`0.0%` (`0` failures)** | Eliminated |
| | CPU avg (1 core eq.) | `69.8%` | **`58.6%`** | `-16.0%` |
| | Memory (RSS end) | `215.48 MB` | `296.06 MB` | Bounded (`_prepared` later removed) |
| | Server `inference` avg / p95 | not instrumented | `60.54 ms` / `256.07 ms` | 0 busy / 0 timeout |
| **Sustained test duration** | 3-minute soak (see §4) | not run | **`180s` (`0.0%` error)** | Validated |

> Note on baseline burst p95: in baseline 20-session runs, 18 of 20 burst requests failed immediately with `503 scoring_busy` without running inference, so only 2 requests actually executed. In the improved run, all 20 executed and succeeded (`0.0%` error rate).

### B. Higher Concurrency Tiers (Improved, single worker, `interval=2.2s`)

| Tier | RPS | Total reqs | Error rate | Sustained `/window` p95 | Burst `/window` p95 | RSS end | CPU avg (1 core eq.) | Unexpected restrictions | Security checks |
|---|---:|---:|---:|---:|---:|---:|---:|---:|---|
| **40 sessions** | `52.23` | `1,501` | **`0.0%`** | **`167.28 ms`** | **`1,108.51 ms`** | `259.53 MB` | `83.1%` | `0` | All passed |
| **60 sessions** | `36.64` | `1,010` | `0.792%` (`7` timeout, `1` busy) | `2,532.38 ms` | `3,216.41 ms` | `266.06 MB` | `137.3%` | `0` | All passed |

At 60 aggressive sessions (`2.2s` interval) on a single uvicorn worker on this 4-core laptop, p95 crossed the `1,500 ms` target while error rate remained under `1%` (`0.792%`), demonstrating graceful bounded-queue backpressure rather than crashes or unbounded growth.

---

## 3. Component Micro-Benchmark (Cold Cache, Dense Window, 132 Sketches)

| Component | Baseline avg | Improved (cold) avg | Peak alloc (baseline → improved) |
|---|---:|---:|---:|
| `extract(probe)` | `0.92 ms` | `0.71 ms` | — |
| `score(model, profile, probe)` | `24.53 ms` | `29.11 ms` | `0.04 MB` → `0.04 MB` |
| `embed keyboard` (batch=1 / batch=16) | `10.23 ms` / `13.64 ms` | `9.06 ms` / `14.14 ms` | — |
| `embed pointer` (batch=1 / batch=16) | `10.99 ms` / `20.15 ms` | `11.34 ms` / `17.21 ms` | — |
| `liveness.replay_coverage(132 hist)` | `273.00 ms` | `232.64 ms` | `21.34 MB` → **`4.19 MB`** (`5.1×` lower) |
| `liveness.matches_keyboard_seq(132)` | `157.72 ms` | **`47.35 ms`** | `0.07 MB` → `0.18 MB` (`3.3×` faster) |
| `liveness.assess(probe, 132 hist)` | `549.40 ms` | **`257.62 ms`** | `21.40 MB` → **`4.22 MB`** (`2.1×` faster, `5.1×` less RAM) |
| `vault.open(132 sketches)` | `219.51 ms` | `220.17 ms` (cold); `97.4%` hit rate warm | `3.09 MB` |
| `FULL /window CPU (132 sketches, cold)` | `824.22 ms` | **`526.81 ms`** | `24.52 MB` → **`7.38 MB`** (`3.3×` less RAM) |
| `prepare_history(100)` (pre-Iteration 3 → parsed array cache) | `103.52 ms` | **`8.71 ms`** stack+sort | Eliminated `59.99 ms` repeated JSON→NumPy parse |

---

## 4. Sustained Soak Test (180 seconds, `20 sessions × 60 mature sketches`, `3.3s` interval)

The `3.3s` interval stays just below the unmodified `20/60s` per-session `capture-ticket` rate limit (`~18.2` tickets/min/session).

| Metric | Iteration 2 (cached raw dicts + `_prepared`) | Iteration 3 (cached parsed NumPy arrays) | Change |
|---|---:|---:|---:|
| Total client requests | `2,880` | **`3,291`** | `+14.3%` |
| Throughput (RPS) | `15.95` | **`18.23`** | `+14.3%` |
| Error rate | `0.139%` (`4` timeouts) | **`0.0%` (`0` failures)** | Eliminated |
| Client `/window` p50 | `408.43 ms` | **`100.24 ms`** | **`4.1×` faster** |
| Client `/window` p95 | `2,605.68 ms` | **`798.30 ms`** | **`3.3×` faster** |
| Client `/window` p99 | `3,320.63 ms` | **`1,309.65 ms`** | **`2.5×` faster** |
| Client `/status` p95 | `145.54 ms` | `166.11 ms` | Stable |
| Server `window` avg / p95 / p99 | `676.65` / `2,453.71` / `3,137.02 ms` | **`163.60` / `527.76` / `971.24 ms`** | **`4.6×` faster p95** |
| Server `inference` avg / p95 / p99 | `373.21` / `1,429.12` / `1,899.07 ms` | **`74.44` / `242.22` / `355.09 ms`** | **`5.9×` faster p95** |
| Sketch cache hits / misses (hit rate) | `72,621` / `2,156` (`97.1%`) | `86,490` / `2,285` (`97.4%`) | High reuse |
| Peak RSS | `290.10 MB` | **`237.62 MB`** | `-52.5 MB` |
| Start → end RSS | `242.18` → `234.29 MB` | `237.62` → `168.54 MB` | **Flat / no leak** |
| CPU avg (1 core eq.) | `74.2%` | **`47.9%`** | `-35.4%` |
| DB pool waiters (`cadence` / `users`) | `0` / `0` (used `9/12`, `5/8`) | `0` / `0` (used `11/12`, `8/8`) | Healthy |
| Unexpected restrictions | `0` (`856/856` `genuine_like`) | **`0` (`984` `genuine_like`, `1` `uncertain`)** | Target met |

---

## 5. Acceptance Target Evaluation

| Target | Result | Status |
|---|---|---|
| Support at least 20 concurrent monitored sessions | `20` (fresh & mature `120` sketches) and `40` sessions passed with `0.0%` errors | **Met** |
| `p95` behavioral verification latency `< 1.5s` | Mature `20×120`: `355.22 ms`; `40` sessions: `167.28 ms`; 180s soak: `798.30 ms` client / `527.76 ms` server | **Met** |
| Request failures `< 1%` during healthy sustained load | `0.0%` on 1, 5, 10, 20, mature `20×120`, 40 sessions, and 180s soak (`0.792%` at 60 sessions) | **Met** |
| Prevent unbounded memory or queue growth | RSS flat/declining across 180s soak (`237.6` → `168.5 MB`); bounded queue (`slots + 32`), bounded LRU cache, bounded metric ring buffers | **Met** |
| Avoid event-loop starvation | `/status` p95 `33.85 ms`, `/activity` p95 `26.59 ms` under mature `20×120` load | **Met** |
| No auth/DPoP/liveness regressions | 6-way concurrent DPoP replay blocked (`[200, 401×5]`), scripted sessions restricted, real WebAuthn recovery succeeded, unauthorized note save blocked | **Met** |
| No unexpected restrictions on genuine sessions | `0` across all tiers and soak | **Met** |

---

## 6. Production-Readiness Assessment & Remaining Issues

| Dimension | Assessment |
|---|---|
| **Performance** | Meets all single-node targets up to 40 aggressive sessions (`2.2s` interval) on a 4-core laptop; multi-worker deployment is supported cleanly because session/DPoP/replay state lives in PostgreSQL. |
| **Reliability** | Graceful backpressure (`503` + `Retry-After: 1`), eager model warmup, DB statement/lock/idle-in-tx timeouts, clean pool shutdown, pool-reusing readiness probes. |
| **Security & Privacy** | Preserved DPoP ES256 + `cnf.jkt` + server nonces + atomic replay protection, WebAuthn UV + operation-bound grants, fail-closed `503`s, zero-PII metrics/logs, and scoped sketch cache. |
| **Database Consistency** | Advisory xact locks, `FOR SHARE` on `observe()`, single-checkout auth+DPoP claim, idempotent migration `012_replay_sketches_index.sql`. |
| **ML Correctness** | Unchanged weights/thresholds; `0.00e+00` encoder diff; bit-for-bit identical liveness verdicts. |
| **Deployment & Observability** | Hardened Dockerfile, nginx keepalive/timeouts/body cap, structured JSON logging, opt-in zero-PII `/health/metrics`. |

### Remaining Limitations by Severity

- **Critical**: None identified in the scoped local codebase audit (real production TLS/secrets/external pen-test must still be verified before internet exposure).
- **High**:
  - **No automated background retention scheduler**: expired rows (`dpop_proof_jtis`, `browser_risk_windows`, `browser_replay_sketches`, `browser_tokens`) rely on inline DPoP batch purges and manual/cron invocation of `scripts/prune_expired.py`. Schedule a periodic job in production.
  - **In-process sketch cache & metrics are per-worker**: safe across workers (immutable ciphertext keys, zero cross-worker correctness dependency), but each worker warms its own cache and exposes its own `/health/metrics` snapshot.
  - **No external distributed rate limiter / WAF**: auth/login throttling is DB-backed per username, and API rate limits are DB-backed per user/session, but unauthenticated edge DDoS/IP rate limiting must be configured at nginx/CDN/ingress.
- **Medium**:
  - **30-minute soak test not run**: sustained soak validated for `180s` due to local environment constraints; longer multi-hour endurance testing should be executed in staging prior to broad rollout.
  - **Cold 20-way simultaneous mature burst** (`1,827.58 ms` p95) exceeds `1.5s` when all 20 users cold-miss the cache at the exact same millisecond (sustained p95 was `355.22 ms`). Multi-worker (`UVICORN_WORKERS=2..4`) or modest horizontal scaling addresses this directly.
  - **Python/PyTorch GIL per worker**: single worker saturates between 40–60 aggressive sessions (`2.2s` interval) on a 4-core CPU; scale horizontally with multiple workers/replicas (stateless app design).
- **Low**:
  - **Dynamic micro-batching not added**: PyTorch `score()` is only ~`29 ms` (~`3%` cold); batch=16 gave ~`10×` per-sample encoder speedup (`0.9 ms` keyboard / `1.1 ms` pointer) and remains an option if future multi-modal models grow heavier.
  - **Per-user `PreparedHistory` incremental updates**: stacking + sorting 100 cached parsed sketches costs `~8.7 ms` per window and is already well within budget.

---

## 7. Interview-Ready Summary

1. **How did you optimize Cadence for concurrent users?**
   I profiled first instead of guessing. PyTorch inference was only 3% (`24.5 ms`) of a mature `/window` request—anti-spoofing replay history (`549 ms`, `21.4 MB`) and decrypting 132 Fernet sketches (`220 ms`) were 93%. I replaced dense replay broadcasting with batched `argsort`/`searchsorted` sparse matching, added a bounded key-scoped LRU cache of pre-parsed compact NumPy sketch arrays (`97.4%` hit rate), replaced the instant-fail semaphore with a bounded inference queue + deadline, halved DB auth checkouts, changed `observe()` from `FOR UPDATE` to `FOR SHARE`, and switched `RequestIdMiddleware` to pure ASGI.
2. **How did you make PyTorch inference efficient?**
   Eager startup loading + dummy warmup, `torch.set_num_threads(1)` and `set_num_interop_threads(1)`, `OMP_NUM_THREADS=1` / `OPENBLAS_NUM_THREADS=1` / `MKL_NUM_THREADS=1`, `torch.inference_mode()`, unpadded `batch_size==1` fast path in `TemporalEncoder.forward` and `embed()`, and tensor reuse (`torch.as_tensor`). Verified `0.00e+00` max absolute diff vs the original encoder.
3. **How do you prevent backend blocking?**
   CPU-heavy scoring/liveness runs off the event loop inside a bounded `ThreadPoolExecutor` with admission control (`inference_slots + inference_queue_size`), pure ASGI middleware avoids `BaseHTTPMiddleware` task/stream overhead, DB pools enforce `statement_timeout`, `lock_timeout`, and `idle_in_transaction_session_timeout`, and overload fails closed with `503` + `Retry-After: 1`. Under mature `20×120` load, `/status` p95 dropped from `845 ms` to `34 ms`.
4. **How does the system handle multiple authenticated sessions?**
   All authoritative state—revoked sessions, DPoP `jti` replay table, per-session risk history, restrictions, WebAuthn grants, and rate limits—lives in PostgreSQL with per-login advisory locks. Switching `observe()` from `FOR UPDATE` to `FOR SHARE` lets multiple sessions of the same user score concurrently without blocking each other while still preventing profile-revision races. Stateless HMAC DPoP nonces allow horizontal scaling across workers.
5. **How did you test scalability?**
   Built `scripts/load_test.py` exercising the real HTTP stack with separate synthetic accounts, HS256 JWTs, ECDSA P-256 DPoP key pairs, real software WebAuthn passkeys, PostgreSQL 18, and real PyTorch/liveness scoring—including barrier-synchronized bursts, a 180s sustained soak with RSS sampling, concurrent DPoP replay attacks, scripted-timing restriction, and passkey recovery.
6. **What concurrency did you successfully validate?**
   On a single uvicorn worker on a 4-core i5 laptop: `20` mature sessions (`120` sketches) at `0.0%` errors and `355 ms` sustained p95 (down from `22.99%` errors and `1,845 ms` p95); `40` aggressive sessions (`2.2s` interval ≈ ~`270` users at `15s` cadence) at `52.23 RPS`, `0.0%` errors, `167 ms` sustained p95; `60` aggressive sessions degraded gracefully at `0.79%` errors (`2.53s` p95); and a `180s` soak (`20×60` sketches) ran `3,291` requests at `0.0%` errors, `798 ms` client p95 (`242 ms` server inference p95), and flat/declining RSS (`238` → `169 MB`).
7. **What makes the implementation production-oriented?**
   Measured bottlenecks fixed without weakening security or ML fidelity, fail-closed backpressure, bounded queues/caches/metrics, zero-PII observability, pool-reusing readiness probes, graceful startup/shutdown, hardened Dockerfile & nginx config, and reproducible automated tests (`431+` backend/PG/ML + `41` frontend tests).

---

## 8. Reproducible Commands

```powershell
# Run full backend + PostgreSQL + ML regression suite
$env:TEST_DATABASE_URL = "postgresql://postgres:<TEMP_PW>@127.0.0.1:55455/cadence_test"
python -m pytest -q

# Run frontend unit tests
npm.cmd --prefix frontend test

# Run localhost HTTP load test against an isolated local server + disposable DB
python scripts/load_test.py `
  --base-url http://127.0.0.1:8020 `
  --origin http://localhost:5193 `
  --sessions 20 `
  --duration 180 `
  --window-interval 3.3 `
  --burst `
  --output load_test_result.json
```

All benchmark secrets and the disposable PostgreSQL 18 cluster used during testing were created outside the repository and are never committed.
