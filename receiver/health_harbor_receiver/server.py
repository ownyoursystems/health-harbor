"""HTTP layer on the standard library.

POST /v2/pair and /v2/pair/finish pair a phone. POST /v2/days and /v2/status carry a sealed,
signed request and get a signed answer. Everything under /v1/ is answered with "update the app".
"""

import io
import json
import re
import socket
import sqlite3
import sys
import time
import weakref
from collections.abc import Callable, Iterable
from datetime import date
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

from . import SCHEMA_VERSION
from .auth import (
    AEAD_TAG_BYTES,
    ANSWER_VERSION,
    FINISH_PATH,
    PAIRING_SCHEMA,
    AuthError,
    AuthStore,
    Opened,
    answer_string,
    b64url_encode,
    b64url_length,
)
from .identity import Identity
from .limits import (
    FAILURE_WINDOW,
    MAX_HEADER_BYTES,
    RATE_WINDOW,
    ConnectionSlots,
    DeadlineReader,
    Limits,
    RequestTooLargeError,
    SlidingWindowLimiter,
    client_key,
)
from .storage import RecordError, Storage
from .validation import DEFAULT_MAX_AGE_DAYS, MAX_BODY_BYTES, PayloadError, parse_payload

MAX_PAIR_BODY_BYTES = 8192
# The sealed content in base64url, plus the keys, signatures and names around it.
MAX_ENVELOPE_BYTES = b64url_length(MAX_BODY_BYTES + AEAD_TAG_BYTES) + 16384
DAYS_PATH = "/v2/days"
STATUS_PATH = "/v2/status"
PAIR_PATH = "/v2/pair"
OLD_PREFIX = "/v1/"
TAILSCALE_LOGIN_HEADER = "Tailscale-User-Login"
BUSY_RETRY_SECONDS = 1
CONTENT_LENGTH_PATTERN = re.compile(r"[0-9]{1,10}")
REFUSAL_LOG_INTERVAL = 10
# First byte of every TLS connection: a handshake record.
TLS_HANDSHAKE = b"\x16"
UPGRADE_REQUIRED = {
    "error": "This receiver needs Health Harbor 2.0 or newer. Update the app and pair again.",
    "code": "upgrade_required",
}
# How long the receiver keeps reading from a client it has already refused, so the refusal
# is not lost to a connection reset.
DRAIN_SECONDS = 1.0


class Handler(BaseHTTPRequestHandler):
    server: "ReceiverServer"
    server_version = "health-harbor"
    sys_version = ""

    def setup(self) -> None:
        limits = self.server.limits
        self.timeout = limits.socket_timeout
        super().setup()
        self.replied = False
        # The deadline starts when the connection is accepted and covers the TLS handshake,
        # headers and body.
        self.reader = DeadlineReader(
            self.connection,
            self.server.deadlines.pop(self.connection, time.monotonic() + limits.request_timeout),
            limits.socket_timeout,
            MAX_HEADER_BYTES + MAX_ENVELOPE_BYTES,
        )
        self.rfile.close()
        self.rfile = io.BufferedReader(self.reader)

    def handle(self) -> None:
        try:
            super().handle()
        except RequestTooLargeError:
            return self._reply_unparsed(
                HTTPStatus.REQUEST_HEADER_FIELDS_TOO_LARGE, "request too large", "too_large"
            )
        if self.reader.expired and not self.replied:
            self._reply_unparsed(
                HTTPStatus.REQUEST_TIMEOUT, "The request took too long to arrive.", "timeout"
            )
        return None

    def send_error(self, code: int, message: str | None = None, explain: str | None = None) -> None:
        """Refusals that http.server makes itself (bad request line, unknown method) as JSON."""
        status = HTTPStatus(code)
        if getattr(self, "request_version", "") == "HTTP/0.9":
            # http.server sends no status line to a request line it could not read.
            self.request_version = "HTTP/1.0"
        self._reply_unparsed(status, status.phrase, "bad_request")

    def do_GET(self) -> None:  # noqa: N802 (name required by http.server)
        self._guarded(self._get)

    def do_POST(self) -> None:  # noqa: N802
        self._guarded(self._post)

    def _guarded(self, respond: Callable[[], None]) -> None:
        try:
            respond()
        except sqlite3.OperationalError:
            # Another process held a database locked for longer than the wait.
            self.log_error("database busy or unavailable")
            self._reply(
                HTTPStatus.SERVICE_UNAVAILABLE,
                {"error": "The receiver database is busy. Try again shortly.", "code": "busy"},
                {"Retry-After": str(BUSY_RETRY_SECONDS)},
            )
        except RecordError:
            # Which record failed is for the owner, not for the caller.
            self.log_error("a stored record failed its integrity check")
            self._reply(
                HTTPStatus.INTERNAL_SERVER_ERROR,
                {"error": "The receiver could not read its stored data.", "code": "storage_error"},
            )

    def _get(self) -> None:
        if not self._within_rate_limit():
            return None
        return self._upgrade_required() if self.path.startswith(OLD_PREFIX) else self._not_found()

    def _not_found(self) -> None:
        self._reply(HTTPStatus.NOT_FOUND, {"error": "not found", "code": "not_found"})

    def _upgrade_required(self) -> None:
        """What an app from before version 2 gets. It shows the text as it is."""
        self._reply(HTTPStatus.UPGRADE_REQUIRED, UPGRADE_REQUIRED)

    def _post(self) -> None:
        if not self._within_rate_limit():
            return None
        if self.path.startswith(OLD_PREFIX):
            return self._upgrade_required()
        if self.path == PAIR_PATH:
            return self._pair()
        if self.path not in (DAYS_PATH, STATUS_PATH, FINISH_PATH):
            return self._not_found()

        body = self._read_body(MAX_ENVELOPE_BYTES)
        opened = None if body is None else self._opened(body)
        if opened is None:
            return None
        if self.path == FINISH_PATH:
            return self._reply_signed(HTTPStatus.OK, {"ok": True, "paired": True}, opened)
        if self.path == STATUS_PATH:
            status = {"ok": True, "schema": SCHEMA_VERSION, **self.server.storage.status()}
            return self._reply_signed(HTTPStatus.OK, status, opened)
        try:
            rows = parse_payload(
                opened.content, date.today(), self.server.max_age_days, self.server.allowed_metrics
            )
        except PayloadError as error:
            # Signed, so the phone can tell a real refusal of these days from a forged one.
            return self._reply_signed(
                HTTPStatus.BAD_REQUEST, {"error": str(error), "code": error.code}, opened
            )

        stored = self.server.storage.upsert(rows)
        days = sorted({row.date for row in rows})
        return self._reply_signed(
            HTTPStatus.OK, {"ok": True, "stored": stored, "days": days}, opened
        )

    def _pair(self) -> None:
        """First step of pairing. Not signed: the phone proves it knows the code shown here."""
        body = self._read_body(MAX_PAIR_BODY_BYTES)
        if body is None or not self._tailscale_identity_ok():
            return None
        try:
            data = json.loads(body)
        except (ValueError, RecursionError):
            data = None
        if not isinstance(data, dict) or data.get("schema") != PAIRING_SCHEMA:
            return self._reply(
                HTTPStatus.BAD_REQUEST,
                {"error": "invalid pairing request", "code": "invalid_request"},
            )
        try:
            result = self.server.auth.complete_pairing(
                data, self.server.identity, self.server.clock()
            )
        except AuthError as error:
            return self._refuse(error)
        return self._reply(HTTPStatus.OK, {"ok": True, **result})

    def _read_body(self, limit: int) -> bytes | None:
        lengths = self.headers.get_all("Content-Length") or []
        if not lengths:
            self._reply(
                HTTPStatus.LENGTH_REQUIRED,
                {"error": "Content-Length required", "code": "length_required"},
            )
            return None
        # Plain digits, once. int() alone would also take "+7", "1_0" and other digit scripts.
        if len(lengths) != 1 or not CONTENT_LENGTH_PATTERN.fullmatch(lengths[0].strip(" \t")):
            self._reply(
                HTTPStatus.BAD_REQUEST,
                {"error": "Content-Length must be one plain number", "code": "invalid_request"},
            )
            return None
        length = int(lengths[0])
        # Checked before a single body byte is read.
        if length > limit:
            # The name that also exists before Python 3.13.
            self._reply(
                HTTPStatus.REQUEST_ENTITY_TOO_LARGE,
                {"error": "payload too large", "code": "too_large"},
            )
            return None
        return self.rfile.read(length)

    def _client_key(self) -> str:
        """The address this request is counted under for the rate limits.

        By default this is the address of the TCP peer. Behind a reverse proxy that is the
        proxy, so all clients share one count and one misbehaving client can get the others
        refused. Forwarded headers are not trusted unless trusted_proxy_header is set, because
        without a proxy any client can write them. With it set, the last address in that header
        is used: the one the nearest proxy added.
        """
        header = self.server.trusted_proxy_header
        values = self.headers.get_all(header) if header else None
        forwarded = client_key(values[-1].rsplit(",", 1)[-1]) if values else None
        return forwarded or client_key(self.client_address[0]) or str(self.client_address[0])

    def _within_rate_limit(self) -> bool:
        key = self._client_key()
        wait = self.server.failures.retry_after(key) or self.server.requests.hit(key)
        if not wait:
            return True
        self._reply(
            HTTPStatus.TOO_MANY_REQUESTS,
            {"error": f"Too many requests. Try again in {wait} seconds.", "code": "rate_limited"},
            {"Retry-After": str(wait)},
        )
        return False

    def _opened(self, body: bytes) -> Opened | None:
        if not self._tailscale_identity_ok():
            return None
        try:
            return self.server.auth.open_request(
                self.command, self.path, body, self.server.identity, self.server.clock()
            )
        except AuthError as error:
            self._refuse(error)
            return None

    def _reply_signed(self, status: HTTPStatus, payload: dict[str, object], opened: Opened) -> None:
        """An answer the phone can check: signed, and tied to the request it answers."""
        answer = json.dumps(payload)
        text = answer_string(
            status,
            opened.receiver_id,
            opened.key_id,
            opened.nonce,
            opened.request_hash,
            answer.encode(),
        )
        classic, post_quantum = self.server.identity.sign(text.encode(), ANSWER_VERSION.encode())
        self._reply(
            status,
            {
                "answer": answer,
                "sig_p256": b64url_encode(classic),
                "sig_mldsa": b64url_encode(post_quantum),
            },
        )

    def _tailscale_identity_ok(self) -> bool:
        """Optional second layer: the request must carry an allowed login from Tailscale Serve."""
        allowed = self.server.tailscale_logins
        if not allowed or self.headers.get(TAILSCALE_LOGIN_HEADER, "") in allowed:
            return True
        self.server.failures.record(self._client_key())
        self._reply(
            HTTPStatus.FORBIDDEN,
            {
                "error": "The request did not arrive as an allowed Tailscale user.",
                "code": "identity",
            },
        )
        return False

    def _refuse(self, error: AuthError) -> None:
        self.server.failures.record(self._client_key())
        status, code, message = error.public
        if code != error.code:
            # The caller gets the general answer; the reason stays here.
            self.log_message("refused: %s", error.code)
        self._reply(HTTPStatus(status), {"error": message, "code": code})

    def _reply_unparsed(self, status: HTTPStatus, message: str, code: str) -> None:
        """Answer a request that never arrived in full. The client may be gone already."""
        if not hasattr(self, "request_version"):
            self.requestline, self.request_version, self.command = "", "", ""
        try:
            self._reply(status, {"error": message, "code": code})
        except OSError:
            pass

    def _reply(
        self, status: HTTPStatus, payload: dict[str, object], headers: dict[str, str] | None = None
    ) -> None:
        body = json.dumps(payload).encode()
        self.replied = True
        # The reader may have left a shorter timeout on the socket.
        self.connection.settimeout(self.server.limits.socket_timeout)
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        for name, value in (headers or {}).items():
            self.send_header(name, value)
        if status is not HTTPStatus.OK:
            # The request body may be unread, so the connection cannot be reused.
            self.send_header("Connection", "close")
            self.close_connection = True
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, format: str, *args: object) -> None:  # noqa: A002
        # Method, path and status only. Bodies, signatures and codes are never logged.
        if not self.server.quiet:
            super().log_message(format, *args)


class ReceiverServer(ThreadingHTTPServer):
    daemon_threads = True

    def __init__(
        self,
        address: tuple[str, int],
        storage: Storage,
        auth: AuthStore,
        identity: Identity,
        max_age_days: int = DEFAULT_MAX_AGE_DAYS,
        quiet: bool = False,
        clock: Callable[[], float] = time.time,
        tailscale_logins: Iterable[str] = (),
        limits: Limits | None = None,
        allowed_metrics: Iterable[str] | None = None,
        trusted_proxy_header: str = "",
        tls: bool = True,
    ) -> None:
        self.storage = storage
        self.auth = auth
        self.max_age_days = max_age_days
        self.quiet = quiet
        self.clock = clock
        self.tailscale_logins = frozenset(tailscale_logins)
        self.limits = limits or Limits()
        self.allowed_metrics = None if allowed_metrics is None else frozenset(allowed_metrics)
        self.trusted_proxy_header = trusted_proxy_header
        self.requests = SlidingWindowLimiter(self.limits.rate_limit, RATE_WINDOW)
        self.failures = SlidingWindowLimiter(self.limits.failure_limit, FAILURE_WINDOW)
        self.slots = ConnectionSlots(
            self.limits.max_connections, self.limits.max_connections_per_address
        )
        self.identity = identity
        # None: plain HTTP, for a reverse proxy on this machine that terminates TLS itself.
        self.tls_context = identity.tls_context() if tls else None
        self.refused_connections = 0
        self._refusals_logged_at = 0.0
        # When each connection that finished its TLS handshake must have sent its request.
        self.deadlines: weakref.WeakKeyDictionary[socket.socket, float] = (
            weakref.WeakKeyDictionary()
        )
        super().__init__(address, Handler)

    def process_request(self, request: socket.socket, client_address: tuple) -> None:
        """Runs in the accept loop: take a slot or refuse, before any thread is started."""
        key = client_key(client_address[0]) or str(client_address[0])
        if not self.slots.acquire(key):
            return self._refuse_connection(request)
        try:
            super().process_request(request, client_address)
        except BaseException:
            self.slots.release(key)
            raise
        return None

    def process_request_thread(self, request: socket.socket, client_address: tuple) -> None:
        try:
            secured = self._secure(request) if self.tls_context is not None else request
            if secured is not None:
                super().process_request_thread(secured, client_address)
        finally:
            self.slots.release(client_key(client_address[0]) or str(client_address[0]))

    def _secure(self, request: socket.socket) -> socket.socket | None:
        """The TLS handshake, in the thread of this connection so the accept loop stays free.

        A client that starts with anything but a TLS handshake is an app version that still
        speaks plain HTTP. It gets one plain answer that says what to do.
        """
        deadline = time.monotonic() + self.limits.request_timeout
        secured = None
        try:
            request.settimeout(min(self.limits.socket_timeout, self.limits.request_timeout))
            first = request.recv(1, socket.MSG_PEEK)
            if first == TLS_HANDSHAKE:
                secured = self.tls_context.wrap_socket(
                    request, server_side=True, do_handshake_on_connect=False
                )
                # One call, one timeout: a client that sends its hello a byte at a time gets
                # what is left of the time for the whole request, not a fresh wait per byte.
                secured.settimeout(max(deadline - time.monotonic(), 0.001))
                secured.do_handshake()
                self.deadlines[secured] = deadline
                return secured
            if first:
                self._refuse_plain_http(request)
        except OSError:
            # Includes a failed handshake and a client that sent nothing in time.
            pass
        self.shutdown_request(secured or request)
        return None

    def _refuse_plain_http(self, request: socket.socket) -> None:
        body = json.dumps(UPGRADE_REQUIRED).encode()
        head = (
            "HTTP/1.0 426 Upgrade Required\r\n"
            "Content-Type: application/json\r\n"
            f"Content-Length: {len(body)}\r\n"
            "Cache-Control: no-store\r\n"
            "Connection: close\r\n\r\n"
        ).encode()
        request.sendall(head + body)
        request.shutdown(socket.SHUT_WR)
        # Closing with unread bytes would reset the connection before the answer is read.
        deadline = time.monotonic() + DRAIN_SECONDS
        while (remaining := deadline - time.monotonic()) > 0:
            request.settimeout(remaining)
            if not request.recv(65536):
                break

    def _refuse_connection(self, request: socket.socket) -> None:
        body = b'{"error": "Too many open connections. Try again shortly.", "code": "busy"}'
        head = (
            "HTTP/1.0 503 Service Unavailable\r\n"
            "Content-Type: application/json\r\n"
            f"Content-Length: {len(body)}\r\n"
            f"Retry-After: {BUSY_RETRY_SECONDS}\r\n"
            "Cache-Control: no-store\r\n"
            "Connection: close\r\n\r\n"
        ).encode()
        try:
            # Never wait for this client: the accept loop must stay free.
            request.settimeout(0)
            request.send(head + body)
        except OSError:
            pass
        self.shutdown_request(request)
        self.refused_connections += 1
        now = time.monotonic()
        if not self.quiet and now - self._refusals_logged_at >= REFUSAL_LOG_INTERVAL:
            self._refusals_logged_at = now
            print(
                f"Connection limit reached: {self.refused_connections} refused so far.",
                file=sys.stderr,
            )
