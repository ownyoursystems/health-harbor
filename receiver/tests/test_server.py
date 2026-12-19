"""End to end over a real socket on 127.0.0.1 with temporary databases. Synthetic values only."""

import json
import sqlite3
import tempfile
import threading
import unittest
import urllib.error
import urllib.request
from contextlib import closing
from datetime import date, timedelta
from pathlib import Path

from health_harbor_receiver.auth import AuthStore, pairing_confirmation, pairing_proof
from health_harbor_receiver.server import ReceiverServer
from health_harbor_receiver.storage import Storage

from .helpers import Phone

NOW = 1_800_000_000.0


class ServerCase(unittest.TestCase):
    tailscale_logins: tuple[str, ...] = ()
    paired = True

    def setUp(self) -> None:
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.db_path = Path(folder.name) / "health.db"
        self.auth = AuthStore(Path(folder.name) / "auth.db")
        self.now = NOW
        self.server = ReceiverServer(
            ("127.0.0.1", 0),
            Storage(self.db_path),
            self.auth,
            quiet=True,
            clock=lambda: self.now,
            tailscale_logins=self.tailscale_logins,
        )
        thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        thread.start()
        self.addCleanup(thread.join)
        self.addCleanup(self.server.server_close)
        self.addCleanup(self.server.shutdown)
        self.base = f"http://127.0.0.1:{self.server.server_address[1]}"
        self.yesterday = (date.today() - timedelta(days=1)).isoformat()
        self.phone = Phone()
        if self.paired:
            self.phone.pair_with(self.auth, NOW)

    def send(
        self, method: str, path: str, data: bytes | None, headers: dict[str, str]
    ) -> tuple[int, dict]:
        request = urllib.request.Request(self.base + path, data=data, method=method)  # noqa: S310
        for name, value in headers.items():
            request.add_header(name, value)
        try:
            with urllib.request.urlopen(request, timeout=5) as response:  # noqa: S310
                return response.status, json.loads(response.read())
        except urllib.error.HTTPError as error:
            with error:
                return error.code, json.loads(error.read())

    def call(
        self,
        method: str,
        path: str,
        body: object = None,
        phone: Phone | None = None,
        extra: dict[str, str] | None = None,
    ) -> tuple[int, dict]:
        """A request signed the way the app signs it."""
        data = json.dumps(body).encode() if body is not None else None
        signer = phone or self.phone
        headers = signer.headers(method, path, data or b"", self.now) | (extra or {})
        return self.send(method, path, data, headers)

    def days(self, day: str, **metrics: float) -> dict:
        return {"schema": 1, "source": "apple_health", "days": [{"date": day, "metrics": metrics}]}

    def rows(self) -> list[tuple]:
        with closing(sqlite3.connect(self.db_path)) as db:
            return db.execute(
                "SELECT date, metric, source, value FROM daily_health ORDER BY date, metric, source"
            ).fetchall()


class ServerTests(ServerCase):
    def test_signed_post_stores_rows(self) -> None:
        status, reply = self.call("POST", "/v1/days", self.days(self.yesterday, steps=5000))
        self.assertEqual(status, 200)
        self.assertEqual(reply, {"ok": True, "stored": 1, "days": [self.yesterday]})
        self.assertEqual(self.rows(), [(self.yesterday, "steps", "apple_health", 5000.0)])

    def test_repeat_of_same_day_replaces_value(self) -> None:
        self.call("POST", "/v1/days", self.days(self.yesterday, steps=5000, hrv_sdnn_ms=40))
        self.call("POST", "/v1/days", self.days(self.yesterday, steps=7500, hrv_sdnn_ms=40))
        self.assertEqual(
            self.rows(),
            [
                (self.yesterday, "hrv_sdnn_ms", "apple_health", 40.0),
                (self.yesterday, "steps", "apple_health", 7500.0),
            ],
        )

    def test_other_source_keeps_its_own_row(self) -> None:
        self.call("POST", "/v1/days", self.days(self.yesterday, steps=5000))
        other = self.days(self.yesterday, steps=6000) | {"source": "other_tracker"}
        self.call("POST", "/v1/days", other)
        self.assertEqual(
            [row[2:] for row in self.rows()],
            [("apple_health", 5000.0), ("other_tracker", 6000.0)],
        )

    def test_unsigned_requests_are_refused(self) -> None:
        body = json.dumps(self.days(self.yesterday, steps=5000)).encode()
        for headers in [{}, {"Authorization": "Bearer some-old-static-token-value"}]:
            with self.subTest(headers=headers):
                status, reply = self.send("POST", "/v1/days", body, headers)
                self.assertEqual((status, reply["code"]), (401, "unsigned"))
                self.assertEqual(self.send("GET", "/v1/status", None, headers)[0], 401)
        self.assertEqual(self.rows(), [])

    def test_signature_from_another_key_is_refused(self) -> None:
        stranger = Phone()
        stranger.receiver_id = self.phone.receiver_id
        body = self.days(self.yesterday, steps=5000)
        status, reply = self.call("POST", "/v1/days", body, phone=stranger)
        self.assertEqual((status, reply["code"]), (401, "unknown_key"))
        self.assertEqual(self.rows(), [])

    def test_altered_body_is_refused(self) -> None:
        signed = json.dumps(self.days(self.yesterday, steps=5000)).encode()
        sent = json.dumps(self.days(self.yesterday, steps=9000)).encode()
        headers = self.phone.headers("POST", "/v1/days", signed, self.now)
        status, reply = self.send("POST", "/v1/days", sent, headers)
        self.assertEqual((status, reply["code"]), (401, "bad_signature"))
        self.assertEqual(self.rows(), [])

    def test_replayed_request_is_refused(self) -> None:
        body = json.dumps(self.days(self.yesterday, steps=5000)).encode()
        headers = self.phone.headers("POST", "/v1/days", body, self.now)
        self.assertEqual(self.send("POST", "/v1/days", body, headers)[0], 200)
        status, reply = self.send("POST", "/v1/days", body, headers)
        self.assertEqual((status, reply["code"]), (401, "replay"))

    def test_stale_request_is_refused(self) -> None:
        body = json.dumps(self.days(self.yesterday, steps=5000)).encode()
        headers = self.phone.headers("POST", "/v1/days", body, self.now)
        self.now += 301
        status, reply = self.send("POST", "/v1/days", body, headers)
        self.assertEqual((status, reply["code"]), (401, "stale"))
        self.assertEqual(self.rows(), [])

    def test_revoked_key_is_refused(self) -> None:
        self.auth.revoke()
        status, reply = self.call("POST", "/v1/days", self.days(self.yesterday, steps=5000))
        self.assertEqual((status, reply["code"]), (403, "unpaired"))

    def test_date_outside_window_is_rejected_and_nothing_stored(self) -> None:
        future = (date.today() + timedelta(days=3)).isoformat()
        body = self.days(self.yesterday, steps=5000)
        body["days"].append({"date": future, "metrics": {"steps": 1}})
        status, reply = self.call("POST", "/v1/days", body)
        self.assertEqual(status, 400)
        self.assertIn("window", reply["error"])
        self.assertEqual(self.rows(), [])

    def test_unknown_metric_is_rejected(self) -> None:
        status, reply = self.call("POST", "/v1/days", self.days(self.yesterday, mood=3))
        self.assertEqual(status, 400)
        self.assertIn("unknown metric", reply["error"])

    def test_status_reports_counts_without_values(self) -> None:
        status, empty = self.call("GET", "/v1/status")
        self.assertEqual(status, 200)
        self.assertEqual((empty["rows"], empty["last_date"]), (0, None))
        self.call("POST", "/v1/days", self.days(self.yesterday, steps=5000, sleep_total_min=420))
        _, reply = self.call("GET", "/v1/status")
        self.assertEqual(
            (reply["ok"], reply["rows"], reply["days"], reply["last_date"]),
            (True, 2, 1, self.yesterday),
        )
        self.assertNotIn("5000", json.dumps(reply))

    def test_unknown_path(self) -> None:
        self.assertEqual(self.call("GET", "/")[0], 404)
        self.assertEqual(self.call("POST", "/v1/other", {})[0], 404)

    def test_database_file_is_private(self) -> None:
        self.assertEqual(self.db_path.stat().st_mode & 0o777, 0o600)


class UnpairedServerTests(ServerCase):
    paired = False

    def pair_body(self, code: str, phone: Phone) -> bytes:
        proof = pairing_proof(code, phone.public_key_b64)
        request = {"schema": 1, "public_key": phone.public_key_b64, "name": "phone", "proof": proof}
        return json.dumps(request).encode()

    def test_unpaired_receiver_refuses_uploads_and_says_how_to_pair(self) -> None:
        status, reply = self.call("POST", "/v1/days", self.days(self.yesterday, steps=5000))
        self.assertEqual((status, reply["code"]), (403, "unpaired"))
        self.assertIn("health_harbor_receiver pair", reply["error"])
        self.assertEqual(self.rows(), [])

    def test_pairing_over_http_then_upload(self) -> None:
        code = self.auth.start_pairing(self.now)
        status, reply = self.send("POST", "/v1/pair", self.pair_body(code, self.phone), {})
        self.assertEqual(status, 200)
        self.assertEqual(reply["key_id"], self.phone.key_id)
        self.assertEqual(
            reply["confirm"], pairing_confirmation(code, reply["receiver_id"], self.phone.key_id)
        )
        self.phone.receiver_id = reply["receiver_id"]
        self.assertEqual(self.call("POST", "/v1/days", self.days(self.yesterday, steps=1))[0], 200)

    def test_pairing_code_works_once(self) -> None:
        code = self.auth.start_pairing(self.now)
        self.assertEqual(
            self.send("POST", "/v1/pair", self.pair_body(code, self.phone), {})[0], 200
        )
        status, reply = self.send("POST", "/v1/pair", self.pair_body(code, Phone()), {})
        self.assertEqual((status, reply["code"]), (403, "no_pairing"))

    def test_pairing_code_expires(self) -> None:
        code = self.auth.start_pairing(self.now)
        self.now += 301
        status, reply = self.send("POST", "/v1/pair", self.pair_body(code, self.phone), {})
        self.assertEqual((status, reply["code"]), (403, "pairing_expired"))
        self.assertEqual(self.auth.devices(), [])

    def test_pairing_without_a_code_or_with_a_bad_body(self) -> None:
        status, reply = self.send("POST", "/v1/pair", self.pair_body("0" * 20, self.phone), {})
        self.assertEqual((status, reply["code"]), (403, "no_pairing"))
        self.auth.start_pairing(self.now)
        for body in [b"not json", b"[]", b'{"schema":2}', b'{"schema":1}']:
            with self.subTest(body=body):
                self.assertIn(self.send("POST", "/v1/pair", body, {})[0], (400, 401))
        self.assertEqual(self.send("POST", "/v1/pair", b" " * 5000, {})[0], 413)
        self.assertEqual(self.auth.devices(), [])


class TailscaleIdentityTests(ServerCase):
    tailscale_logins = ("owner@example.com",)

    def test_signed_request_also_needs_the_allowed_login(self) -> None:
        body = self.days(self.yesterday, steps=5000)
        status, reply = self.call("POST", "/v1/days", body)
        self.assertEqual((status, reply["code"]), (403, "identity"))
        wrong = {"Tailscale-User-Login": "guest@example.com"}
        self.assertEqual(self.call("POST", "/v1/days", body, extra=wrong)[0], 403)
        right = {"Tailscale-User-Login": "owner@example.com"}
        self.assertEqual(self.call("POST", "/v1/days", body, extra=right)[0], 200)

    def test_the_login_header_alone_is_not_enough(self) -> None:
        body = json.dumps(self.days(self.yesterday, steps=5000)).encode()
        headers = {"Tailscale-User-Login": "owner@example.com"}
        status, reply = self.send("POST", "/v1/days", body, headers)
        self.assertEqual((status, reply["code"]), (401, "unsigned"))

    def test_pairing_also_needs_the_allowed_login(self) -> None:
        self.assertEqual(self.send("POST", "/v1/pair", b"{}", {})[0], 403)


if __name__ == "__main__":
    unittest.main()
