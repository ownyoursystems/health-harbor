"""Owner-only permissions for the data folder and database files."""

import os
from pathlib import Path


class PrivateFolderError(Exception):
    """The folder for a database is open to other users. The message says how to fix it."""


def prepare(path: Path) -> None:
    """Create the folder (0700) and the file (0600) if missing. The file mode is always fixed.

    A folder that already exists is never changed: it may be the home folder or one that other
    programs share. If other users can enter or list it, the receiver refuses to use it.
    """
    folder = path.parent
    if not folder.exists():
        folder.mkdir(parents=True)
        folder.chmod(0o700)
    elif folder.stat().st_mode & 0o077:
        raise PrivateFolderError(
            f"The folder {folder} can be opened by other users of this computer "
            f"(mode {folder.stat().st_mode & 0o777:04o}). Keep the database in a folder of its "
            f"own, or run: chmod 700 {folder}"
        )
    if not path.exists():
        os.close(os.open(path, os.O_CREAT | os.O_RDWR, 0o600))
    path.chmod(0o600)
