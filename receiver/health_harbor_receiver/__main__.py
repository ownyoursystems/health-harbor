"""Command line entry.

python3 -m health_harbor_receiver serve   --db PATH   run the receiver
python3 -m health_harbor_receiver pair    --db PATH   show a one-time code for a new phone
python3 -m health_harbor_receiver devices --db PATH   list the paired key
python3 -m health_harbor_receiver revoke  --db PATH   remove the paired key
python3 -m health_harbor_receiver encrypt --db PATH   convert a plain database to an encrypted one
python3 -m health_harbor_receiver export  --db PATH   print the stored days as CSV
"""

import argparse
import csv
import os
import re
import sqlite3
import ssl
import sys
import time
from datetime import date
from decimal import Decimal
from pathlib import Path

from . import qr
from .auth import (
    PAIRING_TTL,
    TRANSPORT_CA,
    TRANSPORT_PINNED,
    AuthError,
    AuthStore,
    checked_address,
    format_code,
    pairing_link,
)
from .identity import HYBRID_GROUP, Identity, hybrid_key_exchange_available, load_identity
from .keys import (
    Keychain,
    KeyFile,
    KeyMissingError,
    KeySource,
    KeyStoreError,
    KeyUnavailableError,
    NoKeySource,
    WrongKeyError,
)
from .limits import FAILURE_WINDOW, RATE_WINDOW, Limits
from .private_files import PrivateFolderError
from .server import ReceiverServer
from .storage import (
    FORMAT_PLAIN,
    DatabaseMissingError,
    RecordError,
    Storage,
    StorageError,
    encrypt_database,
)
from .validation import DEFAULT_MAX_AGE_DAYS, METRICS

LOOPBACK = ("127.0.0.1", "::1", "localhost")
WILDCARDS = ("", "0.0.0.0", "::")  # noqa: S104

# Exit codes. A program that calls the export command can tell these apart.
EXIT_OK = 0
EXIT_FAILED = 1
EXIT_USAGE = 2
EXIT_NO_DATABASE = 3
EXIT_KEY = 4
EXIT_KEY_STORE = 5
EXIT_DAMAGED = 6
OLD_TOKEN_VARIABLE = "HEALTH_HARBOR_TOKEN"  # noqa: S105 (name of a variable that is no longer read)


def count(text: str) -> int:
    value = int(text)
    if value < 0:
        raise argparse.ArgumentTypeError("must be 0 or more")
    return value


def positive_count(text: str) -> int:
    value = int(text)
    if value < 1:
        raise argparse.ArgumentTypeError("must be 1 or more")
    return value


def day(text: str) -> str:
    try:
        if not re.fullmatch(r"[0-9]{4}-[0-9]{2}-[0-9]{2}", text):
            raise ValueError
        return date.fromisoformat(text).isoformat()
    except ValueError:
        raise argparse.ArgumentTypeError("must be a date like 2026-03-09") from None


def seconds(text: str) -> float:
    value = float(text)
    if not 0 < value <= 3600:
        raise argparse.ArgumentTypeError("must be more than 0 and at most 3600")
    return value


def build_parser() -> argparse.ArgumentParser:
    common = argparse.ArgumentParser(add_help=False)
    common.add_argument("--db", type=Path, required=True, help="path to the health SQLite file")
    common.add_argument(
        "--key-file",
        type=Path,
        help="file that holds the encryption key, outside the database folder and with mode "
        "0600; on macOS the key is kept in the login keychain when this is not given",
    )
    common.add_argument(
        "--auth-db",
        type=Path,
        help="path to the file with the paired key (default: health-harbor-auth.db next to --db)",
    )

    parser = argparse.ArgumentParser(
        prog="health_harbor_receiver",
        description="Receive signed daily health aggregates and store them in SQLite.",
    )
    commands = parser.add_subparsers(dest="command", required=True)

    serve = commands.add_parser("serve", parents=[common], help="run the receiver")
    serve.add_argument(
        "--host",
        default="127.0.0.1",
        help="interface to bind to; the default accepts connections from this machine only",
    )
    serve.add_argument("--port", type=int, default=8787)
    serve.add_argument(
        "--behind-proxy",
        action="store_true",
        help="speak plain HTTP instead of TLS, for a reverse proxy on this machine that "
        "terminates TLS with a certificate of a public authority; only with the default host",
    )
    serve.add_argument(
        "--max-age-days",
        type=int,
        default=DEFAULT_MAX_AGE_DAYS,
        help="reject dates older than this many days",
    )
    serve.add_argument(
        "--require-tailscale-login",
        action="append",
        default=[],
        metavar="LOGIN",
        help="also require this login in the identity header that Tailscale Serve adds; "
        "may be given more than once; only with the default host",
    )
    defaults = Limits()
    serve.add_argument(
        "--rate-limit",
        type=count,
        default=defaults.rate_limit,
        metavar="N",
        help=f"requests accepted per client address in {RATE_WINDOW} seconds; 0 switches it off "
        "(default: %(default)s)",
    )
    serve.add_argument(
        "--failure-limit",
        type=count,
        default=defaults.failure_limit,
        metavar="N",
        help="refused signatures and pairing attempts per client address in "
        f"{FAILURE_WINDOW} seconds before that address is refused; 0 switches it off "
        "(default: %(default)s)",
    )
    serve.add_argument(
        "--trusted-proxy-header",
        default="",
        metavar="NAME",
        help="count requests per client address taken from this header, for example "
        "X-Forwarded-For, instead of per connecting address; only behind a reverse proxy that "
        "sets the header itself, and only with the default host",
    )
    serve.add_argument(
        "--request-timeout",
        type=seconds,
        default=defaults.request_timeout,
        metavar="SECONDS",
        help="time a client has to send a whole request (default: %(default)s)",
    )
    serve.add_argument(
        "--socket-timeout",
        type=seconds,
        default=defaults.socket_timeout,
        metavar="SECONDS",
        help="time one read or write may wait for the client (default: %(default)s)",
    )
    serve.add_argument(
        "--max-connections",
        type=positive_count,
        default=defaults.max_connections,
        metavar="N",
        help="open connections in total; more are answered with 503 (default: %(default)s)",
    )
    serve.add_argument(
        "--max-connections-per-address",
        type=positive_count,
        default=defaults.max_connections_per_address,
        metavar="N",
        help="open connections from one address (default: %(default)s)",
    )
    serve.add_argument(
        "--allow-metrics",
        action="append",
        default=[],
        metavar="NAMES",
        help="accept only these catalog metrics, separated by commas; may be given more than "
        "once; without it every catalog metric is accepted",
    )
    serve.add_argument(
        "--allow-metrics-file",
        type=Path,
        metavar="PATH",
        help="like --allow-metrics, one name per line; lines that start with # are ignored",
    )

    pair = commands.add_parser("pair", parents=[common], help="show a one-time pairing code")
    pair.add_argument(
        "--replace",
        action="store_true",
        help="allow the new phone to replace the key that is paired now",
    )

    pair.add_argument(
        "--address",
        metavar="URL",
        help="the address the phone uses for the receiver, for the QR code, such as "
        "https://192.168.1.20:8787; needed when the receiver cannot name it itself",
    )
    pair.add_argument(
        "--public-certificate",
        action="store_true",
        help="the address belongs to a proxy with a certificate of a public authority",
    )
    pair.add_argument("--no-qr", action="store_true", help="print the code as text only")

    commands.add_parser("devices", parents=[common], help="list the paired key")

    revoke = commands.add_parser("revoke", parents=[common], help="remove the paired key")
    revoke.add_argument("key_id", nargs="?", default="", help="key id or its first characters")

    commands.add_parser(
        "encrypt", parents=[common], help="convert a plain database to an encrypted one"
    )

    export = commands.add_parser(
        "export",
        parents=[common],
        help="print stored days as CSV (date,metric,source,value) on standard output",
    )
    export.add_argument("--from", dest="first", type=day, metavar="YYYY-MM-DD", help="first date")
    export.add_argument("--to", dest="last", type=day, metavar="YYYY-MM-DD", help="last date")
    return parser


def key_source(args: argparse.Namespace) -> KeySource:
    if args.key_file is not None:
        return KeyFile(args.key_file, args.db)
    return Keychain() if sys.platform == "darwin" else NoKeySource()


def auth_path(args: argparse.Namespace) -> Path:
    return args.auth_db or args.db.with_name("health-harbor-auth.db")


def auth_store(args: argparse.Namespace) -> AuthStore:
    return AuthStore(auth_path(args))


def identity_source(args: argparse.Namespace) -> KeySource:
    """Where the secret behind the receiver's own keys is kept."""
    if args.key_file is not None:
        return KeyFile(
            args.key_file.with_name(args.key_file.name + ".identity"), args.db, (auth_path(args),)
        )
    if sys.platform == "darwin":
        return Keychain(prefix="identity-")
    return NoKeySource(
        "There is no place to keep the secret behind the receiver's own keys. This system has "
        "no keychain the receiver can use: pass --key-file PATH, a file outside the folders of "
        "the two databases. The secret is kept next to it, as PATH.identity."
    )


def allowed_metrics(args: argparse.Namespace) -> frozenset[str] | None:
    """The metric allowlist from the command line, or None when no option was given."""
    if not args.allow_metrics and args.allow_metrics_file is None:
        return None
    names = [name for group in args.allow_metrics for name in group.split(",")]
    if args.allow_metrics_file is not None:
        lines = args.allow_metrics_file.read_text(encoding="utf-8").splitlines()
        names += [line for line in lines if not line.strip().startswith("#")]
    chosen = frozenset(name.strip() for name in names if name.strip())
    unknown = sorted(chosen - METRICS.keys())
    if unknown:
        raise ValueError(f"not in the metric catalog: {', '.join(unknown)}")
    if not chosen:
        raise ValueError("the metric allowlist is empty, so every upload would be refused")
    return chosen


def serve(args: argparse.Namespace) -> int:
    if args.trusted_proxy_header and args.host not in LOOPBACK:
        print(
            "--trusted-proxy-header only makes sense on 127.0.0.1: on any other interface "
            "a client can reach the receiver without the proxy and set the header itself.",
            file=sys.stderr,
        )
        return 2
    if args.socket_timeout > args.request_timeout:
        print("--socket-timeout cannot be longer than --request-timeout.", file=sys.stderr)
        return 2
    try:
        allowed = allowed_metrics(args)
    except (OSError, ValueError) as error:
        print(f"Metric allowlist: {error}", file=sys.stderr)
        return 2
    if args.require_tailscale_login and args.host not in LOOPBACK:
        print(
            "--require-tailscale-login only makes sense on 127.0.0.1: on any other interface "
            "a client can reach the receiver without Tailscale Serve and set the header itself.",
            file=sys.stderr,
        )
        return 2
    if args.behind_proxy and args.host not in LOOPBACK:
        print(
            "--behind-proxy only makes sense on 127.0.0.1: on any other interface the "
            "connection to the receiver would be plain HTTP on that network.",
            file=sys.stderr,
        )
        return 2
    if os.environ.get(OLD_TOKEN_VARIABLE):
        print(f"Note: {OLD_TOKEN_VARIABLE} is set but no longer used. Remove it.", file=sys.stderr)

    auth = auth_store(args)
    auth.note_listening(*reachable_at(args))
    identities = identity_source(args)
    identity, created = load_identity(identities, auth.receiver_id)
    if created:
        print(f"Made the receiver's own keys. Their secret is in {identities.describe()}.")
    keys = key_source(args)
    storage = Storage(args.db, keys)
    if storage.format == FORMAT_PLAIN:
        print(
            "This database is not encrypted. To convert it, stop the receiver and run: "
            f"python3 -m health_harbor_receiver encrypt --db {args.db}"
        )
    else:
        print(f"Stored values are encrypted. The key is in {keys.describe()}.")
    server = ReceiverServer(
        (args.host, args.port),
        storage,
        auth,
        identity,
        args.max_age_days,
        tailscale_logins=args.require_tailscale_login,
        limits=Limits(
            rate_limit=args.rate_limit,
            failure_limit=args.failure_limit,
            request_timeout=args.request_timeout,
            socket_timeout=args.socket_timeout,
            max_connections=args.max_connections,
            max_connections_per_address=args.max_connections_per_address,
        ),
        allowed_metrics=allowed,
        trusted_proxy_header=args.trusted_proxy_header,
        tls=not args.behind_proxy,
    )
    if args.behind_proxy:
        print("Plain HTTP for a reverse proxy on this machine. The proxy must terminate TLS.")
    else:
        print(f"TLS 1.3 with the receiver's own key. Its fingerprint: {identity.tls_key_hash}")
        if hybrid_key_exchange_available():
            print(
                f"This OpenSSL version supports the post-quantum key exchange ({HYBRID_GROUP}). "
                "Whether a connection uses it is decided in each handshake."
            )
        else:
            print(
                f"Warning: the TLS library of this Python ({ssl.OPENSSL_VERSION}) does not "
                f"offer {HYBRID_GROUP}. The connection uses a classical key exchange; uploads "
                "are still encrypted with a post-quantum key inside it.",
                file=sys.stderr,
            )
    if not auth.devices():
        print("No device is paired yet. Uploads are refused until you run the pair command.")
    if allowed is not None:
        print(f"Accepting {len(allowed)} of {len(METRICS)} catalog metrics.")
    scheme = "http" if args.behind_proxy else "https"
    print(f"health-harbor receiver on {scheme}://{args.host}:{args.port}, database {args.db}")
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        server.server_close()
    return 0


def reachable_at(args: argparse.Namespace) -> tuple[str, str]:
    """The address a phone can use for a receiver started with these options, and the transport.

    Empty when the options do not say: behind a proxy, on this machine only, or on every interface.
    """
    if args.behind_proxy:
        return "", TRANSPORT_CA
    if args.host in LOOPBACK or args.host in WILDCARDS:
        return "", TRANSPORT_PINNED
    host = f"[{args.host}]" if ":" in args.host else args.host
    try:
        return checked_address(f"https://{host}:{args.port}"), TRANSPORT_PINNED
    except ValueError:
        return "", TRANSPORT_PINNED


def qr_for_pairing(args: argparse.Namespace, auth: AuthStore, code: str) -> tuple[str, str]:
    """The QR code as text and the address in it, or an empty code and the reason there is none."""
    recorded = auth.listening()
    public = args.public_certificate or (recorded is not None and recorded[1] == TRANSPORT_CA)
    transport = TRANSPORT_CA if public else TRANSPORT_PINNED
    address = args.address or (recorded[0] if recorded and not public else "")
    if not address:
        if recorded is None:
            return "", "start the receiver first, or pass --address URL"
        return "", "the receiver cannot name its own address: pass --address URL"
    tls_key_hash = ""
    if transport == TRANSPORT_PINNED:
        try:
            tls_key_hash = Identity(identity_source(args).load(auth.receiver_id)).tls_key_hash
        except KeyStoreError:
            return "", "the receiver's own keys could not be read: start the receiver first"
    try:
        link = pairing_link(address, code, transport, tls_key_hash)
        return qr.render(qr.encode(link.encode()), sys.stdout.isatty()), checked_address(address)
    except qr.TooLongError:
        return "", "the address is too long for a QR code"
    except ValueError as error:
        return "", f"the address {address} cannot be used: {error}"


def pair(args: argparse.Namespace) -> int:
    auth = auth_store(args)
    try:
        code = auth.start_pairing(time.time(), replace=args.replace)
    except AuthError:
        print(
            "A device is already paired. Run the devices command to see it. "
            "To let a new phone take its place, run pair again with --replace.",
            file=sys.stderr,
        )
        return 1
    print("Pairing code (type it into the app, Settings > Pair with receiver):")
    print()
    print(f"    {format_code(code)}")
    print()
    print(
        f"It works once and expires in {PAIRING_TTL // 60} minutes. The receiver must be running."
    )
    picture, detail = ("", "") if args.no_qr else qr_for_pairing(args, auth, code)
    if picture:
        print()
        print(f"Or scan this in the app (Settings > Scan QR code). It holds {detail}, the code")
        print("above and the fingerprint of the receiver's key. Show it to your own phone only.")
        print()
        print(picture)
        print()
    else:
        print("In the app enter the receiver address as https://<this computer>:<port>.")
        if detail:
            print(f"No QR code: {detail}.")
    if args.replace:
        print("The key that is paired now stays valid until the new phone completes pairing.")
    return 0


def devices(args: argparse.Namespace) -> int:
    paired = auth_store(args).devices()
    if not paired:
        print("No device is paired.")
    for device in paired:
        print(
            f"{device.key_id}  {device.name}  paired {device.paired_at}  "
            f"last seen {device.last_seen or 'never'}"
            + ("" if device.usable else "  paired before version 2: pair this phone again")
        )
    return 0


def revoke(args: argparse.Namespace) -> int:
    removed = auth_store(args).revoke(args.key_id)
    print(f"Removed {removed} paired key(s). Uploads signed with a removed key are refused.")
    return 0 if removed else 1


def encrypt(args: argparse.Namespace) -> int:
    keys = key_source(args)
    done = encrypt_database(args.db, keys)
    if done is None:
        print(f"{args.db} is encrypted already. Nothing was changed.")
        return EXIT_OK
    print(f"Encrypted {done.values} values of {done.days} days and checked each of them.")
    where = "A new key was saved in" if done.key_created else "The key is the one in"
    print(f"{where} {keys.describe()}. Without it the values cannot be read: keep a copy of it.")
    print(
        "The plain table is gone and the file was rebuilt. SQLite deleted its journal file "
        "without wiping it, and copies or backups made earlier still hold plain values."
    )
    return EXIT_OK


def number_text(value: float) -> str:
    """The shortest text that reads back as the same number: dot, fraction, never an exponent."""
    text = format(Decimal(repr(value)), "f")
    return text if "." in text else text + ".0"


def export(args: argparse.Namespace) -> int:
    """Only the CSV goes to standard output. Nothing is asked on standard input."""
    rows = Storage(args.db, key_source(args), readonly=True).read(args.first, args.last)
    # Written after every record opened, so a failure never leaves half a table behind.
    writer = csv.writer(sys.stdout, lineterminator="\n")
    writer.writerow(["date", "metric", "source", "value"])
    writer.writerows([row.date, row.metric, row.source, number_text(row.value)] for row in rows)
    return EXIT_OK


FAILURES: tuple[tuple[type[Exception], int], ...] = (
    (PrivateFolderError, EXIT_USAGE),
    (DatabaseMissingError, EXIT_NO_DATABASE),
    (KeyMissingError, EXIT_KEY),
    (WrongKeyError, EXIT_KEY),
    (KeyUnavailableError, EXIT_KEY_STORE),
    (KeyStoreError, EXIT_KEY_STORE),
    (RecordError, EXIT_DAMAGED),
    (StorageError, EXIT_FAILED),
    (sqlite3.Error, EXIT_FAILED),
)


def main(argv: list[str] | None = None) -> int:
    argv = list(sys.argv[1:] if argv is None else argv)
    # Older setups start the receiver without a command name.
    if argv and argv[0].startswith("-") and argv[0] not in ("-h", "--help"):
        argv.insert(0, "serve")
    args = build_parser().parse_args(argv)
    commands = {
        "serve": serve,
        "pair": pair,
        "devices": devices,
        "revoke": revoke,
        "encrypt": encrypt,
        "export": export,
    }
    try:
        return commands[args.command](args)
    except tuple(kind for kind, _ in FAILURES) as error:
        print(error, file=sys.stderr)
        return next(code for kind, code in FAILURES if isinstance(error, kind))


if __name__ == "__main__":
    sys.exit(main())
