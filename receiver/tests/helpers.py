"""A stand-in for the phone: holds throwaway keys and builds requests the way the app does."""

import hashlib
import json
import secrets

from cryptography.hazmat.primitives import hashes, hpke, serialization
from cryptography.hazmat.primitives.asymmetric import ec, mldsa, mlkem, x25519
from cryptography.hazmat.primitives.asymmetric.utils import decode_dss_signature

from health_harbor_receiver.auth import (
    ANSWER_VERSION,
    ENVELOPE_VERSION,
    FINISH_PATH,
    PAIRING_SCHEMA,
    SIGNATURE_VERSION,
    TRANSPORT_CA,
    AuthStore,
    answer_string,
    b64url_decode,
    b64url_encode,
    canonical_string,
    hpke_info,
    key_id_for,
    mldsa_signature_is_valid,
    pairing_confirmation,
    pairing_proof,
    signature_is_valid,
)
from health_harbor_receiver.identity import HPKE_ENC_BYTES, HPKE_SUITE, Identity


def hpke_public_key(raw: bytes) -> hpke.MLKEM768X25519PublicKey:
    return hpke.MLKEM768X25519PublicKey(
        mlkem.MLKEM768PublicKey.from_public_bytes(raw[:1184]),
        x25519.X25519PublicKey.from_public_bytes(raw[1184:]),
    )


class Phone:
    def __init__(self) -> None:
        self.private_key = ec.generate_private_key(ec.SECP256R1())
        self.public_key = self.private_key.public_key().public_bytes(
            serialization.Encoding.X962, serialization.PublicFormat.UncompressedPoint
        )
        self.mldsa_private_key = mldsa.MLDSA65PrivateKey.generate()
        self.mldsa_public_key = self.mldsa_private_key.public_key().public_bytes_raw()
        self.key_id = key_id_for(self.public_key, self.mldsa_public_key)
        # What pairing gives the phone.
        self.receiver_id = ""
        self.hpke_public_key = b""
        self.hpke_key_id = ""
        self.sign_public_key = b""
        self.sign_mldsa_public_key = b""
        self.tls_key_hash = ""
        # Nonce and hash of the request built last, for checking its answer.
        self.last_nonce = ""
        self.last_request_hash = ""

    def sign(self, message: bytes) -> bytes:
        r, s = decode_dss_signature(self.private_key.sign(message, ec.ECDSA(hashes.SHA256())))
        return r.to_bytes(32, "big") + s.to_bytes(32, "big")

    def pair_request(
        self,
        code: str,
        transport: str = TRANSPORT_CA,
        tls_key_hash: str = "",
        name: str = "test phone",
    ) -> dict[str, object]:
        """Body of POST /v2/pair."""
        nonce = secrets.token_bytes(16)
        proof = pairing_proof(
            code, self.public_key, self.mldsa_public_key, name, nonce, transport, tls_key_hash
        )
        return {
            "schema": PAIRING_SCHEMA,
            "public_key": b64url_encode(self.public_key),
            "mldsa_public_key": b64url_encode(self.mldsa_public_key),
            "name": name,
            "nonce": b64url_encode(nonce),
            "transport": transport,
            "tls_key_hash": tls_key_hash,
            "proof": proof,
        }

    def accept(self, code: str, request: dict[str, object], answer: dict[str, str]) -> None:
        """Check the receiver's confirmation the way the app does, then keep its keys."""
        identity = _AnsweredIdentity(answer)
        expected = pairing_confirmation(
            code, str(request["proof"]), answer["receiver_id"], self.key_id, identity
        )
        if answer["key_id"] != self.key_id or answer["confirm"] != expected:
            raise AssertionError("the receiver did not confirm the pairing")
        self.receiver_id = answer["receiver_id"]
        self.hpke_public_key = identity.hpke_public_key
        self.hpke_key_id = answer["hpke_key_id"]
        self.sign_public_key = identity.sign_public_key
        self.sign_mldsa_public_key = identity.sign_mldsa_public_key
        self.tls_key_hash = identity.tls_key_hash

    def envelope(
        self,
        method: str,
        path: str,
        content: bytes,
        now: float,
        nonce: str | None = None,
        key_id: str | None = None,
        changes: dict[str, object] | None = None,
    ) -> bytes:
        """A sealed and signed request body. `changes` overwrites fields after signing."""
        nonce = nonce or b64url_encode(secrets.token_bytes(16))
        key_id = key_id or self.key_id
        info = hpke_info(self.receiver_id, key_id, self.hpke_key_id, path)
        sealed = HPKE_SUITE.encrypt(content, hpke_public_key(self.hpke_public_key), info)
        text = canonical_string(
            method, path, sealed, int(now), nonce, key_id, self.receiver_id, self.hpke_key_id
        ).encode()
        self.last_nonce = nonce
        self.last_request_hash = hashlib.sha256(sealed).hexdigest()
        fields: dict[str, object] = {
            "v": ENVELOPE_VERSION,
            "key_id": key_id,
            "ts": int(now),
            "nonce": nonce,
            "hpke_key_id": self.hpke_key_id,
            "enc": b64url_encode(sealed[:HPKE_ENC_BYTES]),
            "ct": b64url_encode(sealed[HPKE_ENC_BYTES:]),
            "sig_p256": b64url_encode(self.sign(text)),
            "sig_mldsa": b64url_encode(
                self.mldsa_private_key.sign(text, SIGNATURE_VERSION.encode())
            ),
        }
        return json.dumps(fields | (changes or {})).encode()

    def read_answer(self, status: int, reply: dict[str, str]) -> dict:
        """Check both signatures of the answer to the request built last, then return it."""
        answer = reply["answer"].encode()
        text = answer_string(
            status, self.receiver_id, self.key_id, self.last_nonce, self.last_request_hash, answer
        ).encode()
        if not (
            signature_is_valid(self.sign_public_key, text, b64url_decode(reply["sig_p256"], "sig"))
            and mldsa_signature_is_valid(
                self.sign_mldsa_public_key,
                text,
                b64url_decode(reply["sig_mldsa"], "sig", limit=8192),
                ANSWER_VERSION.encode(),
            )
        ):
            raise AssertionError("the answer is not signed by the paired receiver")
        return json.loads(answer)

    def pair_with(
        self, store: AuthStore, identity: Identity, now: float, replace: bool = False
    ) -> None:
        """Both steps of pairing, straight on the store."""
        code = store.start_pairing(now, replace=replace)
        request = self.pair_request(code)
        self.accept(code, request, store.complete_pairing(request, identity, now))
        store.open_request(
            "POST", FINISH_PATH, self.envelope("POST", FINISH_PATH, b"{}", now), identity, now
        )


class _AnsweredIdentity:
    """The receiver's public keys as its pairing answer states them."""

    def __init__(self, answer: dict[str, str]) -> None:
        self.tls_key_hash = answer["tls_key_hash"]
        self.hpke_public_key = b64url_decode(answer["hpke_public_key"], "key", limit=4096)
        self.sign_public_key = b64url_decode(answer["sign_public_key"], "key")
        self.sign_mldsa_public_key = b64url_decode(
            answer["sign_mldsa_public_key"], "key", limit=4096
        )
