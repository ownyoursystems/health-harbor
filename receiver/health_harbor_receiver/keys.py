"""Where the key for the stored health values is kept.

The key is 32 random bytes. It is never written to the database, its folder or a log.
On macOS it lives in the login keychain, reached through the `security` tool that ships with
the system. Elsewhere there is no keychain the standard library can use, so the key is a file
that the owner places outside the database folder.
"""

import os
import re
import secrets
import subprocess
from collections.abc import Callable
from pathlib import Path
from typing import Protocol

KEY_BYTES = 32
KEYCHAIN_SERVICE = "health-harbor-receiver"
SECURITY_TOOL = "/usr/bin/security"
# Exit status of `security` when the item does not exist.
SECURITY_NOT_FOUND = 44
# Long enough for the owner to answer a system dialog, short enough not to hang a caller forever.
SECURITY_TIMEOUT = 120
KEY_TEXT_PATTERN = re.compile(r"[0-9a-f]{64}")
NAME_PATTERN = re.compile(r"[A-Za-z0-9._-]{1,64}")


class KeyStoreError(Exception):
    """The key could not be used. The message is for the person at the receiver computer."""


class KeyMissingError(KeyStoreError):
    """There is no key where it should be."""


class WrongKeyError(KeyStoreError):
    """A key was found, but it is not the one this database was encrypted with."""


class KeyUnavailableError(KeyStoreError):
    """The place that holds the key cannot be read now, or must not be used as it is."""


class KeySource(Protocol):
    def describe(self) -> str: ...

    def load(self, key_id: str) -> bytes:
        """Return the key, or raise KeyMissingError or KeyUnavailableError."""

    def create(self, key_id: str) -> bytes:
        """Make a new key, keep it and return it. Never replaces a key that exists."""

    def forget(self, key_id: str) -> None:
        """Remove a key that create made in this run and that nothing uses yet."""


def obtain(source: KeySource, key_id: str) -> tuple[bytes, bool]:
    """The key for a database that is being set up, and whether it was made just now."""
    try:
        return source.load(key_id), False
    except KeyMissingError:
        return source.create(key_id), True


def _decode(text: str, where: str) -> bytes:
    if not KEY_TEXT_PATTERN.fullmatch(text):
        raise KeyUnavailableError(f"{where} does not hold a Health Harbor key.")
    return bytes.fromhex(text)


class NoKeySource:
    """Stands in where no key source is set up. A database without encryption still opens."""

    message = (
        "There is no place to keep the encryption key. This system has no keychain the "
        "receiver can use: pass --key-file PATH, a file outside the database folder."
    )

    def __init__(self, message: str | None = None) -> None:
        if message is not None:
            self.message = message

    def describe(self) -> str:
        return "nowhere"

    def load(self, key_id: str) -> bytes:
        raise KeyUnavailableError(self.message)

    def create(self, key_id: str) -> bytes:
        raise KeyUnavailableError(self.message)

    def forget(self, key_id: str) -> None:
        return None


class Keychain:
    """The macOS login keychain. One item per database, named by the id stored in the database.

    The id travels with the database file, so moving or renaming the file keeps its key, and
    two databases never share one.
    """

    def __init__(
        self,
        service: str = KEYCHAIN_SERVICE,
        run: Callable[..., subprocess.CompletedProcess] = subprocess.run,
        prefix: str = "db-",
    ) -> None:
        if not NAME_PATTERN.fullmatch(service) or not NAME_PATTERN.fullmatch(prefix):
            raise ValueError("bad keychain service name")
        self.service = service
        self.prefix = prefix
        self._run = run

    def describe(self) -> str:
        return f'the login keychain (item "{self.service}")'

    def _account(self, key_id: str) -> str:
        if not NAME_PATTERN.fullmatch(key_id):
            raise KeyUnavailableError("The key id stored in the database is not valid.")
        return f"{self.prefix}{key_id}"

    def _security(self, arguments: list[str], text: str | None = None) -> tuple[int, str, str]:
        try:
            result = self._run(  # noqa: S603 (fixed tool path, arguments checked above)
                [SECURITY_TOOL, *arguments],
                input=text,
                # Without input the tool gets no terminal to ask on: only a system dialog is left.
                stdin=subprocess.DEVNULL if text is None else None,
                capture_output=True,
                text=True,
                timeout=SECURITY_TIMEOUT,
                check=False,
            )
        except (OSError, subprocess.TimeoutExpired) as error:
            raise KeyUnavailableError(
                f"The keychain could not be reached ({type(error).__name__})."
            ) from error
        return result.returncode, result.stdout, result.stderr

    def load(self, key_id: str) -> bytes:
        account = self._account(key_id)
        status, out, err = self._security(
            ["find-generic-password", "-s", self.service, "-a", account, "-w"]
        )
        if status == SECURITY_NOT_FOUND:
            raise KeyMissingError(
                f'The login keychain has no item "{self.service}" with account "{account}". '
                "Without that key the stored values cannot be read."
            )
        if status != 0:
            reason = (err.strip().splitlines() or ["no reason given"])[-1]
            raise KeyUnavailableError(
                f"The login keychain did not give the key (status {status}: {reason}). "
                "It may be locked, or the request was declined."
            )
        return _decode(out.strip(), "The keychain item")

    def create(self, key_id: str) -> bytes:
        account = self._account(key_id)
        key = secrets.token_bytes(KEY_BYTES)
        # The key is passed on standard input, so it never shows in the process list.
        # Without -U the tool refuses to replace an item that exists.
        command = (
            f"add-generic-password -s {self.service} -a {account} "
            f'-l "Health Harbor receiver key" -w {key.hex()}\n'
        )
        self._security(["-i"], command)
        try:
            stored = self.load(key_id)
        except KeyMissingError as error:
            raise KeyUnavailableError(
                "The key could not be saved in the login keychain."
            ) from error
        if stored != key:
            raise KeyUnavailableError("The login keychain holds another key under this name.")
        return key

    def forget(self, key_id: str) -> None:
        self._security(["delete-generic-password", "-s", self.service, "-a", self._account(key_id)])


class KeyFile:
    """A file with the key as 64 hex characters, for systems without a usable keychain.

    `database` is the file whose folder must not hold the key. None switches that check off.
    `also` names further files whose folders must not hold it either.
    """

    def __init__(self, path: Path, database: Path | None, also: tuple[Path, ...] = ()) -> None:
        self.path = Path(path)
        self.database = None if database is None else Path(database)
        self.also = tuple(Path(other) for other in also)

    def describe(self) -> str:
        return f"the key file {self.path}"

    def _check_place(self) -> None:
        if self.database is None:
            return
        folders = {file.resolve().parent for file in (self.database, *self.also)}
        if self.path.resolve().parent in folders:
            raise KeyUnavailableError(
                f"The key file {self.path} is in the same folder as the database. A copy of "
                "that folder would hold the key next to the data. Keep the key file elsewhere."
            )

    def load(self, key_id: str) -> bytes:
        self._check_place()
        try:
            status = self.path.stat()
            if status.st_mode & 0o077 or status.st_uid != os.getuid():
                raise KeyUnavailableError(
                    f"The key file {self.path} must belong to you and have mode 0600. "
                    f"Run: chmod 600 {self.path}"
                )
            text = self.path.read_text(encoding="ascii").strip()
        except FileNotFoundError as error:
            raise KeyMissingError(
                f"The key file {self.path} does not exist. "
                "Without that key the stored values cannot be read."
            ) from error
        except (OSError, ValueError) as error:
            raise KeyUnavailableError(f"The key file {self.path} cannot be read.") from error
        return _decode(text, f"The key file {self.path}")

    def create(self, key_id: str) -> bytes:
        self._check_place()
        key = secrets.token_bytes(KEY_BYTES)
        try:
            handle = os.open(self.path, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600)
        except OSError as error:
            raise KeyUnavailableError(f"The key file {self.path} cannot be created.") from error
        with os.fdopen(handle, "w", encoding="ascii") as file:
            file.write(key.hex() + "\n")
        return key

    def forget(self, key_id: str) -> None:
        self.path.unlink(missing_ok=True)
