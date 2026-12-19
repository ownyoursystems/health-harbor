"""A stand-in for the phone: holds a throwaway P-256 key and signs requests the way the app does."""

import secrets

from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import ec
from cryptography.hazmat.primitives.asymmetric.utils import decode_dss_signature

from health_harbor_receiver.auth import (
    HEADER_KEY_ID,
    HEADER_NONCE,
    HEADER_SIGNATURE,
    HEADER_TIMESTAMP,
    AuthStore,
    b64url_encode,
    canonical_string,
    key_id_for,
    pairing_proof,
)


class Phone:
    def __init__(self) -> None:
        self.private_key = ec.generate_private_key(ec.SECP256R1())
        self.public_key = self.private_key.public_key().public_bytes(
            serialization.Encoding.X962, serialization.PublicFormat.UncompressedPoint
        )
        self.public_key_b64 = b64url_encode(self.public_key)
        self.key_id = key_id_for(self.public_key)
        self.receiver_id = ""

    def sign(self, message: bytes) -> str:
        r, s = decode_dss_signature(self.private_key.sign(message, ec.ECDSA(hashes.SHA256())))
        return b64url_encode(r.to_bytes(32, "big") + s.to_bytes(32, "big"))

    def headers(
        self,
        method: str,
        path: str,
        body: bytes,
        now: float,
        nonce: str | None = None,
        key_id: str | None = None,
    ) -> dict[str, str]:
        nonce = nonce or b64url_encode(secrets.token_bytes(16))
        key_id = key_id or self.key_id
        text = canonical_string(method, path, body, int(now), nonce, key_id, self.receiver_id)
        return {
            HEADER_KEY_ID: key_id,
            HEADER_TIMESTAMP: str(int(now)),
            HEADER_NONCE: nonce,
            HEADER_SIGNATURE: self.sign(text.encode()),
        }

    def pair_with(self, store: AuthStore, now: float, replace: bool = False) -> None:
        code = store.start_pairing(now, replace=replace)
        proof = pairing_proof(code, self.public_key_b64)
        self.receiver_id = store.complete_pairing(self.public_key_b64, "test phone", proof, now)[
            "receiver_id"
        ]
