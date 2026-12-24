"""Device key authentication: signed and sealed requests, replay protection and pairing.

The phone holds two private keys that never leave it: P-256 and ML-DSA-65. This module stores
the public keys and checks that every request was signed by both, is recent, and was not seen
before. A request that passes is opened with the receiver's own key.
"""

import base64
import binascii
import functools
import hashlib
import hmac
import ipaddress
import json
import re
import secrets
import sqlite3
import urllib.parse
from collections.abc import Mapping
from contextlib import closing
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path

from cryptography.exceptions import InvalidSignature
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import ec, mldsa
from cryptography.hazmat.primitives.asymmetric.utils import encode_dss_signature
from cryptography.hazmat.primitives.kdf.hkdf import HKDF

from .identity import HPKE_ENC_BYTES, Identity, SealedError
from .private_files import prepare
from .validation import MAX_BODY_BYTES

SIGNATURE_VERSION = "health-harbor-v2"
PAIRING_VERSION = "health-harbor-pair-v2"
ANSWER_VERSION = "health-harbor-answer-v2"
ENVELOPE_VERSION = 2
PAIRING_SCHEMA = 2
FINISH_PATH = "/v2/pair/finish"

P256_PUBLIC_KEY_BYTES = 65
P256_SIGNATURE_BYTES = 64
MLDSA_PUBLIC_KEY_BYTES = 1952
MLDSA_SIGNATURE_BYTES = 3309
AEAD_TAG_BYTES = 16
MAX_NAME_CHARACTERS = 64

# A request is accepted when its timestamp is at most this many seconds from the receiver clock.
MAX_CLOCK_SKEW = 300
# A used nonce is kept this much longer than its request stays acceptable, so a receiver clock
# that steps back by up to this many seconds does not make a forgotten request fresh again.
NONCE_MARGIN = 2 * MAX_CLOCK_SKEW
PAIRING_TTL = 300
MAX_PAIRING_ATTEMPTS = 5

# How the phone reached the receiver when it paired: with the receiver's own key pinned, or
# through a proxy whose certificate a public authority issued.
TRANSPORT_PINNED = "pinned"
TRANSPORT_CA = "ca"

# Crockford base32: no I, L, O or U, so a code survives being read aloud or typed.
CODE_ALPHABET = "0123456789ABCDEFGHJKMNPQRSTVWXYZ"
CODE_LENGTH = 20

# Used with fullmatch only: match with a $ would also accept a trailing line feed.
KEY_ID_PATTERN = re.compile(r"[0-9a-f]{32}")
LINK_PREFIX = "health-harbor://pair"
LINK_VERSION = "1"
HOST_PATTERN = re.compile(r"[A-Za-z0-9.-]{1,253}")
ADDRESS_PATH_PATTERN = re.compile(r"(/[A-Za-z0-9._~-]+)*/?")
HASH_PATTERN = re.compile(r"[0-9a-f]{64}")
NONCE_PATTERN = re.compile(r"[A-Za-z0-9_-]{16,64}")
BASE64URL_PATTERN = re.compile(r"[A-Za-z0-9_-]+")
MAX_TIMESTAMP = 10**12

PAIR_HINT = "On the receiver computer run: python3 -m health_harbor_receiver pair --db <database>"

SCHEMA = """
CREATE TABLE IF NOT EXISTS device (
    key_id           TEXT PRIMARY KEY,
    public_key       BLOB NOT NULL,
    name             TEXT NOT NULL,
    paired_at        TEXT NOT NULL,
    last_seen        TEXT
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
CREATE TABLE IF NOT EXISTS pending_device (
    id               INTEGER PRIMARY KEY CHECK (id = 1),
    key_id           TEXT NOT NULL,
    public_key       BLOB NOT NULL,
    mldsa_public_key BLOB NOT NULL,
    name             TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS meta (
    key   TEXT PRIMARY KEY,
    value TEXT NOT NULL
);
"""


# What a caller is told when it has not proved who it is. The reason goes to the receiver log
# only: a distinct answer would tell a stranger whether a phone is paired, whether a pairing
# code is open, what the receiver clock says and which key id is the paired one.
UNAUTHORIZED = (
    401,
    "unauthorized",
    "The receiver refused the request. Check that this phone is paired with it "
    "and that the clocks of the phone and the receiver are right.",
)
PAIRING_REFUSED = (
    403,
    "pairing_refused",
    "Pairing was refused. On the receiver computer run the pair command again "
    "and type the new code.",
)


class AuthError(Exception):
    """A request that must be refused.

    status, code and message say what happened and are for the receiver itself. `public` is
    what may be returned to the client: the same, unless the caller is unauthenticated.
    """

    def __init__(
        self, status: int, code: str, message: str, public: tuple[int, str, str] | None = None
    ) -> None:
        super().__init__(message)
        self.status = status
        self.code = code
        self.message = message
        self.public = public or (status, code, message)


@dataclass(frozen=True)
class Device:
    key_id: str
    name: str
    paired_at: str
    last_seen: str | None
    # False for a key paired before version 2: it has no ML-DSA half and cannot sign in.
    usable: bool = True


@dataclass(frozen=True)
class Envelope:
    """One sealed and signed request, as it arrived."""

    key_id: str
    timestamp: int
    nonce: str
    hpke_key_id: str
    sealed: bytes
    signature: bytes
    mldsa_signature: bytes


@dataclass(frozen=True)
class Opened:
    """A request whose two signatures were checked and whose content was opened."""

    key_id: str
    receiver_id: str
    nonce: str
    request_hash: str
    content: bytes


def b64url_decode(
    text: object, what: str, public: tuple[int, str, str] | None = None, limit: int = 512
) -> bytes:
    refusal = AuthError(401 if public else 400, "bad_request", f"{what} is not base64url", public)
    if not isinstance(text, str) or len(text) > limit or not BASE64URL_PATTERN.fullmatch(text):
        raise refusal
    try:
        return base64.urlsafe_b64decode(text + "=" * (-len(text) % 4))
    except (ValueError, binascii.Error) as error:
        raise refusal from error


def _encodes(text: str) -> bool:
    """False for text JSON lets through but UTF-8 cannot carry: a lone surrogate."""
    try:
        text.encode()
    except UnicodeEncodeError:
        return False
    return True


def b64url_encode(data: bytes) -> str:
    return base64.urlsafe_b64encode(data).rstrip(b"=").decode()


def b64url_length(size: int) -> int:
    """Characters that `size` bytes take in base64url without padding."""
    return (size * 4 + 2) // 3


def key_id_for(public_key: bytes, mldsa_public_key: bytes) -> str:
    """Short fingerprint of the phone's two public keys: 128 bits of their SHA-256, as hex."""
    return hashlib.sha256(public_key + mldsa_public_key).hexdigest()[:32]


def framed_hash(*fields: bytes) -> bytes:
    """SHA-256 over the fields, each behind its length, so no two lists hash alike."""
    digest = hashlib.sha256()
    for field in fields:
        digest.update(len(field).to_bytes(4, "big") + field)
    return digest.digest()


def canonical_string(
    method: str,
    path: str,
    sealed: bytes,
    timestamp: int,
    nonce: str,
    key_id: str,
    receiver_id: str,
    hpke_key_id: str,
) -> str:
    """The exact text the phone signs. Every part of the request that matters is in it."""
    return "\n".join(
        [
            SIGNATURE_VERSION,
            method.upper(),
            path,
            hashlib.sha256(sealed).hexdigest(),
            str(timestamp),
            nonce,
            key_id,
            receiver_id,
            hpke_key_id,
        ]
    )


def hpke_info(receiver_id: str, key_id: str, hpke_key_id: str, path: str) -> bytes:
    """Binds a sealed upload to this receiver, this phone, this key and this path."""
    return "\n".join([SIGNATURE_VERSION, receiver_id, key_id, hpke_key_id, path]).encode()


def answer_string(
    status: int, receiver_id: str, key_id: str, nonce: str, request_hash: str, answer: bytes
) -> str:
    """The exact text the receiver signs: its answer, tied to the one request it answers."""
    return "\n".join(
        [
            ANSWER_VERSION,
            str(status),
            receiver_id,
            key_id,
            nonce,
            request_hash,
            hashlib.sha256(answer).hexdigest(),
        ]
    )


def load_public_key(raw: bytes) -> ec.EllipticCurvePublicKey:
    """Accept only an uncompressed P-256 point (65 bytes). The library checks it is on the curve."""
    if len(raw) != P256_PUBLIC_KEY_BYTES or raw[0] != 4:
        raise ValueError("public key must be an uncompressed P-256 point")
    return ec.EllipticCurvePublicKey.from_encoded_point(ec.SECP256R1(), raw)


def signature_is_valid(public_key: bytes, message: bytes, signature: bytes) -> bool:
    """Check a raw ECDSA signature (r and s, 32 bytes each) made with SHA-256."""
    if len(signature) != P256_SIGNATURE_BYTES:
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


def mldsa_signature_is_valid(
    public_key: bytes, message: bytes, signature: bytes, context: bytes
) -> bool:
    """Check an ML-DSA-65 signature made with the given context string."""
    if len(public_key) != MLDSA_PUBLIC_KEY_BYTES or len(signature) != MLDSA_SIGNATURE_BYTES:
        return False
    try:
        mldsa.MLDSA65PublicKey.from_public_bytes(public_key).verify(signature, message, context)
    except (InvalidSignature, ValueError):
        return False
    return True


@functools.cache
def _nobodys_keys() -> tuple[bytes, bytes]:
    """Public keys with the right shape that no request is ever accepted under."""
    classic = ec.derive_private_key(1, ec.SECP256R1()).public_key()
    post_quantum = mldsa.MLDSA65PrivateKey.from_seed_bytes(bytes(32)).public_key()
    return (
        classic.public_bytes(
            serialization.Encoding.X962, serialization.PublicFormat.UncompressedPoint
        ),
        post_quantum.public_bytes_raw(),
    )


def checked_address(text: str) -> str:
    """A receiver address as the app accepts it: https, a plain host, nothing but an optional path.

    Raises ValueError with a reason otherwise.
    """
    try:
        parts = urllib.parse.urlsplit(text.strip())
        host, port = parts.hostname or "", parts.port
    except ValueError as error:
        raise ValueError("it is not an address") from error
    if parts.scheme.lower() != "https":
        raise ValueError("it must start with https://")
    if parts.username is not None or parts.password is not None or parts.query or parts.fragment:
        raise ValueError("it must not hold a user name, a query or a fragment")
    literal = None
    try:
        if "%" in host:
            raise ValueError("an address with an interface name is not accepted")
        literal = ipaddress.ip_address(host)
    except ValueError:
        if not HOST_PATTERN.fullmatch(host):
            raise ValueError("the host may hold letters, digits, dots and hyphens only") from None
    if not ADDRESS_PATH_PATTERN.fullmatch(parts.path):
        raise ValueError("the path holds characters that are not allowed")
    name = f"[{literal}]" if isinstance(literal, ipaddress.IPv6Address) else host.lower()
    return f"https://{name}{'' if port is None else f':{port}'}{parts.path.rstrip('/')}"


def pairing_link(address: str, code: str, transport: str, tls_key_hash: str) -> str:
    """What the pairing QR code holds: where the receiver is, the one-time code and its TLS key.

    Whoever reads it within the life of the code can pair in place of the phone. It adds nothing
    to what the pair command prints as text except the address and the public key hash.
    """
    if transport not in (TRANSPORT_PINNED, TRANSPORT_CA):
        raise ValueError("unknown transport")
    if (transport == TRANSPORT_PINNED) != bool(HASH_PATTERN.fullmatch(tls_key_hash)):
        raise ValueError("the TLS key hash belongs to the pinned transport and only to it")
    fields = {
        "v": LINK_VERSION,
        "u": checked_address(address),
        "c": normalize_code(code),
        "t": transport,
        "k": tls_key_hash,
    }
    return f"{LINK_PREFIX}?" + urllib.parse.urlencode(fields, safe=":/[]")


def normalize_code(text: str) -> str:
    """Upper case, no separators, and the look-alike letters mapped to their digits."""
    cleaned = re.sub(r"[^0-9A-Za-z]", "", text).upper()
    return cleaned.replace("O", "0").replace("I", "1").replace("L", "1")


def format_code(code: str) -> str:
    return "-".join(code[i : i + 4] for i in range(0, len(code), 4))


def pairing_key(code: str, role: str) -> bytes:
    """One key per direction, so a proof can never be played back as a confirmation."""
    info = f"{PAIRING_VERSION} {role}".encode()
    return HKDF(hashes.SHA256(), 32, salt=None, info=info).derive(normalize_code(code).encode())


def pairing_proof(
    code: str,
    public_key: bytes,
    mldsa_public_key: bytes,
    name: str,
    nonce: bytes,
    transport: str,
    tls_key_hash: str,
) -> str:
    """What the phone sends instead of the code itself: a keyed hash over its two public keys
    and over the TLS key it saw.

    Someone who intercepts the pairing request cannot swap in another key without the code,
    and a request that passed through someone else's TLS key names that key.
    """
    message = framed_hash(
        PAIRING_VERSION.encode(),
        b"device",
        public_key,
        mldsa_public_key,
        name.encode(),
        nonce,
        transport.encode(),
        tls_key_hash.encode(),
    )
    return hmac.new(pairing_key(code, "device"), message, hashlib.sha256).hexdigest()


def pairing_confirmation(
    code: str, proof: str, receiver_id: str, key_id: str, identity: Identity
) -> str:
    """What the receiver answers, so the phone knows that the receiver also holds the code and
    that the receiver's keys in the answer are the real ones."""
    message = framed_hash(
        PAIRING_VERSION.encode(),
        b"receiver",
        proof.encode(),
        receiver_id.encode(),
        key_id.encode(),
        identity.tls_key_hash.encode(),
        identity.hpke_public_key,
        identity.sign_public_key,
        identity.sign_mldsa_public_key,
    )
    return hmac.new(pairing_key(code, "receiver"), message, hashlib.sha256).hexdigest()


def read_envelope(body: bytes) -> Envelope:
    """Take a request apart. Anything that is not exactly an envelope is an unsigned request."""
    unsigned = AuthError(401, "unsigned", "The request is not signed.", UNAUTHORIZED)
    try:
        data = json.loads(body)
    except (ValueError, RecursionError) as error:
        raise unsigned from error
    if not isinstance(data, dict) or data.get("v") != ENVELOPE_VERSION:
        raise unsigned
    key_id, timestamp, nonce = data.get("key_id"), data.get("ts"), data.get("nonce")
    hpke_key_id = data.get("hpke_key_id")
    if not (
        isinstance(key_id, str)
        and KEY_ID_PATTERN.fullmatch(key_id)
        and isinstance(hpke_key_id, str)
        and KEY_ID_PATTERN.fullmatch(hpke_key_id)
        and isinstance(nonce, str)
        and NONCE_PATTERN.fullmatch(nonce)
        and type(timestamp) is int
        and 0 <= timestamp < MAX_TIMESTAMP
    ):
        raise unsigned
    enc = b64url_decode(data.get("enc"), "enc", UNAUTHORIZED, b64url_length(HPKE_ENC_BYTES))
    content = b64url_decode(
        data.get("ct"), "ct", UNAUTHORIZED, b64url_length(MAX_BODY_BYTES + AEAD_TAG_BYTES)
    )
    signature = b64url_decode(data.get("sig_p256"), "sig_p256", UNAUTHORIZED)
    mldsa_signature = b64url_decode(
        data.get("sig_mldsa"), "sig_mldsa", UNAUTHORIZED, b64url_length(MLDSA_SIGNATURE_BYTES)
    )
    if len(enc) != HPKE_ENC_BYTES:
        raise unsigned
    return Envelope(
        key_id, timestamp, nonce, hpke_key_id, enc + content, signature, mldsa_signature
    )


def _now_text() -> str:
    return datetime.now(UTC).isoformat(timespec="seconds")


class AuthStore:
    """Paired device, seen nonces and the pending pairing code, in their own SQLite file.

    It is separate from the health database, so that file stays pure data.
    """

    # Seconds to wait for another process that holds the file locked.
    lock_timeout = 10.0

    def __init__(self, path: Path) -> None:
        self.path = Path(path)
        prepare(self.path)
        with closing(self._connect()) as db:
            db.executescript(SCHEMA)
            columns = {row[1] for row in db.execute("PRAGMA table_info(device)")}
            if "mldsa_public_key" not in columns:
                # A file from before version 2. Its key stays listed but cannot sign in.
                db.execute("ALTER TABLE device ADD COLUMN mldsa_public_key BLOB")
            db.execute(
                "INSERT OR IGNORE INTO meta (key, value) VALUES ('receiver_id', ?)",
                (secrets.token_hex(16),),
            )

    def _connect(self) -> sqlite3.Connection:
        # isolation_level=None: transactions are opened by hand with BEGIN IMMEDIATE.
        db = sqlite3.connect(self.path, timeout=self.lock_timeout, isolation_level=None)
        # Deleted rows (a used pairing code, a revoked key) are overwritten, not just unlinked.
        db.execute("PRAGMA secure_delete = ON")
        return db

    def note_listening(self, address: str, transport: str) -> None:
        """Remember where the running receiver can be reached, for the pair command's QR code.

        An empty address means the receiver cannot name one itself.
        """
        with closing(self._connect()) as db, db:
            db.executemany(
                "INSERT INTO meta (key, value) VALUES (?, ?) "
                "ON CONFLICT (key) DO UPDATE SET value = excluded.value",
                [("serve_address", address), ("serve_transport", transport)],
            )

    def listening(self) -> tuple[str, str] | None:
        """Address and transport of the last start of the receiver, or None before the first."""
        with closing(self._connect()) as db:
            found = dict(
                db.execute(
                    "SELECT key, value FROM meta WHERE key IN ('serve_address', 'serve_transport')"
                )
            )
        if len(found) != 2:
            return None
        return found["serve_address"], found["serve_transport"]

    @property
    def receiver_id(self) -> str:
        with closing(self._connect()) as db:
            return db.execute("SELECT value FROM meta WHERE key = 'receiver_id'").fetchone()[0]

    def devices(self) -> list[Device]:
        with closing(self._connect()) as db:
            rows = db.execute(
                "SELECT key_id, name, paired_at, last_seen, mldsa_public_key IS NOT NULL "
                "FROM device ORDER BY paired_at"
            ).fetchall()
        return [Device(*row[:4], usable=bool(row[4])) for row in rows]

    def revoke(self, key_id_prefix: str = "") -> int:
        """Remove paired keys whose id starts with the prefix (all of them when it is empty).

        Used nonces stay until they expire: the same key can be paired again, and a request
        recorded before the revoke must not become acceptable a second time.
        """
        with closing(self._connect()) as db:
            db.execute("BEGIN IMMEDIATE")
            pattern = key_id_prefix.lower().replace("%", "").replace("_", "") + "%"
            removed = db.execute("DELETE FROM device WHERE key_id LIKE ?", (pattern,)).rowcount
            db.execute("COMMIT")
        return removed

    def start_pairing(self, now: float, replace: bool = False) -> str:
        """Create the one-time code. Refuses when a device is paired, unless replace is set.

        A key from before version 2 does not count: it cannot sign in, so it protects nothing.
        """
        with closing(self._connect()) as db:
            db.execute("BEGIN IMMEDIATE")
            if self._paired(db) and not replace:
                db.execute("ROLLBACK")
                raise AuthError(409, "already_paired", "A device is already paired.")
            code = "".join(secrets.choice(CODE_ALPHABET) for _ in range(CODE_LENGTH))
            self._drop_pairing(db)
            db.execute(
                "INSERT INTO pairing (id, code, expires_at, replace_existing) VALUES (1, ?, ?, ?)",
                (code, int(now) + PAIRING_TTL, int(replace)),
            )
            db.execute("COMMIT")
        return code

    @staticmethod
    def _paired(db: sqlite3.Connection) -> bool:
        return bool(
            db.execute("SELECT COUNT(*) FROM device WHERE mldsa_public_key IS NOT NULL").fetchone()[
                0
            ]
        )

    @staticmethod
    def _drop_pairing(db: sqlite3.Connection) -> None:
        db.execute("DELETE FROM pairing")
        db.execute("DELETE FROM pending_device")

    def complete_pairing(
        self, request: Mapping[str, object], identity: Identity, now: float
    ) -> dict[str, str]:
        """First step of pairing: remember the phone's keys if it proves it knows the code.

        Nothing is paired yet and the code stays open. The phone becomes the paired device
        when its first signed request arrives at FINISH_PATH, so an answer that got lost on
        the way leaves the receiver as it was, and the same request may simply be sent again.
        """
        bad_request = AuthError(400, "bad_request", "The pairing request is not valid.")
        public_key = b64url_decode(request.get("public_key"), "public_key")
        mldsa_public_key = b64url_decode(
            request.get("mldsa_public_key"),
            "mldsa_public_key",
            limit=b64url_length(MLDSA_PUBLIC_KEY_BYTES),
        )
        try:
            load_public_key(public_key)
            if len(mldsa_public_key) != MLDSA_PUBLIC_KEY_BYTES:
                raise ValueError
            mldsa.MLDSA65PublicKey.from_public_bytes(mldsa_public_key)
        except ValueError as error:
            raise AuthError(
                400, "bad_public_key", "The pairing request does not hold the two public keys."
            ) from error
        nonce = b64url_decode(request.get("nonce"), "nonce")
        name, transport = request.get("name"), request.get("transport")
        tls_key_hash, proof = request.get("tls_key_hash"), request.get("proof")
        if not (
            isinstance(name, str)
            and len(name) <= MAX_NAME_CHARACTERS
            and _encodes(name)
            and len(nonce) == 16
            and isinstance(proof, str)
            and HASH_PATTERN.fullmatch(proof)
            and isinstance(tls_key_hash, str)
            and (
                (transport == TRANSPORT_PINNED and HASH_PATTERN.fullmatch(tls_key_hash))
                or (transport == TRANSPORT_CA and tls_key_hash == "")
            )
        ):
            raise bad_request
        assert isinstance(transport, str)
        label = "".join(ch for ch in name if ch.isprintable()) or "device"
        key_id = key_id_for(public_key, mldsa_public_key)

        with closing(self._connect()) as db:
            db.execute("BEGIN IMMEDIATE")
            row = db.execute(
                "SELECT code, expires_at, attempts, replace_existing FROM pairing"
            ).fetchone()
            if row is None:
                db.execute("ROLLBACK")
                raise AuthError(
                    403, "no_pairing", f"No pairing is in progress. {PAIR_HINT}", PAIRING_REFUSED
                )
            code, expires_at, attempts, replace = row
            if now > expires_at:
                self._drop_pairing(db)
                db.execute("COMMIT")
                raise AuthError(
                    403,
                    "pairing_expired",
                    f"The pairing code expired. {PAIR_HINT}",
                    PAIRING_REFUSED,
                )

            expected = pairing_proof(
                code, public_key, mldsa_public_key, name, nonce, transport, tls_key_hash
            )
            if not hmac.compare_digest(proof, expected):
                # A wrong guess costs an attempt. After a few the code is thrown away.
                if attempts + 1 >= MAX_PAIRING_ATTEMPTS:
                    self._drop_pairing(db)
                else:
                    db.execute("UPDATE pairing SET attempts = attempts + 1")
                db.execute("COMMIT")
                raise AuthError(
                    403, "pairing_failed", "The pairing code does not match.", PAIRING_REFUSED
                )

            # Only a caller that knows the code gets here, so the answers may say what is wrong.
            if transport == TRANSPORT_PINNED and not hmac.compare_digest(
                tls_key_hash, identity.tls_key_hash
            ):
                db.execute("ROLLBACK")
                raise AuthError(
                    403,
                    "wrong_tls_key",
                    "The phone did not see this receiver's TLS key. Something between the "
                    "phone and the receiver answered in its place.",
                )
            if self._paired(db) and not replace:
                db.execute("ROLLBACK")
                raise AuthError(409, "already_paired", "A device is already paired.")
            claimed = db.execute("SELECT key_id FROM pending_device").fetchone()
            if claimed is not None and claimed[0] != key_id:
                db.execute("ROLLBACK")
                raise AuthError(409, "pairing_claimed", "Another phone is using this pairing code.")

            db.execute(
                "INSERT OR REPLACE INTO pending_device "
                "(id, key_id, public_key, mldsa_public_key, name) VALUES (1, ?, ?, ?, ?)",
                (key_id, public_key, mldsa_public_key, label),
            )
            receiver_id = db.execute("SELECT value FROM meta WHERE key = 'receiver_id'").fetchone()[
                0
            ]
            db.execute("COMMIT")
        return {
            "receiver_id": receiver_id,
            "key_id": key_id,
            "tls_key_hash": identity.tls_key_hash,
            "hpke_public_key": b64url_encode(identity.hpke_public_key),
            "hpke_key_id": identity.hpke_key_id,
            "sign_public_key": b64url_encode(identity.sign_public_key),
            "sign_mldsa_public_key": b64url_encode(identity.sign_mldsa_public_key),
            "confirm": pairing_confirmation(code, proof, receiver_id, key_id, identity),
        }

    def open_request(
        self, method: str, path: str, body: bytes, identity: Identity, now: float
    ) -> Opened:
        """Check both signatures of a request and open its content, or raise AuthError.

        Until the signatures are verified every refusal carries the same public answer. At
        FINISH_PATH the phone that holds the pairing code may sign in, and doing so makes it
        the paired device.
        """
        envelope = read_envelope(body)
        finishing = path == FINISH_PATH
        with closing(self._connect()) as db:
            unknown_key = AuthError(
                401, "unknown_key", "This device is not paired with the receiver.", UNAUTHORIZED
            )
            row = db.execute(
                "SELECT public_key, mldsa_public_key FROM device "
                "WHERE key_id = ? AND mldsa_public_key IS NOT NULL",
                (envelope.key_id,),
            ).fetchone()
            pending = False
            if row is None and finishing:
                row = db.execute(
                    "SELECT public_key, mldsa_public_key FROM pending_device WHERE key_id = ?",
                    (envelope.key_id,),
                ).fetchone()
                pending = row is not None
            known = row is not None
            # An unknown key id goes through the same signature checks, against keys nobody
            # holds, so that the time an answer takes says less about which key id is paired.
            public_key, mldsa_public_key = row if known else _nobodys_keys()

            receiver_id = db.execute("SELECT value FROM meta WHERE key = 'receiver_id'").fetchone()[
                0
            ]
            message = canonical_string(
                method,
                path,
                envelope.sealed,
                envelope.timestamp,
                envelope.nonce,
                envelope.key_id,
                receiver_id,
                envelope.hpke_key_id,
            ).encode()
            # Both must hold: breaking one of the two schemes is not enough to sign in.
            signed = signature_is_valid(
                public_key, message, envelope.signature
            ) and mldsa_signature_is_valid(
                mldsa_public_key, message, envelope.mldsa_signature, SIGNATURE_VERSION.encode()
            )
            if not known:
                raise unknown_key
            if not signed:
                raise AuthError(
                    401, "bad_signature", "The signatures do not match the request.", UNAUTHORIZED
                )

            # From here on the caller holds the paired keys, so the answers may say what is wrong.
            if abs(now - envelope.timestamp) > MAX_CLOCK_SKEW:
                raise AuthError(
                    401, "stale", "The request timestamp is too far from the receiver clock."
                )

            # Only a correctly signed request gets here, so strangers cannot fill the table.
            db.execute("BEGIN IMMEDIATE")
            # The key may have been revoked or replaced while the signatures were being checked.
            if pending:
                still_known = db.execute(
                    "SELECT 1 FROM pending_device, pairing "
                    "WHERE key_id = ? AND public_key = ? AND expires_at >= ?",
                    (envelope.key_id, public_key, int(now)),
                ).fetchone()
            else:
                still_known = db.execute(
                    "SELECT 1 FROM device WHERE key_id = ? AND public_key = ?",
                    (envelope.key_id, public_key),
                ).fetchone()
            if still_known is None:
                db.execute("ROLLBACK")
                raise unknown_key
            db.execute("DELETE FROM nonce WHERE expires_at < ?", (int(now),))
            try:
                db.execute(
                    "INSERT INTO nonce (key_id, nonce, expires_at) VALUES (?, ?, ?)",
                    (
                        envelope.key_id,
                        envelope.nonce,
                        envelope.timestamp + MAX_CLOCK_SKEW + NONCE_MARGIN,
                    ),
                )
            except sqlite3.IntegrityError as error:
                db.execute("ROLLBACK")
                raise AuthError(401, "replay", "This request was already received.") from error
            if pending:
                # The phone proved it holds both keys and got the answer to its pairing
                # request. Now it takes the place of whatever was paired, and the code is spent.
                name = db.execute("SELECT name FROM pending_device").fetchone()[0]
                db.execute("DELETE FROM device")
                db.execute(
                    "INSERT INTO device (key_id, public_key, mldsa_public_key, name, paired_at) "
                    "VALUES (?, ?, ?, ?, ?)",
                    (envelope.key_id, public_key, mldsa_public_key, name, _now_text()),
                )
                self._drop_pairing(db)
            db.execute(
                "UPDATE device SET last_seen = ? WHERE key_id = ?", (_now_text(), envelope.key_id)
            )
            db.execute("COMMIT")

        if not hmac.compare_digest(envelope.hpke_key_id, identity.hpke_key_id):
            raise AuthError(
                409,
                "receiver_key_changed",
                "The request was sealed for a key this receiver no longer has. Pair again.",
            )
        info = hpke_info(receiver_id, envelope.key_id, envelope.hpke_key_id, path)
        try:
            content = identity.open(envelope.sealed, info)
        except SealedError as error:
            raise AuthError(400, "bad_request", "The request could not be opened.") from error
        return Opened(
            envelope.key_id,
            receiver_id,
            envelope.nonce,
            hashlib.sha256(envelope.sealed).hexdigest(),
            content,
        )
