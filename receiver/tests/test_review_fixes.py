"""Fixes from the security review of the receiver. Synthetic values only."""

import contextlib
import json
import sqlite3
import unittest
from datetime import date
from unittest import mock

from health_harbor_receiver import auth
from health_harbor_receiver.auth import (
    MAX_CLOCK_SKEW,
    NONCE_MARGIN,
    AuthError,
    Opened,
)
from health_harbor_receiver.limits import Limits
from health_harbor_receiver.server import Handler
from health_harbor_receiver.validation import PayloadError, parse_payload

from .helpers import Phone
from .test_auth import NOW, StoreCase
from .test_limits import RawClientCase


class PairedStoreCase(StoreCase):
    def setUp(self) -> None:
        super().setUp()
        self.phone.pair_with(self.store, self.identity, NOW)

    def authenticate(self, body: bytes, now: float = NOW) -> Opened:
        return self.open(body, now=now)

    def refusal(self, body: bytes, now: float = NOW) -> AuthError:
        with self.assertRaises(AuthError) as caught:
            self.authenticate(body, now)
        return caught.exception

    def request(self, now: float = NOW, **changes: object) -> bytes:
        return self.build(self.phone, now, **changes)

    def nonce_rows(self) -> int:
        with contextlib.closing(sqlite3.connect(self.path)) as db:
            return db.execute("SELECT COUNT(*) FROM nonce").fetchone()[0]


class ReplayAfterPairingTests(PairedStoreCase):
    def test_request_is_not_accepted_again_after_revoke_and_pairing_again(self) -> None:
        body = self.request()
        self.authenticate(body)
        receiver_id = self.phone.receiver_id
        self.store.revoke()
        self.phone.pair_with(self.store, self.identity, NOW + 10)
        # Same key in the Secure Enclave, same receiver id: the old signature still verifies.
        self.assertEqual(self.phone.receiver_id, receiver_id)
        self.assertEqual(self.refusal(body, NOW + 20).code, "replay")

    def test_request_is_not_accepted_again_after_pair_replace(self) -> None:
        body = self.request()
        self.authenticate(body)
        self.phone.pair_with(self.store, self.identity, NOW + 10, replace=True)
        self.assertEqual(self.refusal(body, NOW + 20).code, "replay")


class NonceRetentionTests(PairedStoreCase):
    def test_clock_stepping_back_does_not_reopen_a_request(self) -> None:
        body = self.request()
        self.authenticate(body)
        # Time passes beyond the acceptance window and another request triggers the cleanup.
        later = NOW + MAX_CLOCK_SKEW + 200
        self.authenticate(self.request(later), later)
        self.assertEqual(self.refusal(body, later).code, "stale")
        # The receiver clock steps back into the window of the first request.
        self.assertEqual(self.refusal(body, NOW + 100).code, "replay")

    def test_nonces_are_dropped_after_the_margin(self) -> None:
        # Pairing left one nonce behind: the finish request.
        paired = self.nonce_rows()
        self.authenticate(self.request())
        kept = NOW + MAX_CLOCK_SKEW + NONCE_MARGIN - 1
        self.authenticate(self.request(kept), kept)
        self.assertEqual(self.nonce_rows(), paired + 2)
        gone = kept + MAX_CLOCK_SKEW + NONCE_MARGIN + 1
        self.authenticate(self.request(gone), gone)
        self.assertEqual(self.nonce_rows(), 1)


class RevokeRaceTests(PairedStoreCase):
    def test_key_revoked_during_the_signature_check_is_refused(self) -> None:
        def revoke_then_accept(*args: object) -> bool:
            self.store.revoke()
            return True

        body = self.request()
        before = self.nonce_rows()
        with mock.patch.object(auth, "signature_is_valid", side_effect=revoke_then_accept):
            error = self.refusal(body)
        self.assertEqual((error.code, error.public[1]), ("unknown_key", "unauthorized"))
        self.assertEqual(self.nonce_rows(), before)

    def test_key_replaced_during_the_signature_check_is_refused(self) -> None:
        real = auth.signature_is_valid
        started: list[bool] = []

        def replace_then_accept(*args: object) -> bool:
            if started:
                return real(*args)
            started.append(True)
            Phone().pair_with(self.store, self.identity, NOW, replace=True)
            return True

        body = self.request()
        with mock.patch.object(auth, "signature_is_valid", side_effect=replace_then_accept):
            self.assertEqual(self.refusal(body).code, "unknown_key")


class StrictFormatTests(PairedStoreCase):
    def test_timestamp_must_be_a_plain_integer(self) -> None:
        for value in [str(int(NOW)), float(NOW), True, -1, None]:
            with self.subTest(timestamp=value):
                error = self.refusal(self.request(ts=value))
                self.assertEqual(error.code, "unsigned")
        self.assertEqual(self.authenticate(self.request()).key_id, self.phone.key_id)

    def test_trailing_line_feed_is_refused_in_envelope_fields(self) -> None:
        fields = json.loads(self.request())
        for name in ["key_id", "nonce", "hpke_key_id", "enc", "ct", "sig_p256", "sig_mldsa"]:
            with self.subTest(field=name):
                error = self.refusal(self.request(**{name: fields[name] + "\n"}))
                self.assertIn(error.code, ("unsigned", "bad_request"))
                self.assertEqual(error.public[1], "unauthorized")

    def test_trailing_line_feed_is_refused_in_the_payload(self) -> None:
        def payload(source: str, day: str) -> bytes:
            entry = {"date": day, "metrics": {"steps": 1}}
            return json.dumps({"schema": 1, "source": source, "days": [entry]}).encode()

        today = date(2026, 3, 10)
        self.assertEqual(len(parse_payload(payload("apple_health", "2026-03-09"), today)), 1)
        for source, day in [("apple_health\n", "2026-03-09"), ("apple_health", "2026-03-09\n")]:
            with self.subTest(source=source, day=day), self.assertRaises(PayloadError):
                parse_payload(payload(source, day), today)


class GenericRefusalTests(RawClientCase):
    limits = Limits(failure_limit=0)

    def upload_reply(self, phone: Phone, at: float | None = None, **changes: object) -> tuple:
        content = json.dumps(self.days(self.yesterday, steps=5000)).encode()
        body = phone.envelope("POST", "/v2/days", content, at or self.now, changes=changes)
        return self.send("POST", "/v2/days", body, {})

    def test_callers_without_a_valid_signature_all_get_the_same_answer(self) -> None:
        stranger = self.stranger()
        unsigned = json.dumps(self.days(self.yesterday, steps=5000)).encode()
        thief = self.envelope(
            "/v2/days", self.days(self.yesterday, steps=5000), stranger, key_id=self.phone.key_id
        )
        with mock.patch.object(Handler, "log_message") as log:
            replies = {
                "unsigned": self.send("POST", "/v2/days", unsigned, {}),
                "unknown_key": self.upload_reply(stranger),
                "unknown_key and old": self.upload_reply(stranger, at=self.now - 4000),
                "bad_signature": self.send("POST", "/v2/days", thief, {}),
                "bad_request": self.upload_reply(self.phone, sig_p256="a!"),
            }
            self.auth.revoke()
            replies["unpaired"] = self.upload_reply(self.phone)
        self.assertEqual(len({json.dumps(reply) for reply in replies.values()}), 1)
        status, reply = replies["unpaired"]
        self.assertEqual((status, reply["code"]), (401, "unauthorized"))
        self.assertEqual(self.rows(), [])
        # The reason is in the receiver log, and only there.
        logged = [call.args[1] for call in log.call_args_list if call.args[0] == "refused: %s"]
        self.assertEqual(
            logged,
            [
                "unsigned",
                "unknown_key",
                "unknown_key",
                "bad_signature",
                "bad_request",
                "unknown_key",
            ],
        )

    def test_holder_of_the_paired_key_is_told_about_the_clock_and_replays(self) -> None:
        status, reply = self.upload_reply(self.phone, at=self.now - 4000)
        self.assertEqual((status, reply["code"]), (401, "stale"))
        body = self.envelope("/v2/days", self.days(self.yesterday, steps=5000))
        self.send("POST", "/v2/days", body, {})
        self.assertEqual(self.send("POST", "/v2/days", body, {})[1]["code"], "replay")


class GenericPairingRefusalTests(RawClientCase):
    paired = False

    def pair_reply(self, code: str) -> tuple:
        request = Phone().pair_request(code)
        return self.send("POST", "/v2/pair", json.dumps(request).encode(), {})

    def test_pairing_refusals_do_not_say_whether_a_code_is_open(self) -> None:
        replies = [self.pair_reply("0" * 20)]
        code = self.auth.start_pairing(self.now)
        replies.append(self.pair_reply("0" * 20))
        self.now += 301
        replies.append(self.pair_reply(code))
        self.assertEqual(len({json.dumps(reply) for reply in replies}), 1)
        self.assertEqual((replies[0][0], replies[0][1]["code"]), (403, "pairing_refused"))


class DatabaseBusyTests(RawClientCase):
    def test_locked_auth_database_answers_503_instead_of_dropping_the_connection(self) -> None:
        self.auth.lock_timeout = 0.2
        with contextlib.closing(sqlite3.connect(self.auth.path, isolation_level=None)) as other:
            other.execute("BEGIN EXCLUSIVE")
            status, headers, reply = self.exchange(
                self.signed("/v2/days", self.days(self.yesterday, steps=5000))
            )
            other.execute("ROLLBACK")
        self.assertEqual((status, reply["code"], headers["Retry-After"]), (503, "busy", "1"))
        self.assertEqual(self.rows(), [])
        self.assertEqual(
            self.call("POST", "/v2/days", self.days(self.yesterday, steps=5000))[0], 200
        )


class ErrorCodeTests(RawClientCase):
    def test_content_length_must_be_one_plain_number(self) -> None:
        for value in ["+7", "1_0", "-1", "0x10", "7 7", "\u0667"]:
            with self.subTest(value=value):
                request = f"POST /v2/days HTTP/1.1\r\nContent-Length: {value}\r\n\r\n1234567890"
                status, _, reply = self.exchange(request.encode())
                self.assertEqual((status, reply["code"]), (400, "invalid_request"))
        twice = b"POST /v2/days HTTP/1.1\r\nContent-Length: 2\r\nContent-Length: 2\r\n\r\n{}"
        self.assertEqual(self.exchange(twice)[0], 400)

    def test_every_refusal_is_json_with_a_code(self) -> None:
        cases = {
            b"GET /nowhere HTTP/1.1\r\n\r\n": (404, "not_found"),
            b"POST /v2/other HTTP/1.1\r\nContent-Length: 0\r\n\r\n": (404, "not_found"),
            b"POST /v2/days HTTP/1.1\r\n\r\n": (411, "length_required"),
            b"POST /v2/days HTTP/1.1\r\nContent-Length: 9999999\r\n\r\n": (413, "too_large"),
            b"POST /v2/pair HTTP/1.1\r\nContent-Length: 2\r\n\r\n[]": (400, "invalid_request"),
            b"PUT /v2/days HTTP/1.1\r\nContent-Length: 0\r\n\r\n": (501, "bad_request"),
            b"nonsense\r\n\r\n": (400, "bad_request"),
            b"GET /v2/status HTTP/9.9\r\n\r\n": (505, "bad_request"),
        }
        for request, expected in cases.items():
            with self.subTest(request=request):
                status, headers, reply = self.exchange(request)
                self.assertEqual((status, reply["code"]), expected)
                self.assertEqual(headers["Content-Type"], "application/json")
                self.assertTrue(reply["error"])
        status, reply = self.call("POST", "/v2/days", {"schema": 1})
        self.assertEqual((status, reply["code"]), (400, "invalid_payload"))


if __name__ == "__main__":
    unittest.main()
