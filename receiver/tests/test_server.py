"""End to end over a real socket on 127.0.0.1 with temporary databases. Synthetic values only."""

import json
import secrets
import sqlite3
import tempfile
import threading
import unittest
import urllib.error
import urllib.request
from contextlib import closing
from datetime import date, timedelta
from pathlib import Path

from health_harbor_receiver.auth import FINISH_PATH, AuthStore
from health_harbor_receiver.identity import Identity
from health_harbor_receiver.limits import Limits
from health_harbor_receiver.server import ReceiverServer
from health_harbor_receiver.storage import Storage

from .helpers import Phone

NOW = 1_800_000_000.0


def learn_receiver(phone: Phone, store: AuthStore, identity: Identity) -> Phone:
    """Give a phone what pairing gives it, without pairing it."""
    phone.receiver_id = store.receiver_id
    phone.hpke_public_key = identity.hpke_public_key
    phone.hpke_key_id = identity.hpke_key_id
    phone.sign_public_key = identity.sign_public_key
    phone.sign_mldsa_public_key = identity.sign_mldsa_public_key
    phone.tls_key_hash = identity.tls_key_hash
    return phone


class ServerCase(unittest.TestCase):
    tailscale_logins: tuple[str, ...] = ()
    paired = True
    limits = Limits()
    allowed_metrics: tuple[str, ...] | None = None
    trusted_proxy_header = ""
    # None keeps the plain format that older versions wrote.
    keys = None

    def setUp(self) -> None:
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.db_path = Path(folder.name) / "health.db"
        self.auth = AuthStore(Path(folder.name) / "auth.db")
        self.identity = Identity(secrets.token_bytes(32))
        self.now = NOW
        self.server = ReceiverServer(
            ("127.0.0.1", 0),
            Storage(self.db_path, self.keys),
            self.auth,
            self.identity,
            quiet=True,
            clock=lambda: self.now,
            tailscale_logins=self.tailscale_logins,
            limits=self.limits,
            allowed_metrics=self.allowed_metrics,
            trusted_proxy_header=self.trusted_proxy_header,
            tls=False,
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
            self.phone.pair_with(self.auth, self.identity, NOW)
        else:
            learn_receiver(self.phone, self.auth, self.identity)

    def stranger(self) -> Phone:
        """A phone that knows the receiver but is not paired with it."""
        return learn_receiver(Phone(), self.auth, self.identity)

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

    def envelope(
        self, path: str, body: object = None, phone: Phone | None = None, **kwargs: object
    ) -> bytes:
        """A sealed and signed POST body, built the way the app builds it."""
        content = json.dumps(body).encode() if body is not None else b"{}"
        return (phone or self.phone).envelope("POST", path, content, self.now, **kwargs)

    def call(
        self,
        method: str,
        path: str,
        body: object = None,
        phone: Phone | None = None,
        extra: dict[str, str] | None = None,
    ) -> tuple[int, dict]:
        """A request the way the app sends it. A signed answer is checked and opened."""
        signer = phone or self.phone
        data = self.envelope(path, body, signer) if method == "POST" else None
        status, reply = self.send(method, path, data, extra or {})
        if "answer" in reply:
            return status, signer.read_answer(status, reply)
        return status, reply

    def days(self, day: str, **metrics: float) -> dict:
        return {"schema": 1, "source": "apple_health", "days": [{"date": day, "metrics": metrics}]}

    def rows(self) -> list[tuple]:
        with closing(sqlite3.connect(self.db_path)) as db:
            return db.execute(
                "SELECT date, metric, source, value FROM daily_health ORDER BY date, metric, source"
            ).fetchall()


class ServerTests(ServerCase):
    def test_signed_post_stores_rows(self) -> None:
        status, reply = self.call("POST", "/v2/days", self.days(self.yesterday, steps=5000))
        self.assertEqual(status, 200)
        self.assertEqual(reply, {"ok": True, "stored": 1, "days": [self.yesterday]})
        self.assertEqual(self.rows(), [(self.yesterday, "steps", "apple_health", 5000.0)])

    def test_repeat_of_same_day_replaces_value(self) -> None:
        self.call("POST", "/v2/days", self.days(self.yesterday, steps=5000, hrv_sdnn_ms=40))
        self.call("POST", "/v2/days", self.days(self.yesterday, steps=7500, hrv_sdnn_ms=40))
        self.assertEqual(
            self.rows(),
            [
                (self.yesterday, "hrv_sdnn_ms", "apple_health", 40.0),
                (self.yesterday, "steps", "apple_health", 7500.0),
            ],
        )

    def test_other_source_keeps_its_own_row(self) -> None:
        self.call("POST", "/v2/days", self.days(self.yesterday, steps=5000))
        other = self.days(self.yesterday, steps=6000) | {"source": "other_tracker"}
        self.call("POST", "/v2/days", other)
        self.assertEqual(
            [row[2:] for row in self.rows()],
            [("apple_health", 5000.0), ("other_tracker", 6000.0)],
        )

    def test_unsigned_requests_are_refused(self) -> None:
        body = json.dumps(self.days(self.yesterday, steps=5000)).encode()
        for headers in [{}, {"Authorization": "Bearer some-old-static-token-value"}]:
            with self.subTest(headers=headers):
                status, reply = self.send("POST", "/v2/days", body, headers)
                self.assertEqual((status, reply["code"]), (401, "unauthorized"))
                self.assertEqual(self.send("POST", "/v2/status", b"{}", headers)[0], 401)
        self.assertEqual(self.rows(), [])

    def test_status_is_not_answered_to_a_get(self) -> None:
        self.assertEqual(self.send("GET", "/v2/status", None, {})[0], 404)

    def test_signature_from_another_key_is_refused(self) -> None:
        body = self.days(self.yesterday, steps=5000)
        status, reply = self.call("POST", "/v2/days", body, phone=self.stranger())
        self.assertEqual((status, reply["code"]), (401, "unauthorized"))
        self.assertEqual(self.rows(), [])

    def test_altered_content_is_refused(self) -> None:
        other = json.loads(self.envelope("/v2/days", self.days(self.yesterday, steps=9000)))
        sent = self.envelope(
            "/v2/days", self.days(self.yesterday, steps=5000), changes={"ct": other["ct"]}
        )
        status, reply = self.send("POST", "/v2/days", sent, {})
        self.assertEqual((status, reply["code"]), (401, "unauthorized"))
        self.assertEqual(self.rows(), [])

    def test_replayed_request_is_refused(self) -> None:
        body = self.envelope("/v2/days", self.days(self.yesterday, steps=5000))
        self.assertEqual(self.send("POST", "/v2/days", body, {})[0], 200)
        status, reply = self.send("POST", "/v2/days", body, {})
        self.assertEqual((status, reply["code"]), (401, "replay"))

    def test_stale_request_is_refused(self) -> None:
        body = self.envelope("/v2/days", self.days(self.yesterday, steps=5000))
        self.now += 301
        status, reply = self.send("POST", "/v2/days", body, {})
        self.assertEqual((status, reply["code"]), (401, "stale"))
        self.assertEqual(self.rows(), [])

    def test_revoked_key_is_refused(self) -> None:
        self.auth.revoke()
        status, reply = self.call("POST", "/v2/days", self.days(self.yesterday, steps=5000))
        self.assertEqual((status, reply["code"]), (401, "unauthorized"))

    def test_date_outside_window_is_rejected_and_nothing_stored(self) -> None:
        future = (date.today() + timedelta(days=3)).isoformat()
        body = self.days(self.yesterday, steps=5000)
        body["days"].append({"date": future, "metrics": {"steps": 1}})
        status, reply = self.call("POST", "/v2/days", body)
        self.assertEqual(status, 400)
        self.assertIn("window", reply["error"])
        self.assertEqual(self.rows(), [])

    def test_unknown_metric_is_rejected(self) -> None:
        status, reply = self.call("POST", "/v2/days", self.days(self.yesterday, mood=3))
        self.assertEqual(status, 400)
        self.assertIn("unknown metric", reply["error"])

    def test_status_reports_counts_without_values(self) -> None:
        status, empty = self.call("POST", "/v2/status")
        self.assertEqual(status, 200)
        self.assertEqual((empty["rows"], empty["last_date"]), (0, None))
        self.call("POST", "/v2/days", self.days(self.yesterday, steps=5000, sleep_total_min=420))
        _, reply = self.call("POST", "/v2/status")
        self.assertEqual(
            (reply["ok"], reply["rows"], reply["days"], reply["last_date"]),
            (True, 2, 1, self.yesterday),
        )
        self.assertNotIn("5000", json.dumps(reply))

    def test_unknown_path(self) -> None:
        self.assertEqual(self.call("GET", "/")[0], 404)
        self.assertEqual(self.call("POST", "/v2/other", {})[0], 404)

    def test_database_file_is_private(self) -> None:
        self.assertEqual(self.db_path.stat().st_mode & 0o777, 0o600)


class UnpairedServerTests(ServerCase):
    paired = False

    def pair_over_http(self, code: str) -> dict:
        request = self.phone.pair_request(code)
        status, reply = self.send("POST", "/v2/pair", json.dumps(request).encode(), {})
        self.assertEqual(status, 200)
        self.phone.accept(code, request, reply)
        return reply

    def test_unpaired_receiver_refuses_uploads(self) -> None:
        status, reply = self.call("POST", "/v2/days", self.days(self.yesterday, steps=5000))
        self.assertEqual((status, reply["code"]), (401, "unauthorized"))
        self.assertIn("paired", reply["error"])
        self.assertEqual(self.rows(), [])

    def test_pairing_over_http_then_upload(self) -> None:
        code = self.auth.start_pairing(self.now)
        reply = self.pair_over_http(code)
        self.assertEqual(reply["key_id"], self.phone.key_id)
        self.assertEqual(reply["receiver_id"], self.auth.receiver_id)
        self.assertEqual(reply["tls_key_hash"], self.identity.tls_key_hash)
        self.assertEqual(self.call("POST", FINISH_PATH, {})[1], {"ok": True, "paired": True})
        self.assertEqual(self.call("POST", "/v2/days", self.days(self.yesterday, steps=1))[0], 200)

    def test_pairing_code_works_once(self) -> None:
        code = self.auth.start_pairing(self.now)
        self.pair_over_http(code)
        self.assertEqual(self.call("POST", FINISH_PATH, {})[0], 200)
        request = Phone().pair_request(code)
        status, reply = self.send("POST", "/v2/pair", json.dumps(request).encode(), {})
        self.assertEqual((status, reply["code"]), (403, "pairing_refused"))

    def test_pairing_code_expires(self) -> None:
        code = self.auth.start_pairing(self.now)
        self.now += 301
        request = self.phone.pair_request(code)
        status, reply = self.send("POST", "/v2/pair", json.dumps(request).encode(), {})
        self.assertEqual((status, reply["code"]), (403, "pairing_refused"))
        self.assertEqual(self.auth.devices(), [])

    def test_pairing_without_a_code_or_with_a_bad_body(self) -> None:
        request = self.phone.pair_request("0" * 20)
        status, reply = self.send("POST", "/v2/pair", json.dumps(request).encode(), {})
        self.assertEqual((status, reply["code"]), (403, "pairing_refused"))
        self.auth.start_pairing(self.now)
        for body in [b"not json", b"[]", b'{"schema":2}', b'{"schema":1}']:
            with self.subTest(body=body):
                self.assertIn(self.send("POST", "/v2/pair", body, {})[0], (400, 401))
        self.assertEqual(self.send("POST", "/v2/pair", b" " * 9000, {})[0], 413)
        self.assertEqual(self.auth.devices(), [])


class TailscaleIdentityTests(ServerCase):
    tailscale_logins = ("owner@example.com",)

    def test_signed_request_also_needs_the_allowed_login(self) -> None:
        body = self.days(self.yesterday, steps=5000)
        status, reply = self.call("POST", "/v2/days", body)
        self.assertEqual((status, reply["code"]), (403, "identity"))
        wrong = {"Tailscale-User-Login": "guest@example.com"}
        self.assertEqual(self.call("POST", "/v2/days", body, extra=wrong)[0], 403)
        right = {"Tailscale-User-Login": "owner@example.com"}
        self.assertEqual(self.call("POST", "/v2/days", body, extra=right)[0], 200)

    def test_the_login_header_alone_is_not_enough(self) -> None:
        body = json.dumps(self.days(self.yesterday, steps=5000)).encode()
        headers = {"Tailscale-User-Login": "owner@example.com"}
        status, reply = self.send("POST", "/v2/days", body, headers)
        self.assertEqual((status, reply["code"]), (401, "unauthorized"))

    def test_pairing_also_needs_the_allowed_login(self) -> None:
        self.assertEqual(self.send("POST", "/v2/pair", b"{}", {})[0], 403)


if __name__ == "__main__":
    unittest.main()
