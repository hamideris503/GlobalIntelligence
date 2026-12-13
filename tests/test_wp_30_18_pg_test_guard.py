"""WP-30.18 — destructive PostgreSQL test guard and lane isolation tests.

Pure validation tests. No database connection, no network, no writes.
"""

from __future__ import annotations

from pathlib import Path

import pytest

from backend.database.pg_test_guard import (
    DEFAULT_PROTECTED_DATABASES,
    DEFAULT_PROTECTED_HOSTS,
    OPT_IN_ENV,
    TEST_DATABASE_ENV,
    DestructiveTestTargetError,
    PgTestGuard,
    destructive_tests_opted_in,
    engine_target_key,
    is_protected_target,
    protected_database_names,
    protected_hosts,
    require_opt_in,
    validate_test_database_url,
)
from tests._pg_lane import clean_pg_tables

VALID_URL = "postgresql+psycopg://tester:s3cret-pass@127.0.0.1:15433/gi_test_lane"
CI_URL = "postgresql+psycopg://tester:s3cret-pass@localhost:5432/gi_test_ci"
ROOT = Path(__file__).resolve().parents[1]


class FakeEngine:
    def __init__(self, url: str) -> None:
        self.url = url


class FakeTable:
    def __init__(self, name: str) -> None:
        self.name = name

    def delete(self) -> str:
        return f"DELETE:{self.name}"


class FakeSession:
    def __init__(self) -> None:
        self.calls: list[object] = []
        self.closed = False

    def execute(self, statement: object) -> None:
        self.calls.append(statement)

    def commit(self) -> None:
        self.calls.append("COMMIT")

    def close(self) -> None:
        self.closed = True
        self.calls.append("CLOSE")


@pytest.fixture(autouse=True)
def _isolated_guard_env(monkeypatch) -> None:
    for name in (
        TEST_DATABASE_ENV,
        OPT_IN_ENV,
        "TEST_PROTECTED_DATABASES",
        "TEST_PROTECTED_HOSTS",
        "POSTGRES_HOST",
        "POSTGRES_DB",
    ):
        monkeypatch.delenv(name, raising=False)


def _enable(monkeypatch) -> None:
    monkeypatch.setenv(OPT_IN_ENV, "1")


def _approve(monkeypatch) -> None:
    _enable(monkeypatch)
    monkeypatch.setenv(TEST_DATABASE_ENV, VALID_URL)


# ---------------------------------------------------------------------------
# 1. Missing configuration and no fallback
# ---------------------------------------------------------------------------


def test_missing_test_database_url_stops_the_lane() -> None:
    with pytest.raises(DestructiveTestTargetError, match=TEST_DATABASE_ENV):
        validate_test_database_url("")
    with pytest.raises(DestructiveTestTargetError, match=TEST_DATABASE_ENV):
        PgTestGuard.from_environment()


def test_no_fallback_to_database_url(monkeypatch) -> None:
    _enable(monkeypatch)
    monkeypatch.setenv(
        "DATABASE_URL", "postgresql+psycopg://tester:s3cret-pass@127.0.0.1:5432/globalintelligence"
    )
    with pytest.raises(DestructiveTestTargetError, match=TEST_DATABASE_ENV):
        PgTestGuard.from_environment()


def test_opt_in_is_required(monkeypatch) -> None:
    monkeypatch.setenv(TEST_DATABASE_ENV, VALID_URL)
    assert destructive_tests_opted_in() is False
    with pytest.raises(DestructiveTestTargetError, match=OPT_IN_ENV):
        PgTestGuard.from_environment()
    with pytest.raises(DestructiveTestTargetError, match=OPT_IN_ENV):
        require_opt_in()


# ---------------------------------------------------------------------------
# 2. Protected targets
# ---------------------------------------------------------------------------


def test_compose_postgres_host_is_rejected() -> None:
    with pytest.raises(DestructiveTestTargetError, match="host is protected"):
        validate_test_database_url(
            "postgresql+psycopg://tester:pw@gi_postgres:5432/gi_test_lane"
        )


def test_project_database_name_is_rejected() -> None:
    with pytest.raises(DestructiveTestTargetError, match="protected"):
        validate_test_database_url(
            "postgresql+psycopg://tester:pw@127.0.0.1:5432/globalintelligence"
        )


def test_system_postgres_database_is_rejected() -> None:
    with pytest.raises(DestructiveTestTargetError, match="protected"):
        validate_test_database_url("postgresql+psycopg://tester:pw@127.0.0.1:5432/postgres")


def test_protected_names_come_from_environment(monkeypatch) -> None:
    monkeypatch.setenv("POSTGRES_DB", "custom_live_db")
    assert "custom_live_db" in protected_database_names()
    with pytest.raises(DestructiveTestTargetError, match="protected"):
        validate_test_database_url(
            "postgresql+psycopg://tester:pw@127.0.0.1:5432/custom_live_db"
        )


def test_protected_hosts_come_from_environment(monkeypatch) -> None:
    monkeypatch.setenv("TEST_PROTECTED_HOSTS", "db-internal")
    assert "db-internal" in protected_hosts()
    with pytest.raises(DestructiveTestTargetError, match="host is protected"):
        validate_test_database_url(
            "postgresql+psycopg://tester:pw@db-internal:5432/gi_test_lane"
        )


def test_default_protected_sets_are_not_empty() -> None:
    assert "globalintelligence" in DEFAULT_PROTECTED_DATABASES
    assert "gi_postgres" in DEFAULT_PROTECTED_HOSTS
    assert is_protected_target("gi_postgres", "gi_test_lane") is True
    assert is_protected_target("127.0.0.1", "globalintelligence") is True
    assert is_protected_target("127.0.0.1", "gi_test_lane") is False


# ---------------------------------------------------------------------------
# 3. Ambiguous or wrong targets
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    "url",
    [
        "not-a-url",
        "postgresql://",
        "postgresql+psycopg://",
        "postgresql+psycopg://tester:pw@/gi_test_lane",
        "postgresql+psycopg://tester:pw@127.0.0.1:15433/",
    ],
)
def test_ambiguous_or_incomplete_url_is_rejected(url: str) -> None:
    with pytest.raises(DestructiveTestTargetError):
        validate_test_database_url(url)


@pytest.mark.parametrize(
    "url",
    [
        "sqlite:///dev.db",
        "mysql+pymysql://tester:pw@127.0.0.1:3306/gi_test_lane",
        "sqlite://",
    ],
)
def test_non_postgres_driver_is_rejected(url: str) -> None:
    with pytest.raises(DestructiveTestTargetError, match="PostgreSQL"):
        validate_test_database_url(url)


def test_remote_host_is_rejected() -> None:
    with pytest.raises(DestructiveTestTargetError, match="not local"):
        validate_test_database_url(
            "postgresql+psycopg://tester:pw@10.20.30.40:5432/gi_test_lane"
        )


def test_non_test_database_name_is_rejected() -> None:
    with pytest.raises(DestructiveTestTargetError, match="test-only"):
        validate_test_database_url(
            "postgresql+psycopg://tester:pw@127.0.0.1:5432/analytics"
        )


# ---------------------------------------------------------------------------
# 4. Environment cannot loosen the guard
# ---------------------------------------------------------------------------


def test_environment_change_cannot_bypass_the_guard(monkeypatch) -> None:
    _approve(monkeypatch)
    guard = PgTestGuard.from_environment()
    guard.require_cleanup(FakeEngine(VALID_URL))

    # The project database name is now the test target name: the guard must tighten.
    monkeypatch.setenv("POSTGRES_DB", "gi_test_lane")
    with pytest.raises(DestructiveTestTargetError, match="protected"):
        guard.require_cleanup(FakeEngine(VALID_URL))


def test_removing_opt_in_stops_later_cleanup(monkeypatch) -> None:
    _approve(monkeypatch)
    guard = PgTestGuard.from_environment()
    monkeypatch.delenv(OPT_IN_ENV)
    with pytest.raises(DestructiveTestTargetError, match=OPT_IN_ENV):
        guard.require_cleanup(FakeEngine(VALID_URL))


def test_switching_test_url_after_creation_does_not_change_target(monkeypatch) -> None:
    _approve(monkeypatch)
    guard = PgTestGuard.from_environment()
    monkeypatch.setenv(
        TEST_DATABASE_ENV, "postgresql+psycopg://tester:pw@127.0.0.1:5432/gi_test_other"
    )
    with pytest.raises(DestructiveTestTargetError, match="does not match"):
        guard.require_cleanup(FakeEngine(
            "postgresql+psycopg://tester:pw@127.0.0.1:5432/gi_test_other"
        ))


# ---------------------------------------------------------------------------
# 5. Engine identity
# ---------------------------------------------------------------------------


def test_engine_identity_must_match_the_approved_target(monkeypatch) -> None:
    _approve(monkeypatch)
    guard = PgTestGuard.from_environment()
    with pytest.raises(DestructiveTestTargetError, match="does not match"):
        guard.require_cleanup(FakeEngine(CI_URL))


def test_engine_without_a_usable_url_is_rejected(monkeypatch) -> None:
    _approve(monkeypatch)
    guard = PgTestGuard.from_environment()
    with pytest.raises(DestructiveTestTargetError, match="cannot read"):
        guard.require_cleanup(FakeEngine(""))
    assert engine_target_key(object()) is None


def test_matching_engine_is_accepted(monkeypatch) -> None:
    _approve(monkeypatch)
    guard = PgTestGuard.from_environment()
    guard.require_cleanup(FakeEngine(VALID_URL))
    assert engine_target_key(FakeEngine(VALID_URL)) == guard.target.key


# ---------------------------------------------------------------------------
# 6. Valid targets
# ---------------------------------------------------------------------------


def test_valid_separate_test_database_is_accepted(monkeypatch) -> None:
    _approve(monkeypatch)
    target = validate_test_database_url(VALID_URL)
    assert target.host == "127.0.0.1"
    assert target.port == 15433
    assert target.database == "gi_test_lane"
    assert PgTestGuard.from_environment().target == target


def test_ci_style_configuration_is_accepted(monkeypatch) -> None:
    _enable(monkeypatch)
    monkeypatch.setenv(TEST_DATABASE_ENV, CI_URL)
    guard = PgTestGuard.from_environment()
    assert guard.target.database == "gi_test_ci"
    assert guard.target.key == ("postgresql", "localhost", 5432, "gi_test_ci")


@pytest.mark.parametrize(
    "database",
    ["gi_test", "gi_test_ci", "test_lane", "analytics_test"],
)
def test_allowed_test_name_patterns(database: str) -> None:
    target = validate_test_database_url(
        f"postgresql+psycopg://tester:pw@127.0.0.1:5432/{database}"
    )
    assert target.database == database


# ---------------------------------------------------------------------------
# 7. Secrets and description
# ---------------------------------------------------------------------------


def test_errors_do_not_leak_credentials(monkeypatch) -> None:
    _enable(monkeypatch)
    secret = "s3cret-pass"
    with pytest.raises(DestructiveTestTargetError) as info:
        validate_test_database_url(
            f"postgresql+psycopg://tester:{secret}@127.0.0.1:5432/globalintelligence"
        )
    message = str(info.value)
    assert secret not in message
    assert "tester" not in message
    assert "postgresql+psycopg://" not in message


def test_engine_mismatch_error_does_not_leak_credentials(monkeypatch) -> None:
    _approve(monkeypatch)
    guard = PgTestGuard.from_environment()
    with pytest.raises(DestructiveTestTargetError) as info:
        guard.require_cleanup(
            FakeEngine("postgresql+psycopg://tester:s3cret-pass@127.0.0.1:5432/other_test")
        )
    assert "s3cret-pass" not in str(info.value)


def test_descriptor_has_no_credentials(monkeypatch) -> None:
    _approve(monkeypatch)
    guard = PgTestGuard.from_environment()
    assert "s3cret-pass" not in guard.descriptor
    assert guard.descriptor == "postgresql+psycopg://127.0.0.1:15433/gi_test_lane"


# ---------------------------------------------------------------------------
# 8. Cleanup helper cannot run unguarded
# ---------------------------------------------------------------------------


def test_cleanup_without_guard_runs_no_sql() -> None:
    table = FakeTable("hypotheses")
    created: list[FakeSession] = []

    def factory() -> FakeSession:
        session = FakeSession()
        created.append(session)
        return session

    with pytest.raises(DestructiveTestTargetError, match="PgTestGuard"):
        clean_pg_tables(
            guard=None,
            engine=FakeEngine(VALID_URL),
            tables=[table],
            session_factory=factory,
        )
    assert created == []


def test_cleanup_without_opt_in_runs_no_sql(monkeypatch) -> None:
    monkeypatch.setenv(TEST_DATABASE_ENV, VALID_URL)
    target = validate_test_database_url(VALID_URL)
    guard = PgTestGuard(target=target)
    table = FakeTable("hypotheses")
    created: list[FakeSession] = []

    def factory() -> FakeSession:
        session = FakeSession()
        created.append(session)
        return session

    with pytest.raises(DestructiveTestTargetError, match=OPT_IN_ENV):
        clean_pg_tables(
            guard=guard,
            engine=FakeEngine(VALID_URL),
            tables=[table],
            session_factory=factory,
        )
    assert created == []


def test_guarded_cleanup_deletes_after_the_guard(monkeypatch) -> None:
    _approve(monkeypatch)
    guard = PgTestGuard.from_environment()
    tables = [FakeTable("hypotheses"), FakeTable("claims")]
    created: list[FakeSession] = []

    def factory() -> FakeSession:
        session = FakeSession()
        created.append(session)
        return session

    clean_pg_tables(
        guard=guard,
        engine=FakeEngine(VALID_URL),
        tables=tables,
        session_factory=factory,
    )
    assert len(created) == 1
    calls = created[0].calls
    assert calls[0] is not None
    assert "DELETE:hypotheses" in calls
    assert "DELETE:claims" in calls
    assert calls.count("COMMIT") == 2
    assert created[0].closed is True


def test_cleanup_refuses_a_different_engine(monkeypatch) -> None:
    _approve(monkeypatch)
    guard = PgTestGuard.from_environment()
    created: list[FakeSession] = []

    def factory() -> FakeSession:
        session = FakeSession()
        created.append(session)
        return session

    with pytest.raises(DestructiveTestTargetError, match="does not match"):
        clean_pg_tables(
            guard=guard,
            engine=FakeEngine(CI_URL),
            tables=[FakeTable("hypotheses")],
            session_factory=factory,
        )
    assert created == []


# ---------------------------------------------------------------------------
# 9. Read-only path stays separate
# ---------------------------------------------------------------------------


def test_read_only_reader_is_not_destructive_mode() -> None:
    from domains.graph.causal_hypothesis_postgres_reader import (
        READ_ONLY_OPTIONS,
        create_readonly_engine,
    )

    engine = create_readonly_engine("postgresql+psycopg://u:p@127.0.0.1:1/gi_test_lane")
    try:
        assert "default_transaction_read_only=on" in READ_ONLY_OPTIONS
        assert engine.pool.__class__.__name__ == "NullPool"
    finally:
        engine.dispose()
    # Destructive mode needs its own opt-in, independent of the read-only path.
    with pytest.raises(DestructiveTestTargetError, match=OPT_IN_ENV):
        require_opt_in()


def test_destructive_guard_does_not_authorise_read_only_proof() -> None:
    # A valid destructive target is still just a target; the guard never proves
    # read-only and never replaces prove_read_only().
    target = validate_test_database_url(VALID_URL)
    assert not hasattr(target, "proven")
    assert not hasattr(PgTestGuard(target=target), "prove_read_only")


# ---------------------------------------------------------------------------
# 10. Harness wiring
# ---------------------------------------------------------------------------


def test_conftest_uses_the_guard_and_no_fallback() -> None:
    source = (ROOT / "tests" / "conftest.py").read_text(encoding="utf-8")
    assert "TEST_DATABASE_URL" in source
    assert "clean_pg_tables" in source
    assert "PgTestGuard.from_environment()" in source
    assert "There is no fallback" in source


def test_cleanup_helper_calls_the_guard_before_delete() -> None:
    source = (ROOT / "tests" / "_pg_lane.py").read_text(encoding="utf-8")
    guard_at = source.index("guard.require_cleanup(engine)")
    delete_at = source.index("table.delete()")
    assert guard_at < delete_at
