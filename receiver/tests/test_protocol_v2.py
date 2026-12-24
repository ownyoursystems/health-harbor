"""Version 2 of the protocol: two-step pairing, sealed and signed requests, signed answers."""

import hashlib
import json
import secrets
import sqlite3
import tempfile
import time
import unittest
from contextlib import closing
from pathlib import Path
from unittest import mock

from cryptography import x509
from cryptography.hazmat.primitives import serialization

from health_harbor_receiver.auth import (
    ANSWER_VERSION,
    FINISH_PATH,
    MAX_PAIRING_ATTEMPTS,
    PAIRING_TTL,
    SIGNATURE_VERSION,
    AuthError,
    AuthStore,
    answer_string,
    b64url_encode,
    canonical_string,
    hpke_info,
)
from health_harbor_receiver.identity import HPKE_ENC_BYTES, HPKE_SUITE, Identity
from health_harbor_receiver.limits import Limits
from health_harbor_receiver.server import (
    MAX_ENVELOPE_BYTES,
    MAX_PAIR_BODY_BYTES,
)
from health_harbor_receiver.validation import MAX_BODY_BYTES

from .helpers import Phone, hpke_public_key
from .test_auth import BODY, NOW, PATH, StoreCase, learn
from .test_limits import RawClientCase
from .test_server import ServerCase, learn_receiver
from .test_tls import TLSCase

V1_PATHS = ["/v1/days", "/v1/status", "/v1/pair", "/v1/", "/v1/anything/else"]


def sealed_envelope(
    phone: Phone,
    path: str,
    sealed: bytes,
    now: float,
    hpke_key_id: str | None = None,
) -> bytes:
    """An envelope with valid signatures over `sealed`, whatever it holds."""
    hpke_key_id = hpke_key_id or phone.hpke_key_id
    nonce = b64url_encode(secrets.token_bytes(16))
    text = canonical_string(
        "POST", path, sealed, int(now), nonce, phone.key_id, phone.receiver_id, hpke_key_id
    ).encode()
    phone.last_nonce = nonce
    phone.last_request_hash = hashlib.sha256(sealed).hexdigest()
    return json.dumps(
        {
            "v": 2,
            "key_id": phone.key_id,
            "ts": int(now),
            "nonce": nonce,
            "hpke_key_id": hpke_key_id,
            "enc": b64url_encode(sealed[:HPKE_ENC_BYTES]),
            "ct": b64url_encode(sealed[HPKE_ENC_BYTES:]),
            "sig_p256": b64url_encode(phone.sign(text)),
            "sig_mldsa": b64url_encode(
                phone.mldsa_private_key.sign(text, SIGNATURE_VERSION.encode())
            ),
        }
    ).encode()


def seal(phone: Phone, content: bytes, path: str) -> bytes:
    info = hpke_info(phone.receiver_id, phone.key_id, phone.hpke_key_id, path)
    return HPKE_SUITE.encrypt(content, hpke_public_key(phone.hpke_public_key), info)


class PairingTests(ServerCase):
    paired = False
    # Wrong proofs must reach the pairing code, not the per-address failure block.
    limits = Limits(failure_limit=0)

    def step_one(self, phone: Phone, code: str, **options: str) -> tuple[int, dict, dict]:
        request = phone.pair_request(code, **options)
        status, reply = self.send("POST", "/v2/pair", json.dumps(request).encode(), {})
        return status, reply, request

    def accepted(self, phone: Phone, code: str, **options: str) -> dict:
        status, reply, request = self.step_one(phone, code, **options)
        self.assertEqual(status, 200)
        phone.accept(code, request, reply)
        return reply

    def finish(self, phone: Phone) -> tuple[int, dict]:
        return self.call("POST", FINISH_PATH, {}, phone)

    def table_count(self, table: str) -> int:
        with closing(sqlite3.connect(self.auth.path)) as db:
            return db.execute(f"SELECT COUNT(*) FROM {table}").fetchone()[0]  # noqa: S608

    def test_step_one_leaves_no_paired_device_and_keeps_the_code(self) -> None:
        code = self.auth.start_pairing(self.now)
        self.accepted(self.phone, code)
        self.assertEqual(self.auth.devices(), [])
        self.assertEqual((self.table_count("pairing"), self.table_count("pending_device")), (1, 1))
        # The phone is not paired, so it cannot upload yet.
        status, reply = self.call("POST", "/v2/days", self.days(self.yesterday, steps=1))
        self.assertEqual((status, reply["code"]), (401, "unauthorized"))

    def test_finish_pairs_the_phone_and_spends_the_code(self) -> None:
        code = self.auth.start_pairing(self.now)
        self.accepted(self.phone, code)
        self.assertEqual(self.finish(self.phone), (200, {"ok": True, "paired": True}))
        self.assertEqual([d.key_id for d in self.auth.devices()], [self.phone.key_id])
        self.assertEqual((self.table_count("pairing"), self.table_count("pending_device")), (0, 0))
        status, reply, _ = self.step_one(Phone(), code)
        self.assertEqual((status, reply["code"]), (403, "pairing_refused"))
        status, _ = self.call("POST", "/v2/days", self.days(self.yesterday, steps=1))
        self.assertEqual(status, 200)

    def test_previous_phone_keeps_working_until_finish_and_stops_after_it(self) -> None:
        old = Phone()
        old.pair_with(self.auth, self.identity, self.now)
        code = self.auth.start_pairing(self.now, replace=True)
        self.accepted(self.phone, code)
        self.assertEqual(
            self.call("POST", "/v2/days", self.days(self.yesterday, steps=1), old)[0], 200
        )
        self.assertEqual([d.key_id for d in self.auth.devices()], [old.key_id])
        self.assertEqual(self.finish(self.phone)[0], 200)
        self.assertEqual([d.key_id for d in self.auth.devices()], [self.phone.key_id])
        status, reply = self.call("POST", "/v2/days", self.days(self.yesterday, steps=2), old)
        self.assertEqual((status, reply["code"]), (401, "unauthorized"))
        self.assertEqual(self.call("POST", "/v2/days", self.days(self.yesterday, steps=3))[0], 200)

    def test_pairing_over_a_paired_device_needs_replace(self) -> None:
        Phone().pair_with(self.auth, self.identity, self.now)
        with self.assertRaises(AuthError) as caught:
            self.auth.start_pairing(self.now)
        self.assertEqual(caught.exception.code, "already_paired")

    def test_the_same_pairing_request_sent_twice_gives_a_valid_confirm_both_times(self) -> None:
        code = self.auth.start_pairing(self.now)
        request = self.phone.pair_request(code)
        body = json.dumps(request).encode()
        answers = []
        for _ in range(2):
            status, reply = self.send("POST", "/v2/pair", body, {})
            self.assertEqual(status, 200)
            self.phone.accept(code, request, reply)
            answers.append(reply)
        self.assertEqual(answers[0], answers[1])
        self.assertEqual(self.table_count("pending_device"), 1)

    def test_a_new_request_from_the_same_phone_is_also_accepted(self) -> None:
        code = self.auth.start_pairing(self.now)
        self.accepted(self.phone, code)
        self.accepted(self.phone, code)
        self.assertEqual(self.finish(self.phone)[0], 200)

    def test_finish_sent_twice_answers_200_both_times(self) -> None:
        code = self.auth.start_pairing(self.now)
        self.accepted(self.phone, code)
        self.assertEqual(self.finish(self.phone), (200, {"ok": True, "paired": True}))
        self.assertEqual(self.finish(self.phone), (200, {"ok": True, "paired": True}))
        self.assertEqual([d.key_id for d in self.auth.devices()], [self.phone.key_id])

    def test_finish_without_pairing_step_one_is_refused(self) -> None:
        self.auth.start_pairing(self.now)
        status, reply = self.finish(self.phone)
        self.assertEqual((status, reply["code"]), (401, "unauthorized"))
        self.assertEqual(self.auth.devices(), [])

    def test_a_second_phone_on_a_claimed_code_is_refused(self) -> None:
        code = self.auth.start_pairing(self.now)
        self.accepted(self.phone, code)
        other = self.stranger()
        status, reply, _ = self.step_one(other, code)
        self.assertEqual((status, reply["code"]), (409, "pairing_claimed"))
        self.assertEqual(self.finish(other)[0], 401)
        self.assertEqual(self.auth.devices(), [])
        self.assertEqual(self.finish(self.phone)[0], 200)
        self.assertEqual([d.key_id for d in self.auth.devices()], [self.phone.key_id])

    def test_a_pending_pairing_expires_with_the_code(self) -> None:
        code = self.auth.start_pairing(self.now)
        self.accepted(self.phone, code)
        self.now += PAIRING_TTL + 1
        status, reply = self.finish(self.phone)
        self.assertEqual((status, reply["code"]), (401, "unauthorized"))
        self.assertEqual(self.auth.devices(), [])

    def test_a_new_code_drops_the_pending_phone(self) -> None:
        code = self.auth.start_pairing(self.now)
        self.accepted(self.phone, code)
        self.auth.start_pairing(self.now)
        self.assertEqual(self.finish(self.phone)[0], 401)
        self.assertEqual(self.auth.devices(), [])

    def test_pinned_transport_with_a_wrong_tls_key_hash_is_refused_and_stores_nothing(self) -> None:
        code = self.auth.start_pairing(self.now)
        status, reply, _ = self.step_one(
            self.phone, code, transport="pinned", tls_key_hash="a" * 64
        )
        self.assertEqual((status, reply["code"]), (403, "wrong_tls_key"))
        self.assertEqual(self.table_count("pending_device"), 0)
        self.assertEqual(self.finish(self.phone)[0], 401)
        self.assertEqual(self.auth.devices(), [])

    def test_pinned_transport_with_the_right_tls_key_hash_pairs(self) -> None:
        code = self.auth.start_pairing(self.now)
        reply = self.accepted(
            self.phone, code, transport="pinned", tls_key_hash=self.identity.tls_key_hash
        )
        self.assertEqual(reply["tls_key_hash"], self.identity.tls_key_hash)
        self.assertEqual(self.finish(self.phone)[0], 200)
        self.assertEqual([d.key_id for d in self.auth.devices()], [self.phone.key_id])

    def test_ca_transport_needs_an_empty_tls_key_hash_and_pinned_needs_a_hash(self) -> None:
        code = self.auth.start_pairing(self.now)
        for options in [
            {"transport": "ca", "tls_key_hash": self.identity.tls_key_hash},
            {"transport": "pinned", "tls_key_hash": ""},
            {"transport": "pinned", "tls_key_hash": "A" * 64},
        ]:
            with self.subTest(options=options):
                self.assertEqual(self.step_one(self.phone, code, **options)[0], 400)
        self.assertEqual(self.table_count("pending_device"), 0)

    def test_wrong_proof_costs_an_attempt_and_the_code_is_dropped_after_the_limit(self) -> None:
        code = self.auth.start_pairing(self.now)
        for attempt in range(1, MAX_PAIRING_ATTEMPTS):
            status, reply, _ = self.step_one(self.phone, "0" * 20)
            self.assertEqual((status, reply["code"]), (403, "pairing_refused"))
            with closing(sqlite3.connect(self.auth.path)) as db:
                self.assertEqual(db.execute("SELECT attempts FROM pairing").fetchone()[0], attempt)
        self.assertEqual(self.step_one(self.phone, "0" * 20)[0], 403)
        self.assertEqual(self.table_count("pairing"), 0)
        status, reply, _ = self.step_one(self.phone, code)
        self.assertEqual((status, reply["code"]), (403, "pairing_refused"))
        self.assertEqual(self.auth.devices(), [])

    def test_malformed_pairing_fields_are_refused_with_400(self) -> None:
        code = self.auth.start_pairing(self.now)
        phone = self.phone
        for name, value in [
            ("public_key", b64url_encode(b"\x04" + b"\x01" * 64)),
            ("public_key", b64url_encode(phone.public_key[:64])),
            ("mldsa_public_key", b64url_encode(phone.mldsa_public_key[:-1])),
            ("nonce", b64url_encode(secrets.token_bytes(15))),
            ("nonce", b64url_encode(secrets.token_bytes(17))),
            ("transport", "carrier"),
            ("transport", None),
            ("name", "n" * 65),
            ("name", 7),
            ("name", "\ud800"),
            ("proof", "xyz"),
            ("proof", "A" * 64),
        ]:
            with self.subTest(name=name, value=str(value)[:12]):
                request = phone.pair_request(code) | {name: value}
                status = self.send("POST", "/v2/pair", json.dumps(request).encode(), {})[0]
                self.assertEqual(status, 400)
        self.assertEqual(self.table_count("pending_device"), 0)
        with closing(sqlite3.connect(self.auth.path)) as db:
            self.assertEqual(db.execute("SELECT attempts FROM pairing").fetchone()[0], 0)

    def test_pairing_fields_that_are_not_base64url_are_refused(self) -> None:
        code = self.auth.start_pairing(self.now)
        long_key = b64url_encode(self.phone.mldsa_public_key + b"\x00")
        for name, value in [
            ("public_key", "not base64!"),
            ("mldsa_public_key", "not base64!"),
            ("mldsa_public_key", long_key),
            ("nonce", "not base64!"),
        ]:
            with self.subTest(name=name, value=value[:8]):
                request = self.phone.pair_request(code) | {name: value}
                status = self.send("POST", "/v2/pair", json.dumps(request).encode(), {})[0]
                self.assertIn(status, (400, 401))
        self.assertEqual(self.table_count("pending_device"), 0)

    def test_a_pairing_request_of_another_schema_is_refused(self) -> None:
        code = self.auth.start_pairing(self.now)
        for schema in [1, 3, "2", None]:
            with self.subTest(schema=schema):
                request = self.phone.pair_request(code) | {"schema": schema}
                status, reply = self.send("POST", "/v2/pair", json.dumps(request).encode(), {})
                self.assertEqual((status, reply["code"]), (400, "invalid_request"))


class SignatureTests(ServerCase):
    def post(self, path: str, body: bytes) -> tuple[int, dict]:
        return self.send("POST", path, body, {})

    def days_body(self, **changes: object) -> bytes:
        return self.envelope("/v2/days", self.days(self.yesterday, steps=5000), **changes)

    def assert_generic_refusal(self, status: int, reply: dict) -> None:
        self.assertEqual((status, reply["code"]), (401, "unauthorized"))
        self.assertEqual(self.rows(), [])

    def test_valid_p256_signature_with_a_wrong_ml_dsa_signature_is_refused(self) -> None:
        wrong = Phone().mldsa_private_key.sign(b"another message", SIGNATURE_VERSION.encode())
        self.assert_generic_refusal(
            *self.post("/v2/days", self.days_body(changes={"sig_mldsa": b64url_encode(wrong)}))
        )

    def test_valid_ml_dsa_signature_with_a_wrong_p256_signature_is_refused(self) -> None:
        wrong = Phone().sign(b"another message")
        self.assert_generic_refusal(
            *self.post("/v2/days", self.days_body(changes={"sig_p256": b64url_encode(wrong)}))
        )

    def test_both_signatures_of_another_phone_are_refused(self) -> None:
        thief = self.stranger()
        sent = self.envelope(
            "/v2/days", self.days(self.yesterday, steps=5000), thief, key_id=self.phone.key_id
        )
        self.assert_generic_refusal(*self.post("/v2/days", sent))

    def test_the_refusal_is_the_same_whichever_half_is_wrong(self) -> None:
        wrong_mldsa = Phone().mldsa_private_key.sign(b"x", SIGNATURE_VERSION.encode())
        replies = [
            self.post(
                "/v2/days", self.days_body(changes={"sig_mldsa": b64url_encode(wrong_mldsa)})
            ),
            self.post("/v2/days", self.days_body(changes={"sig_p256": b64url_encode(bytes(64))})),
        ]
        self.assertEqual(replies[0], replies[1])

    def test_status_envelope_posted_to_days_is_refused_and_stores_nothing(self) -> None:
        sent = self.envelope("/v2/status", self.days(self.yesterday, steps=5000))
        self.assert_generic_refusal(*self.post("/v2/days", sent))

    def test_content_sealed_for_another_path_is_not_opened(self) -> None:
        # Signed for /v2/days, but sealed with the info of /v2/status.
        content = json.dumps(self.days(self.yesterday, steps=5000)).encode()
        sent = sealed_envelope(
            self.phone, "/v2/days", seal(self.phone, content, "/v2/status"), self.now
        )
        status, reply = self.post("/v2/days", sent)
        self.assertEqual((status, reply["code"]), (400, "bad_request"))
        self.assertNotIn("answer", reply)
        self.assertEqual(self.rows(), [])

    def test_content_sealed_for_another_phone_is_not_opened(self) -> None:
        content = json.dumps(self.days(self.yesterday, steps=5000)).encode()
        other_info = hpke_info(
            self.phone.receiver_id, Phone().key_id, self.phone.hpke_key_id, "/v2/days"
        )
        sealed = HPKE_SUITE.encrypt(
            content, hpke_public_key(self.phone.hpke_public_key), other_info
        )
        status, reply = self.post(
            "/v2/days", sealed_envelope(self.phone, "/v2/days", sealed, self.now)
        )
        self.assertEqual((status, reply["code"]), (400, "bad_request"))
        self.assertEqual(self.rows(), [])

    def test_a_changed_ct_is_refused_by_the_signature(self) -> None:
        other = json.loads(self.days_body())
        self.assert_generic_refusal(
            *self.post("/v2/days", self.days_body(changes={"ct": other["ct"]}))
        )

    def test_a_changed_enc_is_refused_by_the_signature(self) -> None:
        other = json.loads(self.days_body())
        self.assert_generic_refusal(
            *self.post("/v2/days", self.days_body(changes={"enc": other["enc"]}))
        )

    def test_a_signed_but_damaged_ct_is_not_opened(self) -> None:
        content = json.dumps(self.days(self.yesterday, steps=5000)).encode()
        sealed = seal(self.phone, content, "/v2/days")
        damaged = sealed[:-1] + bytes([sealed[-1] ^ 1])
        status, reply = self.post(
            "/v2/days", sealed_envelope(self.phone, "/v2/days", damaged, self.now)
        )
        self.assertEqual((status, reply["code"]), (400, "bad_request"))
        self.assertEqual(self.rows(), [])

    def test_another_hpke_key_id_is_refused_by_the_signature(self) -> None:
        self.assert_generic_refusal(
            *self.post("/v2/days", self.days_body(changes={"hpke_key_id": "f" * 32}))
        )

    def test_a_signed_hpke_key_id_the_receiver_does_not_have_says_to_pair_again(self) -> None:
        content = json.dumps(self.days(self.yesterday, steps=5000)).encode()
        sent = sealed_envelope(
            self.phone, "/v2/days", seal(self.phone, content, "/v2/days"), self.now, "f" * 32
        )
        status, reply = self.post("/v2/days", sent)
        self.assertEqual((status, reply["code"]), (409, "receiver_key_changed"))
        self.assertNotIn("answer", reply)
        self.assertEqual(self.rows(), [])

    def test_content_over_the_limit_is_refused_and_stores_nothing(self) -> None:
        sent = self.phone.envelope("POST", "/v2/days", b" " * (MAX_BODY_BYTES + 1), self.now)
        status, reply = self.post("/v2/days", sent)
        self.assertNotEqual(status, 200)
        self.assertNotIn("answer", reply)
        self.assertEqual(self.rows(), [])


class UnknownKeyTests(ServerCase):
    def test_an_unknown_key_id_goes_through_the_signature_checks(self) -> None:
        stranger = Phone()
        learn_receiver(stranger, self.auth, self.identity)
        body = stranger.envelope("POST", "/v2/days", b"{}", self.now)
        with (
            mock.patch(
                "health_harbor_receiver.auth.signature_is_valid", return_value=True
            ) as classic,
            mock.patch(
                "health_harbor_receiver.auth.mldsa_signature_is_valid", return_value=True
            ) as post_quantum,
        ):
            with self.assertRaises(AuthError) as caught:
                self.auth.open_request("POST", "/v2/days", body, self.identity, self.now)
        # Even with both checks answering yes, a key that is not paired signs nothing in.
        self.assertEqual((caught.exception.status, caught.exception.code), (401, "unknown_key"))
        self.assertEqual((classic.call_count, post_quantum.call_count), (1, 1))


class AnswerTests(ServerCase):
    def answered(self, path: str = "/v2/status", body: object = None) -> tuple[int, dict]:
        status, reply = self.send("POST", path, self.envelope(path, body), {})
        self.assertEqual(set(reply), {"answer", "sig_p256", "sig_mldsa"})
        return status, reply

    def test_a_signed_answer_verifies_and_holds_the_inner_answer(self) -> None:
        status, reply = self.answered()
        inner = self.phone.read_answer(status, reply)
        self.assertEqual((status, inner["ok"], inner["rows"]), (200, True, 0))

    def test_a_changed_status_does_not_verify(self) -> None:
        status, reply = self.answered()
        for other in [201, 400, 401, 500]:
            with self.subTest(status=other), self.assertRaises(AssertionError):
                self.phone.read_answer(other, reply)

    def test_a_changed_nonce_does_not_verify(self) -> None:
        status, reply = self.answered()
        self.phone.last_nonce = b64url_encode(secrets.token_bytes(16))
        with self.assertRaises(AssertionError):
            self.phone.read_answer(status, reply)

    def test_a_changed_request_hash_does_not_verify(self) -> None:
        status, reply = self.answered()
        self.phone.last_request_hash = hashlib.sha256(b"another request").hexdigest()
        with self.assertRaises(AssertionError):
            self.phone.read_answer(status, reply)

    def test_a_changed_answer_text_does_not_verify(self) -> None:
        status, reply = self.answered()
        for text in [reply["answer"] + " ", reply["answer"].replace("true", "false", 1)]:
            with self.subTest(text=text[-12:]), self.assertRaises(AssertionError):
                self.phone.read_answer(status, reply | {"answer": text})

    def test_an_answer_to_another_request_does_not_verify(self) -> None:
        _, first = self.answered()
        status, _ = self.answered()
        with self.assertRaises(AssertionError):
            self.phone.read_answer(status, first)

    def test_each_half_of_the_answer_signature_is_needed(self) -> None:
        status, reply = self.answered()
        text = answer_string(
            status,
            self.phone.receiver_id,
            self.phone.key_id,
            self.phone.last_nonce,
            self.phone.last_request_hash,
            reply["answer"].encode(),
        ).encode()
        classic, post_quantum = Identity(secrets.token_bytes(32)).sign(
            text, ANSWER_VERSION.encode()
        )
        other_reply = {"sig_p256": b64url_encode(classic), "sig_mldsa": b64url_encode(post_quantum)}
        for name in ("sig_p256", "sig_mldsa"):
            with self.subTest(replaced=name), self.assertRaises(AssertionError):
                self.phone.read_answer(status, reply | {name: other_reply[name]})
        with self.assertRaises(AssertionError):
            self.phone.read_answer(status, reply | other_reply)

    def test_an_answer_signed_by_another_receiver_does_not_verify(self) -> None:
        status, reply = self.answered()
        other = Identity(secrets.token_bytes(32))
        self.phone.sign_public_key = other.sign_public_key
        with self.assertRaises(AssertionError):
            self.phone.read_answer(status, reply)

    def test_a_payload_refusal_is_signed(self) -> None:
        status, reply = self.answered("/v2/days", self.days(self.yesterday, mood=3))
        self.assertEqual(status, 400)
        inner = self.phone.read_answer(status, reply)
        self.assertEqual(inner["code"], "invalid_payload")
        self.assertIn("unknown metric", inner["error"])
        with self.assertRaises(AssertionError):
            self.phone.read_answer(200, reply)

    def test_a_stored_upload_answer_is_signed(self) -> None:
        status, reply = self.answered("/v2/days", self.days(self.yesterday, steps=5000))
        self.assertEqual(
            self.phone.read_answer(status, reply),
            {"ok": True, "stored": 1, "days": [self.yesterday]},
        )

    def test_refusals_before_the_request_is_opened_are_not_signed(self) -> None:
        for sent in [
            self.envelope("/v2/status", changes={"sig_p256": b64url_encode(bytes(64))}),
            self.envelope("/v2/status", phone=self.stranger()),
            self.envelope("/v2/status", changes={"hpke_key_id": "f" * 32}),
        ]:
            status, reply = self.send("POST", "/v2/status", sent, {})
            self.assertEqual(status, 401)
            self.assertEqual(set(reply), {"error", "code"})
        replay = self.envelope("/v2/status")
        self.send("POST", "/v2/status", replay, {})
        self.assertEqual(set(self.send("POST", "/v2/status", replay, {})[1]), {"error", "code"})


class UpgradeRequiredTests(ServerCase):
    def test_every_v1_path_answers_426_for_get_and_post(self) -> None:
        for path in V1_PATHS:
            for method in ["GET", "POST"]:
                with self.subTest(method=method, path=path):
                    data = b"{}" if method == "POST" else None
                    status, reply = self.send(method, path, data, {})
                    self.assertEqual((status, reply["code"]), (426, "upgrade_required"))
                    self.assertIn("Update the app", reply["error"])

    def test_a_v1_request_with_old_signature_headers_is_not_looked_at(self) -> None:
        headers = {"X-Harbor-Key-Id": "a" * 32, "X-Harbor-Signature": "x"}
        status, reply = self.send("POST", "/v1/days", b'{"schema": 1}', headers)
        self.assertEqual((status, reply["code"]), (426, "upgrade_required"))
        self.assertEqual(self.rows(), [])

    def test_a_v1_post_without_a_length_is_still_answered_426(self) -> None:
        status, reply = self.send("POST", "/v1/days", None, {})
        self.assertEqual((status, reply["code"]), (426, "upgrade_required"))

    def test_paths_outside_v1_and_v2_are_not_found(self) -> None:
        for path in ["/", "/v3/days", "/v2", "/v2/", "/v2/unknown", "/v10/days"]:
            with self.subTest(path=path):
                self.assertEqual(self.send("GET", path, None, {})[0], 404)


class OversizeTests(RawClientCase):
    limits = Limits(request_timeout=2.0, socket_timeout=2.0)

    def test_oversized_envelope_is_refused_with_413_before_it_is_read(self) -> None:
        for path in ["/v2/days", "/v2/status", FINISH_PATH]:
            with self.subTest(path=path):
                client = self.connect()
                head = f"POST {path} HTTP/1.1\r\nContent-Length: {MAX_ENVELOPE_BYTES + 1}\r\n\r\n"
                started = time.monotonic()
                # Not one body byte is sent: a receiver that read first would wait for the timeout.
                client.sendall(head.encode())
                status, _, reply = self.read_reply(client)
                self.assertEqual((status, reply["code"]), (413, "too_large"))
                self.assertLess(time.monotonic() - started, 1)

    def test_oversized_pairing_request_is_refused_with_413_before_it_is_read(self) -> None:
        client = self.connect()
        head = f"POST /v2/pair HTTP/1.1\r\nContent-Length: {MAX_PAIR_BODY_BYTES + 1}\r\n\r\n"
        started = time.monotonic()
        client.sendall(head.encode())
        status, _, reply = self.read_reply(client)
        self.assertEqual((status, reply["code"]), (413, "too_large"))
        self.assertLess(time.monotonic() - started, 1)

    def test_an_envelope_of_a_sealed_upload_fits_under_the_limit(self) -> None:
        sent = self.phone.envelope("POST", "/v2/days", b" " * (MAX_BODY_BYTES - 1), self.now)
        self.assertLessEqual(len(sent), MAX_ENVELOPE_BYTES)


class PinnedOverTLSTests(TLSCase):
    def post(self, path: str, body: bytes) -> tuple[int, dict]:
        client = self.connect()
        client.sendall(
            f"POST {path} HTTP/1.0\r\nContent-Length: {len(body)}\r\n\r\n".encode() + body
        )
        head, _, payload = self.read_all(client).partition(b"\r\n\r\n")
        return int(head.split()[1]), json.loads(payload)

    def seen_tls_key_hash(self) -> str:
        """What the phone computes from the certificate it was shown."""
        certificate = x509.load_der_x509_certificate(self.connect().getpeercert(binary_form=True))
        point = certificate.public_key().public_bytes(
            serialization.Encoding.X962, serialization.PublicFormat.UncompressedPoint
        )
        return hashlib.sha256(point).hexdigest()

    def test_pairing_with_the_hash_the_phone_saw_works_over_tls(self) -> None:
        phone, auth = Phone(), self.server.auth
        code = auth.start_pairing(time.time())
        request = phone.pair_request(code, "pinned", self.seen_tls_key_hash())
        status, reply = self.post("/v2/pair", json.dumps(request).encode())
        self.assertEqual(status, 200)
        phone.accept(code, request, reply)
        self.assertEqual(phone.tls_key_hash, self.identity.tls_key_hash)
        status, reply = self.post(
            FINISH_PATH, phone.envelope("POST", FINISH_PATH, b"{}", time.time())
        )
        self.assertEqual(phone.read_answer(status, reply), {"ok": True, "paired": True})
        self.assertEqual([d.key_id for d in auth.devices()], [phone.key_id])
        status, reply = self.post(
            "/v2/status", phone.envelope("POST", "/v2/status", b"{}", time.time())
        )
        self.assertEqual((status, phone.read_answer(status, reply)["ok"]), (200, True))

    def test_pairing_with_another_tls_key_hash_is_refused_over_tls(self) -> None:
        phone, auth = Phone(), self.server.auth
        code = auth.start_pairing(time.time())
        request = phone.pair_request(code, "pinned", "c" * 64)
        status, reply = self.post("/v2/pair", json.dumps(request).encode())
        self.assertEqual((status, reply["code"]), (403, "wrong_tls_key"))
        self.assertEqual(auth.devices(), [])


class OldDatabaseTests(unittest.TestCase):
    def setUp(self) -> None:
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.path = Path(folder.name) / "auth.db"
        self.old = Phone()
        with closing(sqlite3.connect(self.path, isolation_level=None)) as db:
            db.execute(
                "CREATE TABLE device (key_id TEXT PRIMARY KEY, public_key BLOB NOT NULL, "
                "name TEXT NOT NULL, paired_at TEXT NOT NULL, last_seen TEXT)"
            )
            db.execute(
                "INSERT INTO device VALUES (?, ?, 'old phone', '2026-01-01T00:00:00+00:00', NULL)",
                (self.old.key_id, self.old.public_key),
            )
        self.store = AuthStore(self.path)
        self.identity = Identity(secrets.token_bytes(32))

    def test_the_old_device_is_listed_and_marked_unusable(self) -> None:
        [device] = self.store.devices()
        self.assertEqual(
            (device.key_id, device.name, device.usable), (self.old.key_id, "old phone", False)
        )

    def test_pairing_does_not_need_replace_for_an_old_device(self) -> None:
        code = self.store.start_pairing(NOW)
        self.assertEqual(len(code), 20)
        phone = Phone()
        request = phone.pair_request(code)
        phone.accept(code, request, self.store.complete_pairing(request, self.identity, NOW))
        self.store.open_request(
            "POST", FINISH_PATH, phone.envelope("POST", FINISH_PATH, b"{}", NOW), self.identity, NOW
        )
        self.assertEqual(
            [(d.key_id, d.usable) for d in self.store.devices()], [(phone.key_id, True)]
        )

    def test_the_old_key_cannot_sign_in(self) -> None:
        learn(self.old, self.store, self.identity)
        with self.assertRaises(AuthError) as caught:
            self.store.open_request(
                "POST", PATH, self.old.envelope("POST", PATH, BODY, NOW), self.identity, NOW
            )
        self.assertEqual(
            (caught.exception.code, caught.exception.public[1]), ("unknown_key", "unauthorized")
        )
        self.assertEqual(self.store.revoke(self.old.key_id[:8]), 1)
        self.assertEqual(self.store.devices(), [])

    def test_the_old_key_cannot_finish_a_pairing(self) -> None:
        learn(self.old, self.store, self.identity)
        self.store.start_pairing(NOW)
        with self.assertRaises(AuthError) as caught:
            self.store.open_request(
                "POST",
                FINISH_PATH,
                self.old.envelope("POST", FINISH_PATH, b"{}", NOW),
                self.identity,
                NOW,
            )
        self.assertEqual(caught.exception.code, "unknown_key")

    def test_opening_the_file_again_keeps_the_old_row(self) -> None:
        again = AuthStore(self.path)
        self.assertEqual(
            [(d.key_id, d.usable) for d in again.devices()], [(self.old.key_id, False)]
        )


class StoreLevelTests(StoreCase):
    def test_finish_makes_the_pending_phone_the_only_device(self) -> None:
        old = Phone()
        old.pair_with(self.store, self.identity, NOW)
        code = self.store.start_pairing(NOW, replace=True)
        request = self.phone.pair_request(code)
        self.phone.accept(code, request, self.store.complete_pairing(request, self.identity, NOW))
        self.assertEqual([d.key_id for d in self.store.devices()], [old.key_id])
        self.store.open_request(
            "POST",
            FINISH_PATH,
            self.phone.envelope("POST", FINISH_PATH, b"{}", NOW),
            self.identity,
            NOW,
        )
        self.assertEqual([d.key_id for d in self.store.devices()], [self.phone.key_id])

    def test_the_pending_key_can_sign_only_the_finish_request(self) -> None:
        code = self.store.start_pairing(NOW)
        request = self.phone.pair_request(code)
        self.phone.accept(code, request, self.store.complete_pairing(request, self.identity, NOW))
        with self.assertRaises(AuthError) as caught:
            self.store.open_request(
                "POST", PATH, self.phone.envelope("POST", PATH, BODY, NOW), self.identity, NOW
            )
        self.assertEqual(caught.exception.code, "unknown_key")
        self.assertEqual(self.store.devices(), [])


if __name__ == "__main__":
    unittest.main()
