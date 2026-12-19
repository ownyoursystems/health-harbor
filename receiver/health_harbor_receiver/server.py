"""HTTP layer on the standard library: POST /v1/days, GET /v1/status and POST /v1/pair."""

import json
import time
from collections.abc import Callable, Iterable
from datetime import date
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

from . import SCHEMA_VERSION
from .auth import AuthError, AuthStore
from .storage import Storage
from .validation import DEFAULT_MAX_AGE_DAYS, MAX_BODY_BYTES, PayloadError, parse_payload

MAX_PAIR_BODY_BYTES = 4096
TAILSCALE_LOGIN_HEADER = "Tailscale-User-Login"


class Handler(BaseHTTPRequestHandler):
    server: "ReceiverServer"
    server_version = "health-harbor"
    sys_version = ""
    # Seconds a slow or silent client may hold a connection.
    timeout = 15

    def do_GET(self) -> None:  # noqa: N802 (name required by http.server)
        if self.path != "/v1/status":
            return self._reply(HTTPStatus.NOT_FOUND, {"error": "not found"})
        if not self._authenticated(b""):
            return None
        status = {"ok": True, "schema": SCHEMA_VERSION, **self.server.storage.status()}
        return self._reply(HTTPStatus.OK, status)

    def do_POST(self) -> None:  # noqa: N802
        if self.path == "/v1/pair":
            return self._pair()
        if self.path != "/v1/days":
            return self._reply(HTTPStatus.NOT_FOUND, {"error": "not found"})

        body = self._read_body(MAX_BODY_BYTES)
        if body is None or not self._authenticated(body):
            return None
        try:
            rows = parse_payload(body, date.today(), self.server.max_age_days)
        except PayloadError as error:
            return self._reply(HTTPStatus.BAD_REQUEST, {"error": str(error)})

        stored = self.server.storage.upsert(rows)
        days = sorted({row.date for row in rows})
        return self._reply(HTTPStatus.OK, {"ok": True, "stored": stored, "days": days})

    def _pair(self) -> None:
        """One-time pairing. Not signed: the phone proves it knows the code shown here."""
        body = self._read_body(MAX_PAIR_BODY_BYTES)
        if body is None or not self._tailscale_identity_ok():
            return None
        try:
            data = json.loads(body)
        except (ValueError, RecursionError):
            data = None
        if not isinstance(data, dict) or data.get("schema") != SCHEMA_VERSION:
            return self._reply(HTTPStatus.BAD_REQUEST, {"error": "invalid pairing request"})
        try:
            result = self.server.auth.complete_pairing(
                data.get("public_key"), data.get("name"), data.get("proof"), self.server.clock()
            )
        except AuthError as error:
            return self._refuse(error)
        return self._reply(HTTPStatus.OK, {"ok": True, **result})

    def _read_body(self, limit: int) -> bytes | None:
        try:
            length = int(self.headers.get("Content-Length", ""))
        except ValueError:
            self._reply(HTTPStatus.LENGTH_REQUIRED, {"error": "Content-Length required"})
            return None
        if length < 0 or length > limit:
            self._reply(HTTPStatus.CONTENT_TOO_LARGE, {"error": "payload too large"})
            return None
        return self.rfile.read(length)

    def _authenticated(self, body: bytes) -> bool:
        if not self._tailscale_identity_ok():
            return False
        try:
            self.server.auth.authenticate(
                self.command, self.path, body, self.headers, self.server.clock()
            )
        except AuthError as error:
            self._refuse(error)
            return False
        return True

    def _tailscale_identity_ok(self) -> bool:
        """Optional second layer: the request must carry an allowed login from Tailscale Serve."""
        allowed = self.server.tailscale_logins
        if not allowed or self.headers.get(TAILSCALE_LOGIN_HEADER, "") in allowed:
            return True
        self._reply(
            HTTPStatus.FORBIDDEN,
            {
                "error": "The request did not arrive as an allowed Tailscale user.",
                "code": "identity",
            },
        )
        return False

    def _refuse(self, error: AuthError) -> None:
        self._reply(HTTPStatus(error.status), {"error": error.message, "code": error.code})

    def _reply(self, status: HTTPStatus, payload: dict[str, object]) -> None:
        body = json.dumps(payload).encode()
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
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
        max_age_days: int = DEFAULT_MAX_AGE_DAYS,
        quiet: bool = False,
        clock: Callable[[], float] = time.time,
        tailscale_logins: Iterable[str] = (),
    ) -> None:
        self.storage = storage
        self.auth = auth
        self.max_age_days = max_age_days
        self.quiet = quiet
        self.clock = clock
        self.tailscale_logins = frozenset(tailscale_logins)
        super().__init__(address, Handler)
