"""SQLite storage. One row per date, metric and source."""

import os
import sqlite3
from contextlib import closing
from datetime import UTC, datetime
from pathlib import Path

from .validation import Row

SCHEMA = """
CREATE TABLE IF NOT EXISTS daily_health (
    date   TEXT NOT NULL,
    metric TEXT NOT NULL,
    source TEXT NOT NULL,
    value  REAL NOT NULL,
    PRIMARY KEY (date, metric, source)
);
CREATE TABLE IF NOT EXISTS receiver_meta (
    key   TEXT PRIMARY KEY,
    value TEXT NOT NULL
);
"""


class Storage:
    """Opens a short-lived connection per call, so it is safe to use from several threads."""

    def __init__(self, path: Path) -> None:
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        if not self.path.exists():
            # Create the file readable by the owner only, before SQLite opens it.
            os.close(os.open(self.path, os.O_CREAT | os.O_RDWR, 0o600))
        with closing(self._connect()) as db, db:
            db.executescript(SCHEMA)

    def _connect(self) -> sqlite3.Connection:
        return sqlite3.connect(self.path, timeout=10)

    def upsert(self, rows: list[Row]) -> int:
        """Insert rows; a row with the same date, metric and source is replaced."""
        now = datetime.now(UTC).isoformat(timespec="seconds")
        with closing(self._connect()) as db, db:
            db.executemany(
                "INSERT INTO daily_health (date, metric, source, value) VALUES (?, ?, ?, ?) "
                "ON CONFLICT (date, metric, source) DO UPDATE SET value = excluded.value",
                [(row.date, row.metric, row.source, row.value) for row in rows],
            )
            db.execute(
                "INSERT INTO receiver_meta (key, value) VALUES ('last_received_at', ?) "
                "ON CONFLICT (key) DO UPDATE SET value = excluded.value",
                (now,),
            )
        return len(rows)

    def status(self) -> dict[str, object]:
        """Counts and date range only. No health values."""
        with closing(self._connect()) as db:
            rows, days, first, last = db.execute(
                "SELECT COUNT(*), COUNT(DISTINCT date), MIN(date), MAX(date) FROM daily_health"
            ).fetchone()
            received = db.execute(
                "SELECT value FROM receiver_meta WHERE key = 'last_received_at'"
            ).fetchone()
        return {
            "rows": rows,
            "days": days,
            "first_date": first,
            "last_date": last,
            "last_received_at": received[0] if received else None,
        }
