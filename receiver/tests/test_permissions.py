"""Database files are owner-only. A folder open to other users is refused, never changed."""

import contextlib
import io
import shutil
import stat
import tempfile
import unittest
from pathlib import Path

from health_harbor_receiver.__main__ import main
from health_harbor_receiver.auth import AuthStore
from health_harbor_receiver.private_files import PrivateFolderError
from health_harbor_receiver.storage import Storage


def mode(path: Path) -> int:
    return stat.S_IMODE(path.stat().st_mode)


class PermissionTests(unittest.TestCase):
    def make(self, name: str, folder_mode: int) -> Path:
        folder = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, folder)
        path = folder / name
        path.touch()
        path.chmod(0o644)
        folder.chmod(folder_mode)
        return path

    def test_existing_file_gets_owner_only_mode(self) -> None:
        for store in (Storage, AuthStore):
            with self.subTest(store=store.__name__):
                path = self.make("data.db", 0o700)
                store(path)
                self.assertEqual(mode(path), 0o600)

    def test_existing_folder_open_to_others_is_refused_and_left_alone(self) -> None:
        for store in (Storage, AuthStore):
            for folder_mode in (0o755, 0o750, 0o701):
                with self.subTest(store=store.__name__, mode=oct(folder_mode)):
                    path = self.make("data.db", folder_mode)
                    with self.assertRaises(PrivateFolderError) as caught:
                        store(path)
                    self.assertIn("chmod 700", str(caught.exception))
                    self.assertEqual(mode(path.parent), folder_mode)
                    self.assertEqual(mode(path), 0o644)

    def test_new_folder_and_file_are_owner_only(self) -> None:
        folder = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, folder)
        Storage(folder / "made" / "here" / "new.db")
        self.assertEqual(mode(folder / "made" / "here" / "new.db"), 0o600)
        self.assertEqual(mode(folder / "made" / "here"), 0o700)

    def test_commands_stop_with_a_message(self) -> None:
        path = self.make("health.db", 0o755)
        for command in ("serve", "pair", "devices", "revoke"):
            out = io.StringIO()
            with self.subTest(command=command), contextlib.redirect_stderr(out):
                self.assertEqual(main([command, "--db", str(path)]), 2)
                self.assertIn("other users", out.getvalue())
        self.assertEqual(mode(path.parent), 0o755)
