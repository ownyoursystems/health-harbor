"""HTTP layer on the standard library: POST /v1/days and GET /v1/status."""

import hmac
import json
from datetime import date
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

from . import SCHEMA_VERSION
from .storage import Storage
from .validation import DEFAULT_MAX_AGE_DAYS, MAX_BODY_BYTES, PayloadError, parse_payload

MIN_TOKEN_LENGTH = 24


class Handler(BaseHTTPRequestHandler):
    server: "ReceiverServer"
    server_version = "health-harbor"
    sys_version = ""
    # Seconds a slow or silent client may hold a connection.
    timeout = 15

    def do_GET(self) -> None:  # noqa: N802 (name required by http.server)
        if self.path != "/v1/status":
            return self._reply(HTTPStatus.NOT_FOUND, {"error": "not found"})
        if not self._authorized():
            return self._reply(HTTPStatus.UNAUTHORIZED, {"error": "unauthorized"})
        status = {"ok": True, "schema": SCHEMA_VERSION, **self.server.storage.status()}
        return self._reply(HTTPStatus.OK, status)

    def do_POST(self) -> None:  # noqa: N802
        if self.path != "/v1/days":
            return self._reply(HTTPStatus.NOT_FOUND, {"error": "not found"})
        if not self._authorized():
            return self._reply(HTTPStatus.UNAUTHORIZED, {"error": "unauthorized"})

        try:
            length = int(self.headers.get("Content-Length", ""))
        except ValueError:
            return self._reply(HTTPStatus.LENGTH_REQUIRED, {"error": "Content-Length required"})
        if length < 0 or length > MAX_BODY_BYTES:
            return self._reply(HTTPStatus.CONTENT_TOO_LARGE, {"error": "payload too large"})

        body = self.rfile.read(length)
        try:
            rows = parse_payload(body, date.today(), self.server.max_age_days)
        except PayloadError as error:
            return self._reply(HTTPStatus.BAD_REQUEST, {"error": str(error)})

        stored = self.server.storage.upsert(rows)
        days = sorted({row.date for row in rows})
        return self._reply(HTTPStatus.OK, {"ok": True, "stored": stored, "days": days})

    def _authorized(self) -> bool:
        header = self.headers.get("Authorization", "")
        scheme, _, given = header.partition(" ")
        if scheme.lower() != "bearer":
            return False
        # compare_digest takes the same time whether the first or the last byte differs.
        return hmac.compare_digest(given.strip().encode(), self.server.token.encode())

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
        # Method, path and status only. Bodies and tokens are never logged.
        if not self.server.quiet:
            super().log_message(format, *args)


class ReceiverServer(ThreadingHTTPServer):
    daemon_threads = True

    def __init__(
        self,
        address: tuple[str, int],
        storage: Storage,
        token: str,
        max_age_days: int = DEFAULT_MAX_AGE_DAYS,
        quiet: bool = False,
    ) -> None:
        if len(token) < MIN_TOKEN_LENGTH:
            raise ValueError(f"token must be at least {MIN_TOKEN_LENGTH} characters")
        self.storage = storage
        self.token = token
        self.max_age_days = max_age_days
        self.quiet = quiet
        super().__init__(address, Handler)
