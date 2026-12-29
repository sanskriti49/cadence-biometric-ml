"""Run the frozen encoder off the event loop with bounded queue, concurrency and deadline."""
from concurrent.futures import ThreadPoolExecutor, TimeoutError as FutureTimeout
import logging
from pathlib import Path
from threading import Lock
from time import monotonic, perf_counter

from backend.app.errors import AppError

logger = logging.getLogger(__name__)
_BUSY_HEADERS = {"Retry-After": "1"}


class ScoringService:
    def __init__(self, settings, metrics=None):
        self.settings = settings
        self.metrics = metrics
        self._max_workers = int(settings.inference_slots)
        self._max_in_flight = self._max_workers + int(getattr(settings, "inference_queue_size", 0))
        self.executor = ThreadPoolExecutor(max_workers=self._max_workers, thread_name_prefix="cadence-scoring")
        self._model = None
        self._lock = Lock()
        self._state_lock = Lock()
        self._in_flight = 0
        self._active = 0
        self._retry_after = 0.
        self._closed = False
        from ml.cadence.policy import RiskPolicy

        path = settings.policy_path
        if path:
            self.policy = RiskPolicy.model_validate_json(Path(path).read_bytes())
        else:
            default = RiskPolicy()
            idle = getattr(settings, "idle_timeout_seconds", 600)
            self.policy = RiskPolicy(horizon_seconds=max(default.horizon_seconds, default.history_size * idle))

    @property
    def loaded(self):
        return self._model is not None

    def _update_gauges(self):
        if self.metrics is not None:
            queued = max(0, self._in_flight - self._active)
            self.metrics.set_inference_gauges(self._active, queued)

    def warmup(self):
        """Eagerly load the frozen model and run a tiny dummy forward pass at startup."""
        try:
            model = self.model()
        except AppError:
            return False
        try:
            import torch
            from ml.cadence.model import Evidence, embed

            for modality, enc in model.models.items():
                cols = enc.center.shape[0]
                dummy = Evidence(torch.zeros((8, cols), dtype=torch.float32), 1.0, 1.0)
                embed(enc, [dummy])
            return True
        except Exception as exc:
            logger.warning("cadence_model_warmup_failed error_type=%s", type(exc).__name__)
            return False

    def model(self):
        if self._model is not None:
            return self._model
        with self._lock:
            if self._model is None and monotonic() >= self._retry_after:
                try:
                    import torch
                    from ml.cadence.model import load_model

                    torch.set_num_threads(1)
                    try:
                        torch.set_num_interop_threads(1)
                    except RuntimeError:
                        pass
                    self._model = load_model(self.settings.model_path)
                except Exception as exc:
                    self._retry_after = monotonic() + 30
                    logger.warning("cadence_model_unavailable error_type=%s", type(exc).__name__)
        if self._model is None:
            raise AppError("model_unavailable", "Behavioral checks are unavailable right now.", 503,
                           headers=_BUSY_HEADERS)
        return self._model

    def run(self, operation):
        model = self.model()
        with self._state_lock:
            if self._closed:
                raise AppError("model_unavailable", "Behavioral checks are unavailable right now.", 503,
                               headers=_BUSY_HEADERS)
            if self._in_flight >= self._max_in_flight:
                if self.metrics is not None:
                    self.metrics.record_inference("busy")
                raise AppError("scoring_busy", "Cadence is busy. It will try again shortly.", 503,
                               headers=_BUSY_HEADERS)
            self._in_flight += 1
            self._update_gauges()

        submitted_at = perf_counter()

        def _invoke():
            with self._state_lock:
                self._active += 1
                self._update_gauges()
            try:
                return operation(model)
            finally:
                with self._state_lock:
                    self._active -= 1
                    self._update_gauges()

        try:
            future = self.executor.submit(_invoke)
        except RuntimeError:
            with self._state_lock:
                self._in_flight -= 1
                self._update_gauges()
            if self.metrics is not None:
                self.metrics.record_inference("error")
            raise AppError("model_unavailable", "Behavioral checks are unavailable right now.", 503,
                           headers=_BUSY_HEADERS) from None

        def _release(_):
            with self._state_lock:
                self._in_flight -= 1
                self._update_gauges()

        future.add_done_callback(_release)
        try:
            result = future.result(timeout=self.settings.inference_timeout_ms / 1000)
        except FutureTimeout:
            future.cancel()
            if self.metrics is not None:
                self.metrics.record_inference("timeout", (perf_counter() - submitted_at) * 1000)
            raise AppError("scoring_timeout", "The behavioral check took too long. It will try again.", 503,
                           headers=_BUSY_HEADERS) from None
        except AppError:
            if self.metrics is not None:
                self.metrics.record_inference("error", (perf_counter() - submitted_at) * 1000)
            raise
        except Exception:
            if self.metrics is not None:
                self.metrics.record_inference("error", (perf_counter() - submitted_at) * 1000)
            raise
        if self.metrics is not None:
            self.metrics.record_inference("success", (perf_counter() - submitted_at) * 1000)
        return result

    def close(self):
        with self._state_lock:
            self._closed = True
        self.executor.shutdown(wait=False, cancel_futures=True)
