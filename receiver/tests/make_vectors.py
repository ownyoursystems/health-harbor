"""Builds the test vectors that the receiver tests and the app tests both check.

Everything in the file is synthetic: the keys come from fixed, public byte strings and protect
nothing. The file is made in three steps, because each side contributes what only it can make:

    python3 -m tests.make_vectors receiver     keys of the receiver, keys of the phone, pairing
    HARBOR_WRITE_VECTORS=<file> swift test     a sealed, signed request made by the app code
    python3 -m tests.make_vectors answer       the receiver's signed answer to that request

A second file holds pairing links and the QR codes made from them. It needs one step:

    python3 -m tests.make_vectors qr

Run from the receiver folder. The app tests read a copy in ios/HarborCore/Tests.
"""

import hashlib
import json
import sys
from pathlib import Path

from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric import ec, mldsa

from health_harbor_receiver import qr
from health_harbor_receiver.auth import (
    ANSWER_VERSION,
    TRANSPORT_CA,
    TRANSPORT_PINNED,
    answer_string,
    b64url_decode,
    b64url_encode,
    key_id_for,
    pairing_confirmation,
    pairing_link,
    pairing_proof,
)
from health_harbor_receiver.identity import Identity

VECTOR_FILE = Path(__file__).parent / "vectors" / "protocol-v2.json"
APP_COPY = (
    Path(__file__).parents[2] / "ios/HarborCore/Tests/HarborCoreTests/Vectors/protocol-v2.json"
)

QR_VECTOR_FILE = VECTOR_FILE.with_name("pairing-qr-v1.json")
QR_APP_COPY = APP_COPY.with_name("pairing-qr-v1.json")

IDENTITY_SEED = bytes(range(32))
# The app's test signer: a P-256 key made of the bytes 1 to 32, an ML-DSA-65 seed of 33 to 64.
PHONE_P256 = bytes(range(1, 33))
PHONE_MLDSA_SEED = bytes(range(33, 65))
RECEIVER_ID = "cd" * 16
CODE = "ABCD-EFGH-JKMN-PQRS-TVWX"
NAME = "iPhone"
PAIRING_NONCE = bytes(range(16))
ANSWER = '{"ok": true, "stored": 1, "days": ["2026-03-09"]}'


def phone_keys() -> tuple[bytes, bytes]:
    private = ec.derive_private_key(int.from_bytes(PHONE_P256, "big"), ec.SECP256R1())
    point = private.public_key().public_bytes(
        serialization.Encoding.X962, serialization.PublicFormat.UncompressedPoint
    )
    post_quantum = mldsa.MLDSA65PrivateKey.from_seed_bytes(PHONE_MLDSA_SEED)
    return point, post_quantum.public_key().public_bytes_raw()


def receiver_part() -> dict:
    """Everything that follows from the fixed inputs alone."""
    identity = Identity(IDENTITY_SEED)
    public_key, mldsa_public_key = phone_keys()
    key_id = key_id_for(public_key, mldsa_public_key)
    proof = pairing_proof(
        CODE,
        public_key,
        mldsa_public_key,
        NAME,
        PAIRING_NONCE,
        TRANSPORT_PINNED,
        identity.tls_key_hash,
    )
    return {
        "note": "Synthetic test vectors. The keys come from public byte strings.",
        "code": CODE,
        "receiver": {
            "identity_seed": IDENTITY_SEED.hex(),
            "receiver_id": RECEIVER_ID,
            "tls_key_hash": identity.tls_key_hash,
            "hpke_public_key": b64url_encode(identity.hpke_public_key),
            "hpke_key_id": identity.hpke_key_id,
            "sign_public_key": b64url_encode(identity.sign_public_key),
            "sign_mldsa_public_key": b64url_encode(identity.sign_mldsa_public_key),
        },
        "phone": {
            "public_key": b64url_encode(public_key),
            "mldsa_public_key": b64url_encode(mldsa_public_key),
            "key_id": key_id,
        },
        "pairing": {
            "name": NAME,
            "nonce": b64url_encode(PAIRING_NONCE),
            "transport": TRANSPORT_PINNED,
            "proof": proof,
            "confirm": pairing_confirmation(CODE, proof, RECEIVER_ID, key_id, identity),
        },
    }


def sealed_bytes(envelope: dict) -> bytes:
    return b64url_decode(envelope["enc"], "enc", limit=4096) + b64url_decode(
        envelope["ct"], "ct", limit=4096
    )


def answer_part(vectors: dict) -> dict:
    """The receiver's signed answer to the request the app code made."""
    envelope = json.loads(vectors["request"]["envelope"])
    request_hash = hashlib.sha256(sealed_bytes(envelope)).hexdigest()
    text = answer_string(
        200, RECEIVER_ID, envelope["key_id"], envelope["nonce"], request_hash, ANSWER.encode()
    )
    classic, post_quantum = Identity(IDENTITY_SEED).sign(text.encode(), ANSWER_VERSION.encode())
    return {
        "status": 200,
        "answer": ANSWER,
        "signed_text": text,
        "sig_p256": b64url_encode(classic),
        "sig_mldsa": b64url_encode(post_quantum),
    }


def qr_part() -> dict:
    """Pairing links, and QR codes of several sizes for the app tests to read back."""
    tls_key_hash = Identity(IDENTITY_SEED).tls_key_hash
    addresses = {
        "pinned": ("https://192.168.1.20:8787", TRANSPORT_PINNED),
        "name": ("https://my-mac.local:8787", TRANSPORT_PINNED),
        "ipv6": ("https://[fd7a:115c:a1e0::1]:8787", TRANSPORT_PINNED),
        "public": ("https://harbor.example.org/receiver", TRANSPORT_CA),
    }
    links = {}
    for name, (address, transport) in addresses.items():
        key = tls_key_hash if transport == TRANSPORT_PINNED else ""
        links[name] = {
            "address": address,
            "transport": transport,
            "link": pairing_link(address, CODE, transport, key),
        }
    filler = "".join(chr(97 + index % 26) for index in range(331))
    texts = [link["link"] for link in links.values()]
    texts += [filler[:length] for length in (1, 14, 26, 42, 62, 84, 106, 122, 152, 213, 251, 287)]
    texts.append(filler)
    return {
        "note": "Synthetic test vectors. The code and the key hash protect nothing.",
        "code": CODE,
        "links": links,
        "codes": [
            {
                "text": text,
                "rows": [
                    "".join("1" if dark else "0" for dark in row)
                    for row in qr.encode(text.encode())
                ],
            }
            for text in texts
        ],
    }


def main(step: str) -> None:
    if step == "qr":
        text = json.dumps(qr_part(), indent=1, sort_keys=True) + "\n"
        QR_VECTOR_FILE.write_text(text)
        QR_APP_COPY.write_text(text)
        return
    vectors = json.loads(VECTOR_FILE.read_text()) if VECTOR_FILE.exists() else {}
    if step == "receiver":
        vectors = receiver_part() | {k: v for k, v in vectors.items() if k in ("request", "answer")}
    elif step == "answer":
        vectors = json.loads(APP_COPY.read_text())
        vectors["answer"] = answer_part(vectors)
    else:
        raise SystemExit(__doc__)
    text = json.dumps(vectors, indent=1, sort_keys=True) + "\n"
    VECTOR_FILE.parent.mkdir(exist_ok=True)
    VECTOR_FILE.write_text(text)
    APP_COPY.parent.mkdir(exist_ok=True)
    APP_COPY.write_text(text)


if __name__ == "__main__":
    main(sys.argv[1] if len(sys.argv) == 2 else "")
