"""In-process stand-ins for a psycopg connection pool, used by repository unit tests."""
from typing import Any, Dict, List, Optional, Tuple


class _FakeCursor:
    def __init__(self, rows: List[Tuple[Any, ...]]):
        self._rows = list(rows)
        self._index = 0

    def fetchone(self) -> Optional[Tuple[Any, ...]]:
        if self._index >= len(self._rows):
            return None
        row = self._rows[self._index]
        self._index += 1
        return row

    def fetchall(self) -> List[Tuple[Any, ...]]:
        return list(self._rows)


class _RecordedConnection:
    """A minimal connection that records statements and can be scripted."""

    def __init__(
        self,
        rows_for: Optional[Dict[str, List[Tuple[Any, ...]]]] = None,
        *,
        error_for: Optional[str] = None,
        error: Optional[BaseException] = None,
    ) -> None:
        self.calls: List[Tuple[str, Any]] = []
        self.commits = 0
        self._rows_for = rows_for or {}
        self._error_for = error_for
        self._error = error
        self.transactions = 0

    def transaction(self):
        return _FakeTransaction(self)

    def execute(self, statement: str, params: Optional[Tuple[Any, ...]] = None) -> _FakeCursor:
        self.calls.append((statement, params))
        if self._error_for == statement and self._error is not None:
            raise self._error
        return _FakeCursor(self._rows_for.get(statement, []))


class _FakeTransaction:
    def __init__(self, conn: _RecordedConnection) -> None:
        self.conn = conn

    def __enter__(self):
        self.conn.transactions += 1
        return self

    def __exit__(self, exc_type, exc_val, exc_tb) -> bool:
        if exc_type is None:
            self.conn.commits += 1
        return False


class _FakePool:
    """A pool whose connection() context manager tracks outstanding leases."""

    def __init__(self, conn: _RecordedConnection) -> None:
        self.conn = conn
        self.closed = False
        self.checked_out = 0

    def connection(self):
        return _ConnectionLease(self)

    def close(self) -> None:
        self.closed = True


class _ConnectionLease:
    def __init__(self, pool: _FakePool) -> None:
        self.pool = pool

    def __enter__(self):
        self.pool.checked_out += 1
        return self.pool.conn

    def __exit__(self, *exc) -> bool:
        self.pool.checked_out -= 1
        return False


