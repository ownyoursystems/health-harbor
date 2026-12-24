"""The pair, devices and revoke commands, run in process against temporary files."""

import contextlib
import io
import re
import secrets
import sqlite3
import tempfile
import time
import unittest
from pathlib import Path

from health_harbor_receiver.__main__ import build_parser, main
from health_harbor_receiver.auth import FINISH_PATH, AuthStore
from health_harbor_receiver.identity import Identity

from .helpers import Phone


class CommandTests(unittest.TestCase):
    def setUp(self) -> None:
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.db = Path(folder.name) / "health.db"
        self.store = AuthStore(self.db.with_name("health-harbor-auth.db"))
        self.identity = Identity(secrets.token_bytes(32))

    def run_command(self, *argv: str) -> tuple[int, str]:
        out = io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(out):
            code = main([*argv, "--db", str(self.db)])
        return code, out.getvalue()

    def pair_from_output(self, output: str) -> Phone:
        code = re.search(r"(?:[0-9A-Z]{4}-){4}[0-9A-Z]{4}", output).group(0)
        phone = Phone()
        request = phone.pair_request(code)
        phone.accept(
            code, request, self.store.complete_pairing(request, self.identity, time.time())
        )
        now = time.time()
        self.store.open_request(
            "POST", FINISH_PATH, phone.envelope("POST", FINISH_PATH, b"{}", now), self.identity, now
        )
        return phone

    def test_pair_list_and_revoke(self) -> None:
        self.assertEqual(self.run_command("devices"), (0, "No device is paired.\n"))

        status, output = self.run_command("pair")
        self.assertEqual(status, 0)
        phone = self.pair_from_output(output)

        status, output = self.run_command("devices")
        self.assertIn(phone.key_id, output)
        # The finish request that completed pairing is the first time the key was seen.
        self.assertRegex(output, r"last seen \d{4}-")

        status, output = self.run_command("revoke", phone.key_id[:6])
        self.assertEqual(status, 0)
        self.assertEqual(self.run_command("devices")[1], "No device is paired.\n")
        self.assertEqual(self.run_command("revoke")[0], 1)

    def test_second_phone_needs_replace(self) -> None:
        first = self.pair_from_output(self.run_command("pair")[1])
        status, output = self.run_command("pair")
        self.assertEqual(status, 1)
        self.assertIn("--replace", output)

        status, output = self.run_command("pair", "--replace")
        self.assertEqual(status, 0)
        second = self.pair_from_output(output)
        listed = self.run_command("devices")[1]
        self.assertIn(second.key_id, listed)
        self.assertNotIn(first.key_id, listed)

    def test_devices_marks_a_key_paired_before_version_2(self) -> None:
        old_db = self.db.with_name("old-auth.db")
        with contextlib.closing(sqlite3.connect(old_db, isolation_level=None)) as old:
            old.execute(
                "CREATE TABLE device (key_id TEXT PRIMARY KEY, public_key BLOB NOT NULL, "
                "name TEXT NOT NULL, paired_at TEXT NOT NULL, last_seen TEXT)"
            )
            old.execute(
                "INSERT INTO device VALUES ('abababababababababababababababab', ?, 'old phone', "
                "'2026-01-01T00:00:00+00:00', NULL)",
                (b"\x04" + bytes(64),),
            )
        status, output = self.run_command("devices", "--auth-db", str(old_db))
        self.assertEqual(status, 0)
        self.assertIn("old phone", output)
        self.assertIn("paired before version 2", output)
        status, output = self.run_command("pair", "--auth-db", str(old_db))
        self.assertEqual(status, 0)

    def test_tailscale_flag_is_refused_on_another_interface(self) -> None:
        status, output = self.run_command(
            "serve",
            "--host",
            "0.0.0.0",  # noqa: S104
            "--require-tailscale-login",
            "owner@example.com",
        )
        self.assertEqual(status, 2)
        self.assertIn("127.0.0.1", output)

    def test_serve_is_the_default_command_and_has_no_token_option(self) -> None:
        args = build_parser().parse_args(["serve", "--db", str(self.db)])
        self.assertEqual(
            (args.host, args.port, args.require_tailscale_login), ("127.0.0.1", 8787, [])
        )
        self.assertFalse(any("token" in name for name in vars(args)))


if __name__ == "__main__":
    unittest.main()
