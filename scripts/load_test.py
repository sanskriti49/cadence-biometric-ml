"""End-to-end concurrency and sustained load test for Cadence.

Exercises the real FastAPI + PostgreSQL + PyTorch + DPoP + WebAuthn pipeline
with synthetic identities only. Refuses non-localhost targets unless
``--allow-remote`` is explicitly passed.

Example (against a disposable local server started with a test DB):
    python scripts/load_test.py --base-url http://127.0.0.1:8020 --origin http://localhost:5193 --sessions 20 --duration 30
"""
from __future__ import annotations

import argparse
import base64
from collections import Counter
from concurrent.futures import ThreadPoolExecutor, as_completed
from hashlib import sha256
import json
import math
import os
from pathlib import Path
import random
import secrets
import statistics
import subprocess
import sys
import threading
import time
from typing import Any
from urllib.parse import urlsplit

import cbor2
from cryptography.hazmat.primitives import hashes
from cryptography.hazmat.primitives.asymmetric import ec
import httpx

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from ml.cadence.events import Recording  # noqa: E402
from tests.dpop_testing import DPoPKey  # noqa: E402


def _b64(data: bytes) -> str:
    return base64.urlsafe_b64encode(data).rstrip(b"=").decode("ascii")


class SoftwareAuthenticator:
    """Minimal software ECDSA P-256 WebAuthn authenticator for synthetic test accounts."""

    def __init__(self, origin: str) -> None:
        self.origin = origin
        self.rp_id = urlsplit(origin).hostname or "localhost"
        self.rp_hash = sha256(self.rp_id.encode("utf-8")).digest()
        self.private_key = ec.generate_private_key(ec.SECP256R1())
        pub = self.private_key.public_key().public_numbers()
        self.cose = cbor2.dumps({
            1: 2, 3: -7, -1: 1,
            -2: pub.x.to_bytes(32, "big"),
            -3: pub.y.to_bytes(32, "big"),
        })
        self.credential_id = secrets.token_bytes(32)
        self.credential_id_b64 = _b64(self.credential_id)
        self.sign_count = 0

    def _client_data(self, kind: str, challenge: str) -> bytes:
        return json.dumps({"type": kind, "challenge": challenge, "origin": self.origin}).encode("utf-8")

    def register(self, challenge: str) -> dict[str, Any]:
        cdj = self._client_data("webauthn.create", challenge)
        auth_data = (
            self.rp_hash
            + bytes([0x45])  # UP | UV | AT
            + self.sign_count.to_bytes(4, "big")
            + bytes(16)
            + len(self.credential_id).to_bytes(2, "big")
            + self.credential_id
            + self.cose
        )
        att = cbor2.dumps({"fmt": "none", "authData": auth_data, "attStmt": {}})
        return {
            "id": self.credential_id_b64,
            "rawId": self.credential_id_b64,
            "type": "public-key",
            "response": {
                "clientDataJSON": _b64(cdj),
                "attestationObject": _b64(att),
            },
        }

    def assert_challenge(self, challenge: str) -> dict[str, Any]:
        self.sign_count += 1
        cdj = self._client_data("webauthn.get", challenge)
        auth_data = self.rp_hash + bytes([0x05]) + self.sign_count.to_bytes(4, "big")
        sig = self.private_key.sign(auth_data + sha256(cdj).digest(), ec.ECDSA(hashes.SHA256()))
        return {
            "id": self.credential_id_b64,
            "rawId": self.credential_id_b64,
            "type": "public-key",
            "response": {
                "clientDataJSON": _b64(cdj),
                "authenticatorData": _b64(auth_data),
                "signature": _b64(sig),
            },
        }


def synthetic_window(user_idx: int, seed: int, *, style: str = "owner", seconds: float = 2.0,
                     keys: int = 24, moves: int = 60) -> dict[str, Any]:
    """Generate a unique synthetic behavioral window with human-like timing variance."""
    rng = random.Random(f"load:{user_idx}:{style}:{seed}")
    if style == "owner":
        # Stable per-user timing distribution with natural variance
        base_dwell = 82.0 + (user_idx % 7) * 5.0
        base_gap = 78.0 + (user_idx % 5) * 6.0
        dwell_sd, gap_sd = 15.0, 16.0
        turn_sd, base_step = 0.32, 0.0045
    else:
        # Distinct mismatched timing pattern (high variance & different speed/rhythm)
        base_dwell, dwell_sd = 38.0, 14.0
        base_gap, gap_sd = 195.0, 55.0
        turn_sd, base_step = 1.45, 0.022

    keyboard, at = [], rng.uniform(15.0, 45.0)
    limit_ms = seconds * 1000.0
    for _ in range(keys):
        hold = max(22.0, min(420.0, rng.gauss(base_dwell, dwell_sd)))
        if at + hold > limit_ms - 5:
            break
        keyboard.append({"start_ms": round(at, 3), "end_ms": round(at + hold, 3)})
        at += max(38.0, rng.gauss(base_gap, gap_sd))

    pointer, t, x, y, heading = [], rng.uniform(10.0, 30.0), 0.3, 0.4, rng.uniform(-math.pi, math.pi)
    for _ in range(moves):
        t += rng.uniform(26.0, 38.0)
        if t > limit_ms - 5:
            break
        heading += rng.gauss(0.0, turn_sd)
        step = base_step * rng.uniform(0.45, 1.55)
        x = min(0.98, max(0.02, x + step * math.cos(heading)))
        y = min(0.98, max(0.02, y + step * math.sin(heading)))
        pointer.append({"at_ms": round(t, 3), "x": round(x, 6), "y": round(y, 6), "kind": "move"})

    return Recording.model_validate({
        "schema_version": "browser-timing-v1",
        "keyboard": keyboard,
        "pointer": pointer,
    }).model_dump()


class MetricsCollector:
    def __init__(self) -> None:
        self._lock = threading.Lock()
        self.latencies: dict[str, list[float]] = {}
        self.statuses: Counter[str] = Counter()
        self.errors: Counter[str] = Counter()
        self.total_requests = 0
        self.total_failures = 0
        self.unexpected_restrictions = 0
        self.window_outcomes: Counter[str] = Counter()

    def record(self, label: str, latency_ms: float, status: int, error_code: str | None = None,
               failed: bool = False) -> None:
        with self._lock:
            self.latencies.setdefault(label, []).append(latency_ms)
            self.statuses[f"{label}:{status}"] += 1
            self.total_requests += 1
            if failed:
                self.total_failures += 1
                self.errors[f"{label}:{status}:{error_code or 'unknown'}"] += 1

    def record_window_outcome(self, observation: str, restricted: bool, expected_suspicious: bool = False) -> None:
        with self._lock:
            self.window_outcomes[observation] += 1
            if restricted and not expected_suspicious:
                self.unexpected_restrictions += 1

    def summarize(self, elapsed_s: float) -> dict[str, Any]:
        with self._lock:
            all_lat = [v for vals in self.latencies.values() for v in vals]
            endpoints = {k: _pct_summary(v) for k, v in sorted(self.latencies.items())}
            return {
                "elapsed_seconds": round(elapsed_s, 3),
                "total_requests": self.total_requests,
                "rps": round(self.total_requests / elapsed_s, 2) if elapsed_s > 0 else 0.0,
                "total_failures": self.total_failures,
                "error_rate_pct": round(100.0 * self.total_failures / self.total_requests, 3)
                if self.total_requests else 0.0,
                "unexpected_restrictions": self.unexpected_restrictions,
                "window_outcomes": dict(self.window_outcomes),
                "overall_latency_ms": _pct_summary(all_lat),
                "endpoints": endpoints,
                "status_counts": dict(sorted(self.statuses.items())),
                "error_counts": dict(sorted(self.errors.items())),
            }


def _pct_summary(values: list[float]) -> dict[str, float]:
    if not values:
        return {"count": 0, "avg": 0.0, "p50": 0.0, "p95": 0.0, "p99": 0.0, "max": 0.0}
    ordered = sorted(values)
    n = len(ordered)

    def pct(p: float) -> float:
        idx = min(n - 1, max(0, math.ceil(p * n) - 1))
        return round(ordered[idx], 2)

    return {
        "count": n,
        "avg": round(statistics.mean(ordered), 2),
        "p50": pct(0.50),
        "p95": pct(0.95),
        "p99": pct(0.99),
        "max": round(ordered[-1], 2),
    }


class UserSession:
    def __init__(self, idx: int, base_url: str, dpop_origin: str, auth_origin: str, password: str,
                 timeout: float = 15.0) -> None:
        self.idx = idx
        self.username = f"loadtest_{secrets.token_hex(4)}_{idx}"
        self.password = password
        self.base_url = base_url.rstrip("/")
        self.dpop_origin = dpop_origin.rstrip("/")
        self.auth = SoftwareAuthenticator(auth_origin)
        self.dpop_key = DPoPKey()
        self.token: str | None = None
        self.seed = 100
        self.client = httpx.Client(timeout=timeout)

    def close(self) -> None:
        self.client.close()

    def _dpop_url(self, api_path: str) -> str:
        return f"{self.dpop_origin}/api/v1{api_path}"

    def call(self, method: str, api_path: str, *, json_body: Any = None, use_token: bool = True,
             use_dpop: bool = True, retry_nonce: bool = True) -> tuple[httpx.Response, float]:
        url = f"{self.base_url}/api/v1{api_path}"
        dpop_url = self._dpop_url(api_path)
        t0 = time.perf_counter()
        for attempt in range(2 if retry_nonce else 1):
            headers: dict[str, str] = {}
            if use_dpop:
                headers["DPoP"] = self.dpop_key.proof(method, dpop_url, self.token if use_token else None)
            if use_token and self.token:
                headers["Authorization"] = f"DPoP {self.token}"
            resp = self.client.request(method, url, headers=headers, json=json_body)
            nonce = resp.headers.get("dpop-nonce")
            if nonce:
                self.dpop_key.nonce = nonce
            if (
                retry_nonce
                and attempt == 0
                and resp.status_code in (400, 401)
                and _error_code(resp) == "use_dpop_nonce"
            ):
                continue
            return resp, (time.perf_counter() - t0) * 1000.0
        raise RuntimeError("unreachable")

    def setup(self) -> None:
        # 1. Register
        r, _ = self.call("POST", "/auth/register", json_body={"username": self.username, "password": self.password},
                         use_token=False, use_dpop=False)
        if r.status_code != 201:
            raise RuntimeError(f"register failed for {self.username}: {r.status_code} {r.text}")

        # 2. Fetch nonce via /health, then login with DPoP
        r, _ = self.call("POST", "/auth/login", json_body={"username": self.username, "password": self.password},
                         use_token=False, use_dpop=True)
        if r.status_code != 200:
            raise RuntimeError(f"login failed for {self.username}: {r.status_code} {r.text}")
        self.token = r.json()["access_token"]

        # 3. Register real ECDSA P-256 passkey (retry transient 503 auth_busy with backoff)
        for attempt in range(5):
            r, _ = self.call("POST", "/cadence/passkey/options", json_body={"password": self.password})
            if r.status_code == 503 and attempt < 4:
                time.sleep(0.3 * (attempt + 1))
                continue
            break
        r.raise_for_status()
        opts = r.json()
        cred = self.auth.register(opts["options"]["challenge"])
        r, _ = self.call("POST", "/cadence/passkey/verify", json_body={"ticket": opts["ticket"], "credential": cred})
        r.raise_for_status()

        # 4. Step-up grant & enroll profile (6 realistic windows)
        r, _ = self.call("POST", "/cadence/step-up/profile_write/options")
        r.raise_for_status()
        opts = r.json()
        assertion = self.auth.assert_challenge(opts["options"]["challenge"])
        r, _ = self.call("POST", "/cadence/step-up/profile_write/verify",
                         json_body={"ticket": opts["ticket"], "credential": assertion})
        r.raise_for_status()
        grant = r.json()["grant"]

        recordings = [synthetic_window(self.idx, s, style="owner") for s in range(6)]
        r, _ = self.call("POST", "/cadence/profile",
                         json_body={"grant": grant, "consent": True, "recordings": recordings})
        if r.status_code != 200:
            raise RuntimeError(f"enroll failed for {self.username}: {r.status_code} {r.text}")

    def next_window(self, style: str = "owner") -> dict[str, Any]:
        self.seed += 1
        return synthetic_window(self.idx, self.seed, style=style)

    def recover_with_passkey(self) -> tuple[bool, dict[str, Any]]:
        r, _ = self.call("POST", "/cadence/session-check/options")
        if r.status_code != 200:
            return False, {"stage": "options", "status": r.status_code, "body": r.text}
        opts = r.json()
        assertion = self.auth.assert_challenge(opts["options"]["challenge"])
        r, _ = self.call("POST", "/cadence/session-check/verify",
                         json_body={"ticket": opts["ticket"], "credential": assertion})
        if r.status_code != 200:
            return False, {"stage": "verify", "status": r.status_code, "body": r.text}
        return True, r.json()


def _error_code(resp: httpx.Response) -> str | None:
    try:
        data = resp.json()
        if isinstance(data, dict) and isinstance(data.get("error"), dict):
            return data["error"].get("code")
    except ValueError:
        pass
    return None


def sample_server_process(pid: int | None) -> dict[str, Any] | None:
    if not pid:
        return None
    if os.name == "nt":
        cmd = [
            "powershell", "-NoProfile", "-Command",
            f"$p = Get-Process -Id {pid} -ErrorAction SilentlyContinue; "
            "if ($p) { \"$($p.WorkingSet64),$($p.CPU)\" }",
        ]
        try:
            out = subprocess.check_output(cmd, text=True, timeout=5).strip()
            if out and "," in out:
                ws, cpu = out.split(",", 1)
                return {"rss_mb": round(int(ws) / (1024 * 1024), 2), "cpu_seconds": float(cpu or 0.0)}
        except (OSError, ValueError, subprocess.SubprocessError):
            return None
    return None


class ProcessMonitor:
    def __init__(self, pid: int | None, interval: float = 2.0) -> None:
        self.pid = pid
        self.interval = interval
        self.samples: list[dict[str, Any]] = []
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None

    def start(self) -> None:
        if not self.pid:
            return
        self._thread = threading.Thread(target=self._loop, daemon=True)
        self._thread.start()

    def _loop(self) -> None:
        while not self._stop.is_set():
            snap = sample_server_process(self.pid)
            if snap:
                snap["t"] = time.monotonic()
                self.samples.append(snap)
            self._stop.wait(self.interval)

    def stop(self) -> dict[str, Any]:
        self._stop.set()
        if self._thread:
            self._thread.join(timeout=6)
        if not self.samples:
            return {}
        rss = [s["rss_mb"] for s in self.samples]
        cpu_pcts = []
        for a, b in zip(self.samples, self.samples[1:]):
            dt = b["t"] - a["t"]
            if dt > 0:
                cpu_pcts.append(100.0 * max(0.0, b["cpu_seconds"] - a["cpu_seconds"]) / dt)
        return {
            "samples": len(self.samples),
            "rss_start_mb": rss[0],
            "rss_end_mb": rss[-1],
            "rss_peak_mb": max(rss),
            "rss_delta_mb": round(rss[-1] - rss[0], 2),
            "cpu_pct_avg_single_core": round(statistics.mean(cpu_pcts), 1) if cpu_pcts else 0.0,
            "cpu_pct_peak_single_core": round(max(cpu_pcts), 1) if cpu_pcts else 0.0,
        }


def run_burst_window_test(sessions: list[UserSession], wait_seconds: float, metrics: MetricsCollector) -> None:
    """Acquire tickets for all sessions, wait past MIN_WINDOW_SECONDS, then POST /window simultaneously."""
    tickets: dict[int, str] = {}
    with ThreadPoolExecutor(max_workers=max(1, len(sessions))) as pool:
        def get_ticket(s: UserSession):
            r, ms = s.call("POST", "/cadence/window/options")
            code = _error_code(r) if r.status_code != 200 else None
            metrics.record("window_options", ms, r.status_code, code, failed=r.status_code != 200)
            if r.status_code == 200:
                return s.idx, r.json()["ticket"]
            return s.idx, None

        for idx, ticket in pool.map(get_ticket, sessions):
            if ticket:
                tickets[idx] = ticket

    if wait_seconds > 0:
        time.sleep(wait_seconds)

    barrier = threading.Barrier(max(1, len(tickets)), timeout=15)

    def submit_one(s: UserSession):
        ticket = tickets.get(s.idx)
        if not ticket:
            return
        rec = s.next_window("owner")
        barrier.wait()
        r, ms = s.call("POST", "/cadence/window", json_body={"ticket": ticket, "consent": True, "recording": rec})
        code = _error_code(r) if r.status_code != 200 else None
        metrics.record("window_burst", ms, r.status_code, code, failed=r.status_code != 200)
        if r.status_code == 200:
            body = r.json()
            metrics.record_window_outcome(body.get("observation", "unknown"), bool(body.get("restricted")))

    with ThreadPoolExecutor(max_workers=max(1, len(tickets))) as pool:
        list(pool.map(submit_one, sessions))


def run_sustained_load(sessions: list[UserSession], duration_s: float, window_interval_s: float,
                       metrics: MetricsCollector) -> None:
    """Keep all sessions authenticated and submitting windows + status polls for ``duration_s``."""
    deadline = time.monotonic() + duration_s

    def worker(s: UserSession) -> None:
        # Stagger start slightly so real sessions aren't artificially locked to millisecond 0
        # (separate burst phase tests exact simultaneous spikes).
        stagger = (s.idx % max(1, len(sessions))) * min(0.15, window_interval_s / max(1, len(sessions)))
        time.sleep(stagger)
        while time.monotonic() < deadline:
            # Authenticated read
            r, ms = s.call("GET", "/cadence/status")
            code = _error_code(r) if r.status_code != 200 else None
            metrics.record("status", ms, r.status_code, code, failed=r.status_code != 200)

            # Behavioral window cycle: ticket -> wait -> submit
            r, ms = s.call("POST", "/cadence/window/options")
            code = _error_code(r) if r.status_code != 200 else None
            metrics.record("window_options", ms, r.status_code, code, failed=r.status_code != 200)
            if r.status_code == 200:
                ticket = r.json()["ticket"]
                wait_for = min(max(2.1, window_interval_s), max(0.0, deadline - time.monotonic()))
                if wait_for < 2.05:
                    break
                time.sleep(wait_for)
                rec = s.next_window("owner")
                r, ms = s.call("POST", "/cadence/window",
                               json_body={"ticket": ticket, "consent": True, "recording": rec})
                code = _error_code(r) if r.status_code != 200 else None
                metrics.record("window", ms, r.status_code, code, failed=r.status_code != 200)
                if r.status_code == 200:
                    body = r.json()
                    metrics.record_window_outcome(body.get("observation", "unknown"), bool(body.get("restricted")))
            else:
                time.sleep(0.5)

            # Occasional activity check
            if s.seed % 3 == 0 and time.monotonic() < deadline:
                r, ms = s.call("GET", "/cadence/activity")
                code = _error_code(r) if r.status_code != 200 else None
                metrics.record("activity", ms, r.status_code, code, failed=r.status_code != 200)

    with ThreadPoolExecutor(max_workers=max(1, len(sessions))) as pool:
        futs = [pool.submit(worker, s) for s in sessions]
        for fut in as_completed(futs):
            fut.result()


def run_security_checks(sessions: list[UserSession], wait_seconds: float, metrics: MetricsCollector) -> dict[str, Any]:
    """Verify replay resistance and suspicious-session restriction + passkey recovery under load."""
    results: dict[str, Any] = {}
    if not sessions:
        return results
    s = sessions[0]

    # 1. Concurrent DPoP proof replay
    proof = s.dpop_key.proof("GET", s._dpop_url("/cadence/status"), s.token)
    headers = {"Authorization": f"DPoP {s.token}", "DPoP": proof}
    barrier = threading.Barrier(6, timeout=10)

    def replay_attempt(_):
        with httpx.Client(timeout=10) as c:
            barrier.wait()
            return c.get(f"{s.base_url}/api/v1/cadence/status", headers=headers).status_code

    with ThreadPoolExecutor(max_workers=6) as pool:
        codes = sorted(pool.map(replay_attempt, range(6)))
    results["dpop_concurrent_replay_codes"] = codes
    results["dpop_replay_blocked"] = (codes == [200] + [401] * 5)

    # 2. Suspicious scripted-timing session gets restricted & recovered via real WebAuthn passkey
    sus = sessions[-1]
    restricted = False
    reason = None
    for step in range(4):
        r, _ = sus.call("POST", "/cadence/window/options")
        if r.status_code != 200:
            break
        ticket = r.json()["ticket"]
        time.sleep(wait_seconds)
        # Constant scripted timing triggers liveness suspect (low vote) even if score were high.
        # Vary key count slightly per step so each window is unique (not an exact-digest duplicate).
        keys = [{"start_ms": round(20.0 + i * 70.0, 2), "end_ms": round(110.0 + i * 70.0, 2)}
                for i in range(18 + step)]
        pts = [{"at_ms": round(10.0 + i * 30.0, 2), "x": round(0.2 + i * 0.005, 5), "y": 0.4, "kind": "move"}
               for i in range(38 + step)]
        rec = {"schema_version": "browser-timing-v1", "keyboard": keys, "pointer": pts}
        r, ms = sus.call("POST", "/cadence/window", json_body={"ticket": ticket, "consent": True, "recording": rec})
        if r.status_code == 200:
            body = r.json()
            restricted = bool(body.get("restricted"))
            reason = body.get("restriction_reason")
            metrics.record_window_outcome(body.get("observation", "unknown"), restricted, expected_suspicious=True)
            if restricted:
                break
    results["suspicious_restricted"] = restricted
    results["suspicious_reason"] = reason
    if restricted:
        ok, rec_body = sus.recover_with_passkey()
        results["passkey_recovery_ok"] = bool(ok and rec_body.get("restored") is True)
    else:
        results["passkey_recovery_ok"] = False

    # 3. Verify note write is still refused without an operation-bound passkey grant
    r, _ = s.call("POST", "/cadence/note", json_body={"note": "unauthorized"})
    results["note_blocked_without_grant"] = (r.status_code == 403 and _error_code(r) == "fresh_passkey_required")
    return results


def fetch_metrics(base_url: str) -> dict[str, Any] | None:
    try:
        with httpx.Client(timeout=5) as c:
            r = c.get(f"{base_url.rstrip('/')}/health/metrics")
            if r.status_code == 200:
                return r.json()
    except httpx.HTTPError:
        pass
    return None


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--base-url", default="http://127.0.0.1:8020")
    parser.add_argument("--origin", default="http://localhost:5193")
    parser.add_argument("--dpop-origin", default="")
    parser.add_argument("--sessions", type=int, default=20)
    parser.add_argument("--duration", type=float, default=30.0)
    parser.add_argument("--window-interval", type=float, default=2.2)
    parser.add_argument("--burst", action="store_true", help="Run simultaneous barrier-synchronized /window burst")
    parser.add_argument("--skip-security", action="store_true")
    parser.add_argument("--server-pid", type=int, default=None)
    parser.add_argument("--output", default="")
    parser.add_argument("--allow-remote", action="store_true")
    args = parser.parse_args()

    host = (urlsplit(args.base_url).hostname or "").lower()
    if not args.allow_remote and host not in ("127.0.0.1", "localhost", "::1"):
        sys.exit(f"Refusing to load test non-localhost target '{host}' without --allow-remote.")

    dpop_origin = args.dpop_origin or args.origin
    password = f"LoadTest!{secrets.token_urlsafe(12)}"
    metrics = MetricsCollector()
    sessions = [UserSession(i, args.base_url, dpop_origin, args.origin, password) for i in range(args.sessions)]

    try:
        print(f"Setting up {args.sessions} synthetic authenticated sessions with passkeys + enrolled profiles...",
              flush=True)
        setup_t0 = time.perf_counter()
        # Enroll in small batches to avoid tripping auth_busy (Argon2id concurrency cap)
        with ThreadPoolExecutor(max_workers=min(3, args.sessions)) as pool:
            futs = [pool.submit(s.setup) for s in sessions]
            for fut in as_completed(futs):
                fut.result()
        setup_s = time.perf_counter() - setup_t0
        print(f"Setup completed in {setup_s:.1f}s", flush=True)

        monitor = ProcessMonitor(args.server_pid)
        monitor.start()
        t0 = time.perf_counter()

        if args.burst:
            print(f"Running simultaneous burst of {args.sessions} /window requests...", flush=True)
            run_burst_window_test(sessions, 2.2, metrics)

        if args.duration > 0:
            print(f"Running sustained load for {args.duration}s across {args.sessions} sessions "
                  f"(interval={args.window_interval}s)...", flush=True)
            run_sustained_load(sessions, args.duration, args.window_interval, metrics)

        elapsed = time.perf_counter() - t0
        proc_stats = monitor.stop()

        sec_results = {}
        if not args.skip_security:
            print("Running concurrent DPoP replay + suspicious restriction + passkey recovery checks...", flush=True)
            sec_results = run_security_checks(sessions, 2.2, metrics)

        summary = {
            "config": {
                "base_url": args.base_url,
                "sessions": args.sessions,
                "duration_seconds": args.duration,
                "window_interval_seconds": args.window_interval,
                "burst": args.burst,
            },
            "setup_seconds": round(setup_s, 2),
            "load": metrics.summarize(elapsed),
            "server_process": proc_stats,
            "server_metrics": fetch_metrics(args.base_url),
            "security_checks": sec_results,
        }
        output_text = json.dumps(summary, indent=2)
        if args.output:
            Path(args.output).write_text(output_text, encoding="utf-8")
        print(output_text)
    finally:
        for s in sessions:
            s.close()


if __name__ == "__main__":
    main()
