"""Regression tests for production hardening: bounded inference queue, lifecycle,
pure ASGI metrics middleware, sketch cache isolation, body caps and ML equivalence.
"""
from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
import os
import secrets
import threading
import time
from types import SimpleNamespace

from fastapi.testclient import TestClient
import pytest
import torch

from backend.app.config import Settings
from backend.app.errors import AppError
from backend.app.main import create_app
from backend.app.observability import MetricsRegistry
from backend.app.routes.cadence import BoundedBody, _SketchCache
from backend.app.services.scoring import ScoringService
from ml.cadence import liveness as L
from ml.cadence.encoder import TemporalEncoder
from ml.cadence.model import extract, load_model
from tests.auth_testing import CADENCE
from tests.behavior import window, windows


class TestHardenedSettings:
    def test_rejects_debug_in_production(self):
        with pytest.raises(ValueError, match="debug"):
            Settings(**{**CADENCE, "environment": "production", "debug": True,
                        "origin": "https://app.example", "cors_origins": ("https://app.example",)})

    def test_rejects_invalid_pool_bounds(self):
        with pytest.raises(ValueError, match="db_pool_min_size"):
            Settings(environment="test", db_pool_min_size=10, db_pool_max_size=4)
        with pytest.raises(ValueError, match="inference_queue_size"):
            Settings(environment="test", inference_queue_size=-1)
        with pytest.raises(ValueError, match="sketch_cache_size"):
            Settings(environment="test", sketch_cache_size=-5)

    def test_env_overrides_loaded(self, monkeypatch):
        monkeypatch.setenv("BBA_INFERENCE_SLOTS", "6")
        monkeypatch.setenv("BBA_INFERENCE_QUEUE_SIZE", "24")
        monkeypatch.setenv("BBA_DB_POOL_MAX_SIZE", "16")
        monkeypatch.setenv("BBA_USER_DB_POOL_MAX_SIZE", "10")
        monkeypatch.setenv("BBA_METRICS_ENABLED", "true")
        monkeypatch.setenv("BBA_EAGER_MODEL_LOAD", "false")
        s = Settings.from_env()
        assert s.inference_slots == 6
        assert s.inference_queue_size == 24
        assert s.db_pool_max_size == 16
        assert s.user_db_pool_max_size == 10
        assert s.metrics_enabled is True
        assert s.eager_model_load is False


class TestBoundedScoringQueue:
    def _service(self, slots=1, queue=2, timeout_ms=500):
        settings = Settings(environment="test", inference_slots=slots, inference_queue_size=queue,
                            inference_timeout_ms=timeout_ms)
        metrics = MetricsRegistry()
        svc = ScoringService(settings, metrics=metrics)
        svc._model = SimpleNamespace()  # bypass disk load for queue mechanics tests
        return svc, metrics

    def test_bounded_queue_smooths_bursts_and_sheds_excess(self):
        svc, metrics = self._service(slots=1, queue=1, timeout_ms=1000)
        try:
            started = threading.Event()
            release = threading.Event()

            def slow_op(_model):
                started.set()
                release.wait(timeout=2)
                return "ok"

            with ThreadPoolExecutor(max_workers=3) as pool:
                f1 = pool.submit(svc.run, slow_op)
                assert started.wait(timeout=1)
                f2 = pool.submit(svc.run, lambda _: "queued-ok")
                time.sleep(0.05)  # f2 is now waiting in the 1-slot queue
                with pytest.raises(AppError) as exc_info:
                    svc.run(lambda _: "overflow")
                assert exc_info.value.status_code == 503
                assert exc_info.value.code == "scoring_busy"
                assert exc_info.value.headers.get("Retry-After") == "1"
                release.set()
                assert f1.result(timeout=2) == "ok"
                assert f2.result(timeout=2) == "queued-ok"

            snap = metrics.snapshot()
            assert snap["inference"]["outcomes"]["success"] == 2
            assert snap["inference"]["outcomes"]["busy"] == 1
            assert snap["inference"]["active"] == 0
            assert snap["inference"]["queue_depth"] == 0
        finally:
            svc.close()

    def test_timeout_returns_503_with_retry_after_and_records_metric(self):
        svc, metrics = self._service(slots=1, queue=0, timeout_ms=80)
        try:
            with pytest.raises(AppError) as exc_info:
                svc.run(lambda _: time.sleep(0.3))
            assert exc_info.value.status_code == 503
            assert exc_info.value.code == "scoring_timeout"
            assert exc_info.value.headers.get("Retry-After") == "1"
            assert metrics.snapshot()["inference"]["outcomes"]["timeout"] == 1
        finally:
            svc.close()

    def test_warmup_loads_model_and_reports_loaded(self):
        settings = Settings(environment="test", inference_slots=2, inference_queue_size=4)
        svc = ScoringService(settings)
        try:
            assert svc.loaded is False
            assert svc.warmup() is True
            assert svc.loaded is True
        finally:
            svc.close()


class TestMetricsAndLifecycle:
    def test_metrics_disabled_by_default(self):
        app = create_app(Settings(environment="test", database_url=""))
        with TestClient(app) as client:
            assert client.get("/health/metrics").status_code == 404

    def test_metrics_enabled_returns_aggregate_zero_pii_snapshot(self):
        app = create_app(Settings(environment="test", database_url="", metrics_enabled=True))
        with TestClient(app) as client:
            assert client.get("/health").status_code == 200
            assert client.get("/not-found").status_code == 404
            body = client.get("/health/metrics").json()
            assert body["requests"]["total"] >= 2
            assert body["requests"]["status_classes"]["2xx"] >= 1
            assert body["requests"]["status_classes"]["4xx"] >= 1
            assert "latency_ms" in body["requests"]
            assert "inference" in body
            assert "windows" in body
            assert "auth" in body
            assert "db_pools" in body

    def test_lifespan_closes_user_repository(self):
        closed = []
        app = create_app(Settings(environment="test", database_url=""))
        app.state.user_repository = SimpleNamespace(close=lambda: closed.append(True))
        with TestClient(app) as client:
            assert client.get("/health").status_code == 200
        assert closed == [True]


class TestSketchCacheIsolation:
    def test_cache_scopes_by_user_and_evicts(self):
        cache = _SketchCache(max_entries=2, max_prepared=2)
        calls = {"n": 0}

        def opener(raw):
            calls["n"] += 1
            return {"v": 1, "k": [[float(raw[0]), None]], "p": []}

        blob = b"\x55payload"
        out1, h1, m1 = cache.get_many("user-a:key1", [blob], opener)
        out2, h2, m2 = cache.get_many("user-a:key1", [blob], opener)
        assert (h1, m1) == (0, 1)
        assert (h2, m2) == (1, 0)
        assert calls["n"] == 1
        assert out1 == out2

        # Different user scope or rotated key fingerprint MUST NOT hit cache.
        _, h3, m3 = cache.get_many("user-b:key1", [blob], opener)
        _, h4, m4 = cache.get_many("user-a:key2", [blob], opener)
        assert (h3, m3) == (0, 1)
        assert (h4, m4) == (0, 1)
        assert calls["n"] == 3

        cache.evict_user("user-a:")
        _, h5, m5 = cache.get_many("user-a:key2", [blob], opener)
        assert (h5, m5) == (0, 1)

    def test_cache_disabled_when_zero(self):
        cache = _SketchCache(max_entries=0)
        calls = 0

        def opener(raw):
            nonlocal calls
            calls += 1
            return {"raw": raw}

        cache.get_many("u:k", [b"abc"], opener)
        cache.get_many("u:k", [b"abc"], opener)
        assert calls == 2


class TestBoundedBodyContentLength:
    def test_rejects_oversized_content_length_without_reading_body(self):
        from fastapi import FastAPI

        app = FastAPI()
        app.add_middleware(BoundedBody, prefix="/api/v1/auth", max_bytes=16_384)

        @app.post("/api/v1/auth/login")
        def login():
            return {"ok": True}

        with TestClient(app) as client:
            resp = client.post("/api/v1/auth/login", content=b"x" * 20_000,
                               headers={"Content-Type": "application/json"})
            assert resp.status_code == 413
            assert resp.json()["error"]["code"] == "body_too_large"


class TestMLEquivalence:
    def test_prepared_history_matches_raw_liveness(self):
        hist = [L.sketch(w) for w in windows("owner", 24, seconds=6.0, keys=50, moves=100)]
        prep = L.prepare_history(hist)
        for seed in (100, 101, 102):
            probe = window("owner", seed, seconds=6.0, keys=50, moves=100)
            a = L.assess(probe, hist).public()
            b = L.assess(probe, prep, precomputed_sketch=L.sketch(probe)).public()
            assert a == b

    def test_single_sequence_encoder_matches_packed_path(self):
        model = load_model("models/browser-human-kmt")
        rec = window("owner", 7, seconds=6.0, keys=50, moves=100)
        ev = extract(rec, schema=model.schema, pointer_variant=model.pointer_variant)
        for modality in ("keyboard", "pointer"):
            enc = model.models[modality]
            seq = ev[modality].values
            normed = ((seq - enc.center) / enc.scale).clamp(-8, 8).unsqueeze(0)
            lengths = torch.tensor([len(seq)], dtype=torch.long)
            # Compare fast path (single sequence) vs batch=2 padded path row 0
            padded = torch.cat([normed, torch.zeros((1, 2, normed.shape[2]))], dim=1)
            padded_batch = torch.cat([padded, torch.zeros_like(padded)], dim=0)
            lens_batch = torch.tensor([len(seq), len(seq) - 2], dtype=torch.long)
            with torch.inference_mode():
                fast = enc.temporal(normed, lengths)[0]
                packed = enc.temporal(padded_batch, lens_batch)[0]
            assert torch.allclose(fast, packed, atol=1e-6), f"mismatch in {modality}"


@pytest.mark.skipif(not os.environ.get("TEST_DATABASE_URL"), reason="requires TEST_DATABASE_URL")
class TestPostgresCombinedAuthAndConcurrency:
    def test_single_checkout_auth_does_not_burn_proof_for_revoked_session(self):
        from backend.app.repositories.postgres_user_repository import PostgresUserRepository
        from backend.app.repositories.user_repository import UserRecord
        from backend.app.repositories.errors import utc_now
        from tests.test_cadence_api import reset_database

        reset_database()
        url = os.environ["TEST_DATABASE_URL"]
        repo = PostgresUserRepository(url, max_pool_size=4, min_pool_size=1)
        try:
            uid = "00000000-0000-0000-0000-000000000099"
            sid = "a" * 64
            now = utc_now()
            repo.create(UserRecord(id=uid, username="combined-auth-test", password_hash="$argon2id$dummy",
                                   created_at=now, updated_at=now))
            digest = secrets.token_bytes(32)
            until = int(time.time()) + 300
            repo.revoke_session(uid, sid, until)
            user, claimed = repo.get_session_user_and_claim_dpop(uid, sid, digest, until)
            assert user is None and claimed is False
            # Proof must NOT have been burned by the revoked session attempt.
            assert repo.claim_dpop_proof(digest, until) is True
            assert repo.claim_dpop_proof(digest, until) is False
        finally:
            repo.close()
