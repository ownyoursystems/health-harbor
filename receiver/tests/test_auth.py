"""Signature checks, replay protection and pairing. All keys are generated for the test run."""

import hashlib
import hmac
import json
import secrets
import tempfile
import unittest
from pathlib import Path

from cryptography.hazmat.primitives import hashes
from cryptography.hazmat.primitives.kdf.hkdf import HKDF

from health_harbor_receiver.auth import (
    MAX_CLOCK_SKEW,
    MAX_PAIRING_ATTEMPTS,
    PAIRING_TTL,
    AuthError,
    AuthStore,
    Opened,
    answer_string,
    b64url_encode,
    canonical_string,
    format_code,
    hpke_info,
    key_id_for,
    normalize_code,
    pairing_confirmation,
    pairing_proof,
)
from health_harbor_receiver.identity import Identity

from .helpers import Phone

NOW = 1_800_000_000.0
BODY = b'{"schema":1}'
PATH = "/v2/days"
IDENTITY = Identity(secrets.token_bytes(32))


def learn(phone: Phone, store: AuthStore, identity: Identity = IDENTITY) -> Phone:
    """Give a phone what pairing gives it, without pairing it."""
    phone.receiver_id = store.receiver_id
    phone.hpke_public_key = identity.hpke_public_key
    phone.hpke_key_id = identity.hpke_key_id
    phone.sign_public_key = identity.sign_public_key
    phone.sign_mldsa_public_key = identity.sign_mldsa_public_key
    phone.tls_key_hash = identity.tls_key_hash
    return phone


class StoreCase(unittest.TestCase):
    def setUp(self) -> None:
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.path = Path(folder.name) / "auth.db"
        self.store = AuthStore(self.path)
        self.identity = IDENTITY
        self.phone = Phone()

    def open(self, body: bytes, method: str = "POST", path: str = PATH, now: float = NOW) -> Opened:
        return self.store.open_request(method, path, body, self.identity, now)

    def build(
        self, phone: Phone, now: float = NOW, content: bytes = BODY, **changes: object
    ) -> bytes:
        return phone.envelope("POST", PATH, content, now, changes=changes)

    def check(
        self, phone: Phone, now: float = NOW, content: bytes = BODY, **changes: object
    ) -> str:
        """Sign at `now`, open at NOW."""
        return self.open(self.build(phone, now, content, **changes)).key_id

    def refused(self, code: str, *args: object, **kwargs: object) -> AuthError:
        with self.assertRaises(AuthError) as caught:
            self.check(*args, **kwargs)
        self.assertEqual(caught.exception.code, code)
        return caught.exception

    def stranger(self) -> Phone:
        return learn(Phone(), self.store)


class SignatureTests(StoreCase):
    def setUp(self) -> None:
        super().setUp()
        self.phone.pair_with(self.store, self.identity, NOW)

    def test_good_signature_is_accepted(self) -> None:
        opened = self.open(self.build(self.phone))
        self.assertEqual(opened.key_id, self.phone.key_id)
        self.assertEqual(opened.receiver_id, self.store.receiver_id)
        self.assertEqual(opened.content, BODY)
        self.assertIsNotNone(self.store.devices()[0].last_seen)

    def test_wrong_key_is_refused(self) -> None:
        # Another key signs, but claims the id of the paired key.
        thief = self.stranger()
        body = thief.envelope("POST", PATH, BODY, NOW, key_id=self.phone.key_id)
        with self.assertRaises(AuthError) as caught:
            self.open(body)
        self.assertEqual(caught.exception.code, "bad_signature")

    def test_unknown_key_is_refused(self) -> None:
        self.refused("unknown_key", self.stranger())

    def test_altered_content_is_refused(self) -> None:
        other = json.loads(self.build(self.phone, content=BODY + b" "))
        self.refused("bad_signature", self.phone, ct=other["ct"])

    def test_altered_method_or_path_is_refused(self) -> None:
        body = self.build(self.phone)
        for method, path in [("GET", PATH), ("POST", "/v2/status"), ("POST", PATH + "?x=1")]:
            with self.subTest(method=method, path=path), self.assertRaises(AuthError) as caught:
                self.open(body, method, path)
            self.assertEqual(caught.exception.code, "bad_signature")

    def test_signature_for_another_receiver_is_refused(self) -> None:
        self.phone.receiver_id = "0" * 32
        self.refused("bad_signature", self.phone)

    def test_altered_fields_are_refused(self) -> None:
        for name, value in [
            ("nonce", "A" * 22),
            ("ts", int(NOW) + 1),
            ("hpke_key_id", "f" * 32),
            ("sig_p256", b64url_encode(b"\x01" * 64)),
            ("sig_p256", b64url_encode(b"\x01" * 63)),
            ("sig_mldsa", b64url_encode(b"\x01" * 3309)),
            ("sig_mldsa", b64url_encode(b"\x01" * 3308)),
        ]:
            with self.subTest(name=name, value=str(value)[:8]):
                self.refused("bad_signature", self.phone, **{name: value})

    def test_stale_timestamp_is_refused(self) -> None:
        self.refused("stale", self.phone, now=NOW - MAX_CLOCK_SKEW - 1)
        self.refused("stale", self.phone, now=NOW + MAX_CLOCK_SKEW + 1)
        self.check(self.phone, now=NOW - MAX_CLOCK_SKEW)
        self.check(self.phone, now=NOW + MAX_CLOCK_SKEW)

    def test_replayed_nonce_is_refused(self) -> None:
        body = self.build(self.phone)
        self.open(body)
        with self.assertRaises(AuthError) as caught:
            self.open(body)
        self.assertEqual(caught.exception.code, "replay")

    def test_replay_is_refused_after_a_restart(self) -> None:
        body = self.build(self.phone)
        self.open(body)
        restarted = AuthStore(self.path)
        with self.assertRaises(AuthError) as caught:
            restarted.open_request("POST", PATH, body, self.identity, NOW + 60)
        self.assertEqual(caught.exception.code, "replay")

    def test_a_nonce_never_outlives_its_timestamp(self) -> None:
        # Once the nonce is forgotten, the same request is already too old to be accepted.
        body = self.build(self.phone)
        self.open(body)
        later = NOW + MAX_CLOCK_SKEW + 2
        self.open(self.build(self.phone, now=later), now=later)
        with self.assertRaises(AuthError) as caught:
            self.open(body, now=later)
        self.assertEqual(caught.exception.code, "stale")

    def test_missing_or_malformed_fields_are_refused(self) -> None:
        good = json.loads(self.build(self.phone))
        for name in good:
            with self.subTest(missing=name), self.assertRaises(AuthError) as caught:
                self.open(json.dumps({k: v for k, v in good.items() if k != name}).encode())
            self.assertIn(caught.exception.code, ("unsigned", "bad_request"))
        bad = {
            "v": 3,
            "key_id": "XYZ",
            "ts": "soon",
            "nonce": "short",
            "hpke_key_id": "XYZ",
            "enc": "not base64!",
            "ct": "not base64!",
            "sig_p256": "not base64!",
            "sig_mldsa": "not base64!",
        }
        for name, value in bad.items():
            with self.subTest(bad=name), self.assertRaises(AuthError) as caught:
                self.open(json.dumps(good | {name: value}).encode())
            self.assertEqual(caught.exception.public[1], "unauthorized")

    def test_a_body_that_is_not_an_envelope_is_unsigned(self) -> None:
        for body in [b"", b"not json", b"[]", b"{}", BODY, b'{"v": 1}']:
            with self.subTest(body=body), self.assertRaises(AuthError) as caught:
                self.open(body)
            self.assertEqual(caught.exception.code, "unsigned")

    def test_revoked_key_is_refused(self) -> None:
        self.check(self.phone)
        self.assertEqual(self.store.revoke(self.phone.key_id[:8]), 1)
        self.assertEqual(self.store.devices(), [])
        self.refused("unknown_key", self.phone)


class UnpairedTests(StoreCase):
    def test_unpaired_receiver_refuses_with_the_general_answer(self) -> None:
        error = self.refused("unknown_key", self.stranger())
        self.assertEqual(error.public[:2], (401, "unauthorized"))

    def test_revoke_with_nothing_paired(self) -> None:
        self.assertEqual(self.store.revoke(), 0)


class PairingTests(StoreCase):
    def step_one(
        self, phone: Phone, code: str, now: float = NOW, **options: str
    ) -> tuple[dict[str, object], dict[str, str]]:
        request = phone.pair_request(code, **options)
        return request, self.store.complete_pairing(request, self.identity, now)

    def pair_refused(self, code_name: str, *args: object, **kwargs: object) -> AuthError:
        with self.assertRaises(AuthError) as caught:
            self.step_one(*args, **kwargs)
        self.assertEqual(caught.exception.code, code_name)
        return caught.exception

    def finish(self, phone: Phone, now: float = NOW) -> Opened:
        path = "/v2/pair/finish"
        return self.store.open_request(
            "POST", path, phone.envelope("POST", path, b"{}", now), self.identity, now
        )

    def test_pairing_stores_only_the_public_keys_and_pairs_at_finish(self) -> None:
        code = self.store.start_pairing(NOW)
        request, result = self.step_one(self.phone, code)
        self.assertEqual(result["key_id"], self.phone.key_id)
        self.assertEqual(result["receiver_id"], self.store.receiver_id)
        self.assertEqual(
            result["confirm"],
            pairing_confirmation(
                code, str(request["proof"]), self.store.receiver_id, self.phone.key_id, IDENTITY
            ),
        )
        self.assertEqual(self.store.devices(), [])
        self.phone.accept(code, request, result)
        self.finish(self.phone)
        self.assertEqual([d.key_id for d in self.store.devices()], [self.phone.key_id])
        self.assertNotIn(code.encode(), self.path.read_bytes())

    def test_code_is_accepted_as_typed(self) -> None:
        code = self.store.start_pairing(NOW)
        typed = format_code(code).lower().replace("0", "o").replace("1", "l")
        self.assertEqual(normalize_code(typed), code)
        self.step_one(self.phone, typed)

    def test_code_cannot_be_reused(self) -> None:
        code = self.store.start_pairing(NOW)
        request, result = self.step_one(self.phone, code)
        self.phone.accept(code, request, result)
        self.finish(self.phone)
        self.pair_refused("no_pairing", Phone(), code)
        self.pair_refused("no_pairing", self.phone, code)

    def test_code_expires(self) -> None:
        code = self.store.start_pairing(NOW)
        self.pair_refused("pairing_expired", self.phone, code, now=NOW + PAIRING_TTL + 1)
        error = self.pair_refused("no_pairing", self.phone, code, now=NOW)
        self.assertIn("health_harbor_receiver pair", error.message)
        self.assertEqual(self.store.devices(), [])

    def test_wrong_code_is_refused_and_attempts_are_limited(self) -> None:
        code = self.store.start_pairing(NOW)
        for _ in range(MAX_PAIRING_ATTEMPTS):
            self.pair_refused("pairing_failed", self.phone, "0" * 20)
        # The right code no longer works: too many wrong guesses threw it away.
        self.pair_refused("no_pairing", self.phone, code)

    def test_proof_is_bound_to_the_request(self) -> None:
        code = self.store.start_pairing(NOW)
        other = Phone()
        for name, value in [
            ("public_key", b64url_encode(other.public_key)),
            ("mldsa_public_key", b64url_encode(other.mldsa_public_key)),
            ("name", "other name"),
            ("nonce", b64url_encode(secrets.token_bytes(16))),
        ]:
            with self.subTest(name=name), self.assertRaises(AuthError) as caught:
                request = self.phone.pair_request(code) | {name: value}
                self.store.complete_pairing(request, self.identity, NOW)
            self.assertEqual(caught.exception.code, "pairing_failed")

    def test_without_a_code_nothing_can_pair(self) -> None:
        self.pair_refused("no_pairing", self.phone, "0" * 20)

    def test_second_device_needs_an_explicit_replace(self) -> None:
        self.phone.pair_with(self.store, self.identity, NOW)
        with self.assertRaises(AuthError) as caught:
            self.store.start_pairing(NOW)
        self.assertEqual(caught.exception.code, "already_paired")

        newer = Phone()
        newer.pair_with(self.store, self.identity, NOW, replace=True)
        self.assertEqual([d.key_id for d in self.store.devices()], [newer.key_id])
        self.refused("unknown_key", self.phone)
        self.check(newer)

    def test_a_new_code_replaces_the_pending_one(self) -> None:
        first = self.store.start_pairing(NOW)
        second = self.store.start_pairing(NOW)
        self.pair_refused("pairing_failed", self.phone, first)
        self.step_one(self.phone, second)

    def test_rejects_keys_that_are_not_p256_points(self) -> None:
        code = self.store.start_pairing(NOW)
        for raw in [b"", b"\x04" + b"\x00" * 64, b"\x02" + b"\x01" * 32, b"\x04" + b"\x01" * 64]:
            encoded = b64url_encode(raw) or "A"
            with self.subTest(length=len(raw)), self.assertRaises(AuthError):
                request = self.phone.pair_request(code) | {"public_key": encoded}
                self.store.complete_pairing(request, self.identity, NOW)
        self.assertEqual(self.store.devices(), [])

    def test_auth_file_is_private(self) -> None:
        self.assertEqual(self.path.stat().st_mode & 0o777, 0o600)

    def test_receiver_id_survives_a_restart(self) -> None:
        self.assertEqual(AuthStore(self.path).receiver_id, self.store.receiver_id)


class FormatTests(unittest.TestCase):
    def test_canonical_string(self) -> None:
        text = canonical_string(
            "post",
            "/v2/days",
            b"{}",
            1800000000,
            "AAAAAAAAAAAAAAAAAAAAAA",
            "ab" * 16,
            "cd" * 16,
            "ef" * 16,
        )
        self.assertEqual(
            text,
            "health-harbor-v2\nPOST\n/v2/days\n"
            "44136fa355b3678a1146ad16f7e8649e94fb4fc21fe77e8310c060f61caaff8a\n"
            "1800000000\nAAAAAAAAAAAAAAAAAAAAAA\n"
            + "ab" * 16
            + "\n"
            + "cd" * 16
            + "\n"
            + "ef" * 16,
        )

    def test_hpke_info_binds_receiver_phone_key_and_path(self) -> None:
        self.assertEqual(
            hpke_info("aa", "bb", "cc", "/v2/days"), b"health-harbor-v2\naa\nbb\ncc\n/v2/days"
        )

    def test_answer_string_ties_the_answer_to_its_request(self) -> None:
        text = answer_string(200, "aa", "bb", "nonce", "hash", b"{}")
        self.assertEqual(
            text,
            "health-harbor-answer-v2\n200\naa\nbb\nnonce\nhash\n"
            "44136fa355b3678a1146ad16f7e8649e94fb4fc21fe77e8310c060f61caaff8a",
        )

    def test_key_id_is_128_bits_of_the_hash_of_both_public_keys(self) -> None:
        phone = Phone()
        digest = hashlib.sha256(phone.public_key + phone.mldsa_public_key).hexdigest()
        self.assertEqual(key_id_for(phone.public_key, phone.mldsa_public_key), digest[:32])
        self.assertNotEqual(
            key_id_for(phone.public_key, phone.mldsa_public_key),
            key_id_for(phone.public_key, Phone().mldsa_public_key),
        )

    def test_pairing_proof_follows_the_documented_construction(self) -> None:
        phone = Phone()
        code, name, nonce = "ABCD-EFGH-JKMN-PQRS-TVWX", "phone", bytes(range(16))
        digest = hashlib.sha256()
        for field in [
            b"health-harbor-pair-v2",
            b"device",
            phone.public_key,
            phone.mldsa_public_key,
            name.encode(),
            nonce,
            b"pinned",
            b"a" * 64,
        ]:
            digest.update(len(field).to_bytes(4, "big") + field)
        key = HKDF(hashes.SHA256(), 32, salt=None, info=b"health-harbor-pair-v2 device").derive(
            b"ABCDEFGHJKMNPQRSTVWX"
        )
        expected = hmac.new(key, digest.digest(), hashlib.sha256).hexdigest()
        self.assertEqual(
            pairing_proof(
                code, phone.public_key, phone.mldsa_public_key, name, nonce, "pinned", "a" * 64
            ),
            expected,
        )


if __name__ == "__main__":
    unittest.main()
