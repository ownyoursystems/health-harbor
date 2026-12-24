"""The shared vector file: requests made by the app code are accepted, values made here are fixed"""

import json
import sqlite3
import tempfile
import unittest
from contextlib import closing
from pathlib import Path

from cryptography.exceptions import InvalidSignature
from cryptography.hazmat.primitives import hashes
from cryptography.hazmat.primitives.asymmetric import ec, mldsa
from cryptography.hazmat.primitives.asymmetric.utils import encode_dss_signature

from health_harbor_receiver.auth import ANSWER_VERSION, AuthStore, b64url_decode
from health_harbor_receiver.identity import Identity
from tests.make_vectors import APP_COPY, VECTOR_FILE, answer_part, receiver_part


def raw(text: str) -> bytes:
    return b64url_decode(text, "vector", limit=8192)


class VectorTests(unittest.TestCase):
    def setUp(self) -> None:
        self.vectors = json.loads(VECTOR_FILE.read_text())
        self.identity = Identity(bytes.fromhex(self.vectors["receiver"]["identity_seed"]))

    def test_both_copies_are_the_same_file(self) -> None:
        self.assertEqual(VECTOR_FILE.read_bytes(), APP_COPY.read_bytes())

    def test_keys_and_pairing_values_follow_from_the_fixed_inputs(self) -> None:
        made = receiver_part()
        for part in ("code", "receiver", "phone", "pairing"):
            with self.subTest(part=part):
                self.assertEqual(self.vectors[part], made[part])

    def paired_store(self) -> AuthStore:
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        store = AuthStore(Path(folder.name) / "auth.db")
        phone = self.vectors["phone"]
        with closing(sqlite3.connect(store.path)) as db, db:
            db.execute(
                "UPDATE meta SET value = ? WHERE key = 'receiver_id'",
                (self.vectors["receiver"]["receiver_id"],),
            )
            db.execute(
                "INSERT INTO device (key_id, public_key, mldsa_public_key, name, paired_at) "
                "VALUES (?, ?, ?, 'iPhone', '2026-03-10T00:00:00Z')",
                (phone["key_id"], raw(phone["public_key"]), raw(phone["mldsa_public_key"])),
            )
        return store

    def test_request_made_by_the_app_code_is_accepted_and_opened(self) -> None:
        request = self.vectors["request"]
        body = request["envelope"].encode()
        now = json.loads(body)["ts"]
        opened = self.paired_store().open_request("POST", request["path"], body, self.identity, now)
        self.assertEqual(opened.content, request["content"].encode())
        self.assertEqual(opened.key_id, self.vectors["phone"]["key_id"])

    def test_request_made_by_the_app_code_is_refused_at_another_path(self) -> None:
        request = self.vectors["request"]
        body = request["envelope"].encode()
        now = json.loads(body)["ts"]
        with self.assertRaises(Exception) as caught:
            self.paired_store().open_request("POST", "/v2/status", body, self.identity, now)
        self.assertEqual(getattr(caught.exception, "status", None), 401)

    def test_answer_text_is_fixed_and_its_signatures_verify(self) -> None:
        answer = self.vectors["answer"]
        self.assertEqual(answer_part(self.vectors)["signed_text"], answer["signed_text"])
        text = answer["signed_text"].encode()
        signature = raw(answer["sig_p256"])
        classic = ec.EllipticCurvePublicKey.from_encoded_point(
            ec.SECP256R1(), self.identity.sign_public_key
        )
        classic.verify(
            encode_dss_signature(
                int.from_bytes(signature[:32], "big"), int.from_bytes(signature[32:], "big")
            ),
            text,
            ec.ECDSA(hashes.SHA256()),
        )
        post_quantum = mldsa.MLDSA65PublicKey.from_public_bytes(self.identity.sign_mldsa_public_key)
        post_quantum.verify(raw(answer["sig_mldsa"]), text, ANSWER_VERSION.encode())
        with self.assertRaises(InvalidSignature):
            post_quantum.verify(raw(answer["sig_mldsa"]), text, b"another context")


if __name__ == "__main__":
    unittest.main()
