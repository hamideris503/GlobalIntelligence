"""PostgreSQL test-lane helper (WP-30.18 / WP-30.19).

The only place where destructive test cleanup is executed. It refuses to run
unless it receives a validated :class:`PgTestGuard` for the same engine.

WP-30.19 adds a live identity check: before the first destructive statement the
helper proves, with read-only queries, that the connected server is the approved
disposable database (``current_database()``, server address, port, user,
version, transaction mode). The check runs once per process per target.
"""

from __future__ import annotations

from typing import Any

from sqlalchemy import text

from backend.database.pg_test_guard import (
    DestructiveTestTargetError,
    PgIdentity,
    PgTestGuard,
    verify_live_identity,
)

_verified: PgIdentity | None = None
_verified_key: tuple[str, str, int | None, str] | None = None


def reset_identity_cache() -> None:
    """Forget the verified identity (tests and per-process restart)."""
    global _verified, _verified_key
    _verified = None
    _verified_key = None


def verified_identity() -> PgIdentity | None:
    return _verified


def ensure_identity(
    *,
    guard: PgTestGuard | None,
    engine: Any,
    session_factory: Any,
) -> PgIdentity:
    """Verify the live target once; later calls return the cached identity."""
    global _verified, _verified_key
    if guard is None:
        raise DestructiveTestTargetError(
            "destructive PostgreSQL cleanup requires a validated PgTestGuard"
        )
    guard.require_cleanup(engine)
    if _verified is not None and _verified_key == guard.target.key:
        return _verified
    session = session_factory()
    try:
        identity = verify_live_identity(session, guard.target)
        session.rollback()
    finally:
        session.close()
    _verified = identity
    _verified_key = guard.target.key
    return identity


def clean_pg_tables(
    *,
    guard: PgTestGuard | None,
    engine: Any,
    tables: list[Any],
    session_factory: Any,
) -> None:
    """Delete every row of a disposable test database, after the guard passes.

    The guard runs **before** any trigger change, DELETE or commit. Without it the
    function raises and the database is untouched. A real PostgreSQL engine also
    passes the live identity check before the first ``ALTER``.
    """
    if guard is None:
        raise DestructiveTestTargetError(
            "destructive PostgreSQL cleanup requires a validated PgTestGuard"
        )
    guard.require_cleanup(engine)
    dialect = getattr(getattr(engine, "dialect", None), "name", "")
    if dialect == "postgresql":
        ensure_identity(guard=guard, engine=engine, session_factory=session_factory)

    session = session_factory()
    try:
        # WP-17 append-only triggers protect production; the test lane needs the
        # explicit test-only bypass. Triggers are re-enabled below.
        for table in tables:
            session.execute(text(f'ALTER TABLE "{table.name}" DISABLE TRIGGER USER'))
        for table in tables:
            session.execute(table.delete())
        session.commit()
    finally:
        for table in tables:
            session.execute(text(f'ALTER TABLE "{table.name}" ENABLE TRIGGER USER'))
        session.commit()
        session.close()


__all__ = ["clean_pg_tables", "ensure_identity", "reset_identity_cache", "verified_identity"]
