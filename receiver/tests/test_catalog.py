"""The metric catalog the receiver validates against. All values are synthetic."""

import json
import tempfile
import unittest
from datetime import date
from pathlib import Path

from health_harbor_receiver.validation import (
    CATALOG_PATH,
    METRICS,
    PayloadError,
    load_metrics,
    parse_payload,
)

TODAY = date(2026, 3, 10)
APP_COPY = (
    Path(__file__).resolve().parents[2] / "ios/HarborCore/Sources/HarborCore/Resources/metrics.json"
)

# Names and ranges of the first version. Rows stored with them must stay valid.
ORIGINAL = {
    "steps": (0, 200_000),
    "resting_hr_bpm": (20, 250),
    "hrv_sdnn_ms": (0, 500),
    "sleep_total_min": (0, 1440),
    "sleep_core_min": (0, 1440),
    "sleep_deep_min": (0, 1440),
    "sleep_rem_min": (0, 1440),
    "sleep_awake_min": (0, 1440),
}


def one_day(**metrics: object) -> bytes:
    day = {"date": "2026-03-09", "metrics": metrics}
    return json.dumps({"schema": 1, "source": "apple_health", "days": [day]}).encode()


class CatalogTests(unittest.TestCase):
    def test_original_metrics_keep_name_and_range(self) -> None:
        for name, limits in ORIGINAL.items():
            with self.subTest(metric=name):
                self.assertEqual(METRICS[name], limits)

    def test_catalog_is_much_larger_than_the_original(self) -> None:
        self.assertGreaterEqual(len(METRICS), 80)

    def test_same_file_as_the_app(self) -> None:
        if not APP_COPY.exists():
            self.skipTest("receiver is installed without the app sources")
        self.assertEqual(
            CATALOG_PATH.read_bytes(),
            APP_COPY.read_bytes(),
            "copy the app's metrics.json to receiver/health_harbor_receiver/",
        )

    def test_every_metric_is_accepted_at_both_ends_of_its_range(self) -> None:
        for name, (low, high) in METRICS.items():
            with self.subTest(metric=name):
                rows = parse_payload(one_day(**{name: low}), TODAY)
                self.assertEqual((rows[0].metric, rows[0].value), (name, float(low)))
                self.assertEqual(parse_payload(one_day(**{name: high}), TODAY)[0].value, high)

    def test_every_metric_is_rejected_outside_its_range(self) -> None:
        for name, (low, high) in METRICS.items():
            for value in (low - 1, high + 1):
                with self.subTest(metric=name, value=value), self.assertRaises(PayloadError):
                    parse_payload(one_day(**{name: value}), TODAY)

    def test_unknown_names_are_still_rejected(self) -> None:
        for name in ["mood", "Steps", "steps ", "heart_rate", "sleep", "blood_type"]:
            with self.subTest(metric=name), self.assertRaisesRegex(PayloadError, "unknown metric"):
                parse_payload(one_day(**{name: 1}), TODAY)

    def test_new_and_original_metrics_in_one_day(self) -> None:
        body = one_day(steps=5000, heart_rate_avg_bpm=64.5, mindful_min=10, water_ml=1500)
        self.assertEqual(len(parse_payload(body, TODAY)), 4)

    def test_broken_catalog_file_is_refused(self) -> None:
        def catalog(outputs: list[dict]) -> Path:
            folder = tempfile.TemporaryDirectory()
            self.addCleanup(folder.cleanup)
            path = Path(folder.name) / "metrics.json"
            path.write_text(json.dumps({"schema": 1, "types": [{"outputs": outputs}]}))
            return path

        good = {"metric": "steps", "min": 0, "max": 10}
        self.assertEqual(load_metrics(catalog([good])), {"steps": (0, 10)})
        for bad in ([good, good], [good | {"metric": "Bad Name"}], [good | {"min": 11}]):
            with self.subTest(outputs=bad), self.assertRaises(ValueError):
                load_metrics(catalog(bad))


if __name__ == "__main__":
    unittest.main()
