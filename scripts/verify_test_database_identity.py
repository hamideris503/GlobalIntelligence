"""Prove that TEST_DATABASE_URL points at the approved disposable database.

WP-30.19. Runs the WP-30.18 guard and one read-only identity probe before any
destructive test SQL. Prints only the safe descriptor (host, port, database,
server version, transaction mode). Never prints a user name or password.

Exit codes: 0 = approved, 1 = refused.
"""

from __future__ import annotations

import sys
from pathlib import Path

# Run from the repository root (CI) or from any directory.
_ROOT = Path(__file__).resolve().parents[1]
if str(_ROOT) not in sys.path:
    sys.path.insert(0, str(_ROOT))

from sqlalchemy import create_engine  # noqa: E402
from sqlalchemy.pool import NullPool  # noqa: E402

from backend.database.pg_test_guard import (  # noqa: E402
    DestructiveTestTargetError,
    PgTestGuard,
    verify_live_identity,
)


def main() -> int:
    try:
        guard = PgTestGuard.from_environment()
    except DestructiveTestTargetError as exc:
        print(f"REFUSED: {exc}", file=sys.stderr)
        return 1

    engine = create_engine(guard.target.url, poolclass=NullPool, connect_args={"connect_timeout": 10})
    try:
        with engine.connect() as connection:
            identity = verify_live_identity(connection, guard.target)
    except DestructiveTestTargetError as exc:
        print(f"REFUSED: {exc}", file=sys.stderr)
        return 1
    finally:
        engine.dispose()

    print(f"APPROVED destructive test target: {identity.descriptor}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
