"""The receiver's own keys: the TLS key the phone pins, the key that opens uploads and the
keys that sign answers.

All of them are derived from one 32-byte secret, so only that secret has to be kept. The
certificate is made again at every start: the phone pins the key, not the certificate.
"""

import hashlib
import secrets
import ssl
import tempfile
from datetime import UTC, datetime, timedelta
from pathlib import Path

from cryptography import x509
from cryptography.exceptions import InvalidTag
from cryptography.hazmat.primitives import hashes, hpke, serialization
from cryptography.hazmat.primitives.asymmetric import ec, mldsa, mlkem, x25519
from cryptography.hazmat.primitives.asymmetric.utils import decode_dss_signature
from cryptography.hazmat.primitives.kdf.hkdf import HKDF
from cryptography.x509.oid import NameOID

from .keys import KEY_BYTES, KeySource, obtain

DERIVATION_VERSION = b"health-harbor-identity-v1 "
P256_ORDER = 0xFFFFFFFF00000000FFFFFFFFFFFFFFFFBCE6FAADA7179E84F3B9CAC2FC632551
CERTIFICATE_DAYS = 3650
# The name OpenSSL 3.5 and later use for the hybrid group of ML-KEM-768 and X25519.
HYBRID_GROUP = "X25519MLKEM768"
HPKE_SUITE = hpke.Suite(hpke.KEM.MLKEM768_X25519, hpke.KDF.HKDF_SHA256, hpke.AEAD.AES_256_GCM)
# Bytes of the encapsulated key that precede the ciphertext of a sealed upload.
HPKE_ENC_BYTES = 1120


class SealedError(ValueError):
    """A sealed upload that this receiver's key does not open."""


def _derive(seed: bytes, label: bytes, length: int) -> bytes:
    return HKDF(hashes.SHA256(), length, salt=None, info=DERIVATION_VERSION + label).derive(seed)


def _p256(seed: bytes, label: bytes) -> ec.EllipticCurvePrivateKey:
    # 48 bytes reduced to the group order: the bias is far below anything measurable.
    value = int.from_bytes(_derive(seed, label, 48), "big") % (P256_ORDER - 1) + 1
    return ec.derive_private_key(value, ec.SECP256R1())


def _point(key: ec.EllipticCurvePrivateKey) -> bytes:
    return key.public_key().public_bytes(
        serialization.Encoding.X962, serialization.PublicFormat.UncompressedPoint
    )


def hybrid_key_exchange_available() -> bool:
    """Whether the TLS library of this Python offers the hybrid post-quantum group.

    Python before 3.15 cannot ask for a group, so this reads the library version: OpenSSL has
    X25519MLKEM768 in its default list from 3.5 on.
    """
    return ssl.OPENSSL_VERSION.startswith("OpenSSL ") and ssl.OPENSSL_VERSION_INFO >= (3, 5)


class Identity:
    def __init__(self, seed: bytes) -> None:
        if len(seed) != KEY_BYTES:
            raise ValueError("the identity secret must be 32 bytes")
        self._tls = _p256(seed, b"tls")
        self._sign = _p256(seed, b"answer p256")
        self._sign_mldsa = mldsa.MLDSA65PrivateKey.from_seed_bytes(
            _derive(seed, b"answer mldsa", 32)
        )
        kem = mlkem.MLKEM768PrivateKey.from_seed_bytes(_derive(seed, b"hpke mlkem", 64))
        exchange = x25519.X25519PrivateKey.from_private_bytes(_derive(seed, b"hpke x25519", 32))
        self._hpke = hpke.MLKEM768X25519PrivateKey(kem, exchange)

        # ML-KEM-768 key (1184 bytes) followed by the X25519 key (32 bytes), as X-Wing defines.
        self.hpke_public_key = (
            kem.public_key().public_bytes_raw() + exchange.public_key().public_bytes_raw()
        )
        self.hpke_key_id = hashlib.sha256(self.hpke_public_key).hexdigest()[:32]
        self.sign_public_key = _point(self._sign)
        self.sign_mldsa_public_key = self._sign_mldsa.public_key().public_bytes_raw()
        # What the phone pins: SHA-256 of the uncompressed point of the TLS key.
        self.tls_key_hash = hashlib.sha256(_point(self._tls)).hexdigest()

    def open(self, sealed: bytes, info: bytes) -> bytes:
        try:
            return HPKE_SUITE.decrypt(sealed, self._hpke, info)
        except (InvalidTag, ValueError) as error:
            raise SealedError("the upload could not be opened") from error

    def sign(self, message: bytes, context: bytes) -> tuple[bytes, bytes]:
        """ECDSA P-256 as r and s (64 bytes) and ML-DSA-65 over the same message."""
        r, s = decode_dss_signature(self._sign.sign(message, ec.ECDSA(hashes.SHA256())))
        classic = r.to_bytes(32, "big") + s.to_bytes(32, "big")
        return classic, self._sign_mldsa.sign(message, context)

    def tls_context(self) -> ssl.SSLContext:
        """A TLS 1.3 server context with a new self-signed certificate for the pinned key."""
        name = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, "health-harbor-receiver")])
        now = datetime.now(UTC)
        certificate = (
            x509.CertificateBuilder()
            .subject_name(name)
            .issuer_name(name)
            .public_key(self._tls.public_key())
            .serial_number(x509.random_serial_number())
            .not_valid_before(now - timedelta(days=1))
            .not_valid_after(now + timedelta(days=CERTIFICATE_DAYS))
            .sign(self._tls, hashes.SHA256())
        )
        context = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
        context.minimum_version = ssl.TLSVersion.TLSv1_3
        context.set_alpn_protocols(["http/1.1"])
        # The library loads keys from files only. The file is encrypted with a password that
        # exists for this call, and is removed right after.
        password = secrets.token_hex(32)
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "tls.pem"
            path.touch(mode=0o600)
            path.write_bytes(
                self._tls.private_bytes(
                    serialization.Encoding.PEM,
                    serialization.PrivateFormat.PKCS8,
                    serialization.BestAvailableEncryption(password.encode()),
                )
                + certificate.public_bytes(serialization.Encoding.PEM)
            )
            context.load_cert_chain(path, password=password)
        return context


def load_identity(source: KeySource, receiver_id: str) -> tuple[Identity, bool]:
    """The identity of this receiver, and whether its secret was made just now."""
    seed, created = obtain(source, receiver_id)
    return Identity(seed), created
