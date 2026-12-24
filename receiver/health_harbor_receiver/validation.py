"""Checks an incoming payload and turns it into rows. Nothing here touches the network or disk."""

import json
import math
import re
from dataclasses import dataclass
from datetime import date, timedelta
from pathlib import Path

from . import SCHEMA_VERSION

CATALOG_PATH = Path(__file__).with_name("metrics.json")


def load_metrics(path: Path = CATALOG_PATH) -> dict[str, tuple[float, float]]:
    """Read metric names and their accepted range from the catalog file.

    The file is a copy of the one the phone app reads, so both sides agree on names and ranges.
    """
    catalog = json.loads(path.read_text(encoding="utf-8"))
    metrics: dict[str, tuple[float, float]] = {}
    for health_type in catalog["types"]:
        for output in health_type["outputs"]:
            name, low, high = output["metric"], output["min"], output["max"]
            if not re.fullmatch(r"[a-z][a-z0-9_]{0,47}", name) or name in metrics or low > high:
                raise ValueError(f"bad catalog entry: {name!r}")
            metrics[name] = (low, high)
    return metrics


# Known metrics with the lowest and highest value the receiver accepts.
METRICS = load_metrics()

MAX_BODY_BYTES = 1024 * 1024
MAX_DAYS_PER_PAYLOAD = 100
DEFAULT_MAX_AGE_DAYS = 400
# A phone east of the receiver can already be on the next calendar day.
MAX_FUTURE_DAYS = 1

# Used with fullmatch only: match with a $ would also accept a trailing line feed.
SOURCE_PATTERN = re.compile(r"[a-z][a-z0-9_]{0,31}")
DATE_PATTERN = re.compile(r"[0-9]{4}-[0-9]{2}-[0-9]{2}")


class PayloadError(ValueError):
    """The payload is not acceptable. The message is safe to return to the client."""

    code = "invalid_payload"


class MetricNotAllowedError(PayloadError):
    """The metric is in the catalog, but this receiver is set up not to accept it."""

    code = "metric_not_allowed"


@dataclass(frozen=True)
class Row:
    date: str
    metric: str
    source: str
    value: float


def parse_payload(
    body: bytes,
    today: date,
    max_age_days: int = DEFAULT_MAX_AGE_DAYS,
    allowed_metrics: frozenset[str] | None = None,
) -> list[Row]:
    """Return the rows of a valid payload, or raise PayloadError. All or nothing.

    With allowed_metrics set, a catalog metric outside that set refuses the whole payload.
    """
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
    if not isinstance(source, str) or not SOURCE_PATTERN.fullmatch(source):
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
            number = _parse_value(name, value)
            if allowed_metrics is not None and name not in allowed_metrics:
                raise MetricNotAllowedError(f"this receiver does not accept the metric {name!r}")
            rows.append(Row(day.isoformat(), name, source, number))
    return rows


def _parse_date(text: object) -> date:
    if not isinstance(text, str) or not DATE_PATTERN.fullmatch(text):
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
    try:
        finite = math.isfinite(value)
    except OverflowError:
        finite = False
    if not finite:
        raise PayloadError(f"{name} must be a finite number")
    low, high = METRICS[name]
    if not low <= value <= high:
        raise PayloadError(f"{name} is outside the range {low} to {high}")
    return float(value)
