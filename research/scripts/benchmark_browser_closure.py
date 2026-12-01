"""Local A/B HTTP profiler. Timing hooks are installed only in its disposable server."""
import argparse
from collections import defaultdict
from contextlib import contextmanager
from contextvars import ContextVar, copy_context
from functools import wraps
import json
import os
from pathlib import Path
import subprocess
import sys
from threading import Thread
from time import perf_counter, sleep
from types import SimpleNamespace
from urllib.parse import urlsplit

import httpx
import psutil


request_timing = ContextVar("benchmark_timing", default=None)


@contextmanager
def span(name):
    sample = request_timing.get()
    if sample is None:
        yield
        return
    start = perf_counter()
    try:
        yield
    finally:
        sample[name] += (perf_counter() - start) * 1000
        sample[name + "_calls"] += 1


def trace_method(owner, name, label):
    if not hasattr(owner, name):
        return
    original = getattr(owner, name)

    @wraps(original)
    def measured(*args, **kwargs):
        with span(label):
            return original(*args, **kwargs)

    setattr(owner, name, measured)


def query_name(query):
    text = str(query).lower()
    for needle, name in (
        ("pg_advisory_xact_lock", "session_lock"),
        ("with consumed", "ticket_and_profile"),
        ("revoked_auth_sessions", "revocation_check"),
        ("from browser_profiles", "revision_lock" if "for update" in text else "profile_read"),
        ("browser_recording_digests", "replay_write"),
        ("insert into browser_risk_windows", "risk_write"),
        ("from browser_risk_windows", "history_read"),
        ("browser_limits", "rate_limit"),
        ("browser_tokens", "ticket_sql"),
    ):
        if needle in text:
            return name
    return "other_sql"


def serve(args):
    import psycopg
    import psycopg_pool
    import torch
    import uvicorn

    from research.browser import bundle, encoder

    class TimedConnection(psycopg.Connection):
        def execute(self, query, *values, **kwargs):
            with span("sql_total"), span(query_name(query)):
                return super().execute(query, *values, **kwargs)

        def commit(self):
            if self.autocommit:
                return super().commit()
            with span("db_commit"):
                return super().commit()

    class TimedPool(psycopg_pool.ConnectionPool):
        def __init__(self, *values, **kwargs):
            super().__init__(*values, connection_class=TimedConnection, **kwargs)

        def getconn(self, *values, **kwargs):
            with span("pool_wait"):
                return super().getconn(*values, **kwargs)

    psycopg_pool.ConnectionPool = TimedPool
    from backend.app.main import app
    from backend.app.repositories.browser_pilot import PilotRepository
    from backend.app.repositories.postgres_user_repository import PostgresUserRepository
    from backend.app.routes.browser_pilot import Pilot

    torch.set_num_threads(args.threads)
    torch.set_num_interop_threads(1)
    if args.affinity:
        psutil.Process().cpu_affinity(args.affinity)
    for phase in ("rate", "issue", "consume", "consume_capture", "profile", "observe"):
        trace_method(PilotRepository, phase, "transaction_" + phase)
    trace_method(PostgresUserRepository, "get_session_user", "authenticated_user")
    trace_method(bundle, "batch_features", "preprocess")
    trace_method(encoder.BehavioralEncoder, "forward", "encoder")
    trace_method(bundle, "similarity", "similarity")
    infer = Pilot.infer

    def measured_infer(pilot, operation):
        submitted = perf_counter()
        trace = copy_context()

        def run():
            measured = request_timing.get()
            if measured is not None:
                measured["worker_dispatch"] = (perf_counter() - submitted) * 1000
                measured["worker_dispatch_calls"] = 1
            with span("worker_active"):
                return operation()

        with span("inference_total"):
            return infer(pilot, lambda: trace.run(run))

    Pilot.infer = measured_infer
    samples = []

    async def traced(scope, receive, send):
        request = scope.get("path", "")
        if scope["type"] != "http" or not request.endswith(("/browser-v1/window", "/browser-v1/window/options")):
            await app(scope, receive, send)
            return
        stage = defaultdict(float)
        token = request_timing.set(stage)
        status = 0

        async def check(message):
            nonlocal status
            if message["type"] == "http.response.start":
                status = message["status"]
            await send(message)

        try:
            with span("server_total"):
                await app(scope, receive, check)
        finally:
            request_timing.reset(token)
            samples.append({"request": request.rsplit("/", 1)[-1], "status": status, "timing": dict(stage)})

    server = uvicorn.Server(uvicorn.Config(traced, host="127.0.0.1", port=args.port,
                                          lifespan="on", access_log=False, log_level="warning"))

    def stop_requested():
        while not args.stop.exists():
            sleep(.05)
        server.should_exit = True

    Thread(target=stop_requested, daemon=True).start()
    server.run()
    args.trace.write_text(json.dumps(samples), encoding="utf-8")


def aggregate(raw, summarize):
    groups = defaultdict(list)
    for item in raw:
        groups[f"{item['request']}:{item['status']}"].append(item["timing"])
    result = {}
    for label, samples in groups.items():
        keys = sorted(set().union(*(sample.keys() for sample in samples)))
        result[label] = {
            name: round(sum(sample.get(name, 0.) for sample in samples) / len(samples), 3)
            if name.endswith("_calls") else summarize([sample[name] for sample in samples if name in sample])
            for name in keys
        }
    return result


def run(args):
    from scripts.benchmark_browser_runtime import load, summarize

    dsn = urlsplit(os.environ.get("BBA_DATABASE_URL", ""))
    if dsn.hostname != "127.0.0.1" or dsn.path in ("", "/", "/postgres"):
        raise ValueError("use an explicitly named, disposable loopback database")
    args.output.mkdir(parents=True, exist_ok=False)
    script = Path(__file__).resolve()
    variants = {"before_2threads": (args.baseline.resolve(), 2),
                "after_2threads": (args.trial.resolve(), 2),
                "after_1thread": (args.trial.resolve(), 1)}
    for repetition in range(args.repeats):
        labels = tuple(variants) if repetition % 2 == 0 else tuple(reversed(variants))
        for label in labels:
            root, threads = variants[label]
            prefix = args.output.resolve() / f"{repetition + 1}-{label}"
            log, stop, raw = (prefix.with_suffix(ext) for ext in (".log", ".stop", ".trace"))
            env = {**os.environ, "OMP_NUM_THREADS": str(threads), "MKL_NUM_THREADS": str(threads)}
            env["PYTHONPATH"] = str(root) + os.pathsep + env.get("PYTHONPATH", "")
            command = [sys.executable, "-B", str(script), "serve", "--port", str(args.port),
                       "--threads", str(threads), "--stop", str(stop), "--trace", str(raw)]
            if args.affinity:
                command += ["--affinity", *map(str, args.affinity)]
            with log.open("wb") as log_file:
                server = subprocess.Popen(command, cwd=root, env=env, stdout=log_file, stderr=subprocess.STDOUT)
                try:
                    with httpx.Client(trust_env=False, timeout=1) as client:
                        for _ in range(150):
                            if server.poll() is not None:
                                raise RuntimeError(f"profiling server exited. See {log.name}")
                            try:
                                client.get(f"http://127.0.0.1:{args.port}/health").raise_for_status()
                                break
                            except httpx.TransportError:
                                sleep(.1)
                        else:
                            raise TimeoutError("profiling server did not become ready")
                    options = SimpleNamespace(accounts=args.accounts, per_account=args.per_account,
                                              workers=args.workers, samples=40, server_pid=server.pid)
                    psutil.cpu_percent()
                    measured = load(options, args.bundle.resolve(), args.port, legacy_bundle=label.startswith("before"))
                    utilization = psutil.cpu_percent()
                    switches = psutil.Process(server.pid).num_ctx_switches()
                finally:
                    stop.touch()
                    try:
                        server.wait(timeout=20)
                    except subprocess.TimeoutExpired:
                        server.terminate()
                        server.wait(timeout=10)
            traces = aggregate(json.loads(raw.read_text(encoding="utf-8")), summarize)
            report = {"label": label, "torch_threads": threads, "host_cpu_pct": utilization,
                      "benchmark_cpu_affinity": args.affinity, "server_context_switches": switches._asdict(),
                      "load": measured, "server_stages_by_status": traces}
            prefix.with_suffix(".json").write_text(json.dumps(report, indent=2), encoding="utf-8")
            print(label, measured["responses"], measured["total_roundtrip"], flush=True)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    modes = parser.add_subparsers(dest="mode", required=True)
    for command in ("run", "serve"):
        item = modes.add_parser(command)
        item.add_argument("--port", type=int, default=8037)
        item.add_argument("--affinity", type=int, nargs="+")
    server = modes.choices["serve"]
    server.add_argument("--threads", type=int, required=True)
    server.add_argument("--stop", type=Path, required=True)
    server.add_argument("--trace", type=Path, required=True)
    client = modes.choices["run"]
    for name in ("baseline", "trial", "bundle", "output"):
        client.add_argument("--" + name, type=Path, required=True)
    client.add_argument("--repeats", type=int, choices=(1, 2, 3), default=3)
    client.add_argument("--workers", type=int, choices=(2, 4), default=2)
    client.add_argument("--accounts", type=int, choices=range(1, 33), default=10)
    client.add_argument("--per-account", type=int, choices=range(1, 17), default=12)
    options = parser.parse_args()
    {"run": run, "serve": serve}[options.mode](options)


if __name__ == "__main__":
    main()
