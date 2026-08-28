"""Grant the support role to an existing user (operator tool).

There is deliberately no API endpoint for role changes in the beta; roles
are granted out of band by an operator:

    docker compose exec api python -m scripts.grant_support --handle alice
"""
from __future__ import annotations

import argparse
import os
import sys

import psycopg


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--handle", required=True)
    parser.add_argument("--database-url", default=os.environ.get("DATABASE_URL"))
    args = parser.parse_args()
    if not args.database_url:
        print("DATABASE_URL is not set", file=sys.stderr)
        return 2
    with psycopg.connect(args.database_url) as conn:
        row = conn.execute(
            "UPDATE users SET role = 'support' WHERE handle = %s RETURNING id",
            (args.handle,),
        ).fetchone()
        if row is None:
            print(f"no user with handle {args.handle!r}", file=sys.stderr)
            return 1
        # Invalidate is not needed: role is re-read from the session cache
        # within its short TTL; worst case the promotion takes effect within
        # SESSION_CACHE_TTL_SECONDS (default 300s).
    print(f"user {args.handle!r} is now support")
    return 0


if __name__ == "__main__":
    sys.exit(main())
