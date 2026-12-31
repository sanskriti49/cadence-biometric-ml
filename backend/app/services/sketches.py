"""Keeps recently used replay sketches decrypted in memory, so a check doesn't decrypt up to 132 of them again."""
from collections import OrderedDict
from random import choice
from threading import Lock
from time import monotonic

from backend.app.errors import AppError
from ml.cadence.liveness import parse_sketch, prepare_parsed_history

# Checks come every 15 seconds. After this long, a session has probably paused.
QUIET_SECONDS = 60
FORGET_SECONDS = 900


class SketchCache:
    """One entry per session: ``{sketch row id: parsed arrays}``, holding exactly what its last check used.

    A sketch row never changes, so its id is enough to recognise it. When space runs out, quiet
    sessions go first. If every session is busy, one goes at random: they take turns, so dropping
    the oldest would always drop the one about to be needed, and nobody's sketches would ever be found.
    """

    def __init__(self, max_entries, clock=monotonic):
        self._max = max(0, int(max_entries))
        self._clock = clock
        self._lock = Lock()
        self._sessions = OrderedDict()
        self._size = 0

    def held(self, scope):
        """What is cached for this session. Pass it back to ``prepare``, so an eviction in between does no harm."""
        with self._lock:
            entry = self._sessions.get(scope)
            return entry[1] if entry else {}

    def prepare(self, scope, ids, held, sealed, opener):
        """Return ``(prepared history, hits, misses)`` for ``ids``, decrypting only those not in ``held``."""
        parsed, hits, misses = {}, 0, 0
        for row_id in ids:
            arrays = held.get(row_id)
            if arrays is None:
                if row_id not in sealed:
                    continue
                misses += 1
                try:
                    arrays = parse_sketch(opener(sealed[row_id]))
                except AppError:
                    continue
            else:
                hits += 1
            parsed[row_id] = arrays
        self._store(scope, parsed)
        return (prepare_parsed_history(list(parsed.values())) if parsed else ()), hits, misses

    def _store(self, scope, parsed):
        with self._lock:
            self._drop(scope)
            now = self._clock()
            while self._sessions and now - self._oldest()[1] > FORGET_SECONDS:
                self._drop(self._oldest()[0])
            if not parsed or len(parsed) > self._max:
                return
            while self._size + len(parsed) > self._max:
                oldest, used_at = self._oldest()
                self._drop(oldest if now - used_at > QUIET_SECONDS else choice(list(self._sessions)))
            self._sessions[scope] = (now, parsed)
            self._size += len(parsed)

    def _oldest(self):
        scope = next(iter(self._sessions))
        return scope, self._sessions[scope][0]

    def _drop(self, scope):
        entry = self._sessions.pop(scope, None)
        if entry:
            self._size -= len(entry[1])

    def evict_user(self, prefix):
        with self._lock:
            for scope in [scope for scope in self._sessions if scope.startswith(prefix)]:
                self._drop(scope)
