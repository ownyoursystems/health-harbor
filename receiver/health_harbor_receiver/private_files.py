"""Owner-only permissions for the data folder and database files."""

import os
from pathlib import Path


def prepare(path: Path) -> None:
    """Create the folder (0700) and the file (0600) if missing, and fix the modes if they exist."""
    path.parent.mkdir(parents=True, exist_ok=True)
    path.parent.chmod(0o700)
    if not path.exists():
        os.close(os.open(path, os.O_CREAT | os.O_RDWR, 0o600))
    path.chmod(0o600)
