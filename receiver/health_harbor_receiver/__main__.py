"""Command line entry: python3 -m health_harbor_receiver --db PATH"""

import argparse
import os
import sys
from pathlib import Path

from .server import MIN_TOKEN_LENGTH, ReceiverServer
from .storage import Storage
from .validation import DEFAULT_MAX_AGE_DAYS

TOKEN_VARIABLE = "HEALTH_HARBOR_TOKEN"  # noqa: S105 (name of the variable, not a secret)


def main() -> int:
    parser = argparse.ArgumentParser(
        prog="health_harbor_receiver",
        description="Receive daily health aggregates and store them in SQLite.",
    )
    parser.add_argument("--db", type=Path, required=True, help="path to the SQLite file")
    parser.add_argument(
        "--host",
        default="127.0.0.1",
        help="interface to bind to; the default accepts connections from this machine only",
    )
    parser.add_argument("--port", type=int, default=8787)
    parser.add_argument(
        "--max-age-days",
        type=int,
        default=DEFAULT_MAX_AGE_DAYS,
        help="reject dates older than this many days",
    )
    args = parser.parse_args()

    token = os.environ.get(TOKEN_VARIABLE, "")
    if len(token) < MIN_TOKEN_LENGTH:
        print(
            f"Set {TOKEN_VARIABLE} to a random string of at least {MIN_TOKEN_LENGTH} characters.",
            file=sys.stderr,
        )
        return 2

    server = ReceiverServer((args.host, args.port), Storage(args.db), token, args.max_age_days)
    if args.host not in ("127.0.0.1", "::1", "localhost"):
        print(
            f"Warning: listening on {args.host}. Plain HTTP is readable on that network; "
            "use it only inside an encrypted tunnel.",
            file=sys.stderr,
        )
    print(f"health-harbor receiver on http://{args.host}:{args.port}, database {args.db}")
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        server.server_close()
    return 0


if __name__ == "__main__":
    sys.exit(main())
