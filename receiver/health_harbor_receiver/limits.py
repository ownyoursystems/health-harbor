"""Limits that keep one client from tying up the receiver.

Everything here lives in the memory of one process. A restart forgets it, and two receiver
processes do not share it.
"""

import io
import ipaddress
import math
import socket
import threading
import time
from collections import OrderedDict, deque
from collections.abc import Callable
from dataclasses import dataclass

RATE_WINDOW = 60
# Same length as the life of a pairing code, see failure_limit below.
FAILURE_WINDOW = 300
MAX_TRACKED_ADDRESSES = 4096
MAX_HEADER_BYTES = 64 * 1024


@dataclass(frozen=True)
class Limits:
    # Requests per address in RATE_WINDOW seconds. 0 switches the limit off.
    rate_limit: int = 60
    # Refused signatures and pairing attempts per address in FAILURE_WINDOW seconds.
    # Below the 5 attempts a pairing code allows, so one address cannot use them up. 0 is off.
    failure_limit: int = 4
    # Seconds for the whole request, headers and body.
    request_timeout: float = 30
    # Seconds one read or write may wait for the client.
    socket_timeout: float = 10
    max_connections: int = 32
    max_connections_per_address: int = 8


def client_key(address: str) -> str | None:
    """The name an address is counted under, or None when the text is not an IP address.

    IPv6 clients are counted per /64, because one host usually controls a whole /64.
    """
    try:
        ip = ipaddress.ip_address(address.strip().split("%")[0])
    except ValueError:
        return None
    if ip.version == 6:
        if ip.ipv4_mapped:
            return str(ip.ipv4_mapped)
        return f"{ipaddress.ip_network((ip, 64), strict=False).network_address}/64"
    return str(ip)


class SlidingWindowLimiter:
    """At most `limit` events per key in any `window` seconds.

    Memory is bounded: at most `max_keys` keys with at most `limit` timestamps each. When the
    table is full the key that was seen longest ago is dropped, so a client with more addresses
    than `max_keys` can make the receiver forget its earlier ones.
    """

    def __init__(
        self,
        limit: int,
        window: float,
        max_keys: int = MAX_TRACKED_ADDRESSES,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        self.limit = limit
        self.window = window
        self.max_keys = max_keys
        self.clock = clock
        self._events: OrderedDict[str, deque[float]] = OrderedDict()
        self._lock = threading.Lock()

    def __len__(self) -> int:
        return len(self._events)

    def retry_after(self, key: str) -> int:
        """Seconds until the key is under the limit again, 0 when it is. Records nothing."""
        if self.limit <= 0:
            return 0
        with self._lock:
            return self._wait(key, self.clock())

    def record(self, key: str) -> None:
        if self.limit <= 0:
            return
        with self._lock:
            self._add(key, self.clock())

    def hit(self, key: str) -> int:
        """Record one event if the key is under the limit. Returns like retry_after."""
        if self.limit <= 0:
            return 0
        with self._lock:
            now = self.clock()
            wait = self._wait(key, now)
            if not wait:
                self._add(key, now)
            return wait

    def _wait(self, key: str, now: float) -> int:
        events = self._events.get(key)
        if events is None:
            return 0
        while events and events[0] <= now - self.window:
            events.popleft()
        if len(events) < self.limit:
            return 0
        return max(1, math.ceil(events[0] + self.window - now))

    def _add(self, key: str, now: float) -> None:
        events = self._events.setdefault(key, deque(maxlen=self.limit))
        events.append(now)
        self._events.move_to_end(key)
        # The front holds the keys seen longest ago: drop the expired ones, then any overflow.
        while self._events:
            oldest = next(iter(self._events))
            expired = self._events[oldest][-1] <= now - self.window
            if not expired and len(self._events) <= self.max_keys:
                break
            del self._events[oldest]


class ConnectionSlots:
    """Counts open connections, in total and per address."""

    def __init__(self, total: int, per_key: int) -> None:
        self.total = total
        self.per_key = per_key
        self._open: dict[str, int] = {}
        self._count = 0
        self._lock = threading.Lock()

    @property
    def open(self) -> int:
        return self._count

    def acquire(self, key: str) -> bool:
        with self._lock:
            if self._count >= self.total or self._open.get(key, 0) >= self.per_key:
                return False
            self._count += 1
            self._open[key] = self._open.get(key, 0) + 1
            return True

    def release(self, key: str) -> None:
        with self._lock:
            self._count -= 1
            if self._open[key] <= 1:
                del self._open[key]
            else:
                self._open[key] -= 1


class RequestTooLargeError(Exception):
    """The client sent more bytes than one request may have."""


class DeadlineReader(io.RawIOBase):
    """Reads a request from a socket under a total deadline and a byte budget.

    The socket timeout alone bounds one read, so a client that sends one byte at a time could
    hold a connection for as long as it likes. This reader also stops at `deadline`.
    """

    def __init__(
        self,
        connection: socket.socket,
        deadline: float,
        socket_timeout: float,
        budget: int,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        self.connection = connection
        self.deadline = deadline
        self.socket_timeout = socket_timeout
        self.budget = budget
        self.clock = clock
        self.expired = False

    def readable(self) -> bool:
        return True

    def readinto(self, buffer: bytearray | memoryview) -> int:
        if self.budget <= 0:
            raise RequestTooLargeError
        remaining = self.deadline - self.clock()
        if remaining <= 0:
            self.expired = True
            raise TimeoutError("request deadline passed")
        self.connection.settimeout(min(self.socket_timeout, remaining))
        try:
            count = self.connection.recv_into(memoryview(buffer)[: self.budget])
        except TimeoutError:
            self.expired = True
            raise
        self.budget -= count
        return count
