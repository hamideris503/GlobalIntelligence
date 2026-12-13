"""Destructive PostgreSQL test guard (WP-30.18).

The test suite may clean tables. That is destructive. This module is the single
authority that decides whether a PostgreSQL target may receive destructive test
SQL.

Rules:

- The test target comes from ``TEST_DATABASE_URL`` only. There is **no** fallback
  to ``DATABASE_URL`` or to any production setting.
- Destructive tests need an explicit opt-in: ``ALLOW_DESTRUCTIVE_PG_TESTS=1``.
- The target must be PostgreSQL, local, and named like a test database
  (``gi_test_*``, ``test*`` or ``*_test``).
- Known live targets are refused: the project database name, the compose service
  hosts (``gi_postgres``, ``postgres``, ``gi_staging_postgres``) and the system
  ``postgres`` database. The protected list is read from the environment and the
  settings, not hardcoded to one name.
- Every cleanup re-validates the stored target and the opt-in flag, and compares
  the engine URL with the approved target. A changed environment can only make
  the guard stricter, never looser.
- Error messages never contain a user name, password or full URL.

This module never opens a connection and never writes. It is pure validation.
"""

from __future__ import annotations

import ipaddress
import os
import re
from dataclasses import dataclass

from sqlalchemy import text
from sqlalchemy.engine import make_url

TEST_DATABASE_ENV = "TEST_DATABASE_URL"
OPT_IN_ENV = "ALLOW_DESTRUCTIVE_PG_TESTS"
PROTECTED_DATABASES_ENV = "TEST_PROTECTED_DATABASES"
PROTECTED_HOSTS_ENV = "TEST_PROTECTED_HOSTS"

POSTGRES_SCHEMES = ("postgresql", "postgres")

#: Hosts that may host a disposable test database.
LOCAL_HOSTS = frozenset({"127.0.0.1", "localhost", "::1"})

#: Live database names that must never receive destructive test SQL.
DEFAULT_PROTECTED_DATABASES = frozenset(
    {"globalintelligence", "postgres", "template0", "template1", "production", "prod"}
)

#: Live database hosts (compose services and staging).
DEFAULT_PROTECTED_HOSTS = frozenset(
    {"gi_postgres", "postgres", "gi_staging_postgres", "db"}
)

#: A test database name must be recognisable as test-only.
TEST_DATABASE_NAME_RE = re.compile(r"^(gi_test[a-z0-9_]*|test[a-z0-9_]*|[a-z0-9_]+_test)$")

_TRUTHY = {"1", "true", "yes", "on"}


class DestructiveTestTargetError(RuntimeError):
    """Raised when a destructive PostgreSQL test target is not provably safe."""


@dataclass(frozen=True)
class PgTestTarget:
    """A validated, disposable PostgreSQL test target. Never printed with secrets."""

    drivername: str
    host: str
    port: int | None
    database: str
    url: str

    @property
    def key(self) -> tuple[str, str, int | None, str]:
        return (self.drivername.split("+", 1)[0], self.host, self.port, self.database)

    @property
    def descriptor(self) -> str:
        """Safe description for logs and errors: no user, no password."""
        return f"{self.drivername}://{self.host}:{self.port}/{self.database}"


def _truthy(value: str | None) -> bool:
    return (value or "").strip().lower() in _TRUTHY


def destructive_tests_opted_in() -> bool:
    return _truthy(os.environ.get(OPT_IN_ENV))


def require_opt_in() -> None:
    if not destructive_tests_opted_in():
        raise DestructiveTestTargetError(
            f"destructive PostgreSQL tests require {OPT_IN_ENV}=1 (opt-in, fail-closed)"
        )


def _env_list(name: str) -> set[str]:
    raw = os.environ.get(name, "")
    return {item.strip().lower() for item in raw.split(",") if item.strip()}


def _settings_postgres() -> tuple[str | None, str | None]:
    """Read the configured project database name/host without failing imports."""
    try:
        from backend.core.config import get_settings

        settings = get_settings()
        return (
            str(getattr(settings, "postgres_db", "") or "").lower() or None,
            str(getattr(settings, "postgres_host", "") or "").lower() or None,
        )
    except Exception:  # noqa: BLE001 — guard must work without settings
        return None, None


def protected_database_names() -> frozenset[str]:
    names = set(DEFAULT_PROTECTED_DATABASES)
    names |= _env_list(PROTECTED_DATABASES_ENV)
    env_db = os.environ.get("POSTGRES_DB", "").strip().lower()
    if env_db:
        names.add(env_db)
    settings_db, _ = _settings_postgres()
    if settings_db:
        names.add(settings_db)
    ambient = os.environ.get("DATABASE_URL", "").strip()
    if ambient:
        try:
            url = make_url(ambient)
            if (url.drivername or "").lower().startswith(POSTGRES_SCHEMES) and url.database:
                names.add(str(url.database).lower())
        except Exception:  # noqa: BLE001 — an unparsable ambient URL adds nothing
            pass
    return frozenset(names)


def protected_hosts() -> frozenset[str]:
    hosts = set(DEFAULT_PROTECTED_HOSTS)
    hosts |= _env_list(PROTECTED_HOSTS_ENV)
    env_host = os.environ.get("POSTGRES_HOST", "").strip().lower()
    if env_host and env_host not in LOCAL_HOSTS:
        hosts.add(env_host)
    _, settings_host = _settings_postgres()
    if settings_host and settings_host not in LOCAL_HOSTS:
        hosts.add(settings_host)
    # Local hosts are never protected: destructive tests are only ever allowed
    # on 127.0.0.1/localhost/::1, so protecting them would make the lane unusable.
    hosts -= set(LOCAL_HOSTS)
    return frozenset(hosts)


def is_protected_target(host: str, database: str) -> bool:
    return host.strip().lower() in protected_hosts() or (
        database.strip().lower() in protected_database_names()
    )


def validate_test_database_url(raw: str | None) -> PgTestTarget:
    """Validate an explicit test database URL. Raises on any doubt (fail-closed)."""
    text = (raw or "").strip()
    if not text:
        raise DestructiveTestTargetError(
            f"{TEST_DATABASE_ENV} is not set; destructive PostgreSQL tests are disabled"
        )
    try:
        url = make_url(text)
    except Exception as exc:  # noqa: BLE001 — never echo the URL
        raise DestructiveTestTargetError(
            f"{TEST_DATABASE_ENV} is not a valid database URL"
        ) from exc

    drivername = (url.drivername or "").lower()
    if not drivername.startswith(POSTGRES_SCHEMES):
        raise DestructiveTestTargetError(
            f"{TEST_DATABASE_ENV} must be a PostgreSQL URL (driver is not PostgreSQL)"
        )
    host = (url.host or "").strip().lower()
    database = (url.database or "").strip().lower()
    if not host or not database:
        raise DestructiveTestTargetError(
            f"{TEST_DATABASE_ENV} must name an explicit host and database"
        )
    if host in protected_hosts():
        raise DestructiveTestTargetError(f"test database host is protected: {host!r}")
    if host not in LOCAL_HOSTS:
        raise DestructiveTestTargetError(
            f"test database host is not local: {host!r} (only 127.0.0.1/localhost/::1)"
        )
    if database in protected_database_names():
        raise DestructiveTestTargetError(
            f"test database name is protected: {database!r}"
        )
    if not TEST_DATABASE_NAME_RE.match(database):
        raise DestructiveTestTargetError(
            "test database name is not test-only; use gi_test_*, test* or *_test"
        )

    return PgTestTarget(
        drivername=drivername,
        host=host,
        port=url.port,
        database=database,
        url=text,
    )


def engine_target_key(engine: object) -> tuple[str, str, int | None, str] | None:
    """Key of an engine URL, or None when it cannot be parsed."""
    try:
        url = make_url(str(getattr(engine, "url", "") or ""))
    except Exception:  # noqa: BLE001
        return None
    drivername = (url.drivername or "").lower()
    host = (url.host or "").strip().lower()
    database = (url.database or "").strip().lower()
    if not drivername or not host or not database:
        return None
    return (drivername.split("+", 1)[0], host, url.port, database)


#: Read-only identity probe. It runs before the first destructive statement.
IDENTITY_SQL = (
    "SELECT current_database() AS database_name, current_user AS user_name, "
    "COALESCE(inet_server_addr()::text, '') AS server_addr, "
    "COALESCE(inet_server_port(), 0) AS server_port, "
    "current_setting('transaction_read_only') AS transaction_read_only, "
    "current_setting('server_version') AS server_version"
)


@dataclass(frozen=True)
class PgIdentity:
    """What the server says about itself. Safe to log: no credential."""

    database: str
    user: str
    server_addr: str
    server_port: int
    transaction_read_only: str
    server_version: str

    @property
    def descriptor(self) -> str:
        where = self.server_addr or "local"
        return (
            f"{self.database}@{where}:{self.server_port} "
            f"(PostgreSQL {self.server_version}, transaction_read_only={self.transaction_read_only})"
        )


def _normalize_addr(addr: str) -> str:
    text = (addr or "").strip().lower()
    if "/" in text:
        text = text.split("/", 1)[0]
    return text


def _is_loopback(addr: str) -> bool:
    try:
        return ipaddress.ip_address(_normalize_addr(addr)).is_loopback
    except ValueError:
        return False


def _is_private(addr: str) -> bool:
    """True for RFC1918 / link-local addresses used by containerised CI services."""
    try:
        ip = ipaddress.ip_address(_normalize_addr(addr))
        return ip.is_private and not ip.is_loopback
    except ValueError:
        return False


def verify_live_identity(connection: object, target: PgTestTarget) -> PgIdentity:
    """Prove that the live server is the approved disposable target.

    ``connection`` is any SQLAlchemy connection or session. This function only
    reads. A mismatch raises ``DestructiveTestTargetError`` with no credential in
    the message.
    """
    row = connection.execute(text(IDENTITY_SQL)).mappings().one()  # type: ignore[attr-defined]
    identity = PgIdentity(
        database=str(row["database_name"] or "").strip().lower(),
        user=str(row["user_name"] or "").strip(),
        server_addr=str(row["server_addr"] or "").strip().lower(),
        server_port=int(row["server_port"] or 0),
        transaction_read_only=str(row["transaction_read_only"] or "").strip().lower(),
        server_version=str(row["server_version"] or "").strip(),
    )
    if identity.database != target.database:
        raise DestructiveTestTargetError(
            "connected database does not match the approved test database "
            f"(connected {identity.database!r}, approved {target.database!r})"
        )
    if identity.server_addr and not (
        _is_loopback(identity.server_addr) or _is_private(identity.server_addr)
    ):
        raise DestructiveTestTargetError(
            f"connected server address is not local: {identity.server_addr!r}; "
            "refusing destructive test cleanup"
        )
    if identity.server_port and target.port and identity.server_port != target.port:
        raise DestructiveTestTargetError(
            "connected server port does not match the approved test database"
        )
    if identity.transaction_read_only in {"on", "true", "yes"}:
        raise DestructiveTestTargetError(
            "connected session is read-only; the destructive lane needs a read-write "
            "disposable database (the read-only lane must not be reused)"
        )
    if not identity.server_version:
        raise DestructiveTestTargetError("cannot read the PostgreSQL server version")
    if not identity.user:
        raise DestructiveTestTargetError("cannot read current_user for the test database")
    return identity


@dataclass(frozen=True)
class PgTestGuard:
    """Approved destructive test target. Re-checked before every cleanup."""

    target: PgTestTarget

    @classmethod
    def from_environment(cls) -> PgTestGuard:
        """Build the guard from ``TEST_DATABASE_URL`` and the opt-in flag."""
        target = validate_test_database_url(os.environ.get(TEST_DATABASE_ENV, ""))
        require_opt_in()
        return cls(target=target)

    def require_cleanup(self, engine: object | None = None) -> None:
        """Re-validate everything, then allow one destructive cleanup."""
        require_opt_in()
        # Re-validate the stored URL: a changed environment can only tighten.
        validate_test_database_url(self.target.url)
        if engine is not None:
            actual = engine_target_key(engine)
            if actual is None:
                raise DestructiveTestTargetError(
                    "cannot read the engine database URL; refusing destructive cleanup"
                )
            if actual != self.target.key:
                raise DestructiveTestTargetError(
                    "engine target does not match the approved test database"
                )

    @property
    def descriptor(self) -> str:
        return self.target.descriptor


__all__ = [
    "DEFAULT_PROTECTED_DATABASES",
    "DEFAULT_PROTECTED_HOSTS",
    "DestructiveTestTargetError",
    "LOCAL_HOSTS",
    "OPT_IN_ENV",
    "IDENTITY_SQL",
    "PgIdentity",
    "PgTestGuard",
    "PgTestTarget",
    "TEST_DATABASE_ENV",
    "TEST_DATABASE_NAME_RE",
    "destructive_tests_opted_in",
    "engine_target_key",
    "is_protected_target",
    "protected_database_names",
    "protected_hosts",
    "require_opt_in",
    "validate_test_database_url",
    "verify_live_identity",
]
