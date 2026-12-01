"""Component and HTTP benchmarks against a disposable loopback pilot."""
import argparse
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
import json
from pathlib import Path
import random
import socket
from time import perf_counter
from urllib.parse import urlsplit
from uuid import uuid4

import httpx
import numpy as np
import psutil
import torch

from research.browser.bundle import BrowserBundle
from research.browser.events import Recording, batch_features
from research.browser.smoke_data import recording_for
from research.browser.study import write_new


def summarize(values):
    if not values:
        return {"n": 0}
    levels = [50, 95, 99] if len(values) >= 100 else [50, 95] if len(values) >= 20 else [50]
    return {"n": len(values), **{f"p{level}_ms": float(np.percentile(values, level)) for level in levels}}


def timed(operation, count):
    values = []
    for _ in range(count):
        started = perf_counter()
        operation()
        values.append((perf_counter() - started) * 1000)
    return summarize(values)


def connections(port, repetitions, request_count):
    outcomes = {}
    for host in ("127.0.0.1", "localhost"):
        addresses = socket.getaddrinfo(host, port, type=socket.SOCK_STREAM)
        resolved = list(dict.fromkeys(entry[4][0] for entry in addresses))
        loopback = all(address in {"::1", "127.0.0.1"} for address in resolved)
        if not loopback:
            raise ValueError("benchmark requires loopback-only name resolution")
        case = {"resolved_order": resolved,
                "getaddrinfo": timed(lambda: socket.getaddrinfo(host, port, type=socket.SOCK_STREAM), request_count)}

        def tcp():
            with socket.create_connection((host, port), timeout=5):
                pass

        def cold():
            with httpx.Client(trust_env=False, timeout=8, limits=httpx.Limits(max_keepalive_connections=0)) as client:
                client.get(f"http://{host}:{port}/health").raise_for_status()

        for address in resolved:
            explicit_ms = []
            errors = Counter()
            for _ in range(repetitions):
                started = perf_counter()
                try:
                    with socket.create_connection((address, port), timeout=5):
                        pass
                except OSError as error:
                    errors[str(error.errno)] += 1
                explicit_ms.append((perf_counter() - started) * 1000)
            case[f"attempt_{address}"] = {**summarize(explicit_ms), "errors": dict(errors)}
        case["fresh_tcp"] = timed(tcp, repetitions)
        case["fresh_http_with_client_init"] = timed(cold, repetitions)
        with httpx.Client(trust_env=False, timeout=8, limits=httpx.Limits(max_keepalive_connections=0)) as client:
            url = f"http://{host}:{port}/health"
            case["fresh_http_reusing_client"] = timed(lambda: client.get(url).raise_for_status(), repetitions)
        with httpx.Client(trust_env=False, timeout=8) as client:
            url = f"http://{host}:{port}/health"
            client.get(url).raise_for_status()
            case["retained_http_health"] = timed(lambda: client.get(url).raise_for_status(), request_count)
        outcomes[host] = case
    return outcomes


def components(bundle_path, count):
    recording = Recording.model_validate(recording_for("p-00000001", random.Random(242), "desktop"))
    torch.set_num_threads(2)
    bundle = BrowserBundle(bundle_path)
    if bundle.manifest.evidence != "synthetic-smoke":
        raise ValueError("use a synthetic fixture bundle")
    from backend.app.routes.browser_pilot import Window

    cached_features = batch_features([recording])
    validated_body = Window(ticket="a" * 43, recording=recording, consent=True).model_dump_json()
    probe = bundle.encode([recording])[0]
    from research.browser.bundle import similarity
    with ThreadPoolExecutor(max_workers=1) as scheduling:
        scheduling.submit(perf_counter).result()
        delays = []
        for _ in range(count):
            submitted = perf_counter()
            delays.append((scheduling.submit(perf_counter).result() - submitted) * 1000)
    with torch.inference_mode():
        bundle.encode([recording])
        return {
            "decode_and_validate_window": timed(lambda: Window.model_validate_json(validated_body), count),
            "executor_dispatch_no_queue": summarize(delays),
            "similarity_only": timed(lambda: similarity(probe, probe), count),
            "cold_load": timed(lambda: BrowserBundle(bundle_path), 8),
            "cold_load_and_first_encode": timed(lambda: BrowserBundle(bundle_path).encode([recording]), 8),
            "warm_preprocess": timed(lambda: batch_features([recording]), count),
            "warm_encoder": timed(lambda: bundle.model(*cached_features), count),
            "warm_encode_including_preprocess": timed(lambda: bundle.encode([recording]), count),
        }


def load(args, bundle_path, port, *, legacy_bundle=False):
    from backend.app.auth.dependencies import CurrentUser
    from backend.app.auth.security import create_access_token
    from backend.app.config import Settings
    from backend.app.repositories.postgres_user_repository import PostgresUserRepository
    from backend.app.repositories.user_repository import UserRecord
    from backend.app.routes.browser_pilot import Pilot

    settings = Settings.from_env()
    if urlsplit(settings.database_url).hostname not in {"127.0.0.1", "localhost"}:
        raise ValueError("load fixtures require a disposable local database")
    pilot = Pilot(settings)
    users = PostgresUserRepository.from_settings(settings)
    bundle = BrowserBundle(bundle_path) if legacy_bundle else pilot.get_bundle()
    if Path(settings.browser_bundle_path).resolve() != bundle_path.resolve():
        raise ValueError("benchmark settings and the requested bundle path differ")
    with httpx.Client(trust_env=False, timeout=10) as control:
        control.get(f"http://127.0.0.1:{port}/health").raise_for_status()
    counts = args.accounts
    fixtures = []
    origin = f"http://127.0.0.1:{port}{settings.api_prefix}/browser-v1"
    try:
        captures = [Recording.model_validate(recording_for("p-00000001", random.Random(i), "desktop"))
                    for i in range(bundle.manifest.calibration.k)]
        centroid = bundle.enroll(captures)
        for _ in range(counts):
            identifier = str(uuid4())
            owner = CurrentUser(identifier, "pilot-bench-" + identifier[:12], "benchmark")
            now = datetime.now(timezone.utc).isoformat()
            users.create(UserRecord(owner.id, owner.username, "fixture-unusable-password", now, now))
            fixtures.append(owner)
            pilot.store.save_profile(owner, bundle.id, pilot.seal(owner, bundle, centroid), len(captures), None)

        def measure_account(owner):
            elapsed, observed, tickets, scoring = [], Counter(), [], []
            token = create_access_token(settings, owner.id)
            with httpx.Client(headers={"Authorization": "Bearer " + token}, timeout=15, trust_env=False) as client:
                ready = client.get(origin + "/status")
                ready.raise_for_status()  # establish each connection and load the model outside the timed loop
                if ready.json()["revision"] is None or ready.json()["evidence"] != "synthetic-smoke":
                    raise RuntimeError("fixture bundle and live server do not match")
                for index in range(args.per_account):
                    sample = recording_for("p-00000001", random.Random(f"{owner.id}:{index}"), "desktop")
                    started = perf_counter()
                    response = client.post(origin + "/window/options")
                    tickets.append((perf_counter() - started) * 1000)
                    if response.status_code == 200:
                        started_score = perf_counter()
                        response = client.post(origin + "/window",
                                               json={"ticket": response.json()["ticket"],
                                                     "recording": sample, "consent": True})
                        scoring.append((perf_counter() - started_score) * 1000)
                    outcome = f"{response.status_code}:{response.json().get('error', {}).get('code', 'ok')}"
                    elapsed.append((outcome, (perf_counter() - started) * 1000))
                    observed[outcome] += 1
            return elapsed, observed, tickets, scoring

        process = psutil.Process(args.server_pid) if args.server_pid else None
        cpu_start = sum(process.cpu_times()[:2]) if process else None
        started = perf_counter()
        with ThreadPoolExecutor(args.workers) as pool:
            measured = list(pool.map(measure_account, fixtures))
        duration = perf_counter() - started
        cpu_end = sum(process.cpu_times()[:2]) if process else None
        rss_after_load = process.memory_info().rss if process else None
        complete = Counter()
        for _, outcome, _, _ in measured:
            complete.update(outcome)
        total = args.accounts * args.per_account
        with pilot.store.pool.connection() as connection:
            database = timed(lambda: connection.execute("SELECT 1").fetchone(), args.samples)
        fixture = fixtures[0]
        revision, _ = pilot.store.profile(fixture, bundle.id)
        index = iter(range(args.samples))
        commit = timed(lambda: pilot.store.observe(fixture, bundle.id, revision, "genuine_like", .75,
                                                  [str(next(index)).encode()]), args.samples)
        return {"database_observation_transaction": commit,
                "accounts": counts, "workers": args.workers, "requested_windows": total,
                "wall_seconds_including_worker_setup": duration, "success_per_sec": complete["200:ok"] / duration,
                "offered_per_sec": total / duration,
                "error_rate": 1 - complete["200:ok"] / total, "responses": dict(complete),
                "ticket": summarize([v for _, _, values, _ in measured for v in values]),
                "scoring_http": summarize([v for _, _, _, values in measured for v in values]),
                "total_roundtrip": summarize([v for values, _, _, _ in measured for _, v in values]),
                "successful_roundtrip": summarize([v for values, _, _, _ in measured
                                                   for label, v in values if label == "200:ok"]),
                "rejected_roundtrip": summarize([v for values, _, _, _ in measured
                                                 for label, v in values if label != "200:ok"]),
                "db_warm_trivial_query": database,
                "server_memory_rss": rss_after_load,
                "server_cpu_seconds_per_wall_sec": ((cpu_end - cpu_start) / duration if process else None)}
    finally:
        with pilot.store.pool.connection() as connection:
            for owner in fixtures:
                connection.execute("DELETE FROM users WHERE id = %s", (owner.id,))
        users.close()
        pilot.store.pool.close()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--bundle", type=Path, required=True)
    parser.add_argument("--port", type=int, default=8019)
    parser.add_argument("--samples", type=int, default=120)
    parser.add_argument("--cold-samples", type=int, default=5)
    parser.add_argument("--accounts", type=int, default=10)
    parser.add_argument("--per-account", type=int, default=12)
    parser.add_argument("--workers", type=int, default=4)
    parser.add_argument("--server-pid", type=int)
    parser.add_argument("--load", action="store_true")
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    if (args.output.exists() or not 1 <= args.accounts <= 32 or not 1 <= args.per_account <= 16
            or not 1 <= args.workers <= 8 or args.cold_samples < 1 or args.samples < 1):
        parser.error("use a fresh output and supported sample, account, and worker counts")
    def new_client():
        with httpx.Client(trust_env=False, timeout=8):
            pass

    report = {"httpx_client_init": timed(new_client, args.cold_samples),
              "evidence": "local-synthetic-runtime", "torch": torch.__version__, "port": args.port,
              "network": connections(args.port, args.cold_samples, args.samples),
              "process_components": components(args.bundle, args.samples)}
    if args.load:
        report["live_http_load"] = load(args, args.bundle, args.port)
    write_new(args.output, report)
    print(json.dumps({"network": report["network"], "load": report.get("live_http_load")}))


if __name__ == "__main__":
    main()
