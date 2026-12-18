"""Checks an incoming payload and turns it into rows. Nothing here touches the network or disk."""

import json
import math
import re
from dataclasses import dataclass
from datetime import date, timedelta

from . import SCHEMA_VERSION

# Known metrics with the lowest and highest value the receiver accepts.
METRICS: dict[str, tuple[float, float]] = {
    "steps": (0, 200_000),
    "resting_hr_bpm": (20, 250),
    "hrv_sdnn_ms": (0, 500),
    "sleep_total_min": (0, 1440),
    "sleep_core_min": (0, 1440),
    "sleep_deep_min": (0, 1440),
    "sleep_rem_min": (0, 1440),
    "sleep_awake_min": (0, 1440),
}

MAX_BODY_BYTES = 256 * 1024
MAX_DAYS_PER_PAYLOAD = 100
DEFAULT_MAX_AGE_DAYS = 400
# A phone east of the receiver can already be on the next calendar day.
MAX_FUTURE_DAYS = 1

SOURCE_PATTERN = re.compile(r"^[a-z][a-z0-9_]{0,31}$")
DATE_PATTERN = re.compile(r"^\d{4}-\d{2}-\d{2}$")


class PayloadError(ValueError):
    """The payload is not acceptable. The message is safe to return to the client."""


@dataclass(frozen=True)
class Row:
    date: str
    metric: str
    source: str
    value: float


def parse_payload(body: bytes, today: date, max_age_days: int = DEFAULT_MAX_AGE_DAYS) -> list[Row]:
    """Return the rows of a valid payload, or raise PayloadError. All or nothing."""
    if len(body) > MAX_BODY_BYTES:
        raise PayloadError("payload too large")
    try:
        data = json.loads(body)
    except (ValueError, RecursionError) as error:
        raise PayloadError("body is not valid JSON") from error
    if not isinstance(data, dict):
        raise PayloadError("payload must be a JSON object")
    if data.get("schema") != SCHEMA_VERSION:
        raise PayloadError(f"schema must be {SCHEMA_VERSION}")

    source = data.get("source")
    if not isinstance(source, str) or not SOURCE_PATTERN.match(source):
        raise PayloadError("source must be a short lowercase name")

    days = data.get("days")
    if not isinstance(days, list) or not days:
        raise PayloadError("days must be a non-empty list")
    if len(days) > MAX_DAYS_PER_PAYLOAD:
        raise PayloadError(f"at most {MAX_DAYS_PER_PAYLOAD} days per payload")

    oldest = today - timedelta(days=max_age_days)
    newest = today + timedelta(days=MAX_FUTURE_DAYS)
    rows: list[Row] = []
    seen: set[str] = set()
    for entry in days:
        if not isinstance(entry, dict):
            raise PayloadError("each day must be an object")
        day = _parse_date(entry.get("date"))
        if not oldest <= day <= newest:
            raise PayloadError(f"date {day.isoformat()} is outside the accepted window")
        if day.isoformat() in seen:
            raise PayloadError(f"date {day.isoformat()} appears twice")
        seen.add(day.isoformat())

        metrics = entry.get("metrics")
        if not isinstance(metrics, dict) or not metrics:
            raise PayloadError("metrics must be a non-empty object")
        for name, value in metrics.items():
            rows.append(Row(day.isoformat(), name, source, _parse_value(name, value)))
    return rows


def _parse_date(text: object) -> date:
    if not isinstance(text, str) or not DATE_PATTERN.match(text):
        raise PayloadError("date must look like YYYY-MM-DD")
    try:
        return date.fromisoformat(text)
    except ValueError as error:
        raise PayloadError("date is not a real calendar day") from error


def _parse_value(name: str, value: object) -> float:
    if name not in METRICS:
        raise PayloadError(f"unknown metric: {name[:40]!r}")
    # bool is a subclass of int in Python, so it is excluded by hand.
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise PayloadError(f"{name} must be a number")
    if not math.isfinite(value):
        raise PayloadError(f"{name} must be a finite number")
    low, high = METRICS[name]
    if not low <= value <= high:
        raise PayloadError(f"{name} is outside the range {low} to {high}")
    return float(value)
