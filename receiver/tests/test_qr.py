"""The QR code writer, the pairing link inside the code and what the pair command prints."""

import contextlib
import io
import json
import tempfile
import unittest
import urllib.parse
from pathlib import Path

from health_harbor_receiver import qr
from health_harbor_receiver.__main__ import build_parser, main, reachable_at
from health_harbor_receiver.auth import (
    TRANSPORT_CA,
    TRANSPORT_PINNED,
    AuthStore,
    checked_address,
    normalize_code,
    pairing_link,
)
from health_harbor_receiver.identity import Identity
from health_harbor_receiver.keys import KeyFile
from tests.make_vectors import CODE, QR_APP_COPY, QR_VECTOR_FILE, qr_part

KEY_HASH = "ab" * 32
ADDRESS = "https://192.168.1.20:8787"


def as_rows(matrix: qr.Matrix) -> list[str]:
    return ["".join("1" if dark else "0" for dark in row) for row in matrix]


class EncoderTests(unittest.TestCase):
    def test_capacity_per_version_matches_the_standard(self) -> None:
        # Level M, byte mode, versions 1 to 13, from the capacity table of ISO/IEC 18004.
        expected = [14, 26, 42, 62, 84, 106, 122, 152, 180, 213, 251, 287, 331]
        self.assertEqual([qr.capacity(v) for v in range(1, qr.MAX_VERSION + 1)], expected)

    def test_smallest_version_that_fits_is_used(self) -> None:
        for length, modules in [(0, 21), (14, 21), (15, 25), (180, 53), (181, 57), (331, 69)]:
            with self.subTest(length=length):
                matrix = qr.encode(b"x" * length)
                self.assertEqual((len(matrix), {len(row) for row in matrix}), (modules, {modules}))

    def test_text_that_does_not_fit_is_refused(self) -> None:
        with self.assertRaises(qr.TooLongError):
            qr.encode(b"x" * 332)

    def test_fixed_patterns_are_in_place(self) -> None:
        rows = as_rows(qr.encode(b"x" * 200))
        size = len(rows)
        finder = ["1111111", "1000001", "1011101", "1011101", "1011101", "1000001", "1111111"]
        for left, top in [(0, 0), (size - 7, 0), (0, size - 7)]:
            self.assertEqual([rows[top + y][left : left + 7] for y in range(7)], finder)
        timing = "".join("1" if x % 2 == 0 else "0" for x in range(8, size - 8))
        self.assertEqual(rows[6][8 : size - 8], timing)
        self.assertEqual(rows[size - 8][8], "1")

    def test_same_text_gives_the_same_code_and_another_text_another(self) -> None:
        self.assertEqual(qr.encode(b"health"), qr.encode(b"health"))
        self.assertNotEqual(qr.encode(b"health"), qr.encode(b"harbor"))

    def test_error_correction_of_a_known_block(self) -> None:
        # The worked example of the standard: the digits 0 to 7 at version 1, level M.
        data = [0x10, 0x20, 0x0C, 0x56, 0x61, 0x80] + [0xEC, 0x11] * 5
        ecc = [0xA5, 0x24, 0xD4, 0xC1, 0xED, 0x36, 0xC7, 0x87, 0x2C, 0x55]
        self.assertEqual(qr._remainder(data, qr._divisor(10)), ecc)

    def test_render_has_a_quiet_zone_and_one_line_per_two_rows(self) -> None:
        matrix = qr.encode(b"health-harbor")
        plain = qr.render(matrix, False).split("\n")
        width = len(matrix) + 2 * qr.QUIET_ZONE
        self.assertEqual((len(plain), {len(line) for line in plain}), ((width + 1) // 2, {width}))
        self.assertEqual(set(plain[0] + plain[1]), {" "})
        self.assertLessEqual(set("".join(plain)), set(" ▄▀█"))
        colored = qr.render(matrix, True).split("\n")
        self.assertTrue(all(line.startswith("\x1b[") for line in colored))
        self.assertTrue(all(line.endswith("\x1b[0m") for line in colored))

    def test_shared_vectors_are_what_this_code_makes(self) -> None:
        stored = json.loads(QR_VECTOR_FILE.read_text())
        self.assertEqual(QR_VECTOR_FILE.read_bytes(), QR_APP_COPY.read_bytes())
        self.assertEqual(stored, qr_part())
        for sample in stored["codes"]:
            with self.subTest(length=len(sample["text"])):
                self.assertEqual(as_rows(qr.encode(sample["text"].encode())), sample["rows"])


class LinkTests(unittest.TestCase):
    def fields(self, link: str) -> dict[str, list[str]]:
        parts = urllib.parse.urlsplit(link)
        self.assertEqual((parts.scheme, parts.netloc, parts.path), ("health-harbor", "pair", ""))
        return urllib.parse.parse_qs(parts.query, keep_blank_values=True, strict_parsing=True)

    def test_link_holds_address_code_transport_and_key(self) -> None:
        link = pairing_link(ADDRESS, "abcd-efgh-jkmn-pqrs-tvwx", TRANSPORT_PINNED, KEY_HASH)
        self.assertEqual(
            self.fields(link),
            {
                "v": ["1"],
                "u": [ADDRESS],
                "c": [normalize_code(CODE)],
                "t": ["pinned"],
                "k": [KEY_HASH],
            },
        )
        self.assertNotIn("%", link)
        self.assertLessEqual(len(link), qr.capacity(9))

    def test_public_certificate_link_has_no_key(self) -> None:
        link = pairing_link("https://harbor.example.org/receiver/", CODE, TRANSPORT_CA, "")
        self.assertEqual(self.fields(link)["k"], [""])
        self.assertEqual(self.fields(link)["u"], ["https://harbor.example.org/receiver"])

    def test_key_and_transport_must_fit_together(self) -> None:
        for transport, key in [
            (TRANSPORT_PINNED, ""),
            (TRANSPORT_CA, KEY_HASH),
            (TRANSPORT_PINNED, "AB" * 32),
            ("other", ""),
        ]:
            with self.subTest(transport=transport, key=key[:4]), self.assertRaises(ValueError):
                pairing_link(ADDRESS, CODE, transport, key)

    def test_addresses_the_app_would_refuse_are_refused_here(self) -> None:
        for address in [
            "http://192.168.1.20:8787",
            "192.168.1.20:8787",
            "https://",
            "https://someone" + "@" + "receiver.local",
            "https://receiver.local/?next=1",
            "https://receiver.local/#top",
            "https://rec eiver.local",
            "https://receiver_1.local",
            "https://receiver.local/a&k=1",
            "https://receiver.local/a b",
            "https://receiver.local:99999",
            "https://[fe80::1%25en0]:8787",
            "https://receiver.local&c=AAAA",
        ]:
            with self.subTest(address=address), self.assertRaises(ValueError):
                checked_address(address)

    def test_addresses_are_normalized(self) -> None:
        self.assertEqual(
            checked_address(" https://Receiver.LOCAL:8787/ "), "https://receiver.local:8787"
        )
        self.assertEqual(checked_address("https://[FD7A::1]:8787"), "https://[fd7a::1]:8787")
        self.assertEqual(checked_address("https://my-mac"), "https://my-mac")


class PairCommandTests(unittest.TestCase):
    def setUp(self) -> None:
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        root = Path(folder.name)
        (root / "data").mkdir(mode=0o700)
        (root / "keys").mkdir(mode=0o700)
        self.db, self.key_file = root / "data" / "health.db", root / "keys" / "db.key"
        self.auth = AuthStore(self.db.with_name("health-harbor-auth.db"))

    def make_identity(self) -> Identity:
        source = KeyFile(self.key_file.with_name("db.key.identity"), self.db, (self.auth.path,))
        return Identity(source.create(self.auth.receiver_id))

    def pair(self, *argv: str) -> str:
        out = io.StringIO()
        command = ["pair", "--db", str(self.db), "--key-file", str(self.key_file), "--replace"]
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(out):
            self.assertEqual(main([*command, *argv]), 0)
        return out.getvalue()

    def picture(self, output: str, address: str, transport: str, key: str) -> str:
        """The code the pair command should have drawn for the pairing code it printed."""
        code = next(
            line.strip()
            for line in output.splitlines()
            if len(line.strip()) == 24 and line.count("-") == 4
        )
        return qr.render(qr.encode(pairing_link(address, code, transport, key).encode()), False)

    def test_before_the_first_start_there_is_the_code_and_no_picture(self) -> None:
        output = self.pair()
        self.assertIn("No QR code: start the receiver first", output)
        self.assertNotIn("█", output)

    def test_address_recorded_at_start_goes_into_the_picture(self) -> None:
        identity = self.make_identity()
        self.auth.note_listening(ADDRESS, TRANSPORT_PINNED)
        output = self.pair()
        self.assertIn(
            self.picture(output, ADDRESS, TRANSPORT_PINNED, identity.tls_key_hash), output
        )
        self.assertIn(ADDRESS, output)
        self.assertNotIn("No QR code", output)

    def test_address_option_wins_and_is_needed_when_the_receiver_cannot_name_one(self) -> None:
        identity = self.make_identity()
        self.auth.note_listening("", TRANSPORT_PINNED)
        self.assertIn("pass --address URL", self.pair())
        output = self.pair("--address", "https://my-mac.local:8787")
        expected = self.picture(
            output, "https://my-mac.local:8787", TRANSPORT_PINNED, identity.tls_key_hash
        )
        self.assertIn(expected, output)

    def test_behind_a_proxy_the_picture_names_the_public_address_and_no_key(self) -> None:
        self.auth.note_listening("", TRANSPORT_CA)
        self.assertIn("pass --address URL", self.pair())
        output = self.pair("--address", "https://harbor.example.org")
        self.assertIn(self.picture(output, "https://harbor.example.org", TRANSPORT_CA, ""), output)

    def test_without_the_receivers_keys_there_is_no_picture(self) -> None:
        self.auth.note_listening(ADDRESS, TRANSPORT_PINNED)
        self.assertIn("could not be read", self.pair())

    def test_a_bad_address_and_the_no_qr_option_leave_the_code_alone(self) -> None:
        self.make_identity()
        output = self.pair("--address", "http://192.168.1.20:8787")
        self.assertIn("cannot be used: it must start with https://", output)
        self.assertIn("Pairing code", output)
        self.auth.note_listening(ADDRESS, TRANSPORT_PINNED)
        output = self.pair("--no-qr")
        self.assertNotIn("█", output)
        self.assertNotIn("No QR code", output)

    def test_serve_options_say_where_the_receiver_can_be_reached(self) -> None:
        def at(*argv: str) -> tuple[str, str]:
            return reachable_at(build_parser().parse_args(["serve", "--db", str(self.db), *argv]))

        self.assertEqual(at("--host", "192.168.1.20"), (ADDRESS, TRANSPORT_PINNED))
        self.assertEqual(
            at("--host", "fd7a::1", "--port", "9000"), ("https://[fd7a::1]:9000", TRANSPORT_PINNED)
        )
        self.assertEqual(
            at("--host", "my-mac.local"), ("https://my-mac.local:8787", TRANSPORT_PINNED)
        )
        for argv in [(), ("--host", "0.0.0.0"), ("--host", "::"), ("--host", "localhost")]:  # noqa: S104
            with self.subTest(argv=argv):
                self.assertEqual(at(*argv), ("", TRANSPORT_PINNED))
        self.assertEqual(at("--behind-proxy"), ("", TRANSPORT_CA))


if __name__ == "__main__":
    unittest.main()
