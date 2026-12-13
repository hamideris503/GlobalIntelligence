"""WP-30.42 — runtime wiring checks for SQLite policy (isolated SQLite only)."""
from __future__ import annotations

import os
import sqlite3
import tempfile
from pathlib import Path
from types import SimpleNamespace

import pytest
from sqlalchemy import create_engine, text
from sqlalchemy.exc import IntegrityError
from sqlalchemy.pool import NullPool

from backend.database import session as session_mod
from backend.database import sqlite_policy


def _tmp_db() -> Path:
    fd, name = tempfile.mkstemp(suffix=".db")
    os.close(fd)
    Path(name).unlink(missing_ok=True)
    return Path(name)


def _make_schema(conn) -> None:
    conn.execute("CREATE TABLE parent (id INTEGER PRIMARY KEY)")
    conn.execute(
        "CREATE TABLE child (id INTEGER PRIMARY KEY, parent_id INTEGER "
        "REFERENCES parent(id))"
    )
    conn.commit()


def test_install_idempotent():
    sqlite_policy.install()
    sqlite_policy.install()  # must not raise
    assert sqlite_policy._installed is True


def test_app_engine_sqlite_fk_and_busy_timeout(monkeypatch):
    db = _tmp_db()
    url = f"sqlite:///{db.as_posix()}"
    monkeypatch.setenv("DATABASE_URL", url)
    # reset cached settings/engine
    try:
        from backend.core.config import get_settings
        get_settings.cache_clear()
    except Exception:
        pass
    session_mod._engine = None
    session_mod._session_factory = None

    engine = session_mod.get_engine()
    assert engine is session_mod.get_engine()  # singleton
    with engine.connect() as conn:
        fk = conn.execute(text("PRAGMA foreign_keys")).scalar()
        bt = conn.execute(text("PRAGMA busy_timeout")).scalar()
        assert fk == 1, f"FK not enabled: {fk}"
        assert bt == sqlite_policy.busy_timeout_ms(), f"busy_timeout mismatch: {bt}"
        # schema + violation
        conn.execute(text("CREATE TABLE parent (id INTEGER PRIMARY KEY)"))
        conn.execute(text("CREATE TABLE child (id INTEGER PRIMARY KEY, parent_id INTEGER REFERENCES parent(id))"))
        conn.commit()
        with pytest.raises(IntegrityError):
            conn.execute(text("INSERT INTO child (id, parent_id) VALUES (1, 999)"))
            conn.commit()
    engine.dispose()
    db.unlink(missing_ok=True)


def test_migration_engine_isolated_from_app_engine():
    db = _tmp_db()
    url = f"sqlite:///{db.as_posix()}"
    # migration-style engine
    mig = create_engine(url, poolclass=__import__("sqlalchemy.pool", fromlist=["NullPool"]).NullPool)
    sqlite_policy.install()
    sqlite_policy.disable_for_migration(mig)
    with mig.connect() as conn:
        assert conn.execute(text("PRAGMA foreign_keys")).scalar() == 0
        assert conn.execute(text("PRAGMA busy_timeout")).scalar() == sqlite_policy.busy_timeout_ms()
    mig.dispose()

    # separate app-style engine keeps FK on
    app = create_engine(url)
    sqlite_policy.install()
    with app.connect() as conn:
        assert conn.execute(text("PRAGMA foreign_keys")).scalar() == 1
    app.dispose()
    db.unlink(missing_ok=True)


def test_pg_isolation_no_pragma_on_non_sqlite():
    # _apply must return early without touching a non-sqlite3 connection.
    dummy_conn = SimpleNamespace(execute=lambda *a, **k: (_ for _ in ()).throw(AssertionError("execute called")))
    record = SimpleNamespace(info={})
    result = sqlite_policy._apply(dummy_conn, record)
    assert result is None


def test_disable_for_migration_noop_on_non_sqlite():
    class FakeDialect:
        name = "postgresql"
    class FakeEngine:
        dialect = FakeDialect()
    # should return without registering listeners
    sqlite_policy.disable_for_migration(FakeEngine())  # no exception


def test_connect_readonly_regression():
    db = _tmp_db()
    # create a writable connection first to make a table
    w = sqlite_policy.connect(db)
    w.execute("CREATE TABLE t (id INTEGER PRIMARY KEY, v TEXT)")
    w.execute("INSERT INTO t (id, v) VALUES (1, 'x')")
    w.commit()
    w.close()

    ro = sqlite_policy.connect_readonly(db)
    try:
        cur = ro.execute("SELECT v FROM t WHERE id=1")
        assert cur.fetchone()[0] == "x"
        cur.close()
        # query_only blocks writes
        with pytest.raises(sqlite3.OperationalError):
            ro.execute("INSERT INTO t (id, v) VALUES (2, 'y')")
        # mode=ro also blocks at SQLite level
        with pytest.raises(sqlite3.OperationalError):
            ro.execute("DELETE FROM t")
        # FK enabled
        assert ro.execute("PRAGMA foreign_keys").fetchone()[0] == 1
        # busy_timeout
        assert ro.execute("PRAGMA busy_timeout").fetchone()[0] == sqlite_policy.busy_timeout_ms()
    finally:
        ro.close()
    db.unlink(missing_ok=True)


def test_connect_closes_on_failure(monkeypatch):
    # force _enable to raise by monkeypatching _read_state to return 0
    db = _tmp_db()
    orig = sqlite_policy._read_state
    sqlite_policy._read_state = lambda c: 0
    try:
        with pytest.raises(RuntimeError):
            sqlite_policy.connect(db)
    finally:
        sqlite_policy._read_state = orig
    # file may or may not exist; no open connection leaked (nothing to assert beyond no crash)
    db.unlink(missing_ok=True)


# --- WP-30.44: strict read-only semantics for in-memory SQLite ---

def test_connect_readonly_memory_rejected_str():
    with pytest.raises(ValueError) as exc:
        sqlite_policy.connect_readonly(":memory:")
    msg = str(exc.value)
    assert "Read-only mode is not supported for in-memory SQLite databases" in msg
    assert "Read-only mode برای SQLite حافظه‌ای تضمین سخت ندارد" in msg


def test_connect_readonly_memory_rejected_path():
    with pytest.raises(ValueError):
        sqlite_policy.connect_readonly(Path(":memory:"))


def test_connect_readonly_memory_no_connection_created(monkeypatch):
    calls = {"n": 0}
    orig = sqlite3.connect

    def tracked(*a, **k):
        calls["n"] += 1
        return orig(*a, **k)

    monkeypatch.setattr(sqlite3, "connect", tracked)
    with pytest.raises(ValueError):
        sqlite_policy.connect_readonly(":memory:")
    assert calls["n"] == 0, "no sqlite3.connect should be invoked for :memory:"


def test_connect_memory_still_writable():
    conn = sqlite_policy.connect(":memory:")
    try:
        conn.execute("CREATE TABLE t (id INTEGER PRIMARY KEY)")
        conn.execute("INSERT INTO t (id) VALUES (1)")
        conn.commit()
        assert conn.execute("SELECT COUNT(*) FROM t").fetchone()[0] == 1
    finally:
        conn.close()


def test_connect_readonly_file_success():
    db = _tmp_db()
    w = sqlite_policy.connect(db)
    w.execute("CREATE TABLE t (id INTEGER PRIMARY KEY, v TEXT)")
    w.execute("INSERT INTO t (id, v) VALUES (1, 'x')")
    w.commit()
    w.close()

    ro = sqlite_policy.connect_readonly(db)
    try:
        assert ro.execute("SELECT v FROM t WHERE id=1").fetchone()[0] == "x"
        assert ro.execute("PRAGMA foreign_keys").fetchone()[0] == 1
        assert ro.execute("PRAGMA busy_timeout").fetchone()[0] == sqlite_policy.busy_timeout_ms()
    finally:
        ro.close()
    db.unlink(missing_ok=True)


def test_connect_readonly_file_rejects_insert():
    db = _tmp_db()
    w = sqlite_policy.connect(db)
    w.execute("CREATE TABLE t (id INTEGER PRIMARY KEY, v TEXT)")
    w.execute("INSERT INTO t (id, v) VALUES (1, 'x')")
    w.commit()
    w.close()

    ro = sqlite_policy.connect_readonly(db)
    try:
        with pytest.raises(sqlite3.OperationalError):
            ro.execute("INSERT INTO t (id, v) VALUES (2, 'y')")
    finally:
        ro.close()
    db.unlink(missing_ok=True)


def test_connect_readonly_file_query_only_toggle_does_not_allow_write():
    db = _tmp_db()
    w = sqlite_policy.connect(db)
    w.execute("CREATE TABLE t (id INTEGER PRIMARY KEY, v TEXT)")
    w.execute("INSERT INTO t (id, v) VALUES (1, 'x')")
    w.commit()
    w.close()

    ro = sqlite_policy.connect_readonly(db)
    try:
        ro.execute("PRAGMA query_only=OFF")
        assert ro.execute("PRAGMA query_only").fetchone()[0] == 0
        with pytest.raises(sqlite3.OperationalError):
            ro.execute("INSERT INTO t (id, v) VALUES (2, 'y')")
    finally:
        ro.close()
    db.unlink(missing_ok=True)


def test_connect_readonly_missing_file_not_created():
    db = _tmp_db()
    # ensure absent
    db.unlink(missing_ok=True)
    assert not db.exists()
    with pytest.raises(sqlite3.OperationalError):
        sqlite_policy.connect_readonly(db)
    assert not db.exists(), "missing file must not be created"
    db.unlink(missing_ok=True)


def test_connect_readonly_closes_on_failure():
    db = _tmp_db()
    db.unlink(missing_ok=True)
    # missing file -> OperationalError; ensure no leak (best-effort: call succeeds raising)
    with pytest.raises(sqlite3.OperationalError):
        sqlite_policy.connect_readonly(db)
    db.unlink(missing_ok=True)


# --- WP-30.45: fail-closed migration FK verification + final audit ---

def test_wp3045_migration_engine_fk_zero_verified():
    db = _tmp_db()
    url = f"sqlite:///{db.as_posix()}"
    mig = create_engine(url, poolclass=NullPool)
    sqlite_policy.install()
    sqlite_policy.disable_for_migration(mig)
    with mig.connect() as conn:
        fk = conn.execute(text("PRAGMA foreign_keys")).scalar()
        bt = conn.execute(text("PRAGMA busy_timeout")).scalar()
        assert fk == 0, f"migration FK not disabled: {fk}"
        assert bt == sqlite_policy.busy_timeout_ms(), f"busy_timeout mismatch: {bt}"
    mig.dispose()
    db.unlink(missing_ok=True)


def test_wp3045_migration_engine_actual_value_read():
    db = _tmp_db()
    url = f"sqlite:///{db.as_posix()}"
    mig = create_engine(url, poolclass=NullPool)
    sqlite_policy.install()
    sqlite_policy.disable_for_migration(mig)
    # connect and read raw value again to confirm verification happened
    with mig.connect() as conn:
        assert int(conn.execute(text("PRAGMA foreign_keys")).scalar()) == 0
    mig.dispose()
    db.unlink(missing_ok=True)


def test_wp3045_app_engine_fk_one_after_migration_engine():
    db = _tmp_db()
    url = f"sqlite:///{db.as_posix()}"
    mig = create_engine(url, poolclass=NullPool)
    sqlite_policy.install()
    sqlite_policy.disable_for_migration(mig)
    try:
        with mig.connect():
            pass
    except Exception:
        pass
    app = create_engine(url)
    sqlite_policy.install()
    with app.connect() as conn:
        assert conn.execute(text("PRAGMA foreign_keys")).scalar() == 1
    app.dispose()
    mig.dispose()
    db.unlink(missing_ok=True)


def test_wp3045_second_independent_engine_fk_one():
    db = _tmp_db()
    url = f"sqlite:///{db.as_posix()}"
    e1 = create_engine(url)
    e2 = create_engine(url)
    sqlite_policy.install()
    with e1.connect() as c1:
        assert c1.execute(text("PRAGMA foreign_keys")).scalar() == 1
    with e2.connect() as c2:
        assert c2.execute(text("PRAGMA foreign_keys")).scalar() == 1
    e1.dispose()
    e2.dispose()
    db.unlink(missing_ok=True)


def test_wp3045_disable_for_migration_fail_closed(monkeypatch):
    db = _tmp_db()
    url = f"sqlite:///{db.as_posix()}"
    mig = create_engine(url, poolclass=NullPool)
    sqlite_policy.install()
    sqlite_policy.disable_for_migration(mig)
    orig = sqlite_policy._read_state
    sqlite_policy._read_state = lambda c: 1
    try:
        with pytest.raises(RuntimeError) as exc:
            with mig.connect():
                pass
        msg = str(exc.value)
        assert "Foreign Key isolation for migration has not been established" in msg
        assert "continuing execution is not permitted" in msg
    finally:
        sqlite_policy._read_state = orig
        mig.dispose()
        db.unlink(missing_ok=True)


def test_wp3045_disable_for_migration_error_clear(monkeypatch):
    db = _tmp_db()
    url = f"sqlite:///{db.as_posix()}"
    mig = create_engine(url, poolclass=NullPool)
    sqlite_policy.install()
    sqlite_policy.disable_for_migration(mig)
    orig = sqlite_policy._read_state
    sqlite_policy._read_state = lambda c: 1
    try:
        with pytest.raises(RuntimeError) as exc:
            mig.connect()
        assert "PRAGMA foreign_keys=OFF" in str(exc.value)
    finally:
        sqlite_policy._read_state = orig
        mig.dispose()
        db.unlink(missing_ok=True)


class _TrackedConn(sqlite3.Connection):
    def __init__(self, *a, **k):
        super().__init__(*a, **k)
        self.closed_count = [0]

    def close(self):
        # record on a shared list via module global set during test
        _close_counter["n"] += 1
        super().close()


_close_counter = {"n": 0}


def test_wp3045_disable_for_migration_closes_connection():
    global _close_counter
    _close_counter = {"n": 0}
    db = _tmp_db()
    url = f"sqlite:///{db.as_posix()}"

    def creator():
        return _TrackedConn(db.as_posix())

    mig = create_engine(url, creator=creator, poolclass=NullPool)
    sqlite_policy.install()
    sqlite_policy.disable_for_migration(mig)
    orig = sqlite_policy._read_state
    sqlite_policy._read_state = lambda c: 1
    try:
        with pytest.raises(RuntimeError):
            with mig.connect():
                pass
    finally:
        sqlite_policy._read_state = orig
        mig.dispose()
        db.unlink(missing_ok=True)
    assert _close_counter["n"] >= 1, "connection should be closed on failure"


def test_wp3045_disable_failure_does_not_change_main_engine(monkeypatch):
    db = _tmp_db()
    url = f"sqlite:///{db.as_posix()}"
    app = create_engine(url)
    sqlite_policy.install()
    with app.connect() as conn:
        assert conn.execute(text("PRAGMA foreign_keys")).scalar() == 1

    mig = create_engine(url, poolclass=NullPool)
    sqlite_policy.disable_for_migration(mig)
    orig = sqlite_policy._read_state
    sqlite_policy._read_state = lambda c: 1
    try:
        with pytest.raises(RuntimeError):
            with mig.connect():
                pass
    finally:
        sqlite_policy._read_state = orig

    with app.connect() as conn:
        assert conn.execute(text("PRAGMA foreign_keys")).scalar() == 1
    app.dispose()
    mig.dispose()
    db.unlink(missing_ok=True)


def test_wp3045_pg_connections_not_affected_by_sqlite_listener():
    # disable_for_migration is a no-op for non-sqlite engines
    class FakeDialect:
        name = "postgresql"

    class FakeEngine:
        dialect = FakeDialect()

    sqlite_policy.disable_for_migration(FakeEngine())  # no exception, no listener

    # _apply returns early for non-sqlite3 connections
    dummy = SimpleNamespace(execute=lambda *a, **k: (_ for _ in ()).throw(AssertionError("execute called")))
    record = SimpleNamespace(info={})
    assert sqlite_policy._apply(dummy, record) is None


# --- WP-30.47: migration listener idempotency hardening ---

def test_wp3047_disable_once_registers_listener():
    db = _tmp_db()
    url = f"sqlite:///{db.as_posix()}"
    mig = create_engine(url, poolclass=NullPool)
    sqlite_policy.install()
    sqlite_policy.disable_for_migration(mig)
    assert event_contains(mig) is True
    mig.dispose()
    db.unlink(missing_ok=True)


def event_contains(engine):
    from sqlalchemy import event
    return event.contains(engine, "connect", sqlite_policy._fk_off)


def test_wp3047_disable_repeated_no_duplicate_listener():
    db = _tmp_db()
    url = f"sqlite:///{db.as_posix()}"
    mig = create_engine(url, poolclass=NullPool)
    sqlite_policy.install()
    for _ in range(5):
        sqlite_policy.disable_for_migration(mig)
    # still registered once
    from sqlalchemy import event
    assert event.contains(mig, "connect", sqlite_policy._fk_off) is True
    with mig.connect() as conn:
        assert conn.execute(text("PRAGMA foreign_keys")).scalar() == 0
        assert conn.execute(text("PRAGMA busy_timeout")).scalar() == sqlite_policy.busy_timeout_ms()
    mig.dispose()
    db.unlink(missing_ok=True)


def test_wp3047_no_duplicate_callback_execution():
    db = _tmp_db()
    url = f"sqlite:///{db.as_posix()}"
    calls = {"n": 0}
    orig_fk_off = sqlite_policy._fk_off

    def tracking_fk_off(conn, record):
        calls["n"] += 1
        return orig_fk_off(conn, record)

    sqlite_policy._fk_off = tracking_fk_off
    try:
        mig = create_engine(url, poolclass=NullPool)
        sqlite_policy.install()
        for _ in range(3):
            sqlite_policy.disable_for_migration(mig)
        with mig.connect():
            pass
        assert calls["n"] == 1, f"callback ran {calls['n']} times"
        mig.dispose()
    finally:
        sqlite_policy._fk_off = orig_fk_off
    db.unlink(missing_ok=True)


def test_wp3047_two_independent_engines_independent():
    db = _tmp_db()
    url = f"sqlite:///{db.as_posix()}"
    e1 = create_engine(url, poolclass=NullPool)
    e2 = create_engine(url, poolclass=NullPool)
    sqlite_policy.install()
    sqlite_policy.disable_for_migration(e1)
    sqlite_policy.disable_for_migration(e2)
    from sqlalchemy import event
    assert event.contains(e1, "connect", sqlite_policy._fk_off) is True
    assert event.contains(e2, "connect", sqlite_policy._fk_off) is True
    with e1.connect() as c:
        assert c.execute(text("PRAGMA foreign_keys")).scalar() == 0
    with e2.connect() as c:
        assert c.execute(text("PRAGMA foreign_keys")).scalar() == 0
    # application engine unaffected
    app = create_engine(url)
    sqlite_policy.install()
    with app.connect() as c:
        assert c.execute(text("PRAGMA foreign_keys")).scalar() == 1
    e1.dispose()
    e2.dispose()
    app.dispose()
    db.unlink(missing_ok=True)


def test_wp3047_app_engine_fk_one_after_idempotent_migration():
    db = _tmp_db()
    url = f"sqlite:///{db.as_posix()}"
    mig = create_engine(url, poolclass=NullPool)
    sqlite_policy.install()
    for _ in range(3):
        sqlite_policy.disable_for_migration(mig)
    app = create_engine(url)
    sqlite_policy.install()
    with app.connect() as c:
        assert c.execute(text("PRAGMA foreign_keys")).scalar() == 1
    mig.dispose()
    app.dispose()
    db.unlink(missing_ok=True)


def test_wp3047_pg_unaffected_idempotent():
    class FakeDialect:
        name = "postgresql"

    class FakeEngine:
        dialect = FakeDialect()

    for _ in range(3):
        sqlite_policy.disable_for_migration(FakeEngine())  # no exception
