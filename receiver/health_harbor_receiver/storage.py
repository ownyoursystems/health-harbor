"""SQLite storage for the daily totals.

Encrypted format: one record per date and source. The record holds every metric of that day as
JSON, sealed with AES-256-GCM, so metric names and values are both hidden. The date and the
source stay readable, because a later upload for the same day has to find its record.

Plain format: one row per date, metric and source. It is what older versions wrote. It is still
read and written until the owner converts the file with the encrypt command.
"""

import json
import secrets
import sqlite3
from contextlib import closing
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from urllib.parse import quote

from cryptography.exceptions import InvalidTag
from cryptography.hazmat.primitives.ciphers.aead import AESGCM

from .keys import KeyMissingError, KeySource, WrongKeyError, obtain
from .private_files import prepare
from .validation import Row

FORMAT_PLAIN = "plain"
FORMAT_ENCRYPTED = "encrypted-v1"
# First line of the associated data. A change of the record layout gets a new value.
RECORD_VERSION = "health-harbor-store-v1"
NONCE_BYTES = 12
# Records are padded to a multiple of this, so their size shows less about how many metrics
# a day has.
PAD_BYTES = 1024

PLAIN_SCHEMA = """
CREATE TABLE IF NOT EXISTS daily_health (
    date   TEXT NOT NULL,
    metric TEXT NOT NULL,
    source TEXT NOT NULL,
    value  REAL NOT NULL,
    PRIMARY KEY (date, metric, source)
);
"""
META_SCHEMA = """
CREATE TABLE IF NOT EXISTS receiver_meta (
    key   TEXT PRIMARY KEY,
    value TEXT NOT NULL
);
"""
ENCRYPTED_SCHEMA = """
CREATE TABLE IF NOT EXISTS daily_health_sealed (
    date       TEXT NOT NULL,
    source     TEXT NOT NULL,
    nonce      BLOB NOT NULL,
    ciphertext BLOB NOT NULL,
    PRIMARY KEY (date, source)
);
"""


class StorageError(Exception):
    """The database cannot be used as asked. The message is for the person at the computer."""


class DatabaseMissingError(StorageError):
    """There is no Health Harbor database at the path."""


class RecordError(StorageError):
    """A stored record failed its integrity check."""


@dataclass(frozen=True)
class Conversion:
    days: int
    values: int
    key_created: bool


class Sealer:
    """Encrypts and opens records with one key."""

    def __init__(self, key: bytes) -> None:
        self._aead = AESGCM(key)

    def seal(self, date: str, source: str, metrics: dict[str, float]) -> tuple[bytes, bytes]:
        text = json.dumps(metrics, sort_keys=True, separators=(",", ":")).encode()
        # Trailing spaces are valid JSON, so the padding needs no length field.
        text += b" " * (-len(text) % PAD_BYTES)
        nonce = secrets.token_bytes(NONCE_BYTES)
        return nonce, self._aead.encrypt(nonce, text, _associated(date, source))

    def open(self, date: str, source: str, nonce: bytes, ciphertext: bytes) -> dict[str, float]:
        """The metrics of a record. Fails if it was changed or moved to another day or source."""
        try:
            metrics = json.loads(self._aead.decrypt(nonce, ciphertext, _associated(date, source)))
        except (InvalidTag, ValueError) as error:
            raise RecordError(
                f"The stored record for {date} ({source}) failed its integrity check: "
                "it was changed, damaged or moved from another day."
            ) from error
        return {name: float(value) for name, value in metrics.items()}

    def key_check(self) -> str:
        """A sealed constant, stored next to the data, that tells a wrong key from a right one."""
        nonce = secrets.token_bytes(NONCE_BYTES)
        return (nonce + self._aead.encrypt(nonce, b"", _KEY_CHECK)).hex()

    def matches(self, check: str) -> bool:
        try:
            raw = bytes.fromhex(check)
            self._aead.decrypt(raw[:NONCE_BYTES], raw[NONCE_BYTES:], _KEY_CHECK)
        except (InvalidTag, ValueError):
            return False
        return True


_KEY_CHECK = f"{RECORD_VERSION}\nkey-check".encode()


def _associated(date: str, source: str) -> bytes:
    return f"{RECORD_VERSION}\n{date}\n{source}".encode()


def _tables(db: sqlite3.Connection) -> set[str]:
    return {name for (name,) in db.execute("SELECT name FROM sqlite_master WHERE type = 'table'")}


def _meta(db: sqlite3.Connection, key: str) -> str | None:
    row = db.execute("SELECT value FROM receiver_meta WHERE key = ?", (key,)).fetchone()
    return row[0] if row else None


def _set_meta(db: sqlite3.Connection, key: str, value: str) -> None:
    db.execute(
        "INSERT INTO receiver_meta (key, value) VALUES (?, ?) "
        "ON CONFLICT (key) DO UPDATE SET value = excluded.value",
        (key, value),
    )


def _format(db: sqlite3.Connection) -> str | None:
    """The format of an existing database, or None when the file holds no Health Harbor tables."""
    tables = _tables(db)
    if "receiver_meta" in tables and _meta(db, "storage_format") == FORMAT_ENCRYPTED:
        return FORMAT_ENCRYPTED
    return FORMAT_PLAIN if "daily_health" in tables else None


def _group(rows: list[Row]) -> dict[tuple[str, str], dict[str, float]]:
    days: dict[tuple[str, str], dict[str, float]] = {}
    for row in rows:
        days.setdefault((row.date, row.source), {})[row.metric] = row.value
    return days


class Storage:
    """Opens a short-lived connection per call, so it is safe to use from several threads.

    A new database is encrypted when a key source is given. An existing one keeps its format.
    With readonly set nothing is created or changed, not even file modes.
    """

    lock_timeout = 10.0

    def __init__(self, path: Path, keys: KeySource | None = None, readonly: bool = False) -> None:
        self.path = Path(path)
        self.readonly = readonly
        self._sealer: Sealer | None = None
        if readonly:
            if not self.path.is_file():
                raise DatabaseMissingError(f"There is no database at {self.path}.")
        else:
            prepare(self.path)
        try:
            with closing(self._connect()) as db:
                found = _format(db)
                if found is None and readonly:
                    raise DatabaseMissingError(f"{self.path} is not a Health Harbor database.")
                if found is None and keys is not None:
                    self._create_encrypted(db, keys)
                elif found == FORMAT_ENCRYPTED:
                    self._unlock(db, keys)
                elif not readonly:
                    with db:
                        db.executescript(PLAIN_SCHEMA + META_SCHEMA)
        except sqlite3.DatabaseError as error:
            if readonly:
                raise DatabaseMissingError(
                    f"{self.path} cannot be read as a Health Harbor database."
                ) from error
            raise
        self.format = FORMAT_ENCRYPTED if self._sealer else FORMAT_PLAIN

    def _connect(self) -> sqlite3.Connection:
        if self.readonly:
            address = f"file:{quote(str(self.path.resolve()))}?mode=ro"
            return sqlite3.connect(address, uri=True, timeout=self.lock_timeout)
        # isolation_level=None: transactions are opened by hand with BEGIN IMMEDIATE.
        return sqlite3.connect(self.path, timeout=self.lock_timeout, isolation_level=None)

    def _create_encrypted(self, db: sqlite3.Connection, keys: KeySource) -> None:
        key_id = secrets.token_hex(16)
        # The key is in place before the database refers to it.
        key, _ = obtain(keys, key_id)
        self._sealer = Sealer(key)
        db.execute("BEGIN IMMEDIATE")
        # execute, not executescript: that one would commit the open transaction first.
        db.execute(META_SCHEMA)
        db.execute(ENCRYPTED_SCHEMA)
        _set_meta(db, "storage_format", FORMAT_ENCRYPTED)
        _set_meta(db, "key_id", key_id)
        _set_meta(db, "key_check", self._sealer.key_check())
        db.execute("COMMIT")

    def _unlock(self, db: sqlite3.Connection, keys: KeySource | None) -> None:
        if keys is None:
            raise KeyMissingError(f"{self.path} is encrypted and no key source was given.")
        sealer = Sealer(keys.load(_meta(db, "key_id") or ""))
        if not sealer.matches(_meta(db, "key_check") or ""):
            raise WrongKeyError(
                f"The key from {keys.describe()} does not open {self.path}. "
                "It is the key of another database, or the file was changed."
            )
        self._sealer = sealer

    def upsert(self, rows: list[Row]) -> int:
        """Insert rows; a row with the same date, metric and source is replaced."""
        now = datetime.now(UTC).isoformat(timespec="seconds")
        with closing(self._connect()) as db:
            db.execute("BEGIN IMMEDIATE")
            try:
                if self._sealer:
                    self._upsert_sealed(db, rows)
                else:
                    db.executemany(
                        "INSERT INTO daily_health (date, metric, source, value) "
                        "VALUES (?, ?, ?, ?) "
                        "ON CONFLICT (date, metric, source) DO UPDATE SET value = excluded.value",
                        [(row.date, row.metric, row.source, row.value) for row in rows],
                    )
                _set_meta(db, "last_received_at", now)
            except BaseException:
                db.execute("ROLLBACK")
                raise
            db.execute("COMMIT")
        return len(rows)

    def _upsert_sealed(self, db: sqlite3.Connection, rows: list[Row]) -> None:
        assert self._sealer
        for (day, source), metrics in _group(rows).items():
            stored = db.execute(
                "SELECT nonce, ciphertext FROM daily_health_sealed WHERE date = ? AND source = ?",
                (day, source),
            ).fetchone()
            # Metrics that this upload does not mention keep their stored value.
            merged = (self._sealer.open(day, source, *stored) if stored else {}) | metrics
            nonce, ciphertext = self._sealer.seal(day, source, merged)
            db.execute(
                "INSERT INTO daily_health_sealed (date, source, nonce, ciphertext) "
                "VALUES (?, ?, ?, ?) ON CONFLICT (date, source) DO UPDATE SET "
                "nonce = excluded.nonce, ciphertext = excluded.ciphertext",
                (day, source, nonce, ciphertext),
            )

    def read(self, first: str | None = None, last: str | None = None) -> list[Row]:
        """Stored values from first to last date, both included, by date, metric and source."""
        table = "daily_health_sealed" if self._sealer else "daily_health"
        columns = "nonce, ciphertext" if self._sealer else "metric, value"
        query = (
            f"SELECT date, source, {columns} FROM {table} "  # noqa: S608 (fixed names)
            "WHERE (?1 IS NULL OR date >= ?1) AND (?2 IS NULL OR date <= ?2)"
        )
        with closing(self._connect()) as db:
            found = db.execute(query, (first, last)).fetchall()
        if self._sealer:
            rows = [
                Row(day, metric, source, value)
                for day, source, nonce, ciphertext in found
                for metric, value in self._sealer.open(day, source, nonce, ciphertext).items()
            ]
        else:
            rows = [Row(day, metric, source, value) for day, source, metric, value in found]
        return sorted(rows, key=lambda row: (row.date, row.metric, row.source))

    def status(self) -> dict[str, object]:
        """Counts and date range only. No health values."""
        table = "daily_health_sealed" if self._sealer else "daily_health"
        with closing(self._connect()) as db:
            query = f"SELECT COUNT(*), COUNT(DISTINCT date), MIN(date), MAX(date) FROM {table}"  # noqa: S608
            rows, days, first, last = db.execute(query).fetchone()
            received = _meta(db, "last_received_at")
        if self._sealer:
            rows = len(self.read())
        return {
            "rows": rows,
            "days": days,
            "first_date": first,
            "last_date": last,
            "last_received_at": received,
        }


def encrypt_database(path: Path, keys: KeySource) -> Conversion | None:
    """Convert a plain database in place. Returns None when it is encrypted already.

    Everything happens in one transaction: the sealed records are written, read back and
    compared with the plain values, and only then is the plain table dropped. A failure at any
    point leaves the plain database as it was.
    """
    path = Path(path)
    if not path.is_file():
        raise DatabaseMissingError(f"There is no database at {path}.")
    prepare(path)
    key_id = secrets.token_hex(16)
    key_created = False
    with closing(sqlite3.connect(path, timeout=Storage.lock_timeout, isolation_level=None)) as db:
        found = _format(db)
        if found == FORMAT_ENCRYPTED:
            return None
        if found is None:
            raise DatabaseMissingError(f"{path} is not a Health Harbor database.")
        key, key_created = obtain(keys, key_id)
        sealer = Sealer(key)
        # Freed pages are overwritten with zeros instead of being left as they are.
        db.execute("PRAGMA secure_delete = ON")
        db.execute("BEGIN IMMEDIATE")
        try:
            plain = [
                Row(*row)
                for row in db.execute("SELECT date, metric, source, value FROM daily_health")
            ]
            days = _group(plain)
            db.execute(META_SCHEMA)
            db.execute(ENCRYPTED_SCHEMA)
            db.execute("DELETE FROM daily_health_sealed")
            for (day, source), metrics in days.items():
                db.execute(
                    "INSERT INTO daily_health_sealed (date, source, nonce, ciphertext) "
                    "VALUES (?, ?, ?, ?)",
                    (day, source, *sealer.seal(day, source, metrics)),
                )
            sealed = {
                (day, source): sealer.open(day, source, nonce, ciphertext)
                for day, source, nonce, ciphertext in db.execute(
                    "SELECT date, source, nonce, ciphertext FROM daily_health_sealed"
                )
            }
            if sealed != days or sum(len(metrics) for metrics in sealed.values()) != len(plain):
                raise StorageError(
                    "The encrypted copy does not match the stored values. Nothing was changed."
                )
            _set_meta(db, "storage_format", FORMAT_ENCRYPTED)
            _set_meta(db, "key_id", key_id)
            _set_meta(db, "key_check", sealer.key_check())
            db.execute("DROP TABLE daily_health")
            db.execute("COMMIT")
        except BaseException:
            if db.in_transaction:
                db.execute("ROLLBACK")
            if key_created:
                keys.forget(key_id)
            raise
        # Rebuild the file, so no page of it still holds plain values.
        db.execute("PRAGMA wal_checkpoint(TRUNCATE)")
        db.execute("VACUUM")
    return Conversion(len(days), len(plain), key_created)
