"""Device key authentication: signed requests, replay protection and one-time pairing.

The phone holds a P-256 private key that never leaves it. This module stores the public key
and checks that every request was signed by it, is recent, and was not seen before.
"""

import base64
import binascii
import hashlib
import hmac
import os
import re
import secrets
import sqlite3
from collections.abc import Mapping
from contextlib import closing
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path

from cryptography.exceptions import InvalidSignature
from cryptography.hazmat.primitives import hashes
from cryptography.hazmat.primitives.asymmetric import ec
from cryptography.hazmat.primitives.asymmetric.utils import encode_dss_signature

SIGNATURE_VERSION = "health-harbor-v1"
PAIRING_VERSION = "health-harbor-pair-v1"

# A request is accepted when its timestamp is at most this many seconds from the receiver clock.
MAX_CLOCK_SKEW = 300
PAIRING_TTL = 300
MAX_PAIRING_ATTEMPTS = 5

HEADER_KEY_ID = "X-Harbor-Key-Id"
HEADER_TIMESTAMP = "X-Harbor-Timestamp"
HEADER_NONCE = "X-Harbor-Nonce"
HEADER_SIGNATURE = "X-Harbor-Signature"

# Crockford base32: no I, L, O or U, so a code survives being read aloud or typed.
CODE_ALPHABET = "0123456789ABCDEFGHJKMNPQRSTVWXYZ"
CODE_LENGTH = 20

KEY_ID_PATTERN = re.compile(r"^[0-9a-f]{32}$")
NONCE_PATTERN = re.compile(r"^[A-Za-z0-9_-]{16,64}$")
TIMESTAMP_PATTERN = re.compile(r"^[0-9]{1,12}$")
BASE64URL_PATTERN = re.compile(r"^[A-Za-z0-9_-]+$")

PAIR_HINT = "On the receiver computer run: python3 -m health_harbor_receiver pair --db <database>"

SCHEMA = """
CREATE TABLE IF NOT EXISTS device (
    key_id     TEXT PRIMARY KEY,
    public_key BLOB NOT NULL,
    name       TEXT NOT NULL,
    paired_at  TEXT NOT NULL,
    last_seen  TEXT
);
CREATE TABLE IF NOT EXISTS nonce (
    key_id     TEXT NOT NULL,
    nonce      TEXT NOT NULL,
    expires_at INTEGER NOT NULL,
    PRIMARY KEY (key_id, nonce)
);
CREATE TABLE IF NOT EXISTS pairing (
    id               INTEGER PRIMARY KEY CHECK (id = 1),
    code             TEXT NOT NULL,
    expires_at       INTEGER NOT NULL,
    attempts         INTEGER NOT NULL DEFAULT 0,
    replace_existing INTEGER NOT NULL DEFAULT 0
);
CREATE TABLE IF NOT EXISTS meta (
    key   TEXT PRIMARY KEY,
    value TEXT NOT NULL
);
"""


class AuthError(Exception):
    """A request that must be refused. The message is safe to return to the client."""

    def __init__(self, status: int, code: str, message: str) -> None:
        super().__init__(message)
        self.status = status
        self.code = code
        self.message = message


@dataclass(frozen=True)
class Device:
    key_id: str
    name: str
    paired_at: str
    last_seen: str | None


def b64url_decode(text: object, what: str) -> bytes:
    if not isinstance(text, str) or not BASE64URL_PATTERN.match(text) or len(text) > 512:
        raise AuthError(401, "bad_request", f"{what} is not base64url")
    try:
        return base64.urlsafe_b64decode(text + "=" * (-len(text) % 4))
    except (ValueError, binascii.Error) as error:
        raise AuthError(401, "bad_request", f"{what} is not base64url") from error


def b64url_encode(data: bytes) -> str:
    return base64.urlsafe_b64encode(data).rstrip(b"=").decode()


def key_id_for(public_key: bytes) -> str:
    """Short fingerprint of a public key: the first 128 bits of its SHA-256, as hex."""
    return hashlib.sha256(public_key).hexdigest()[:32]


def canonical_string(
    method: str, path: str, body: bytes, timestamp: int, nonce: str, key_id: str, receiver_id: str
) -> str:
    """The exact text the phone signs. Every part of the request that matters is in it."""
    return "\n".join(
        [
            SIGNATURE_VERSION,
            method.upper(),
            path,
            hashlib.sha256(body).hexdigest(),
            str(timestamp),
            nonce,
            key_id,
            receiver_id,
        ]
    )


def load_public_key(raw: bytes) -> ec.EllipticCurvePublicKey:
    """Accept only an uncompressed P-256 point (65 bytes). The library checks it is on the curve."""
    if len(raw) != 65 or raw[0] != 4:
        raise ValueError("public key must be an uncompressed P-256 point")
    return ec.EllipticCurvePublicKey.from_encoded_point(ec.SECP256R1(), raw)


def signature_is_valid(public_key: bytes, message: bytes, signature: bytes) -> bool:
    """Check a raw ECDSA signature (r and s, 32 bytes each) made with SHA-256."""
    if len(signature) != 64:
        return False
    r = int.from_bytes(signature[:32], "big")
    s = int.from_bytes(signature[32:], "big")
    try:
        load_public_key(public_key).verify(
            encode_dss_signature(r, s), message, ec.ECDSA(hashes.SHA256())
        )
    except (InvalidSignature, ValueError):
        return False
    return True


def normalize_code(text: str) -> str:
    """Upper case, no separators, and the look-alike letters mapped to their digits."""
    cleaned = re.sub(r"[^0-9A-Za-z]", "", text).upper()
    return cleaned.replace("O", "0").replace("I", "1").replace("L", "1")


def format_code(code: str) -> str:
    return "-".join(code[i : i + 4] for i in range(0, len(code), 4))


def pairing_proof(code: str, public_key_b64: str) -> str:
    """What the phone sends instead of the code itself: a keyed hash that binds its public key.

    Someone who intercepts the pairing request cannot swap in another key without the code.
    """
    message = f"{PAIRING_VERSION}\ndevice\n{public_key_b64}".encode()
    return hmac.new(normalize_code(code).encode(), message, hashlib.sha256).hexdigest()


def pairing_confirmation(code: str, receiver_id: str, key_id: str) -> str:
    """What the receiver answers, so the phone knows the receiver also holds the code."""
    message = f"{PAIRING_VERSION}\nreceiver\n{receiver_id}\n{key_id}".encode()
    return hmac.new(normalize_code(code).encode(), message, hashlib.sha256).hexdigest()


def _now_text() -> str:
    return datetime.now(UTC).isoformat(timespec="seconds")


class AuthStore:
    """Paired device, seen nonces and the pending pairing code, in their own SQLite file.

    It is separate from the health database, so that file stays pure data.
    """

    def __init__(self, path: Path) -> None:
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        if not self.path.exists():
            os.close(os.open(self.path, os.O_CREAT | os.O_RDWR, 0o600))
        with closing(self._connect()) as db:
            db.executescript(SCHEMA)
            db.execute(
                "INSERT OR IGNORE INTO meta (key, value) VALUES ('receiver_id', ?)",
                (secrets.token_hex(16),),
            )

    def _connect(self) -> sqlite3.Connection:
        # isolation_level=None: transactions are opened by hand with BEGIN IMMEDIATE.
        db = sqlite3.connect(self.path, timeout=10, isolation_level=None)
        # Deleted rows (a used pairing code, a revoked key) are overwritten, not just unlinked.
        db.execute("PRAGMA secure_delete = ON")
        return db

    @property
    def receiver_id(self) -> str:
        with closing(self._connect()) as db:
            return db.execute("SELECT value FROM meta WHERE key = 'receiver_id'").fetchone()[0]

    def devices(self) -> list[Device]:
        with closing(self._connect()) as db:
            rows = db.execute(
                "SELECT key_id, name, paired_at, last_seen FROM device ORDER BY paired_at"
            ).fetchall()
        return [Device(*row) for row in rows]

    def revoke(self, key_id_prefix: str = "") -> int:
        """Remove paired keys whose id starts with the prefix (all of them when it is empty)."""
        with closing(self._connect()) as db:
            db.execute("BEGIN IMMEDIATE")
            pattern = key_id_prefix.lower().replace("%", "").replace("_", "") + "%"
            removed = db.execute("DELETE FROM device WHERE key_id LIKE ?", (pattern,)).rowcount
            db.execute("DELETE FROM nonce WHERE key_id NOT IN (SELECT key_id FROM device)")
            db.execute("COMMIT")
        return removed

    def start_pairing(self, now: float, replace: bool = False) -> str:
        """Create the one-time code. Refuses when a device is paired, unless replace is set."""
        with closing(self._connect()) as db:
            db.execute("BEGIN IMMEDIATE")
            paired = db.execute("SELECT COUNT(*) FROM device").fetchone()[0]
            if paired and not replace:
                db.execute("ROLLBACK")
                raise AuthError(409, "already_paired", "A device is already paired.")
            code = "".join(secrets.choice(CODE_ALPHABET) for _ in range(CODE_LENGTH))
            db.execute("DELETE FROM pairing")
            db.execute(
                "INSERT INTO pairing (id, code, expires_at, replace_existing) VALUES (1, ?, ?, ?)",
                (code, int(now) + PAIRING_TTL, int(replace)),
            )
            db.execute("COMMIT")
        return code

    def complete_pairing(
        self, public_key_b64: object, name: object, proof: object, now: float
    ) -> dict[str, str]:
        """Store the phone's public key if it proves knowledge of the pending code."""
        public_key = b64url_decode(public_key_b64, "public_key")
        try:
            load_public_key(public_key)
        except ValueError as error:
            raise AuthError(400, "bad_public_key", "public_key is not a P-256 key") from error
        if not isinstance(proof, str) or not re.fullmatch(r"[0-9a-f]{64}", proof):
            raise AuthError(400, "bad_request", "proof must be 64 hex characters")
        label = name if isinstance(name, str) else ""
        label = "".join(ch for ch in label if ch.isprintable())[:64] or "device"

        with closing(self._connect()) as db:
            db.execute("BEGIN IMMEDIATE")
            row = db.execute(
                "SELECT code, expires_at, attempts, replace_existing FROM pairing"
            ).fetchone()
            if row is None:
                db.execute("ROLLBACK")
                raise AuthError(403, "no_pairing", f"No pairing is in progress. {PAIR_HINT}")
            code, expires_at, attempts, replace = row
            if now > expires_at:
                db.execute("DELETE FROM pairing")
                db.execute("COMMIT")
                raise AuthError(403, "pairing_expired", f"The pairing code expired. {PAIR_HINT}")

            assert isinstance(public_key_b64, str)
            if not hmac.compare_digest(proof, pairing_proof(code, public_key_b64)):
                # A wrong guess costs an attempt. After a few the code is thrown away.
                if attempts + 1 >= MAX_PAIRING_ATTEMPTS:
                    db.execute("DELETE FROM pairing")
                else:
                    db.execute("UPDATE pairing SET attempts = attempts + 1")
                db.execute("COMMIT")
                raise AuthError(403, "pairing_failed", "The pairing code does not match.")

            if db.execute("SELECT COUNT(*) FROM device").fetchone()[0] and not replace:
                db.execute("ROLLBACK")
                raise AuthError(409, "already_paired", "A device is already paired.")

            key_id = key_id_for(public_key)
            db.execute("DELETE FROM device")
            db.execute("DELETE FROM nonce")
            db.execute(
                "INSERT INTO device (key_id, public_key, name, paired_at) VALUES (?, ?, ?, ?)",
                (key_id, public_key, label, _now_text()),
            )
            # The code worked once. It can never be used again.
            db.execute("DELETE FROM pairing")
            receiver_id = db.execute("SELECT value FROM meta WHERE key = 'receiver_id'").fetchone()[
                0
            ]
            db.execute("COMMIT")
        return {
            "receiver_id": receiver_id,
            "key_id": key_id,
            "confirm": pairing_confirmation(code, receiver_id, key_id),
        }

    def authenticate(
        self, method: str, path: str, body: bytes, headers: Mapping[str, str], now: float
    ) -> str:
        """Return the key id of the device that signed the request, or raise AuthError."""
        with closing(self._connect()) as db:
            if not db.execute("SELECT COUNT(*) FROM device").fetchone()[0]:
                raise AuthError(
                    403, "unpaired", f"No device is paired with this receiver. {PAIR_HINT}"
                )

            key_id = headers.get(HEADER_KEY_ID) or ""
            timestamp_text = headers.get(HEADER_TIMESTAMP) or ""
            nonce = headers.get(HEADER_NONCE) or ""
            if not (
                KEY_ID_PATTERN.match(key_id)
                and TIMESTAMP_PATTERN.match(timestamp_text)
                and NONCE_PATTERN.match(nonce)
            ):
                raise AuthError(401, "unsigned", "The request is not signed.")
            signature = b64url_decode(headers.get(HEADER_SIGNATURE), "signature")

            timestamp = int(timestamp_text)
            if abs(now - timestamp) > MAX_CLOCK_SKEW:
                raise AuthError(
                    401, "stale", "The request timestamp is too far from the receiver clock."
                )

            row = db.execute("SELECT public_key FROM device WHERE key_id = ?", (key_id,)).fetchone()
            if row is None:
                raise AuthError(401, "unknown_key", "This device is not paired with the receiver.")

            receiver_id = db.execute("SELECT value FROM meta WHERE key = 'receiver_id'").fetchone()[
                0
            ]
            message = canonical_string(method, path, body, timestamp, nonce, key_id, receiver_id)
            if not signature_is_valid(row[0], message.encode(), signature):
                raise AuthError(401, "bad_signature", "The signature does not match the request.")

            # Only a correctly signed request gets here, so strangers cannot fill the table.
            db.execute("BEGIN IMMEDIATE")
            db.execute("DELETE FROM nonce WHERE expires_at < ?", (int(now),))
            try:
                db.execute(
                    "INSERT INTO nonce (key_id, nonce, expires_at) VALUES (?, ?, ?)",
                    (key_id, nonce, timestamp + MAX_CLOCK_SKEW + 1),
                )
            except sqlite3.IntegrityError as error:
                db.execute("ROLLBACK")
                raise AuthError(401, "replay", "This request was already received.") from error
            db.execute("UPDATE device SET last_seen = ? WHERE key_id = ?", (_now_text(), key_id))
            db.execute("COMMIT")
        return key_id
