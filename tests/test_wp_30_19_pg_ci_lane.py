"""WP-30.19 — disposable CI PostgreSQL lane: identity, reporting, workflow.

Pure tests. No PostgreSQL connection: the identity check is driven by a fake
session, and the workflow is checked as text.
"""

from __future__ import annotations

import importlib.util
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest

from backend.database.pg_test_guard import (
    IDENTITY_SQL,
    DestructiveTestTargetError,
    validate_test_database_url,
    verify_live_identity,
)
from tests._pg_lane import (
    clean_pg_tables,
    ensure_identity,
    reset_identity_cache,
    verified_identity,
)

ROOT = Path(__file__).resolve().parents[1]
CI_WORKFLOW = (ROOT / ".github" / "workflows" / "ci.yml").read_text(encoding="utf-8")
PG_WORKFLOW = (ROOT / ".github" / "workflows" / "pg-destructive-lane.yml").read_text(encoding="utf-8")
WORKFLOW = PG_WORKFLOW

TARGET = validate_test_database_url(
    "postgresql+psycopg://tester:pw@127.0.0.1:5433/gi_test_ci"
)


class FakeMappings:
    def __init__(self, row: dict) -> None:
        self._row = row

    def one(self) -> dict:
        return self._row


class FakeResult:
    def __init__(self, row: dict) -> None:
        self._row = row

    def mappings(self) -> FakeMappings:
        return FakeMappings(self._row)


def identity_row(**overrides) -> dict:
    row = {
        "database_name": "gi_test_ci",
        "user_name": "gi_user",
        "server_addr": "127.0.0.1",
        "server_port": 5433,
        "transaction_read_only": "off",
        "server_version": "16.16",
    }
    row.update(overrides)
    return row


class FakeSession:
    def __init__(self, row: dict | None = None) -> None:
        self.row = row if row is not None else identity_row()
        self.calls: list[str] = []
        self.rolled_back = False

    def execute(self, statement):
        sql = str(statement)
        self.calls.append(sql)
        return FakeResult(self.row)

    def commit(self) -> None:
        self.calls.append("COMMIT")

    def rollback(self) -> None:
        self.rolled_back = True

    def close(self) -> None:
        self.calls.append("CLOSE")


class FakeEngine:
    def __init__(self, url: str = str(TARGET.url)) -> None:
        self.url = url


class PgDialectEngine(FakeEngine):
    dialect = SimpleNamespace(name="postgresql")


def session_factory(row: dict | None = None):
    sessions: list[FakeSession] = []

    def factory() -> FakeSession:
        session = FakeSession(row)
        sessions.append(session)
        return session

    factory.sessions = sessions  # type: ignore[attr-defined]
    return factory


@pytest.fixture(autouse=True)
def _clean_lane_state(monkeypatch) -> None:
    reset_identity_cache()
    for name in ("TEST_DATABASE_URL", "ALLOW_DESTRUCTIVE_PG_TESTS", "DATABASE_URL", "POSTGRES_DB"):
        monkeypatch.delenv(name, raising=False)


def _approve(monkeypatch) -> None:
    monkeypatch.setenv("TEST_DATABASE_URL", str(TARGET.url))
    monkeypatch.setenv("ALLOW_DESTRUCTIVE_PG_TESTS", "1")


# ---------------------------------------------------------------------------
# Identity proof
# ---------------------------------------------------------------------------


def test_identity_accepts_the_disposable_target() -> None:
    identity = verify_live_identity(FakeSession(), TARGET)
    assert identity.database == "gi_test_ci"
    assert identity.server_addr == "127.0.0.1"
    assert identity.server_port == 5433
    assert "tester" not in identity.descriptor
    assert "pw" not in identity.descriptor


def test_identity_query_is_read_only() -> None:
    assert "current_database()" in IDENTITY_SQL
    assert "current_user" in IDENTITY_SQL
    assert "inet_server_addr()" in IDENTITY_SQL
    assert "transaction_read_only" in IDENTITY_SQL
    assert "server_version" in IDENTITY_SQL
    assert "DELETE" not in IDENTITY_SQL.upper()
    assert "ALTER" not in IDENTITY_SQL.upper()


def test_identity_rejects_a_different_database() -> None:
    with pytest.raises(DestructiveTestTargetError, match="does not match"):
        verify_live_identity(FakeSession(identity_row(database_name="globalintelligence")), TARGET)


def test_identity_rejects_a_non_local_server() -> None:
    with pytest.raises(DestructiveTestTargetError, match="not local"):
        verify_live_identity(FakeSession(identity_row(server_addr="10.1.2.3")), TARGET)


def test_identity_rejects_a_different_port() -> None:
    with pytest.raises(DestructiveTestTargetError, match="port"):
        verify_live_identity(FakeSession(identity_row(server_port=5432)), TARGET)


def test_identity_rejects_a_read_only_session() -> None:
    with pytest.raises(DestructiveTestTargetError, match="read-only"):
        verify_live_identity(FakeSession(identity_row(transaction_read_only="on")), TARGET)


def test_identity_rejects_a_missing_version() -> None:
    with pytest.raises(DestructiveTestTargetError, match="server version"):
        verify_live_identity(FakeSession(identity_row(server_version="")), TARGET)


def test_identity_error_has_no_credential() -> None:
    with pytest.raises(DestructiveTestTargetError) as info:
        verify_live_identity(FakeSession(identity_row(database_name="globalintelligence")), TARGET)
    assert "tester" not in str(info.value)
    assert "pw" not in str(info.value)


def test_identity_is_checked_once_and_cached(monkeypatch) -> None:
    _approve(monkeypatch)
    factory = session_factory()
    engine = PgDialectEngine()
    guard = ensure_identity(guard=_guard(), engine=engine, session_factory=factory)
    second = ensure_identity(guard=_guard(), engine=engine, session_factory=factory)
    assert guard == second
    assert len(factory.sessions) == 1
    assert factory.sessions[0].rolled_back is True
    assert verified_identity() is not None


def test_identity_cache_resets() -> None:
    reset_identity_cache()
    assert verified_identity() is None


def _guard():
    from backend.database.pg_test_guard import PgTestGuard

    return PgTestGuard(target=TARGET)


# ---------------------------------------------------------------------------
# Guard before the first destructive statement
# ---------------------------------------------------------------------------


class RecordingSession(FakeSession):
    def execute(self, statement):
        sql = str(statement)
        self.calls.append(sql)
        if "current_database()" in sql:
            return FakeResult(self.row)
        return SimpleNamespace(rowcount=0)


class StatementTable:
    name = "hypotheses"

    def delete(self):
        return "DELETE_STATEMENT"


def test_guard_and_identity_run_before_the_first_alter(monkeypatch) -> None:
    _approve(monkeypatch)
    recording: list[RecordingSession] = []

    def rec_factory() -> RecordingSession:
        session = RecordingSession()
        recording.append(session)
        return session

    clean_pg_tables(
        guard=_guard(),
        engine=PgDialectEngine(),
        tables=[StatementTable()],
        session_factory=rec_factory,
    )
    all_sql = [call for session in recording for call in session.calls]
    identity_index = next(i for i, call in enumerate(all_sql) if "current_database()" in call)
    alter_index = next(i for i, call in enumerate(all_sql) if "ALTER TABLE" in call)
    delete_index = all_sql.index("DELETE_STATEMENT")
    assert identity_index < alter_index < delete_index


def test_identity_runs_before_guard_failure_reaches_sql(monkeypatch) -> None:
    # No opt-in: the guard stops the lane before identity or cleanup opens SQL.
    monkeypatch.setenv("TEST_DATABASE_URL", str(TARGET.url))
    factory = session_factory()
    with pytest.raises(DestructiveTestTargetError, match="ALLOW_DESTRUCTIVE_PG_TESTS"):
        clean_pg_tables(
            guard=_guard(),
            engine=PgDialectEngine(),
            tables=[StatementTable()],
            session_factory=factory,
        )
    assert factory.sessions == []  # type: ignore[attr-defined]


def test_cleanup_refuses_when_identity_disagrees(monkeypatch) -> None:
    _approve(monkeypatch)
    factory = session_factory(identity_row(database_name="globalintelligence"))
    with pytest.raises(DestructiveTestTargetError, match="does not match"):
        clean_pg_tables(
            guard=_guard(),
            engine=PgDialectEngine(),
            tables=[StatementTable()],
            session_factory=factory,
        )
    # No DELETE ran: the first session was only used for the identity SELECT.
    assert all("DELETE" not in call for session in factory.sessions for call in session.calls)


# ---------------------------------------------------------------------------
# CI workflow
# ---------------------------------------------------------------------------


def test_workflow_has_an_independent_destructive_lane_job() -> None:
    assert "pg-destructive-lane:" in WORKFLOW
    job = WORKFLOW.split("pg-destructive-lane:", 1)[1]
    assert "services:" in job
    assert "postgres:" in job
    assert "gi_test_ci" in job
    assert "TEST_DATABASE_URL" in job
    assert 'ALLOW_DESTRUCTIVE_PG_TESTS: "1"' in job


def test_destructive_lane_uses_its_own_port_and_local_host() -> None:
    job = WORKFLOW.split("pg-destructive-lane:", 1)[1]
    assert "5433:5432" in job
    assert "@127.0.0.1:5433/gi_test_ci" in job


def test_destructive_lane_never_names_the_project_database() -> None:
    job = WORKFLOW.split("pg-destructive-lane:", 1)[1]
    assert "globalintelligence" not in job.lower()
    assert "gi_postgres" not in job.lower()


def test_destructive_lane_uses_only_ephemeral_ci_credentials() -> None:
    job = WORKFLOW.split("pg-destructive-lane:", 1)[1]
    assert "${{ secrets." not in job
    assert "gi_password" in job


def test_destructive_lane_proves_identity_before_the_suite() -> None:
    job = WORKFLOW.split("pg-destructive-lane:", 1)[1]
    assert "scripts/verify_test_database_identity.py" in job
    identity_at = job.index("verify_test_database_identity.py")
    tests_at = job.index("pytest")
    assert identity_at < tests_at


def test_workflow_writes_a_lane_report() -> None:
    assert PG_WORKFLOW.count("scripts/test_lane_report.py") >= 1
    assert "--lane D" in PG_WORKFLOW


def test_normal_sqlite_job_does_not_enable_the_destructive_lane() -> None:
    job = CI_WORKFLOW.split("backend-sqlite:", 1)[1].split("docker:", 1)[0]
    assert "TEST_DATABASE_URL" not in job
    assert "ALLOW_DESTRUCTIVE_PG_TESTS" not in job


# ---------------------------------------------------------------------------
# Lane report script
# ---------------------------------------------------------------------------


def _load_report_module():
    path = ROOT / "scripts" / "test_lane_report.py"
    spec = importlib.util.spec_from_file_location("test_lane_report", path)
    module = importlib.util.module_from_spec(spec)
    assert spec.loader is not None
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


def _write_junit(path: Path, passed: int, failed: int, errors: int, skipped: int) -> None:
    cases = []
    for index in range(passed):
        cases.append(f'<testcase classname="t" name="p{index}"/>')
    for index in range(failed):
        cases.append(f'<testcase classname="t" name="f{index}"><failure/></testcase>')
    for index in range(errors):
        cases.append(f'<testcase classname="t" name="e{index}"><error/></testcase>')
    for index in range(skipped):
        cases.append(f'<testcase classname="t" name="s{index}"><skipped/></testcase>')
    path.write_text(
        f'<testsuite tests="{len(cases)}">' + "".join(cases) + "</testsuite>",
        encoding="utf-8",
    )


def test_lane_report_passes_on_green_run(tmp_path: Path) -> None:
    module = _load_report_module()
    junit = tmp_path / "lane.xml"
    _write_junit(junit, 4, 0, 0, 1)
    result = module.build_result(lane="D", junit=junit, executed=True)
    assert (result.passed, result.skipped, result.status) == (4, 1, "PASS")
    assert "| D |" in result.row()


def test_lane_report_fails_on_red_run(tmp_path: Path) -> None:
    module = _load_report_module()
    junit = tmp_path / "lane.xml"
    _write_junit(junit, 2, 1, 1, 0)
    result = module.build_result(lane="C", junit=junit, executed=True)
    assert result.status == "FAIL"


def test_lane_report_marks_a_missing_run_as_blocked(tmp_path: Path) -> None:
    module = _load_report_module()
    result = module.build_result(
        lane="D", junit=tmp_path / "missing.xml", executed=False, note="CI run not observed"
    )
    assert result.status == "BLOCKED"
    assert "CI run not observed" in result.row()


def test_lane_report_marks_an_unrun_lane(tmp_path: Path) -> None:
    module = _load_report_module()
    result = module.build_result(lane="C", junit=None, executed=False)
    assert result.status == "BLOCKED"  # a missing report is not a pass
    result = module.build_result(lane="C", junit=tmp_path / "x.xml", executed=False, note="")
    assert result.status == "BLOCKED"


def test_lane_report_writes_the_summary(tmp_path: Path) -> None:
    module = _load_report_module()
    junit = tmp_path / "lane.xml"
    _write_junit(junit, 1, 0, 0, 0)
    summary = tmp_path / "summary.md"
    assert module.main(
        ["--lane", "A", "--junit", str(junit), "--summary", str(summary)]
    ) == 0
    text = summary.read_text(encoding="utf-8")
    assert "| Lane | Purpose | Status |" in text
    assert "| A |" in text


def test_lane_report_exit_code_is_non_zero_on_failure(tmp_path: Path) -> None:
    module = _load_report_module()
    junit = tmp_path / "lane.xml"
    _write_junit(junit, 0, 1, 0, 0)
    assert module.main(["--lane", "B", "--junit", str(junit)]) == 1
