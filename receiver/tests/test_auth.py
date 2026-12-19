"""Signature checks, replay protection and pairing. All keys are generated for the test run."""

import tempfile
import unittest
from pathlib import Path

from health_harbor_receiver.auth import (
    HEADER_KEY_ID,
    HEADER_NONCE,
    HEADER_SIGNATURE,
    HEADER_TIMESTAMP,
    MAX_CLOCK_SKEW,
    MAX_PAIRING_ATTEMPTS,
    PAIRING_TTL,
    AuthError,
    AuthStore,
    b64url_decode,
    b64url_encode,
    canonical_string,
    format_code,
    key_id_for,
    normalize_code,
    pairing_confirmation,
    pairing_proof,
    signature_is_valid,
)

from .helpers import Phone

NOW = 1_800_000_000.0
BODY = b'{"schema":1}'


class StoreCase(unittest.TestCase):
    def setUp(self) -> None:
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.path = Path(folder.name) / "auth.db"
        self.store = AuthStore(self.path)
        self.phone = Phone()

    def check(self, phone: Phone, now: float = NOW, body: bytes = BODY, **changes: str) -> str:
        headers = phone.headers("POST", "/v1/days", BODY, now) | changes
        return self.store.authenticate("POST", "/v1/days", body, headers, NOW)

    def refused(self, code: str, *args: object, **kwargs: object) -> AuthError:
        with self.assertRaises(AuthError) as caught:
            self.check(*args, **kwargs)
        self.assertEqual(caught.exception.code, code)
        return caught.exception


class SignatureTests(StoreCase):
    def setUp(self) -> None:
        super().setUp()
        self.phone.pair_with(self.store, NOW)

    def test_good_signature_is_accepted(self) -> None:
        self.assertEqual(self.check(self.phone), self.phone.key_id)
        self.assertIsNotNone(self.store.devices()[0].last_seen)

    def test_wrong_key_is_refused(self) -> None:
        # Another key signs, but claims the id of the paired key.
        thief = Phone()
        thief.receiver_id = self.phone.receiver_id
        headers = thief.headers("POST", "/v1/days", BODY, NOW, key_id=self.phone.key_id)
        with self.assertRaises(AuthError) as caught:
            self.store.authenticate("POST", "/v1/days", BODY, headers, NOW)
        self.assertEqual(caught.exception.code, "bad_signature")

    def test_unknown_key_is_refused(self) -> None:
        stranger = Phone()
        stranger.receiver_id = self.phone.receiver_id
        self.refused("unknown_key", stranger)

    def test_altered_body_is_refused(self) -> None:
        self.refused("bad_signature", self.phone, body=BODY + b" ")

    def test_altered_method_or_path_is_refused(self) -> None:
        headers = self.phone.headers("POST", "/v1/days", BODY, NOW)
        for method, path in [("GET", "/v1/days"), ("POST", "/v1/status"), ("POST", "/v1/days?x=1")]:
            with self.subTest(method=method, path=path), self.assertRaises(AuthError) as caught:
                self.store.authenticate(method, path, BODY, headers, NOW)
            self.assertEqual(caught.exception.code, "bad_signature")

    def test_signature_for_another_receiver_is_refused(self) -> None:
        self.phone.receiver_id = "0" * 32
        self.refused("bad_signature", self.phone)

    def test_altered_headers_are_refused(self) -> None:
        self.refused("bad_signature", self.phone, **{HEADER_NONCE: "A" * 22})
        self.refused("bad_signature", self.phone, **{HEADER_TIMESTAMP: str(int(NOW) + 1)})
        self.refused("bad_signature", self.phone, **{HEADER_SIGNATURE: b64url_encode(b"\x01" * 64)})
        self.refused("bad_signature", self.phone, **{HEADER_SIGNATURE: b64url_encode(b"\x01" * 63)})

    def test_stale_timestamp_is_refused(self) -> None:
        self.refused("stale", self.phone, now=NOW - MAX_CLOCK_SKEW - 1)
        self.refused("stale", self.phone, now=NOW + MAX_CLOCK_SKEW + 1)
        self.check(self.phone, now=NOW - MAX_CLOCK_SKEW)
        self.check(self.phone, now=NOW + MAX_CLOCK_SKEW)

    def test_replayed_nonce_is_refused(self) -> None:
        headers = self.phone.headers("POST", "/v1/days", BODY, NOW)
        self.store.authenticate("POST", "/v1/days", BODY, headers, NOW)
        with self.assertRaises(AuthError) as caught:
            self.store.authenticate("POST", "/v1/days", BODY, headers, NOW)
        self.assertEqual(caught.exception.code, "replay")

    def test_replay_is_refused_after_a_restart(self) -> None:
        headers = self.phone.headers("POST", "/v1/days", BODY, NOW)
        self.store.authenticate("POST", "/v1/days", BODY, headers, NOW)
        restarted = AuthStore(self.path)
        with self.assertRaises(AuthError) as caught:
            restarted.authenticate("POST", "/v1/days", BODY, headers, NOW + 60)
        self.assertEqual(caught.exception.code, "replay")

    def test_a_nonce_never_outlives_its_timestamp(self) -> None:
        # Once the nonce is forgotten, the same request is already too old to be accepted.
        headers = self.phone.headers("POST", "/v1/days", BODY, NOW)
        self.store.authenticate("POST", "/v1/days", BODY, headers, NOW)
        later = NOW + MAX_CLOCK_SKEW + 2
        self.store.authenticate(
            "POST", "/v1/days", BODY, self.phone.headers("POST", "/v1/days", BODY, later), later
        )
        with self.assertRaises(AuthError) as caught:
            self.store.authenticate("POST", "/v1/days", BODY, headers, later)
        self.assertEqual(caught.exception.code, "stale")

    def test_missing_or_malformed_headers_are_refused(self) -> None:
        good = self.phone.headers("POST", "/v1/days", BODY, NOW)
        for name in good:
            with self.subTest(missing=name), self.assertRaises(AuthError) as caught:
                self.store.authenticate(
                    "POST", "/v1/days", BODY, {k: v for k, v in good.items() if k != name}, NOW
                )
            self.assertIn(caught.exception.code, ("unsigned", "bad_request"))
        bad = {
            HEADER_KEY_ID: "XYZ",
            HEADER_TIMESTAMP: "soon",
            HEADER_NONCE: "short",
            HEADER_SIGNATURE: "not base64!",
        }
        for name, value in bad.items():
            with self.subTest(bad=name), self.assertRaises(AuthError):
                self.store.authenticate("POST", "/v1/days", BODY, good | {name: value}, NOW)

    def test_an_old_bearer_token_is_not_accepted(self) -> None:
        with self.assertRaises(AuthError) as caught:
            self.store.authenticate(
                "POST", "/v1/days", BODY, {"Authorization": "Bearer anything"}, NOW
            )
        self.assertEqual(caught.exception.code, "unsigned")

    def test_revoked_key_is_refused(self) -> None:
        self.check(self.phone)
        self.assertEqual(self.store.revoke(self.phone.key_id[:8]), 1)
        self.assertEqual(self.store.devices(), [])
        self.refused("unpaired", self.phone)


class UnpairedTests(StoreCase):
    def test_unpaired_receiver_refuses_and_says_how_to_pair(self) -> None:
        error = self.refused("unpaired", self.phone)
        self.assertEqual(error.status, 403)
        self.assertIn("health_harbor_receiver pair", error.message)

    def test_revoke_with_nothing_paired(self) -> None:
        self.assertEqual(self.store.revoke(), 0)


class PairingTests(StoreCase):
    def pair(self, phone: Phone, code: str, now: float = NOW) -> dict[str, str]:
        proof = pairing_proof(code, phone.public_key_b64)
        return self.store.complete_pairing(phone.public_key_b64, "phone", proof, now)

    def pair_refused(self, code_name: str, *args: object, **kwargs: object) -> None:
        with self.assertRaises(AuthError) as caught:
            self.pair(*args, **kwargs)
        self.assertEqual(caught.exception.code, code_name)

    def test_pairing_stores_only_the_public_key(self) -> None:
        code = self.store.start_pairing(NOW)
        result = self.pair(self.phone, code)
        self.assertEqual(result["key_id"], self.phone.key_id)
        self.assertEqual(result["receiver_id"], self.store.receiver_id)
        self.assertEqual(
            result["confirm"], pairing_confirmation(code, self.store.receiver_id, self.phone.key_id)
        )
        self.assertEqual([d.key_id for d in self.store.devices()], [self.phone.key_id])
        self.assertNotIn(code.encode(), self.path.read_bytes())

    def test_code_is_accepted_as_typed(self) -> None:
        code = self.store.start_pairing(NOW)
        typed = format_code(code).lower().replace("0", "o").replace("1", "l")
        self.assertEqual(normalize_code(typed), code)
        self.pair(self.phone, typed)

    def test_code_cannot_be_reused(self) -> None:
        code = self.store.start_pairing(NOW)
        self.pair(self.phone, code)
        self.pair_refused("no_pairing", Phone(), code)
        self.pair_refused("no_pairing", self.phone, code)

    def test_code_expires(self) -> None:
        code = self.store.start_pairing(NOW)
        self.pair_refused("pairing_expired", self.phone, code, now=NOW + PAIRING_TTL + 1)
        self.pair_refused("no_pairing", self.phone, code, now=NOW)
        self.assertEqual(self.store.devices(), [])

    def test_wrong_code_is_refused_and_attempts_are_limited(self) -> None:
        code = self.store.start_pairing(NOW)
        for _ in range(MAX_PAIRING_ATTEMPTS):
            self.pair_refused("pairing_failed", self.phone, "0" * 20)
        # The right code no longer works: too many wrong guesses threw it away.
        self.pair_refused("no_pairing", self.phone, code)

    def test_proof_is_bound_to_the_public_key(self) -> None:
        code = self.store.start_pairing(NOW)
        other = Phone()
        proof = pairing_proof(code, self.phone.public_key_b64)
        with self.assertRaises(AuthError) as caught:
            self.store.complete_pairing(other.public_key_b64, "phone", proof, NOW)
        self.assertEqual(caught.exception.code, "pairing_failed")

    def test_without_a_code_nothing_can_pair(self) -> None:
        self.pair_refused("no_pairing", self.phone, "0" * 20)

    def test_second_device_needs_an_explicit_replace(self) -> None:
        self.phone.pair_with(self.store, NOW)
        with self.assertRaises(AuthError) as caught:
            self.store.start_pairing(NOW)
        self.assertEqual(caught.exception.code, "already_paired")

        newer = Phone()
        newer.pair_with(self.store, NOW, replace=True)
        self.assertEqual([d.key_id for d in self.store.devices()], [newer.key_id])
        self.refused("unknown_key", self.phone)
        self.check(newer)

    def test_a_new_code_replaces_the_pending_one(self) -> None:
        first = self.store.start_pairing(NOW)
        second = self.store.start_pairing(NOW)
        self.pair_refused("pairing_failed", self.phone, first)
        self.pair(self.phone, second)

    def test_rejects_keys_that_are_not_p256_points(self) -> None:
        code = self.store.start_pairing(NOW)
        for raw in [b"", b"\x04" + b"\x00" * 64, b"\x02" + b"\x01" * 32, b"\x04" + b"\x01" * 64]:
            encoded = b64url_encode(raw) or "A"
            with self.subTest(length=len(raw)), self.assertRaises(AuthError):
                self.store.complete_pairing(encoded, "phone", pairing_proof(code, encoded), NOW)
        self.assertEqual(self.store.devices(), [])

    def test_auth_file_is_private(self) -> None:
        self.assertEqual(self.path.stat().st_mode & 0o777, 0o600)

    def test_receiver_id_survives_a_restart(self) -> None:
        self.assertEqual(AuthStore(self.path).receiver_id, self.store.receiver_id)


class FormatTests(unittest.TestCase):
    def test_canonical_string(self) -> None:
        text = canonical_string(
            "post", "/v1/days", b"{}", 1800000000, "AAAAAAAAAAAAAAAAAAAAAA", "ab" * 16, "cd" * 16
        )
        self.assertEqual(
            text,
            "health-harbor-v1\nPOST\n/v1/days\n"
            "44136fa355b3678a1146ad16f7e8649e94fb4fc21fe77e8310c060f61caaff8a\n"
            "1800000000\nAAAAAAAAAAAAAAAAAAAAAA\n" + "ab" * 16 + "\n" + "cd" * 16,
        )

    def test_vector_signed_by_the_app_code(self) -> None:
        # Produced once by the Swift signer (CryptoKit) with a throwaway key. It proves that
        # the two sides agree on key format, canonical string and signature encoding.
        public_key = b64url_decode(SWIFT_PUBLIC_KEY, "key")
        self.assertEqual(key_id_for(public_key), SWIFT_KEY_ID)
        text = canonical_string(
            "POST", "/v1/days", SWIFT_BODY, 1800000000, SWIFT_NONCE, SWIFT_KEY_ID, "cd" * 16
        )
        signature = b64url_decode(SWIFT_SIGNATURE, "signature")
        self.assertTrue(signature_is_valid(public_key, text.encode(), signature))
        self.assertFalse(signature_is_valid(public_key, text.encode() + b" ", signature))

    def test_pairing_proof_vector(self) -> None:
        self.assertEqual(pairing_proof("ABCD-EFGH-JKMN-PQRS-TVWX", SWIFT_PUBLIC_KEY), SWIFT_PROOF)
        self.assertEqual(
            pairing_confirmation("ABCD-EFGH-JKMN-PQRS-TVWX", "cd" * 16, SWIFT_KEY_ID), SWIFT_CONFIRM
        )


SWIFT_BODY = b'{"days":[],"schema":1,"source":"apple_health"}'
SWIFT_NONCE = "AAECAwQFBgcICQoLDA0ODw"
SWIFT_PUBLIC_KEY = (
    "BFFcPW6545a5BNP-yn9U_c0MwemXvzddylFa0KbDtANfRTa-OlDzGPv5pUdZAqIhUCvvDVfgjFOyzApW8X2fk1Q"
)
SWIFT_KEY_ID = "4269889431e3131966fcaf6a45714194"
SWIFT_SIGNATURE = (
    "p1cJ71TIcrhLJ0LjrLhgjWBKNmHsj2tTrejkWIUzbmcUqncMaKSIMsHjawH3PXxAAVZ92O7XWFD41m0wNx8qjw"
)
SWIFT_PROOF = "3c8389480bbb5fd03b5e85f5161cf70cf7747737400ab9fe84f9a2b5234e0932"
SWIFT_CONFIRM = "3d0883facdcffefe0e313c4ba389da9f74a55f40b3adefc7498e9225da95c2bd"

if __name__ == "__main__":
    unittest.main()
