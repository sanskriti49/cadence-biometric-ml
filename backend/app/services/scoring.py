"""Run the frozen encoder off the event loop with bounded concurrency and a deadline."""
from concurrent.futures import ThreadPoolExecutor, TimeoutError as FutureTimeout
import logging
from pathlib import Path
from threading import BoundedSemaphore, Lock
from time import monotonic

from backend.app.errors import AppError

logger = logging.getLogger(__name__)


class ScoringService:
    def __init__(self, settings):
        self.settings = settings
        self.slots = BoundedSemaphore(settings.inference_slots)
        self.executor = ThreadPoolExecutor(max_workers=settings.inference_slots, thread_name_prefix="cadence-scoring")
        self._model = None
        self._lock = Lock()
        self._retry_after = 0.
        from ml.cadence.policy import RiskPolicy

        path = settings.policy_path
        self.policy = RiskPolicy.model_validate_json(Path(path).read_bytes()) if path else RiskPolicy()

    @property
    def loaded(self):
        return self._model is not None

    def model(self):
        if self._model is not None:
            return self._model
        with self._lock:
            if self._model is None and monotonic() >= self._retry_after:
                try:
                    import torch
                    from ml.cadence.model import load_model

                    torch.set_num_threads(1)
                    self._model = load_model(self.settings.model_path)
                except Exception as exc:  # noqa: BLE001 - reported as a structured 503
                    self._retry_after = monotonic() + 30
                    logger.warning("cadence_model_unavailable error_type=%s", type(exc).__name__)
        if self._model is None:
            raise AppError("model_unavailable", "Behavioral checks are unavailable right now.", 503)
        return self._model

    def run(self, operation):
        model = self.model()
        if not self.slots.acquire(blocking=False):
            raise AppError("scoring_busy", "Cadence is busy. It will try again shortly.", 503)
        try:
            future = self.executor.submit(operation, model)
        except RuntimeError:
            self.slots.release()
            raise AppError("model_unavailable", "Behavioral checks are unavailable right now.", 503) from None
        future.add_done_callback(lambda _: self.slots.release())
        try:
            return future.result(timeout=self.settings.inference_timeout_ms / 1000)
        except FutureTimeout:
            future.cancel()
            raise AppError("scoring_timeout", "The behavioral check took too long. It will try again.", 503) from None

    def close(self):
        self.executor.shutdown(wait=False, cancel_futures=True)
