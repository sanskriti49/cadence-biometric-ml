"""
Phase 15B — structured JSON logging and request correlation.

* :class:`JsonFormatter` renders log records as single-line JSON with a fixed
  whitelist of fields. It never includes free-form ``record.__dict__`` extras;
  only the explicitly approved keys below are emitted, so credentials, request
  bodies, headers, raw behavioural events and derived embeddings can never
  appear in a log line.
* :func:`configure_logging` installs process-wide logging (used by the
  application factory so production logging does not depend on the old
  development-only ``logging.basicConfig`` path). It is idempotent: it adds a
  handler at most once and never removes handlers installed by the test
  runner / tooling.
* :class:`RequestIdMiddleware` accepts a caller-supplied ``X-Request-Id`` (when
  safe), otherwise generates one, echoes it on the response, and emits a
  structured access-log record with ``method`` / ``path`` / ``status`` /
  ``duration_ms`` / ``request_id``. It never logs request or response bodies,
  never reads ``Authorization`` and never logs query strings.

All stack-trace text that a handler would normally write is kept out of the
JSON body for records without ``exc_info``; coloured/sensitive exception detail
appears only when an explicit ``exc_info`` is attached (e.g. the centralised
unhandled-exception handler), still without request payloads.
"""

from __future__ import annotations

from collections import Counter, deque
import json
import logging
import math
import re
import secrets
from threading import Lock
import time
from typing import Any, Dict, Optional

from starlette.datastructures import Headers, MutableHeaders

REQUEST_ID_HEADER = "X-Request-Id"

# Header values are echoed verbatim onto responses, so constrain the accepted
# charset to RFC-safe, non-newline characters and a sane length.
_SAFE_ID_PATTERN = re.compile(r"^[A-Za-z0-9._:*+\-]{1,128}$")

# The complete set of fields a JSON log line may carry. Anything not listed
# here is deliberately omitted (no request body, no headers, no query, no
# free-form record attributes).
_JSON_FIELDS = (
    "timestamp",
    "level",
    "logger",
    "message",
    "request_id",
    "method",
    "path",
    "status",
    "duration_ms",
    "exception",
)

_ACCESS_LOGGER = logging.getLogger("backend.app.http")
_DEV_FORMAT = "%(asctime)s %(levelname)s %(name)s %(message)s"


def _utc_timestamp(record: logging.LogRecord) -> str:
    return time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(record.created))


class JsonFormatter(logging.Formatter):
    """Emit one JSON object per log line with a fixed field whitelist."""

    def format(self, record: logging.LogRecord) -> str:
        entry: Dict[str, Any] = {
            "timestamp": _utc_timestamp(record),
            "level": record.levelname,
            "logger": record.name,
            "message": record.getMessage(),
        }
        for field in (
            "request_id",
            "method",
            "path",
            "status",
            "duration_ms",
        ):
            value = getattr(record, field, None)
            if value is not None:
                entry[field] = value
        if record.exc_info:
            entry["exception"] = self.formatException(record.exc_info)
        try:
            return json.dumps(entry, ensure_ascii=False, default=str)
        except (TypeError, ValueError):  # pragma: no cover - defensive only
            return json.dumps(
                {
                    "timestamp": _utc_timestamp(record),
                    "level": record.levelname,
                    "logger": record.name,
                    "message": "log record could not be serialized fully",
                },
                ensure_ascii=False,
            )

    @classmethod
    def json_fields(cls) -> tuple:
        return _JSON_FIELDS


def _safe_request_id(raw: Optional[str]) -> str:
    """Return ``raw`` when it is a safe ID, otherwise a generated one."""
    if raw and _SAFE_ID_PATTERN.match(raw):
        return raw
    return secrets.token_hex(16)


class RequestIdMiddleware:
    """Pure ASGI correlation-ID and structured access-log middleware.

    Avoids Starlette ``BaseHTTPMiddleware``'s per-request task/stream wrapper
    while keeping identical header echo and privacy-safe access log fields.
    """

    def __init__(self, app: Any, metrics: Optional["MetricsRegistry"] = None) -> None:  # noqa: ANN401
        self.app = app
        self.metrics = metrics
        self._header_name = REQUEST_ID_HEADER.lower().encode("ascii")

    async def __call__(self, scope: Dict[str, Any], receive: Any, send: Any) -> None:  # noqa: ANN401
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return
        headers = Headers(scope=scope)
        request_id = _safe_request_id(headers.get(REQUEST_ID_HEADER.lower()))
        method = scope.get("method", "")
        path = scope.get("path", "")
        started = time.perf_counter()
        status_code = 500
        sent_start = False

        async def send_with_id(message: Dict[str, Any]) -> None:
            nonlocal status_code, sent_start
            if message["type"] == "http.response.start":
                sent_start = True
                status_code = int(message.get("status", 500))
                out_headers = MutableHeaders(scope=message)
                out_headers[REQUEST_ID_HEADER] = request_id
            await send(message)

        try:
            await self.app(scope, receive, send_with_id)
        finally:
            duration_ms = round((time.perf_counter() - started) * 1000, 3)
            if not sent_start:
                status_code = 500
            if self.metrics is not None:
                self.metrics.record_request(status_code, duration_ms)
            _ACCESS_LOGGER.info(
                "request",
                extra={
                    "request_id": request_id,
                    "method": method,
                    "path": path,
                    "status": status_code,
                    "duration_ms": duration_ms,
                },
            )


def _latency_summary(samples: deque) -> Dict[str, float]:
    if not samples:
        return {"count": 0, "avg": 0.0, "p50": 0.0, "p95": 0.0, "p99": 0.0}
    ordered = sorted(samples)
    n = len(ordered)

    def pct(p: float) -> float:
        return round(ordered[min(n - 1, max(0, math.ceil(p * n) - 1))], 2)

    return {
        "count": n,
        "avg": round(sum(ordered) / n, 2),
        "p50": pct(0.50),
        "p95": pct(0.95),
        "p99": pct(0.99),
    }


class MetricsRegistry:
    """Bounded-memory, lock-safe, zero-PII operational metrics registry.

    Stores only aggregate counts, gauges and bounded latency ring buffers.
    Never accepts user IDs, session IDs, tokens, headers or behavioral data.
    """

    def __init__(self, *, max_samples: int = 1024) -> None:
        self._lock = Lock()
        self._started_at = time.time()
        self.requests_total = 0
        self.status_classes: Counter[str] = Counter()
        self.auth_failures_total = 0
        self.dpop_failures_total = 0
        self.windows_total = 0
        self.window_outcomes: Counter[str] = Counter()
        self.restrictions_total: Counter[str] = Counter()
        self.inference_outcomes: Counter[str] = Counter()
        self.inference_active = 0
        self.inference_queue_depth = 0
        self.sketch_cache_hits = 0
        self.sketch_cache_misses = 0
        self._request_latencies: deque = deque(maxlen=max_samples)
        self._inference_latencies: deque = deque(maxlen=max_samples)
        self._window_latencies: deque = deque(maxlen=max_samples)

    def record_request(self, status_code: int, duration_ms: float) -> None:
        bucket = f"{status_code // 100}xx"
        with self._lock:
            self.requests_total += 1
            self.status_classes[bucket] += 1
            self._request_latencies.append(duration_ms)

    def record_auth_failure(self) -> None:
        with self._lock:
            self.auth_failures_total += 1

    def record_dpop_failure(self) -> None:
        with self._lock:
            self.dpop_failures_total += 1

    def record_inference(self, outcome: str, latency_ms: Optional[float] = None) -> None:
        with self._lock:
            self.inference_outcomes[outcome] += 1
            if latency_ms is not None:
                self._inference_latencies.append(latency_ms)

    def set_inference_gauges(self, active: int, queued: int) -> None:
        with self._lock:
            self.inference_active = active
            self.inference_queue_depth = queued

    def record_window(self, observation: str, latency_ms: float, *, restriction_reason: Optional[str] = None) -> None:
        with self._lock:
            self.windows_total += 1
            self.window_outcomes[observation] += 1
            self._window_latencies.append(latency_ms)
            if restriction_reason:
                self.restrictions_total[restriction_reason] += 1

    def record_sketch_cache(self, *, hits: int, misses: int) -> None:
        if not hits and not misses:
            return
        with self._lock:
            self.sketch_cache_hits += hits
            self.sketch_cache_misses += misses

    def snapshot(self, *, db_pools: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
        with self._lock:
            return {
                "uptime_seconds": round(max(0.0, time.time() - self._started_at), 1),
                "requests": {
                    "total": self.requests_total,
                    "status_classes": dict(self.status_classes),
                    "latency_ms": _latency_summary(self._request_latencies),
                },
                "auth": {
                    "failures": self.auth_failures_total,
                    "dpop_failures": self.dpop_failures_total,
                },
                "windows": {
                    "total": self.windows_total,
                    "outcomes": dict(self.window_outcomes),
                    "restrictions": dict(self.restrictions_total),
                    "latency_ms": _latency_summary(self._window_latencies),
                },
                "inference": {
                    "outcomes": dict(self.inference_outcomes),
                    "active": self.inference_active,
                    "queue_depth": self.inference_queue_depth,
                    "latency_ms": _latency_summary(self._inference_latencies),
                },
                "sketch_cache": {
                    "hits": self.sketch_cache_hits,
                    "misses": self.sketch_cache_misses,
                },
                "db_pools": db_pools or {},
            }


_configured = False


def configure_logging(level: str, *, json_format: bool = False) -> None:
    """Configure root logging once per process; never disturbs existing hooks.

    Args:
        level: a log level name (``INFO``, ``DEBUG``, ...).
        json_format: when True, emits structured JSON lines (production) and
            disables uvicorn's own access logger in favour of the middleware's
            structured records.
    """
    global _configured  # noqa: PLW0603 - process-wide idempotent install
    root = logging.getLogger()
    root.setLevel(level)
    logging.getLogger("uvicorn.access").disabled = bool(json_format)
    if _configured:
        return
    handler = logging.StreamHandler()
    if json_format:
        handler.setFormatter(JsonFormatter())
    else:
        handler.setFormatter(logging.Formatter(_DEV_FORMAT))
    root.addHandler(handler)
    _configured = True


__all__ = [
    "JsonFormatter",
    "MetricsRegistry",
    "REQUEST_ID_HEADER",
    "RequestIdMiddleware",
    "configure_logging",
]