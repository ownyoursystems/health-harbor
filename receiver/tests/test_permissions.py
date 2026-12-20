"""Database files and the data folder are owner-only, also when they already exist."""

import stat
import tempfile
import unittest
from pathlib import Path

from health_harbor_receiver.auth import AuthStore
from health_harbor_receiver.storage import Storage


def mode(path: Path) -> int:
    return stat.S_IMODE(path.stat().st_mode)


class PermissionTests(unittest.TestCase):
    def make(self, name: str) -> Path:
        folder = Path(tempfile.mkdtemp())
        self.addCleanup(lambda: [f.unlink() for f in folder.iterdir()] or folder.rmdir())
        path = folder / name
        path.touch()
        path.chmod(0o644)
        folder.chmod(0o755)
        return path

    def test_storage_fixes_existing_modes(self) -> None:
        path = self.make("data.db")
        Storage(path)
        self.assertEqual(mode(path), 0o600)
        self.assertEqual(mode(path.parent), 0o700)

    def test_auth_store_fixes_existing_modes(self) -> None:
        path = self.make("auth.db")
        AuthStore(path)
        self.assertEqual(mode(path), 0o600)
        self.assertEqual(mode(path.parent), 0o700)

    def test_new_files_are_owner_only(self) -> None:
        folder = Path(tempfile.mkdtemp())
        self.addCleanup(lambda: [f.unlink() for f in folder.iterdir()] or folder.rmdir())
        Storage(folder / "new.db")
        self.assertEqual(mode(folder / "new.db"), 0o600)
