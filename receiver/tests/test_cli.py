"""The pair, devices and revoke commands, run in process against temporary files."""

import contextlib
import io
import re
import tempfile
import time
import unittest
from pathlib import Path

from health_harbor_receiver.__main__ import build_parser, main
from health_harbor_receiver.auth import AuthStore, pairing_proof

from .helpers import Phone


class CommandTests(unittest.TestCase):
    def setUp(self) -> None:
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.db = Path(folder.name) / "health.db"
        self.store = AuthStore(self.db.with_name("health-harbor-auth.db"))

    def run_command(self, *argv: str) -> tuple[int, str]:
        out = io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(out):
            code = main([*argv, "--db", str(self.db)])
        return code, out.getvalue()

    def pair_from_output(self, output: str) -> Phone:
        code = re.search(r"(?:[0-9A-Z]{4}-){4}[0-9A-Z]{4}", output).group(0)
        phone = Phone()
        proof = pairing_proof(code, phone.public_key_b64)
        self.store.complete_pairing(phone.public_key_b64, "phone", proof, time.time())
        return phone

    def test_pair_list_and_revoke(self) -> None:
        self.assertEqual(self.run_command("devices"), (0, "No device is paired.\n"))

        status, output = self.run_command("pair")
        self.assertEqual(status, 0)
        phone = self.pair_from_output(output)

        status, output = self.run_command("devices")
        self.assertIn(phone.key_id, output)
        self.assertIn("last seen never", output)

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
