"""The receiver's own keys and its TLS listener. Throwaway secrets, 127.0.0.1 only."""

import argparse
import hashlib
import json
import secrets
import socket
import ssl
import sys
import tempfile
import threading
import time
import unittest
from pathlib import Path
from unittest import mock

from cryptography import x509
from cryptography.hazmat.primitives import hashes, hpke, serialization
from cryptography.hazmat.primitives.asymmetric import ec, mldsa, mlkem, x25519
from cryptography.hazmat.primitives.asymmetric.utils import encode_dss_signature

from health_harbor_receiver.__main__ import identity_source
from health_harbor_receiver.auth import AuthStore
from health_harbor_receiver.identity import (
    HPKE_ENC_BYTES,
    HPKE_SUITE,
    Identity,
    SealedError,
    load_identity,
)
from health_harbor_receiver.keys import KeyFile, KeyUnavailableError
from health_harbor_receiver.limits import Limits
from health_harbor_receiver.server import ReceiverServer
from health_harbor_receiver.storage import Storage

SEED = bytes(range(32))


def hpke_public_key(raw: bytes) -> hpke.MLKEM768X25519PublicKey:
    return hpke.MLKEM768X25519PublicKey(
        mlkem.MLKEM768PublicKey.from_public_bytes(raw[:1184]),
        x25519.X25519PublicKey.from_public_bytes(raw[1184:]),
    )


class IdentityTests(unittest.TestCase):
    def test_same_secret_gives_the_same_keys(self) -> None:
        first, second, other = Identity(SEED), Identity(SEED), Identity(bytes(32))
        for name in ("tls_key_hash", "hpke_public_key", "sign_public_key", "sign_mldsa_public_key"):
            with self.subTest(name=name):
                self.assertEqual(getattr(first, name), getattr(second, name))
                self.assertNotEqual(getattr(first, name), getattr(other, name))
        self.assertEqual(len(first.hpke_public_key), 1216)
        self.assertEqual(len(first.sign_public_key), 65)
        self.assertEqual(len(first.sign_mldsa_public_key), 1952)
        self.assertRegex(first.tls_key_hash, r"\A[0-9a-f]{64}\Z")

    def test_secret_must_be_32_bytes(self) -> None:
        with self.assertRaises(ValueError):
            Identity(b"short")

    def test_opens_what_was_sealed_for_it_and_nothing_else(self) -> None:
        identity = Identity(SEED)
        sealed = HPKE_SUITE.encrypt(b"day", hpke_public_key(identity.hpke_public_key), b"info")
        self.assertEqual(len(sealed), HPKE_ENC_BYTES + len(b"day") + 16)
        self.assertEqual(identity.open(sealed, b"info"), b"day")
        changed = sealed[:-1] + bytes([sealed[-1] ^ 1])
        for bad, info in [
            (sealed, b"other"),
            (changed, b"info"),
            (sealed[:50], b"info"),
            (b"", b""),
        ]:
            with self.subTest(length=len(bad), info=info), self.assertRaises(SealedError):
                identity.open(bad, info)
        with self.assertRaises(SealedError):
            Identity(bytes(32)).open(sealed, b"info")

    def test_both_answer_signatures_verify(self) -> None:
        identity = Identity(SEED)
        classic, post_quantum = identity.sign(b"answer", b"context")
        self.assertEqual((len(classic), len(post_quantum)), (64, 3309))
        signature = encode_dss_signature(
            int.from_bytes(classic[:32], "big"), int.from_bytes(classic[32:], "big")
        )
        ec.EllipticCurvePublicKey.from_encoded_point(
            ec.SECP256R1(), identity.sign_public_key
        ).verify(signature, b"answer", ec.ECDSA(hashes.SHA256()))
        mldsa.MLDSA65PublicKey.from_public_bytes(identity.sign_mldsa_public_key).verify(
            post_quantum, b"answer", b"context"
        )

    def test_secret_is_made_once_and_kept_in_the_key_file(self) -> None:
        with tempfile.TemporaryDirectory() as folder:
            source = KeyFile(Path(folder) / "identity.key", None)
            first, created = load_identity(source, "a" * 32)
            again, created_again = load_identity(source, "a" * 32)
            self.assertEqual((created, created_again), (True, False))
            self.assertEqual(first.tls_key_hash, again.tls_key_hash)
            self.assertEqual((Path(folder) / "identity.key").stat().st_mode & 0o777, 0o600)

    def test_secret_is_refused_next_to_either_database(self) -> None:
        with tempfile.TemporaryDirectory() as folder:
            data, auth, keys = (Path(folder) / name for name in ("data", "auth", "keys"))
            for place in (data, auth):
                source = KeyFile(place / "db.key.identity", data / "health.db", (auth / "auth.db",))
                with self.subTest(place=place.name), self.assertRaises(KeyUnavailableError):
                    source.create("a" * 32)
            keys.mkdir()
            source = KeyFile(keys / "db.key.identity", data / "health.db", (auth / "auth.db",))
            self.assertEqual(len(source.create("a" * 32)), 32)

    def test_without_a_keychain_the_secret_needs_a_key_file(self) -> None:
        args = argparse.Namespace(key_file=None, db=Path("health.db"), auth_db=None)
        with mock.patch.object(sys, "platform", "linux"):
            source = identity_source(args)
        with self.assertRaisesRegex(KeyUnavailableError, "--key-file"):
            load_identity(source, "a" * 32)


class TLSCase(unittest.TestCase):
    limits = Limits()

    def setUp(self) -> None:
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.identity = Identity(secrets.token_bytes(32))
        self.server = ReceiverServer(
            ("127.0.0.1", 0),
            Storage(Path(folder.name) / "health.db", None),
            AuthStore(Path(folder.name) / "auth.db"),
            quiet=True,
            limits=self.limits,
            identity=self.identity,
        )
        thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        thread.start()
        self.addCleanup(thread.join)
        self.addCleanup(self.server.server_close)
        self.addCleanup(self.server.shutdown)
        self.port = self.server.server_address[1]

    def connect(self, context: ssl.SSLContext | None = None) -> ssl.SSLSocket:
        if context is None:
            # Like the app: the certificate is not checked against any authority, only its key.
            context = ssl.SSLContext(ssl.PROTOCOL_TLS_CLIENT)
            context.minimum_version = ssl.TLSVersion.TLSv1_3
            context.check_hostname = False
            context.verify_mode = ssl.CERT_NONE
        raw = socket.create_connection(("127.0.0.1", self.port), timeout=5)
        self.addCleanup(raw.close)
        return context.wrap_socket(raw, server_hostname="receiver.invalid")

    def read_all(self, client: socket.socket) -> bytes:
        data = b""
        while chunk := client.recv(65536):
            data += chunk
        return data


class TLSTests(TLSCase):
    def test_tls13_with_the_key_the_identity_names(self) -> None:
        client = self.connect()
        self.assertEqual(client.version(), "TLSv1.3")
        certificate = x509.load_der_x509_certificate(client.getpeercert(binary_form=True))
        point = certificate.public_key().public_bytes(
            serialization.Encoding.X962, serialization.PublicFormat.UncompressedPoint
        )
        self.assertEqual(hashlib.sha256(point).hexdigest(), self.identity.tls_key_hash)
        client.sendall(b"GET /nothing HTTP/1.0\r\n\r\n")
        reply = self.read_all(client)
        self.assertTrue(reply.startswith(b"HTTP/1.0 404"), reply[:40])

    def test_certificate_is_not_trusted_by_default(self) -> None:
        context = ssl.create_default_context()
        context.minimum_version = ssl.TLSVersion.TLSv1_3
        with self.assertRaises(ssl.SSLCertVerificationError):
            self.connect(context)

    def test_tls12_is_refused(self) -> None:
        context = ssl.SSLContext(ssl.PROTOCOL_TLS_CLIENT)
        context.check_hostname = False
        context.verify_mode = ssl.CERT_NONE
        context.minimum_version = ssl.TLSVersion.TLSv1_2
        context.maximum_version = ssl.TLSVersion.TLSv1_2
        with self.assertRaises(ssl.SSLError):
            self.connect(context)

    def test_plain_http_gets_one_clear_answer(self) -> None:
        body = b'{"schema": 1}'
        with socket.create_connection(("127.0.0.1", self.port), timeout=5) as client:
            client.sendall(
                b"POST /v1/days HTTP/1.1\r\nHost: x\r\nContent-Length: %d\r\n\r\n%s"
                % (len(body), body)
            )
            reply = self.read_all(client)
        head, _, payload = reply.partition(b"\r\n\r\n")
        self.assertTrue(head.startswith(b"HTTP/1.0 426"), head[:40])
        answer = json.loads(payload)
        self.assertEqual(answer["code"], "upgrade_required")
        self.assertIn("Update the app", answer["error"])

    def test_server_keeps_working_after_bad_clients(self) -> None:
        with socket.create_connection(("127.0.0.1", self.port), timeout=5) as client:
            client.sendall(TLS_GARBAGE)
            self.read_all(client)
        socket.create_connection(("127.0.0.1", self.port), timeout=5).close()
        self.assertEqual(self.connect().version(), "TLSv1.3")


class SilentClientTests(TLSCase):
    limits = Limits(request_timeout=0.6, socket_timeout=0.3)

    def test_silent_client_is_dropped_and_frees_its_slot(self) -> None:
        with socket.create_connection(("127.0.0.1", self.port), timeout=5) as client:
            self.assertEqual(client.recv(1), b"")
        self.assertEqual(self.connect().version(), "TLSv1.3")


class SlowHandshakeTests(TLSCase):
    limits = Limits(request_timeout=2.0, socket_timeout=2.0)

    def drip_hello(
        self, client: socket.socket, seconds: float
    ) -> tuple[ssl.SSLObject, ssl.MemoryBIO, ssl.MemoryBIO]:
        """Start a handshake by hand and send its first message a few bytes at a time."""
        context = ssl.SSLContext(ssl.PROTOCOL_TLS_CLIENT)
        context.minimum_version = ssl.TLSVersion.TLSv1_3
        context.check_hostname = False
        context.verify_mode = ssl.CERT_NONE
        incoming, outgoing = ssl.MemoryBIO(), ssl.MemoryBIO()
        tls = context.wrap_bio(incoming, outgoing)
        with self.assertRaises(ssl.SSLWantReadError):
            tls.do_handshake()
        hello = outgoing.read()
        steps = 12
        for index in range(steps):
            client.sendall(hello[index * len(hello) // steps : (index + 1) * len(hello) // steps])
            time.sleep(seconds / steps)
        return tls, incoming, outgoing

    def test_a_dripped_hello_is_cut_off_at_the_request_deadline(self) -> None:
        started = time.monotonic()
        with socket.create_connection(("127.0.0.1", self.port), timeout=10) as client:
            with self.assertRaises(OSError):
                # Never finishes its hello: every wait is far below the socket timeout.
                for _ in range(200):
                    client.sendall(b"\x16")
                    time.sleep(0.05)
        self.assertLess(time.monotonic() - started, 3.5)
        self.assertEqual(self.connect().version(), "TLSv1.3")

    def test_time_spent_on_the_handshake_is_taken_from_the_request(self) -> None:
        started = time.monotonic()
        with socket.create_connection(("127.0.0.1", self.port), timeout=10) as client:
            tls, incoming, outgoing = self.drip_hello(client, 1.2)
            while True:
                try:
                    tls.do_handshake()
                    break
                except ssl.SSLWantReadError:
                    client.sendall(outgoing.read())
                    incoming.write(client.recv(65536))
            client.sendall(outgoing.read())
            # No request follows. The receiver gives up 2 seconds after the connection was
            # made, not 2 seconds after the handshake.
            while client.recv(65536):
                pass
        self.assertLess(time.monotonic() - started, 2.8)


# A handshake record header followed by nonsense.
TLS_GARBAGE = b"\x16\x03\x01\x00\x05hello"

if __name__ == "__main__":
    unittest.main()
