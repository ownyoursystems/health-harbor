"""Encrypted storage, key sources, conversion and the export command.

Temporary databases and key files only. The keychain is replaced by a stand-in, except in one
test that runs only when HEALTH_HARBOR_TEST_KEYCHAIN is set and uses an item of its own.
"""

import contextlib
import io
import os
import secrets
import sqlite3
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from health_harbor_receiver import __main__ as cli
from health_harbor_receiver.keys import (
    SECURITY_NOT_FOUND,
    Keychain,
    KeyFile,
    KeyMissingError,
    KeyUnavailableError,
    NoKeySource,
    WrongKeyError,
)
from health_harbor_receiver.storage import (
    FORMAT_ENCRYPTED,
    FORMAT_PLAIN,
    PAD_BYTES,
    DatabaseMissingError,
    RecordError,
    Storage,
    encrypt_database,
)
from health_harbor_receiver.validation import Row

from .test_limits import RawClientCase

ROWS = [
    Row("2026-03-08", "steps", "apple_health", 8124.0),
    Row("2026-03-08", "hrv_sdnn_ms", "apple_health", 41.9),
    Row("2026-03-09", "steps", "apple_health", 5000.0),
    Row("2026-03-09", "steps", "other_tracker", 5100.0),
    Row("2026-03-10", "sleep_total_min", "apple_health", 431.0),
]
BY_DATE = sorted(ROWS, key=lambda row: (row.date, row.metric, row.source))


class MemoryKeys:
    """A key source that lives in the test."""

    def __init__(self) -> None:
        self.keys: dict[str, bytes] = {}

    def describe(self) -> str:
        return "the test"

    def load(self, key_id: str) -> bytes:
        if key_id not in self.keys:
            raise KeyMissingError("no key")
        return self.keys[key_id]

    def create(self, key_id: str) -> bytes:
        self.keys[key_id] = secrets.token_bytes(32)
        return self.keys[key_id]

    def forget(self, key_id: str) -> None:
        self.keys.pop(key_id, None)


class FakeSecurity:
    """Stands in for /usr/bin/security: keeps items in memory and records every call."""

    def __init__(self) -> None:
        self.items: dict[tuple[str, str], str] = {}
        self.calls: list[list[str]] = []
        self.locked = False

    def __call__(self, command: list[str], **options: object) -> subprocess.CompletedProcess:
        self.calls.append(command)
        arguments = command[1:]
        if arguments == ["-i"]:
            arguments = str(options["input"]).split()
        if self.locked:
            return subprocess.CompletedProcess(command, 36, "", "User interaction is not allowed.")
        name = (arguments[arguments.index("-s") + 1], arguments[arguments.index("-a") + 1])
        if arguments[0] == "add-generic-password":
            if name in self.items:
                return subprocess.CompletedProcess(command, 45, "", "already exists")
            self.items[name] = arguments[arguments.index("-w") + 1]
        elif name not in self.items:
            return subprocess.CompletedProcess(command, SECURITY_NOT_FOUND, "", "not found")
        elif arguments[0] == "delete-generic-password":
            del self.items[name]
        else:
            return subprocess.CompletedProcess(command, 0, self.items[name] + "\n", "")
        return subprocess.CompletedProcess(command, 0, "", "")


class Case(unittest.TestCase):
    def setUp(self) -> None:
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.folder = Path(folder.name)
        self.db = self.folder / "data" / "health.db"
        self.keys = MemoryKeys()

    def raw(self, query: str, *values: object) -> list[tuple]:
        with contextlib.closing(sqlite3.connect(self.db)) as db, db:
            return db.execute(query, values).fetchall()

    def file_bytes(self) -> bytes:
        return b"".join(path.read_bytes() for path in self.db.parent.iterdir())

    def make_plain(self) -> Storage:
        storage = Storage(self.db)
        storage.upsert(ROWS)
        return storage


class EncryptedStorageTests(Case):
    def test_new_database_is_encrypted_and_reads_back(self) -> None:
        storage = Storage(self.db, self.keys)
        self.assertEqual(storage.format, FORMAT_ENCRYPTED)
        storage.upsert(ROWS)
        self.assertEqual(Storage(self.db, self.keys).read(), BY_DATE)
        self.assertEqual(len(self.keys.keys), 1)

    def test_file_shows_dates_and_sources_but_no_metric_names_or_values(self) -> None:
        Storage(self.db, self.keys).upsert(ROWS)
        tables = {name for (name,) in self.raw("SELECT name FROM sqlite_master")}
        self.assertNotIn("daily_health", tables)
        self.assertEqual(
            self.raw("SELECT date, source FROM daily_health_sealed ORDER BY date, source"),
            [
                ("2026-03-08", "apple_health"),
                ("2026-03-09", "apple_health"),
                ("2026-03-09", "other_tracker"),
                ("2026-03-10", "apple_health"),
            ],
        )
        content = self.file_bytes()
        for hidden in [b"steps", b"hrv_sdnn_ms", b"sleep_total_min", b"8124", b"41.9"]:
            self.assertNotIn(hidden, content)
        key = next(iter(self.keys.keys.values()))
        self.assertNotIn(key, content)
        self.assertNotIn(key.hex().encode(), content)

    def test_records_have_one_size_whatever_the_number_of_metrics(self) -> None:
        Storage(self.db, self.keys).upsert(ROWS)
        sizes = {size for (size,) in self.raw("SELECT LENGTH(ciphertext) FROM daily_health_sealed")}
        self.assertEqual(sizes, {PAD_BYTES + 16})

    def test_upload_replaces_given_metrics_and_keeps_the_others(self) -> None:
        storage = Storage(self.db, self.keys)
        storage.upsert(ROWS)
        before = self.raw("SELECT nonce FROM daily_health_sealed WHERE date = '2026-03-08'")
        storage.upsert([Row("2026-03-08", "steps", "apple_health", 9000.0)])
        day = [row for row in storage.read("2026-03-08", "2026-03-08")]
        self.assertEqual(
            [(row.metric, row.value) for row in day], [("hrv_sdnn_ms", 41.9), ("steps", 9000.0)]
        )
        # Every write gets a fresh nonce.
        after = self.raw("SELECT nonce FROM daily_health_sealed WHERE date = '2026-03-08'")
        self.assertNotEqual(before, after)

    def test_read_by_date_range_is_inclusive(self) -> None:
        storage = Storage(self.db, self.keys)
        storage.upsert(ROWS)
        self.assertEqual(
            [row.date for row in storage.read("2026-03-09", "2026-03-09")], ["2026-03-09"] * 2
        )
        self.assertEqual(len(storage.read(first="2026-03-09")), 3)
        self.assertEqual(len(storage.read(last="2026-03-08")), 2)
        self.assertEqual(storage.read("2027-01-01"), [])

    def test_status_counts_values_without_showing_them(self) -> None:
        storage = Storage(self.db, self.keys)
        storage.upsert(ROWS)
        status = storage.status()
        self.assertEqual(
            (status["rows"], status["days"], status["first_date"], status["last_date"]),
            (5, 3, "2026-03-08", "2026-03-10"),
        )

    def test_without_a_key_source_a_new_database_stays_plain(self) -> None:
        self.assertEqual(self.make_plain().format, FORMAT_PLAIN)
        self.assertEqual(Storage(self.db, self.keys).format, FORMAT_PLAIN)
        self.assertEqual(self.keys.keys, {})


class FailureTests(Case):
    def setUp(self) -> None:
        super().setUp()
        self.storage = Storage(self.db, self.keys)
        self.storage.upsert(ROWS)

    def test_missing_key(self) -> None:
        self.keys.keys.clear()
        with self.assertRaises(KeyMissingError):
            Storage(self.db, self.keys)
        with self.assertRaises(KeyMissingError):
            Storage(self.db)

    def test_wrong_key(self) -> None:
        for key_id in self.keys.keys:
            self.keys.keys[key_id] = secrets.token_bytes(32)
        with self.assertRaises(WrongKeyError) as caught:
            Storage(self.db, self.keys)
        self.assertIn("does not open", str(caught.exception))

    def test_wrong_key_is_noticed_in_an_empty_database(self) -> None:
        other = self.folder / "data" / "empty.db"
        keys = MemoryKeys()
        Storage(other, keys)
        keys.keys = {key_id: secrets.token_bytes(32) for key_id in keys.keys}
        with self.assertRaises(WrongKeyError):
            Storage(other, keys)

    def test_tampered_record(self) -> None:
        (ciphertext,) = self.raw(
            "SELECT ciphertext FROM daily_health_sealed WHERE date = '2026-03-10'"
        )[0]
        changed = bytes([ciphertext[0] ^ 1]) + ciphertext[1:]
        self.raw("UPDATE daily_health_sealed SET ciphertext = ? WHERE date = '2026-03-10'", changed)
        with self.assertRaises(RecordError) as caught:
            self.storage.read()
        self.assertIn("2026-03-10", str(caught.exception))
        # Other days are still readable, and an upload for the damaged day is refused, not merged.
        self.assertEqual(len(self.storage.read(last="2026-03-09")), 4)
        with self.assertRaises(RecordError):
            self.storage.upsert([Row("2026-03-10", "steps", "apple_health", 1.0)])

    def test_record_moved_to_another_date_or_source(self) -> None:
        where = "WHERE date = '2026-03-10'"
        for change, back in [
            ("date = '2026-03-11'", "date = '2026-03-10' WHERE date = '2026-03-11'"),
            ("source = 'moved'", "source = 'apple_health' WHERE source = 'moved'"),
        ]:
            with self.subTest(change=change):
                self.raw(f"UPDATE daily_health_sealed SET {change} {where}")  # noqa: S608
                with self.assertRaises(RecordError):
                    self.storage.read()
                self.raw(f"UPDATE daily_health_sealed SET {back}")  # noqa: S608
                self.assertEqual(len(self.storage.read()), 5)

    def test_records_swapped_between_two_days(self) -> None:
        first, second = self.raw(
            "SELECT nonce, ciphertext FROM daily_health_sealed "
            "WHERE source = 'apple_health' AND date IN ('2026-03-08', '2026-03-09') ORDER BY date"
        )
        swap = (
            "UPDATE daily_health_sealed SET nonce = ?, ciphertext = ? "
            "WHERE date = ? AND source = 'apple_health'"
        )
        self.raw(swap, *second, "2026-03-08")
        self.raw(swap, *first, "2026-03-09")
        with self.assertRaises(RecordError):
            self.storage.read()


class KeyFileTests(Case):
    def setUp(self) -> None:
        super().setUp()
        self.key_path = self.folder / "keys" / "harbor.key"
        self.key_path.parent.mkdir()
        self.source = KeyFile(self.key_path, self.db)

    def test_key_file_is_created_private_and_used_again(self) -> None:
        Storage(self.db, self.source).upsert(ROWS)
        self.assertEqual(self.key_path.stat().st_mode & 0o777, 0o600)
        self.assertRegex(self.key_path.read_text(), r"\A[0-9a-f]{64}\n\Z")
        self.assertEqual(Storage(self.db, self.source).read(), BY_DATE)

    def test_key_file_open_to_others_is_refused(self) -> None:
        Storage(self.db, self.source)
        for mode in (0o644, 0o640, 0o604):
            self.key_path.chmod(mode)
            with self.subTest(mode=oct(mode)), self.assertRaises(KeyUnavailableError) as caught:
                Storage(self.db, self.source)
            self.assertIn("0600", str(caught.exception))

    def test_key_file_in_the_database_folder_is_refused(self) -> None:
        beside = KeyFile(self.db.parent / "harbor.key", self.db)
        with self.assertRaises(KeyUnavailableError) as caught:
            Storage(self.db, beside)
        self.assertIn("same folder", str(caught.exception))
        self.assertFalse((self.db.parent / "harbor.key").exists())

    def test_missing_or_damaged_key_file(self) -> None:
        Storage(self.db, self.source)
        text = self.key_path.read_text()
        self.key_path.write_text("not a key\n")
        with self.assertRaises(KeyUnavailableError):
            Storage(self.db, self.source)
        self.key_path.unlink()
        with self.assertRaises(KeyMissingError):
            Storage(self.db, self.source)
        self.key_path.write_text(text)
        self.key_path.chmod(0o600)
        self.assertEqual(Storage(self.db, self.source).format, FORMAT_ENCRYPTED)

    def test_no_key_source_refuses_a_new_database_but_opens_a_plain_one(self) -> None:
        with self.assertRaises(KeyUnavailableError) as caught:
            Storage(self.db, NoKeySource())
        self.assertIn("--key-file", str(caught.exception))
        other = self.folder / "plain" / "health.db"
        Storage(other).upsert(ROWS)
        self.assertEqual(Storage(other, NoKeySource()).read(), BY_DATE)


class KeychainTests(Case):
    def setUp(self) -> None:
        super().setUp()
        self.security = FakeSecurity()
        self.source = Keychain(service="health-harbor-test", run=self.security)

    def test_key_is_stored_under_the_database_id_and_never_on_the_command_line(self) -> None:
        Storage(self.db, self.source).upsert(ROWS)
        ((service, account), key_text) = next(iter(self.security.items.items()))
        key_id = self.raw("SELECT value FROM receiver_meta WHERE key = 'key_id'")[0][0]
        self.assertEqual((service, account), ("health-harbor-test", f"db-{key_id}"))
        for call in self.security.calls:
            self.assertNotIn(key_text, " ".join(call))
        self.assertEqual(Storage(self.db, self.source).read(), BY_DATE)

    def test_two_databases_get_two_keys_and_a_moved_database_keeps_its_key(self) -> None:
        Storage(self.db, self.source).upsert(ROWS)
        Storage(self.folder / "second" / "health.db", self.source)
        self.assertEqual(len(set(self.security.items.values())), 2)
        moved = self.folder / "elsewhere"
        self.db.parent.rename(moved)
        self.assertEqual(Storage(moved / "health.db", self.source).read(), BY_DATE)

    def test_item_that_was_deleted(self) -> None:
        Storage(self.db, self.source)
        self.security.items.clear()
        with self.assertRaises(KeyMissingError) as caught:
            Storage(self.db, self.source)
        self.assertIn("login keychain", str(caught.exception))

    def test_locked_or_unavailable_keychain(self) -> None:
        Storage(self.db, self.source)
        self.security.locked = True
        with self.assertRaises(KeyUnavailableError) as caught:
            Storage(self.db, self.source)
        self.assertIn("User interaction is not allowed", str(caught.exception))
        # A new database gets no tables when its key cannot be stored.
        new = self.folder / "new" / "health.db"
        with self.assertRaises(KeyUnavailableError):
            Storage(new, self.source)
        with contextlib.closing(sqlite3.connect(new)) as db:
            self.assertEqual(db.execute("SELECT name FROM sqlite_master").fetchall(), [])

    def test_tool_that_cannot_be_started_or_does_not_answer(self) -> None:
        for error in (FileNotFoundError(), subprocess.TimeoutExpired("security", 1)):
            source = Keychain(run=mock.Mock(side_effect=error))
            with self.subTest(error=error), self.assertRaises(KeyUnavailableError):
                source.load("0" * 32)

    def test_an_existing_item_is_never_replaced(self) -> None:
        key = self.source.create("a" * 32)
        with self.assertRaises(KeyUnavailableError):
            self.source.create("a" * 32)
        self.assertEqual(self.source.load("a" * 32), key)

    @unittest.skipUnless(
        sys.platform == "darwin" and os.environ.get("HEALTH_HARBOR_TEST_KEYCHAIN"),
        "set HEALTH_HARBOR_TEST_KEYCHAIN=1 on macOS to use the real login keychain",
    )
    def test_real_login_keychain_with_an_item_of_its_own(self) -> None:
        source = Keychain(service="health-harbor-selftest")
        key_id = secrets.token_hex(16)
        self.addCleanup(source.forget, key_id)
        with self.assertRaises(KeyMissingError):
            source.load(key_id)
        key = source.create(key_id)
        self.assertEqual(source.load(key_id), key)
        with self.assertRaises(KeyUnavailableError):
            source.create(key_id)
        source.forget(key_id)
        with self.assertRaises(KeyMissingError):
            source.load(key_id)


class ConversionTests(Case):
    def test_plain_database_is_converted_with_equal_values(self) -> None:
        plain = self.make_plain()
        before = plain.read()
        status = plain.status()
        done = encrypt_database(self.db, self.keys)
        self.assertEqual((done.days, done.values, done.key_created), (4, 5, True))
        converted = Storage(self.db, self.keys)
        self.assertEqual(converted.format, FORMAT_ENCRYPTED)
        self.assertEqual(converted.read(), before)
        self.assertEqual(converted.status(), status)

    def test_no_plain_value_is_left_in_the_file_or_beside_it(self) -> None:
        self.make_plain()
        self.assertIn(b"hrv_sdnn_ms", self.file_bytes())
        encrypt_database(self.db, self.keys)
        self.assertEqual([path.name for path in self.db.parent.iterdir()], ["health.db"])
        content = self.file_bytes()
        for hidden in [b"steps", b"hrv_sdnn_ms", b"sleep_total_min"]:
            self.assertNotIn(hidden, content)
        tables = {name for (name,) in self.raw("SELECT name FROM sqlite_master")}
        self.assertNotIn("daily_health", tables)

    def test_database_in_wal_mode_leaves_no_plain_sidecar(self) -> None:
        self.make_plain()
        self.raw("PRAGMA journal_mode = WAL")
        self.raw("INSERT INTO daily_health VALUES ('2026-03-11', 'steps', 'apple_health', 77)")
        encrypt_database(self.db, self.keys)
        self.assertNotIn(b"steps", self.file_bytes())
        self.assertEqual(len(Storage(self.db, self.keys).read()), 6)

    def test_converting_twice_changes_nothing(self) -> None:
        self.make_plain()
        encrypt_database(self.db, self.keys)
        content = self.db.read_bytes()
        self.assertIsNone(encrypt_database(self.db, self.keys))
        self.assertEqual(self.db.read_bytes(), content)
        self.assertEqual(len(self.keys.keys), 1)

    def test_failed_check_leaves_the_plain_database_and_no_key(self) -> None:
        plain = self.make_plain()
        with (
            mock.patch("health_harbor_receiver.storage.Sealer.open", return_value={"steps": 1.0}),
            self.assertRaises(Exception) as caught,
        ):
            encrypt_database(self.db, self.keys)
        self.assertIn("Nothing was changed", str(caught.exception))
        self.assertEqual(Storage(self.db, self.keys).format, FORMAT_PLAIN)
        self.assertEqual(plain.read(), BY_DATE)
        self.assertEqual(self.keys.keys, {})

    def test_key_source_failure_leaves_the_plain_database(self) -> None:
        plain = self.make_plain()
        with self.assertRaises(KeyUnavailableError):
            encrypt_database(self.db, NoKeySource())
        self.assertEqual(plain.read(), BY_DATE)

    def test_missing_or_foreign_file(self) -> None:
        with self.assertRaises(DatabaseMissingError):
            encrypt_database(self.folder / "data" / "absent.db", self.keys)
        self.db.parent.mkdir(mode=0o700)
        self.raw("CREATE TABLE other (x)")
        with self.assertRaises(DatabaseMissingError):
            encrypt_database(self.db, self.keys)

    def test_plain_database_keeps_working_until_it_is_converted(self) -> None:
        plain = Storage(self.db, self.keys)
        self.assertEqual(plain.format, FORMAT_ENCRYPTED)
        other = self.folder / "old" / "health.db"
        Storage(other).upsert(ROWS)
        still_plain = Storage(other, self.keys)
        still_plain.upsert([Row("2026-03-11", "steps", "apple_health", 1.0)])
        self.assertEqual((still_plain.format, len(still_plain.read())), (FORMAT_PLAIN, 6))


class CommandTests(Case):
    def setUp(self) -> None:
        super().setUp()
        self.key_path = self.folder / "keys" / "harbor.key"
        self.key_path.parent.mkdir()

    def run_command(self, *argv: str, key: bool = True) -> tuple[int, str, str]:
        out, err = io.StringIO(), io.StringIO()
        options = ["--key-file", str(self.key_path)] if key else []
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            try:
                code = cli.main([*argv, "--db", str(self.db), *options])
            except SystemExit as error:
                code = int(error.code or 0)
        return code, out.getvalue(), err.getvalue()

    def source(self) -> KeyFile:
        return KeyFile(self.key_path, self.db)

    CSV = (
        "date,metric,source,value\n"
        "2026-03-08,hrv_sdnn_ms,apple_health,41.9\n"
        "2026-03-08,steps,apple_health,8124.0\n"
        "2026-03-09,steps,apple_health,5000.0\n"
        "2026-03-09,steps,other_tracker,5100.0\n"
        "2026-03-10,sleep_total_min,apple_health,431.0\n"
    )

    def test_export_is_the_same_for_a_plain_and_an_encrypted_database(self) -> None:
        self.make_plain()
        self.assertEqual(self.run_command("export"), (0, self.CSV, ""))
        code, out, _ = self.run_command("encrypt")
        self.assertEqual(code, 0)
        self.assertIn("5 values of 4 days", out)
        self.assertEqual(self.run_command("export"), (0, self.CSV, ""))

    def test_numbers_have_a_dot_a_fraction_and_no_exponent(self) -> None:
        for value, text in [
            (8124.0, "8124.0"),
            (41.9, "41.9"),
            (0.0, "0.0"),
            (0.00001, "0.00001"),
            (1e16, "10000000000000000.0"),
            (0.1 + 0.2, "0.30000000000000004"),
        ]:
            self.assertEqual(cli.number_text(value), text)
            self.assertEqual(float(text), value)

    def test_export_range_and_empty_result(self) -> None:
        Storage(self.db, self.source()).upsert(ROWS)
        code, out, err = self.run_command("export", "--from", "2026-03-09", "--to", "2026-03-09")
        self.assertEqual((code, err), (0, ""))
        self.assertEqual(out.splitlines()[1:], self.CSV.splitlines()[3:5])
        self.assertEqual(
            self.run_command("export", "--from", "2030-01-01"),
            (0, "date,metric,source,value\n", ""),
        )
        self.assertEqual(self.run_command("export", "--from", "9 March")[0], 2)

    def test_export_exit_codes_and_empty_standard_output_on_failure(self) -> None:
        code, out, err = self.run_command("export")
        self.assertEqual((code, out), (3, ""))
        self.assertIn("no database", err)
        self.assertFalse(self.db.exists())

        Storage(self.db, self.source()).upsert(ROWS)
        key_text = self.key_path.read_text()
        self.key_path.unlink()
        self.assertEqual(self.run_command("export")[:2], (4, ""))
        self.key_path.write_text(secrets.token_hex(32) + "\n")
        self.key_path.chmod(0o600)
        code, out, err = self.run_command("export")
        self.assertEqual((code, out), (4, ""))
        self.assertIn("does not open", err)
        self.key_path.chmod(0o644)
        self.assertEqual(self.run_command("export")[:2], (5, ""))
        self.key_path.write_text(key_text)
        self.key_path.chmod(0o600)
        self.raw("UPDATE daily_health_sealed SET date = '2026-03-12' WHERE date = '2026-03-10'")
        code, out, err = self.run_command("export")
        self.assertEqual((code, out), (6, ""))
        self.assertIn("2026-03-12", err)

    def test_export_changes_nothing_and_does_not_read_standard_input(self) -> None:
        Storage(self.db, self.source()).upsert(ROWS)
        self.db.chmod(0o640)
        before = self.db.read_bytes()
        with mock.patch("sys.stdin", new=mock.Mock(side_effect=AssertionError)) as stdin:
            self.assertEqual(self.run_command("export")[0], 0)
        self.assertEqual(stdin.mock_calls, [])
        self.assertEqual(self.db.read_bytes(), before)
        self.assertEqual(self.db.stat().st_mode & 0o777, 0o640)

    def test_encrypt_messages_and_exit_codes(self) -> None:
        self.assertEqual(self.run_command("encrypt")[0], 3)
        self.make_plain()
        code, out, _ = self.run_command("encrypt")
        self.assertEqual(code, 0)
        self.assertIn("A new key was saved in the key file", out)
        self.assertNotIn(self.key_path.read_text().strip(), out)
        code, out, _ = self.run_command("encrypt")
        self.assertEqual(code, 0)
        self.assertIn("encrypted already", out)

    def test_other_systems_need_a_key_file(self) -> None:
        with mock.patch.object(cli.sys, "platform", "linux"):
            self.make_plain()
            self.assertEqual(self.run_command("export", key=False), (0, self.CSV, ""))
            code, _, err = self.run_command("encrypt", key=False)
            self.assertEqual(code, 5)
            self.assertIn("--key-file", err)


class EncryptedServerTests(RawClientCase):
    keys = MemoryKeys()

    def test_upload_status_and_merge_over_http(self) -> None:
        self.assertEqual(self.server.storage.format, FORMAT_ENCRYPTED)
        self.call("POST", "/v2/days", self.days(self.yesterday, steps=5000, hrv_sdnn_ms=40))
        status, reply = self.call("POST", "/v2/days", self.days(self.yesterday, steps=7500))
        self.assertEqual((status, reply["stored"]), (200, 1))
        stored = [(row.metric, row.value) for row in self.server.storage.read()]
        self.assertEqual(stored, [("hrv_sdnn_ms", 40.0), ("steps", 7500.0)])
        _, reply = self.call("POST", "/v2/status")
        self.assertEqual((reply["rows"], reply["days"], reply["last_date"]), (2, 1, self.yesterday))
        self.assertNotIn(b"steps", self.db_path.read_bytes())

    def test_damaged_record_answers_500_without_details(self) -> None:
        self.call("POST", "/v2/days", self.days(self.yesterday, steps=5000))
        with contextlib.closing(sqlite3.connect(self.db_path)) as db, db:
            db.execute("UPDATE daily_health_sealed SET nonce = ?", (bytes(12),))
        status, reply = self.call("POST", "/v2/days", self.days(self.yesterday, steps=1))
        self.assertEqual((status, reply["code"]), (500, "storage_error"))
        self.assertNotIn(self.yesterday, reply["error"])


if __name__ == "__main__":
    unittest.main()
