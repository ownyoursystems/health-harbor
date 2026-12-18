"""End to end over a real socket on 127.0.0.1 with a temporary database. Synthetic values only."""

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

from health_harbor_receiver.server import ReceiverServer
from health_harbor_receiver.storage import Storage

TOKEN = "synthetic-test-token-not-a-real-secret"  # noqa: S105


class ServerTests(unittest.TestCase):
    def setUp(self) -> None:
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.db_path = Path(folder.name) / "health.db"
        self.server = ReceiverServer(("127.0.0.1", 0), Storage(self.db_path), TOKEN, quiet=True)
        thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        thread.start()
        self.addCleanup(thread.join)
        self.addCleanup(self.server.server_close)
        self.addCleanup(self.server.shutdown)
        self.base = f"http://127.0.0.1:{self.server.server_address[1]}"
        self.yesterday = (date.today() - timedelta(days=1)).isoformat()

    def call(
        self, method: str, path: str, body: object = None, token: str | None = TOKEN
    ) -> tuple[int, dict]:
        data = json.dumps(body).encode() if body is not None else None
        request = urllib.request.Request(self.base + path, data=data, method=method)  # noqa: S310
        if token is not None:
            request.add_header("Authorization", f"Bearer {token}")
        try:
            with urllib.request.urlopen(request, timeout=5) as response:  # noqa: S310
                return response.status, json.loads(response.read())
        except urllib.error.HTTPError as error:
            with error:
                return error.code, json.loads(error.read())

    def days(self, day: str, **metrics: float) -> dict:
        return {"schema": 1, "source": "apple_health", "days": [{"date": day, "metrics": metrics}]}

    def rows(self) -> list[tuple]:
        with closing(sqlite3.connect(self.db_path)) as db:
            return db.execute(
                "SELECT date, metric, source, value FROM daily_health ORDER BY date, metric, source"
            ).fetchall()

    def test_post_stores_rows(self) -> None:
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

    def test_auth_failure(self) -> None:
        body = self.days(self.yesterday, steps=5000)
        for token in [None, "", "wrong-token-wrong-token-wrong", TOKEN + "x", TOKEN[:-1]]:
            with self.subTest(token=token):
                self.assertEqual(self.call("POST", "/v1/days", body, token=token)[0], 401)
                self.assertEqual(self.call("GET", "/v1/status", token=token)[0], 401)
        self.assertEqual(self.rows(), [])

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
        self.assertIsNotNone(reply["last_received_at"])
        self.assertNotIn("5000", json.dumps(reply))

    def test_unknown_path(self) -> None:
        self.assertEqual(self.call("GET", "/")[0], 404)
        self.assertEqual(self.call("POST", "/v1/other", {})[0], 404)

    def test_database_file_is_private(self) -> None:
        self.assertEqual(self.db_path.stat().st_mode & 0o777, 0o600)

    def test_short_token_is_refused(self) -> None:
        with self.assertRaises(ValueError):
            ReceiverServer(("127.0.0.1", 0), Storage(self.db_path), "short")


if __name__ == "__main__":
    unittest.main()
