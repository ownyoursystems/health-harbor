"""Command line entry.

python3 -m health_harbor_receiver serve   --db PATH   run the receiver
python3 -m health_harbor_receiver pair    --db PATH   show a one-time code for a new phone
python3 -m health_harbor_receiver devices --db PATH   list the paired key
python3 -m health_harbor_receiver revoke  --db PATH   remove the paired key
"""

import argparse
import os
import sys
import time
from pathlib import Path

from .auth import PAIRING_TTL, AuthError, AuthStore, format_code
from .server import ReceiverServer
from .storage import Storage
from .validation import DEFAULT_MAX_AGE_DAYS

LOOPBACK = ("127.0.0.1", "::1", "localhost")
OLD_TOKEN_VARIABLE = "HEALTH_HARBOR_TOKEN"  # noqa: S105 (name of a variable that is no longer read)


def build_parser() -> argparse.ArgumentParser:
    common = argparse.ArgumentParser(add_help=False)
    common.add_argument("--db", type=Path, required=True, help="path to the health SQLite file")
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

    pair = commands.add_parser("pair", parents=[common], help="show a one-time pairing code")
    pair.add_argument(
        "--replace",
        action="store_true",
        help="allow the new phone to replace the key that is paired now",
    )

    commands.add_parser("devices", parents=[common], help="list the paired key")

    revoke = commands.add_parser("revoke", parents=[common], help="remove the paired key")
    revoke.add_argument("key_id", nargs="?", default="", help="key id or its first characters")
    return parser


def auth_store(args: argparse.Namespace) -> AuthStore:
    return AuthStore(args.auth_db or args.db.with_name("health-harbor-auth.db"))


def serve(args: argparse.Namespace) -> int:
    if args.require_tailscale_login and args.host not in LOOPBACK:
        print(
            "--require-tailscale-login only makes sense on 127.0.0.1: on any other interface "
            "a client can reach the receiver without Tailscale Serve and set the header itself.",
            file=sys.stderr,
        )
        return 2
    if os.environ.get(OLD_TOKEN_VARIABLE):
        print(f"Note: {OLD_TOKEN_VARIABLE} is set but no longer used. Remove it.", file=sys.stderr)

    auth = auth_store(args)
    server = ReceiverServer(
        (args.host, args.port),
        Storage(args.db),
        auth,
        args.max_age_days,
        tailscale_logins=args.require_tailscale_login,
    )
    if args.host not in LOOPBACK:
        print(
            f"Warning: listening on {args.host}. Plain HTTP is readable on that network; "
            "use it only inside an encrypted tunnel.",
            file=sys.stderr,
        )
    if not auth.devices():
        print("No device is paired yet. Uploads are refused until you run the pair command.")
    print(f"health-harbor receiver on http://{args.host}:{args.port}, database {args.db}")
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        server.server_close()
    return 0


def pair(args: argparse.Namespace) -> int:
    try:
        code = auth_store(args).start_pairing(time.time(), replace=args.replace)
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
        )
    return 0


def revoke(args: argparse.Namespace) -> int:
    removed = auth_store(args).revoke(args.key_id)
    print(f"Removed {removed} paired key(s). Uploads signed with a removed key are refused.")
    return 0 if removed else 1


def main(argv: list[str] | None = None) -> int:
    argv = list(sys.argv[1:] if argv is None else argv)
    # Older setups start the receiver without a command name.
    if argv and argv[0].startswith("-") and argv[0] not in ("-h", "--help"):
        argv.insert(0, "serve")
    args = build_parser().parse_args(argv)
    return {"serve": serve, "pair": pair, "devices": devices, "revoke": revoke}[args.command](args)


if __name__ == "__main__":
    sys.exit(main())
