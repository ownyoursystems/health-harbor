"""Rate limits, the request deadline, the connection cap and the metric allowlist.

Over real sockets on 127.0.0.1 with temporary databases. Synthetic values only.
"""

import contextlib
import io
import json
import select
import socket
import tempfile
import time
import unittest
from datetime import date
from pathlib import Path

from health_harbor_receiver.__main__ import build_parser, main
from health_harbor_receiver.limits import (
    ConnectionSlots,
    Limits,
    SlidingWindowLimiter,
    client_key,
)
from health_harbor_receiver.server import MAX_ENVELOPE_BYTES
from health_harbor_receiver.validation import (
    MAX_BODY_BYTES,
    MetricNotAllowedError,
    PayloadError,
    parse_payload,
)

from .test_server import ServerCase


class FakeClock:
    def __init__(self) -> None:
        self.now = 1000.0

    def __call__(self) -> float:
        return self.now


class LimiterTests(unittest.TestCase):
    def test_limit_then_wait_then_free_again(self) -> None:
        clock = FakeClock()
        limiter = SlidingWindowLimiter(3, 60, clock=clock)
        self.assertEqual([limiter.hit("a") for _ in range(3)], [0, 0, 0])
        self.assertEqual(limiter.hit("a"), 60)
        self.assertEqual(limiter.hit("b"), 0)
        clock.now += 59.5
        self.assertEqual(limiter.hit("a"), 1)
        clock.now += 0.5
        self.assertEqual(limiter.hit("a"), 0)

    def test_a_refused_hit_is_not_counted(self) -> None:
        clock = FakeClock()
        limiter = SlidingWindowLimiter(1, 60, clock=clock)
        limiter.hit("a")
        for _ in range(50):
            clock.now += 1
            limiter.hit("a")
        clock.now += 10
        self.assertEqual(limiter.hit("a"), 0)

    def test_memory_is_bounded_and_the_oldest_address_goes_first(self) -> None:
        clock = FakeClock()
        limiter = SlidingWindowLimiter(2, 60, max_keys=3, clock=clock)
        for number in range(100):
            clock.now += 0.01
            limiter.hit(f"10.0.0.{number}")
            limiter.hit(f"10.0.0.{number}")
            self.assertLessEqual(len(limiter), 3)
        self.assertEqual(limiter.retry_after("10.0.0.99"), 60)
        self.assertEqual(limiter.retry_after("10.0.0.0"), 0)

    def test_expired_addresses_are_dropped(self) -> None:
        clock = FakeClock()
        limiter = SlidingWindowLimiter(2, 60, clock=clock)
        for number in range(50):
            limiter.hit(f"10.0.0.{number}")
        clock.now += 61
        limiter.hit("10.0.1.1")
        self.assertEqual(len(limiter), 1)

    def test_zero_switches_the_limit_off(self) -> None:
        limiter = SlidingWindowLimiter(0, 60)
        limiter.record("a")
        self.assertEqual((limiter.hit("a"), limiter.retry_after("a"), len(limiter)), (0, 0, 0))

    def test_addresses_are_counted_per_host_or_ipv6_network(self) -> None:
        self.assertEqual(client_key(" 192.0.2.7 "), "192.0.2.7")
        self.assertEqual(client_key("::ffff:192.0.2.7"), "192.0.2.7")
        self.assertEqual(client_key("2001:db8:1:2:3:4:5:6"), client_key("2001:db8:1:2::9"))
        self.assertNotEqual(client_key("2001:db8:1:2::9"), client_key("2001:db8:1:3::9"))
        self.assertEqual(client_key("fe80::1%en0"), "fe80::/64")
        for text in ["", "unknown", "192.0.2.7:1234", "a" * 500]:
            self.assertIsNone(client_key(text))

    def test_connection_slots(self) -> None:
        slots = ConnectionSlots(total=3, per_key=2)
        self.assertEqual([slots.acquire("a") for _ in range(3)], [True, True, False])
        self.assertTrue(slots.acquire("b"))
        self.assertFalse(slots.acquire("c"))
        slots.release("a")
        self.assertTrue(slots.acquire("c"))
        for key in "abc":
            slots.release(key)
        self.assertEqual(slots.open, 0)


class RawClientCase(ServerCase):
    """Adds clients that speak to the socket directly, so they can misbehave."""

    def connect(self) -> socket.socket:
        client = socket.create_connection(self.server.server_address, timeout=10)
        self.addCleanup(client.close)
        return client

    def read_reply(self, client: socket.socket) -> tuple[int, dict[str, str], dict]:
        """Read until the server closes. Returns status, headers and the JSON body."""
        data = b""
        while chunk := client.recv(65536):
            data += chunk
        head, _, body = data.partition(b"\r\n\r\n")
        lines = head.decode().split("\r\n")
        headers = dict(line.split(": ", 1) for line in lines[1:])
        return int(lines[0].split()[1]), headers, json.loads(body)

    def request_bytes(self, method: str, path: str, body: bytes, headers: dict[str, str]) -> bytes:
        lines = [f"{method} {path} HTTP/1.1", "Host: receiver", f"Content-Length: {len(body)}"]
        lines += [f"{name}: {value}" for name, value in headers.items()]
        return "\r\n".join(lines).encode() + b"\r\n\r\n" + body

    def signed(self, path: str, body: object = None, **headers: str) -> bytes:
        """A whole POST with a sealed and signed body."""
        return self.request_bytes("POST", path, self.envelope(path, body), headers)

    def exchange(self, request: bytes) -> tuple[int, dict[str, str], dict]:
        client = self.connect()
        client.sendall(request)
        return self.read_reply(client)

    def wait_until_no_connection_is_open(self) -> None:
        deadline = time.monotonic() + 5
        while self.server.slots.open and time.monotonic() < deadline:
            time.sleep(0.01)
        self.assertEqual(self.server.slots.open, 0)


class RateLimitTests(RawClientCase):
    limits = Limits(rate_limit=5, failure_limit=3)

    def test_burst_over_the_limit_gets_429_with_retry_after(self) -> None:
        clock = FakeClock()
        self.server.requests.clock = clock
        replies = [self.exchange(self.signed("/v2/status")) for _ in range(8)]
        self.assertEqual([status for status, _, _ in replies], [200] * 5 + [429] * 3)
        _, headers, body = replies[-1]
        self.assertEqual((headers["Retry-After"], body["code"]), ("60", "rate_limited"))
        self.assertEqual(headers["Connection"], "close")
        clock.now += 60
        self.assertEqual(self.exchange(self.signed("/v2/status"))[0], 200)

    def test_upload_over_the_limit_stores_nothing(self) -> None:
        for _ in range(5):
            self.exchange(self.signed("/v2/status"))
        upload = self.signed("/v2/days", self.days(self.yesterday, steps=5000))
        self.assertEqual(self.exchange(upload)[0], 429)
        self.assertEqual(self.rows(), [])

    def test_refused_signatures_block_the_address_sooner(self) -> None:
        clock = FakeClock()
        self.server.failures.clock = clock
        stranger = self.stranger()
        body = self.days(self.yesterday, steps=5000)
        for _ in range(3):
            sent = self.envelope("/v2/days", body, stranger)
            self.assertEqual(self.send("POST", "/v2/days", sent, {})[0], 401)
        # Blocked now, also with a valid signature, and before the limit of 5 requests.
        status, headers, reply = self.exchange(
            self.signed("/v2/days", self.days(self.yesterday, steps=5000))
        )
        self.assertEqual(
            (status, reply["code"], headers["Retry-After"]), (429, "rate_limited", "300")
        )
        self.assertEqual(self.rows(), [])
        clock.now += 300
        self.assertEqual(
            self.call("POST", "/v2/days", self.days(self.yesterday, steps=5000))[0], 200
        )

    def test_forwarded_header_is_ignored_by_default(self) -> None:
        statuses = [
            self.exchange(self.signed("/v2/status", **{"X-Forwarded-For": f"10.0.0.{n}"}))[0]
            for n in range(7)
        ]
        self.assertEqual(statuses, [200] * 5 + [429] * 2)


class TrustedProxyHeaderTests(RawClientCase):
    limits = Limits(rate_limit=2)
    trusted_proxy_header = "X-Forwarded-For"

    def status_from(self, forwarded: str) -> int:
        return self.exchange(self.signed("/v2/status", **{"X-Forwarded-For": forwarded}))[0]

    def test_each_forwarded_address_has_its_own_count(self) -> None:
        self.assertEqual([self.status_from("10.0.0.1") for _ in range(3)], [200, 200, 429])
        self.assertEqual(self.status_from("10.0.0.2"), 200)
        # Only the last address counts: the one the nearest proxy added.
        self.assertEqual(self.status_from("10.0.0.9, 10.0.0.1"), 429)
        self.assertEqual(self.status_from("10.0.0.1, 10.0.0.2"), 200)
        self.assertEqual(self.status_from("10.0.0.1, 10.0.0.2"), 429)

    def test_missing_or_unreadable_header_counts_as_the_peer(self) -> None:
        statuses = [self.exchange(self.signed("/v2/status"))[0] for _ in range(2)]
        statuses.append(self.status_from("not an address"))
        self.assertEqual(statuses, [200, 200, 429])


class PairingFailureLimitTests(RawClientCase):
    paired = False

    def pair(self, code: str) -> tuple[int, dict]:
        request = self.phone.pair_request(code)
        return self.send("POST", "/v2/pair", json.dumps(request).encode(), {})

    def test_one_address_cannot_use_up_the_pairing_attempts(self) -> None:
        clock = FakeClock()
        self.server.failures.clock = clock
        code = self.auth.start_pairing(self.now)
        statuses = [self.pair("0" * 20)[0] for _ in range(8)]
        self.assertEqual(statuses, [403] * 4 + [429] * 4)
        clock.now += 300
        # The code survived: the default limit of 4 is below the 5 attempts a code allows.
        self.assertEqual(self.pair(code)[0], 200)


class DeadlineTests(RawClientCase):
    limits = Limits(request_timeout=1.0, socket_timeout=0.5)

    def test_slow_client_sending_headers_byte_by_byte_is_cut_off(self) -> None:
        client = self.connect()
        request = self.signed("/v2/status")
        started = time.monotonic()
        sent = 0
        try:
            for byte in request[:-1]:
                client.sendall(bytes([byte]))
                sent += 1
                time.sleep(0.05)
        except OSError:
            pass
        elapsed = time.monotonic() - started
        # Every pause was far below the socket timeout, so only the deadline can have ended it.
        self.assertLess(sent, len(request) - 1)
        self.assertLess(elapsed, 3)
        self.wait_until_no_connection_is_open()

    def test_slow_headers_get_a_408_at_the_deadline(self) -> None:
        client = self.connect()
        started = time.monotonic()
        for chunk in [b"GET /v2/st", b"atus HTTP/1.1\r\n", b"Host: rec"]:
            client.sendall(chunk)
            time.sleep(0.4)
        status, headers, reply = self.read_reply(client)
        self.assertEqual((status, reply["code"], headers["Connection"]), (408, "timeout", "close"))
        self.assertLess(time.monotonic() - started, 3)

    def test_silent_client_is_cut_off_by_the_socket_timeout(self) -> None:
        client = self.connect()
        started = time.monotonic()
        status, _, reply = self.read_reply(client)
        elapsed = time.monotonic() - started
        self.assertEqual((status, reply["code"]), (408, "timeout"))
        self.assertTrue(0.4 < elapsed < 0.95, elapsed)

    def test_slow_body_is_cut_off_and_nothing_is_stored(self) -> None:
        client = self.connect()
        request = self.signed("/v2/days", self.days(self.yesterday, steps=5000))
        head, _, body = request.partition(b"\r\n\r\n")
        client.sendall(head + b"\r\n\r\n")
        started = time.monotonic()
        sent = 0
        try:
            for byte in body[:-1]:
                if select.select([client], [], [], 0.1)[0]:
                    break
                client.sendall(bytes([byte]))
                sent += 1
            # A byte that crosses the answer on the wire turns the close into a reset.
            status, _, reply = self.read_reply(client)
            self.assertEqual((status, reply["code"]), (408, "timeout"))
        except ConnectionError:
            pass
        self.assertLess(sent, len(body) - 1)
        self.assertLess(time.monotonic() - started, 3)
        self.wait_until_no_connection_is_open()
        self.assertEqual(self.rows(), [])

    def test_request_in_time_still_works(self) -> None:
        upload = self.signed("/v2/days", self.days(self.yesterday, steps=5000))
        self.assertEqual(self.exchange(upload)[0], 200)
        self.assertEqual(len(self.rows()), 1)


class BodyLimitTests(RawClientCase):
    limits = Limits(request_timeout=2.0, socket_timeout=2.0)

    def test_too_large_body_is_refused_before_it_is_read(self) -> None:
        client = self.connect()
        head = f"POST /v2/days HTTP/1.1\r\nContent-Length: {MAX_ENVELOPE_BYTES + 1}\r\n\r\n"
        started = time.monotonic()
        # Not one body byte is sent: a receiver that read first would wait for the timeout.
        client.sendall(head.encode())
        status, _, reply = self.read_reply(client)
        self.assertEqual((status, reply["error"]), (413, "payload too large"))
        self.assertLess(time.monotonic() - started, 1)

    def test_missing_or_negative_length_is_refused(self) -> None:
        for head, expected in [("", 411), ("Content-Length: -1\r\n", 400)]:
            with self.subTest(head=head):
                request = f"POST /v2/days HTTP/1.1\r\n{head}\r\n".encode()
                self.assertEqual(self.exchange(request)[0], expected)

    def test_endless_headers_are_cut_off(self) -> None:
        client = self.connect()
        line = b"X-Filler: " + b"a" * 1000 + b"\r\n"
        sent = 0
        with contextlib.suppress(OSError):
            client.sendall(b"GET /v2/status HTTP/1.1\r\n")
            while sent < 4 * MAX_BODY_BYTES:
                client.sendall(line)
                sent += len(line)
        self.assertLess(sent, 4 * MAX_BODY_BYTES)
        self.wait_until_no_connection_is_open()


class ConnectionCapTests(RawClientCase):
    limits = Limits(max_connections=3, max_connections_per_address=3, request_timeout=20)

    def test_connections_over_the_cap_are_refused_with_503(self) -> None:
        held = [self.connect() for _ in range(3)]
        held[0].sendall(b"GET /v2/status HTTP/1.1\r\n")
        deadline = time.monotonic() + 5
        while self.server.slots.open < 3 and time.monotonic() < deadline:
            time.sleep(0.01)

        for _ in range(4):
            status, headers, reply = self.read_reply(self.connect())
            self.assertEqual((status, reply["code"], headers["Retry-After"]), (503, "busy", "1"))
        # The server counts a refusal after it has sent the reply.
        deadline = time.monotonic() + 5
        while self.server.refused_connections < 4 and time.monotonic() < deadline:
            time.sleep(0.01)
        self.assertEqual(self.server.refused_connections, 4)
        self.assertEqual(self.server.slots.open, 3)

        # A free slot is usable again at once.
        held.pop().close()
        deadline = time.monotonic() + 5
        while self.server.slots.open > 2 and time.monotonic() < deadline:
            time.sleep(0.01)
        self.assertEqual(self.exchange(self.signed("/v2/status"))[0], 200)
        for client in held:
            client.close()
        self.wait_until_no_connection_is_open()


class ConnectionCapPerAddressTests(RawClientCase):
    limits = Limits(max_connections=10, max_connections_per_address=2, request_timeout=20)

    def test_one_address_cannot_take_every_slot(self) -> None:
        held = [self.connect() for _ in range(2)]
        deadline = time.monotonic() + 5
        while self.server.slots.open < 2 and time.monotonic() < deadline:
            time.sleep(0.01)
        status, _, reply = self.read_reply(self.connect())
        self.assertEqual((status, reply["code"]), (503, "busy"))
        for client in held:
            client.close()


class AllowlistTests(RawClientCase):
    allowed_metrics = ("steps", "sleep_total_min")

    def test_allowed_metrics_are_stored(self) -> None:
        body = self.days(self.yesterday, steps=5000, sleep_total_min=420)
        self.assertEqual(self.call("POST", "/v2/days", body)[0], 200)
        self.assertEqual(len(self.rows()), 2)

    def test_metric_outside_the_list_refuses_the_request_and_stores_nothing(self) -> None:
        body = self.days(self.yesterday, steps=5000, resting_hr_bpm=58)
        status, reply = self.call("POST", "/v2/days", body)
        self.assertEqual((status, reply["code"]), (400, "metric_not_allowed"))
        self.assertIn("resting_hr_bpm", reply["error"])
        self.assertEqual(self.rows(), [])
        _, status_reply = self.call("POST", "/v2/status")
        self.assertEqual((status_reply["rows"], status_reply["last_received_at"]), (0, None))

    def test_refused_metric_on_a_later_day_stores_no_earlier_day(self) -> None:
        body = self.days(self.yesterday, steps=5000)
        today = date.today().isoformat()
        body["days"].append({"date": today, "metrics": {"hrv_sdnn_ms": 40}})
        self.assertEqual(self.call("POST", "/v2/days", body)[0], 400)
        self.assertEqual(self.rows(), [])

    def test_unknown_metric_is_still_reported_as_unknown(self) -> None:
        status, reply = self.call("POST", "/v2/days", self.days(self.yesterday, mood=3))
        self.assertEqual(status, 400)
        self.assertIn("unknown metric", reply["error"])
        self.assertEqual(reply["code"], "invalid_payload")

    def test_without_a_list_every_catalog_metric_passes(self) -> None:
        body = json.dumps(self.days("2026-03-09", steps=1, resting_hr_bpm=58)).encode()
        today = date(2026, 3, 10)
        self.assertEqual(len(parse_payload(body, today)), 2)
        with self.assertRaises(MetricNotAllowedError):
            parse_payload(body, today, allowed_metrics=frozenset({"steps"}))
        with self.assertRaises(PayloadError):
            parse_payload(body, today, allowed_metrics=frozenset())


class OptionTests(unittest.TestCase):
    def setUp(self) -> None:
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.folder = Path(folder.name)
        self.db = self.folder / "health.db"

    def run_serve(self, *argv: str) -> tuple[int, str]:
        out = io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(out):
            try:
                code = main(["serve", "--db", str(self.db), *argv])
            except SystemExit as error:
                code = int(error.code or 0)
        return code, out.getvalue()

    def test_defaults(self) -> None:
        args = build_parser().parse_args(["serve", "--db", str(self.db)])
        self.assertEqual(
            (args.rate_limit, args.failure_limit, args.request_timeout, args.socket_timeout),
            (60, 4, 30, 10),
        )
        self.assertEqual((args.max_connections, args.max_connections_per_address), (32, 8))
        self.assertEqual(
            (args.allow_metrics, args.allow_metrics_file, args.trusted_proxy_header), ([], None, "")
        )

    def test_bad_values_are_refused_at_start(self) -> None:
        for argv in [
            ("--rate-limit", "-1"),
            ("--max-connections", "0"),
            ("--request-timeout", "0"),
            ("--socket-timeout", "20", "--request-timeout", "5"),
            ("--allow-metrics", "steps,mood"),
            ("--allow-metrics", ","),
            ("--allow-metrics-file", str(self.folder / "missing.txt")),
            ("--host", "192.0.2.1", "--trusted-proxy-header", "X-Forwarded-For"),
        ]:
            with self.subTest(argv=argv):
                self.assertEqual(self.run_serve(*argv)[0], 2)
        self.assertIn("mood", self.run_serve("--allow-metrics", "steps,mood")[1])

    def test_plain_http_for_a_proxy_is_refused_on_another_interface(self) -> None:
        code, output = self.run_serve("--behind-proxy", "--host", "192.0.2.1")
        self.assertEqual(code, 2)
        self.assertIn("--behind-proxy", output)

    def test_allowlist_from_options_and_file(self) -> None:
        from health_harbor_receiver.__main__ import allowed_metrics

        path = self.folder / "metrics.txt"
        path.write_text("# heart\nresting_hr_bpm\n\n  hrv_sdnn_ms  \n", encoding="utf-8")
        parse = build_parser().parse_args
        base = ["serve", "--db", str(self.db)]
        self.assertIsNone(allowed_metrics(parse(base)))
        args = parse(
            [*base, "--allow-metrics", "steps, sleep_total_min", "--allow-metrics", "steps"]
        )
        self.assertEqual(allowed_metrics(args), {"steps", "sleep_total_min"})
        args = parse([*base, "--allow-metrics", "steps", "--allow-metrics-file", str(path)])
        self.assertEqual(allowed_metrics(args), {"steps", "resting_hr_bpm", "hrv_sdnn_ms"})


if __name__ == "__main__":
    unittest.main()
