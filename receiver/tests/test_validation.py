"""Payload format and date window. All values are synthetic."""

import json
import unittest
from datetime import date

from health_harbor_receiver.validation import PayloadError, Row, parse_payload

TODAY = date(2026, 3, 10)


def payload(**changes: object) -> bytes:
    data: dict[str, object] = {
        "schema": 1,
        "source": "apple_health",
        "days": [{"date": "2026-03-09", "metrics": {"steps": 1234, "sleep_total_min": 400}}],
    }
    data.update(changes)
    return json.dumps(data).encode()


def day(day_text: object, **metrics: object) -> bytes:
    return payload(days=[{"date": day_text, "metrics": metrics or {"steps": 1}}])


class FormatTests(unittest.TestCase):
    def test_valid_payload_becomes_rows(self) -> None:
        rows = parse_payload(payload(), TODAY)
        self.assertEqual(
            rows,
            [
                Row("2026-03-09", "steps", "apple_health", 1234.0),
                Row("2026-03-09", "sleep_total_min", "apple_health", 400.0),
            ],
        )

    def test_rejects_bad_shapes(self) -> None:
        bad = [
            b"not json",
            b"[]",
            payload(schema=2),
            payload(source="Apple Health"),
            payload(source=7),
            payload(days=[]),
            payload(days="2026-03-09"),
            payload(days=[{"date": "2026-03-09", "metrics": {}}]),
            payload(days=[{"date": "2026-03-09"}]),
            payload(days=["2026-03-09"]),
        ]
        for body in bad:
            with self.subTest(body=body), self.assertRaises(PayloadError):
                parse_payload(body, TODAY)

    def test_rejects_unknown_metric(self) -> None:
        with self.assertRaisesRegex(PayloadError, "unknown metric"):
            parse_payload(day("2026-03-09", steps=10, blood_type=1), TODAY)

    def test_rejects_bad_values(self) -> None:
        # json.dumps writes NaN as a bare word, which Python's parser also reads back.
        for value in ["100", None, True, -1, 200_001, [1], float("nan"), float("inf")]:
            with self.subTest(value=value), self.assertRaises(PayloadError):
                parse_payload(day("2026-03-09", steps=value), TODAY)

    def test_rejects_duplicate_date(self) -> None:
        entry = {"date": "2026-03-09", "metrics": {"steps": 1}}
        with self.assertRaisesRegex(PayloadError, "twice"):
            parse_payload(payload(days=[entry, entry]), TODAY)

    def test_rejects_oversized_body(self) -> None:
        with self.assertRaisesRegex(PayloadError, "too large"):
            parse_payload(b" " * (1024 * 1024 + 1), TODAY)


class DateWindowTests(unittest.TestCase):
    def test_accepts_edges_of_window(self) -> None:
        for text in ["2026-03-10", "2026-03-11", "2025-02-03"]:
            with self.subTest(date=text):
                self.assertEqual(len(parse_payload(day(text), TODAY)), 1)

    def test_rejects_outside_window(self) -> None:
        for text in ["2026-03-12", "2025-02-02", "1999-01-01"]:
            with self.subTest(date=text), self.assertRaisesRegex(PayloadError, "window"):
                parse_payload(day(text), TODAY)

    def test_custom_window(self) -> None:
        with self.assertRaisesRegex(PayloadError, "window"):
            parse_payload(day("2026-03-01"), TODAY, max_age_days=7)

    def test_rejects_malformed_dates(self) -> None:
        for text in ["2026-3-9", "2026-02-30", "09.03.2026", "2026-03-09T00:00", 9, None]:
            with self.subTest(date=text), self.assertRaises(PayloadError):
                parse_payload(day(text), TODAY)


if __name__ == "__main__":
    unittest.main()


class HugeNumberTests(unittest.TestCase):
    def test_huge_integer_is_refused_not_raised(self) -> None:
        body = b'{"schema":1,"source":"apple_health","days":[{"date":"2026-03-09","metrics":{"steps":' + b"9" * 400 + b"}}]}"
        with self.assertRaises(PayloadError):
            parse_payload(body, TODAY)
