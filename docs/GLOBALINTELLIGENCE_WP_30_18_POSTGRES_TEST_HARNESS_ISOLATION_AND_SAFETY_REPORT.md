# WP-30.18 — PostgreSQL Test Harness Isolation & Destructive Fixture Protection

Status: **VERIFIED_WITH_FINDINGS**

Delivered: the test suite can no longer reach a live PostgreSQL database by
accident. Destructive cleanup needs an explicit, disposable, validated test
target and an explicit opt-in. A protected target is refused closed.

No database was created, dropped, migrated or changed. No DDL/DML ran. No seed,
backfill or schema change. No commit, push, reset, checkout, clean or stash.

## 1. Baseline (start and end)

| Item | Start | End |
|---|---|---|
| `git rev-parse HEAD` | `190ea0e10da6280762879bcccb572ac1273214e1` | unchanged |
| Working tree entries | 1620 (1513 untracked) | 1626 (1516 untracked) |
| `dev.db` SHA-256 | `e8905d2369bbd49d95bab5b82a6c495c3213ae5ee636e99f7d036febff10ebbf` | unchanged |
| `dev.db` size | 2,469,888 bytes | unchanged |
| Migration files | 93 | 93 |
| `dev.db` alembic rows | `wp38aiusagedomain`, `wp42temporalmemories`, `wp28aq_dataset_lifecycle` | unchanged |

Changes are: modified `tests/conftest.py`, `.github/workflows/ci.yml`,
`.env.example`; new `backend/database/pg_test_guard.py`,
`tests/_pg_lane.py`, `tests/test_wp_30_18_pg_test_guard.py`, and this report.

PostgreSQL was not connected to in this WP. Its last read-only probe
(WP-30.17) showed `default_transaction_read_only=on`, `transaction_read_only=on`,
head `044a27d01525`, 0 hypotheses, 0 claims, 0 evidence. This WP ran no query.

## 2. Destructive fixtures and dependencies

| Fixture / path | What it does | When | Who depends on it |
|---|---|---|---|
| `tests/conftest.py::_clean_tables` (autouse) | disables user triggers, `DELETE` on every table, commit, re-enables triggers | before every test | the whole suite |
| PostgreSQL branch of `_clean_tables` | the same, on the engine built from `DATABASE_URL` | when `DATABASE_URL` contained `postgres` | CI `backend` job, any local run with a PG URL |
| `_no_writes_to_real_database`, `_real_database_untouched` (autouse) | protect only SQLite files (`dev.db`); they do not see PostgreSQL | every test | the whole suite |
| `test_sqlite_portability.py::migrated_db_url` | runs Alembic `upgrade head` on a temp SQLite file | on request | SQLite portability tests |
| WP-30.15 CI-only tests (`@pg_only`) | read-only queries | CI only, skipped locally | reader contract |

There is one `conftest.py` (`tests/conftest.py`); no sub-directory conftest and no
backend conftest exists.

## 3. The previous risk

Before this WP:

1. `tests/conftest.py` chose the PostgreSQL lane when `DATABASE_URL` merely
   contained the text `postgres`. There was no separate test URL.
2. The autouse `_clean_tables` then disabled triggers and deleted every row of
   that database **before every test**.
3. The existing SQLite guard (`backend/database/db_guard.py`, WP-28AR-G) protects
   `dev.db` only. For PostgreSQL, `validate_test_target()` returned success for
   any non-`dev.db` target, and its name check looked for the literal text
   `dev.db`. No live PostgreSQL name or host was protected.
4. The only SQLite write protection (`PRAGMA query_only`) does not apply to
   PostgreSQL at all.

Consequence: pointing the test run at the real compose database
(`globalintelligence` on `gi_postgres`, or a remote production host) would have
deleted its rows. This was a real, unguarded path. It was not exercised in this
WP.

## 4. Test database configuration architecture

New module: `backend/database/pg_test_guard.py`.

- The test target comes only from `TEST_DATABASE_URL`. There is no fallback to
  `DATABASE_URL`, to settings, or to any production value.
- Destructive execution needs `ALLOW_DESTRUCTIVE_PG_TESTS=1`.
- A target must be PostgreSQL, on a local host (`127.0.0.1`, `localhost`, `::1`),
  with a test-only name: `gi_test*`, `test*` or `*_test`.
- The guard never connects. It only parses and validates.
- Errors never include a user name, a password or the raw URL. Only the host and
  database name appear, and only when they are not secrets.

`tests/conftest.py` now:

- reads `TEST_DATABASE_URL`; if it is set, builds the guard first and raises
  `pytest.UsageError` when validation fails;
- raises a clear `pytest.UsageError` when `DATABASE_URL` points to PostgreSQL but
  `TEST_DATABASE_URL` is absent — no fallback;
- uses in-memory SQLite otherwise, exactly as before.

The fail-closed behaviour was checked by collection-only probes (exit code 4):
ambient PG URL without a test URL, protected `gi_postgres` target, and a valid
test URL without the opt-in flag. Each stopped before any connection.

## 5. Destructive fixture guard

`PgTestGuard`:

- `from_environment()` validates `TEST_DATABASE_URL` and requires the opt-in.
- `require_cleanup(engine)` runs before every cleanup and:
  - re-reads the opt-in flag (removing it stops later cleanups);
  - re-validates the stored URL against the **current** protected lists, so an
    environment change can only make the guard stricter;
  - compares the engine URL (scheme, host, port, database) with the approved
    target; a different engine is refused.
- A stored target never changes when the environment variable changes after
  creation.

`tests/_pg_lane.py::clean_pg_tables` is the only code path that runs destructive
test cleanup. It refuses `guard=None`, and calls `guard.require_cleanup(engine)`
before the first `ALTER TABLE`/`DELETE`, as a source-order test and a fake-session
test both prove. `_clean_tables` calls it for PostgreSQL; the old inline
trigger-disable/delete block is gone.

## 6. Protected database policy

Protected names (from defaults, environment and settings, not one hardcoded
string):

- `globalintelligence` (project database), `postgres`, `template0`, `template1`,
  `production`, `prod`;
- plus `POSTGRES_DB`, `TEST_PROTECTED_DATABASES`, the settings `postgres_db`, and
  the database name of an ambient PostgreSQL `DATABASE_URL`.

Protected hosts: `gi_postgres`, `postgres`, `gi_staging_postgres`, `db`, plus
`POSTGRES_HOST`, `TEST_PROTECTED_HOSTS` and the settings `postgres_host`.

Host protection is evaluated before the "must be local" rule, so a compose host
is refused as protected and a remote host as non-local. Both are fail-closed.
A name outside the test pattern is refused as "not test-only".

## 7. Test lanes

| Lane | Target | How to run | Status here |
|---|---|---|---|
| A — unit / pure logic | none | normal pytest | RUN (all pure WP-30 tests) |
| B — SQLite integration | in-memory / temp file under pytest roots | normal pytest; `dev.db` writes are blocked by the WP-28AR-G guard | RUN |
| C — PostgreSQL read-only | `DATABASE_URL` through the WP-30.15 reader | CI `pg_only` tests; skipped locally | NOT RUN locally (skipped, CI only) |
| D — PostgreSQL destructive | `TEST_DATABASE_URL` + opt-in | opt-in, disposable DB pre-provisioned | ENVIRONMENT_BLOCKED (no disposable DB exists; not created here) |

No test was deleted or weakened. Lane D is blocked because no disposable database
exists, and this WP must not create one.

## 8. CI isolation

`.github/workflows/ci.yml` (backend job):

- the service database is now `gi_test_ci` (health check updated);
- `TEST_DATABASE_URL` points at `gi_test_ci` on localhost;
- `ALLOW_DESTRUCTIVE_PG_TESTS=1` is set explicitly;
- `DATABASE_URL` points at the same disposable CI service (the app settings need
  it; it is not used to select the lane).

The `backend-sqlite` job is unchanged: no `TEST_DATABASE_URL`, no PostgreSQL,
`-m "not pg"`. No CI secret is added or printed. The CI lane itself was not run
here (no CI execution is available), so the YAML change is not verified by a
remote run.

## 9. Read-only regression (WP-30.15)

Unchanged and still enforced:

- `READ_ONLY_OPTIONS = "-c default_transaction_read_only=on"`;
- `SET TRANSACTION READ ONLY` before any query;
- `prove_read_only()` refuses to continue unless both settings report `on`;
- `NullPool`, rollback and close; no commit in the reader.

The destructive guard is a separate module and a separate authorization. A valid
destructive target does not weaken the reader, and the reader configuration is not
used by the test cleanup path. WP-30.15 tests: 50 passed, 7 skipped (CI-only).

## 10. Guard tests and exact results

Command: `PYTHONPATH=backend python -m pytest tests/test_wp_30_18_pg_test_guard.py -q`
Result: **42 passed**.

Covered: missing test URL, no fallback to `DATABASE_URL`, opt-in required,
protected compose host, protected project database name, system `postgres`
database, protected names/hosts from environment, ambiguous and incomplete URLs,
non-PostgreSQL drivers, remote host, non-test name, environment change cannot
loosen the guard, removing opt-in stops cleanup, changing `TEST_DATABASE_URL`
cannot change the approved target, engine identity match and mismatch,
unreadable engine URL, valid separate test database, CI-style configuration,
allowed name patterns, no credential leaks in errors or descriptor, cleanup
without a guard runs no SQL, cleanup without opt-in runs no SQL, guarded cleanup
order, read-only/destructive separation, harness wiring.

All tests use fake engines and fake sessions. No PostgreSQL connection was made.

## 11. Lanes, counts and honest status

| Lane | Command | Result |
|---|---|---|
| Guard (new) | `pytest tests/test_wp_30_18_pg_test_guard.py -q` | 42 passed |
| Existing SQLite guards | `test_dev_db_guard.py`, `test_wp28arg_db_guard.py`, `test_wp_gov_07_12_4_3_7_8_protected_runtime_guard.py` | 3 + 25 (2 skipped) + 18 (1 skipped) passed |
| SQLite isolation lane | `pytest tests/test_sqlite_*.py tests/test_db_backup_sqlite.py tests/test_wp_product_07_8_4_4_sqlite_immutability.py -q` | 74 passed, 1 skipped, **1 pre-existing failure** (§12) |
| WP-30.13 | causal hypothesis | 50 passed |
| WP-30.14 | adapter | 49 passed |
| WP-30.15 | reader + preflight | 50 passed, 7 skipped |
| WP-30.16 | evidence assessment | 106 passed |
| WP-30.17 | orchestrator | 67 passed |
| Graph lane | `pytest tests/test_wp_30_*.py -q` | 431 passed, 7 skipped |
| Compile | `compileall` on new/changed files | exit 0 |
| Lane D (PG destructive) | — | **ENVIRONMENT_BLOCKED**: no disposable database exists; not created |
| Lane C (PG read-only) | CI `pg_only` tests | skipped locally, as designed |

## 12. Ruff and Known Findings

- `ruff check backend/database/pg_test_guard.py tests/_pg_lane.py
  tests/conftest.py tests/test_wp_30_18_pg_test_guard.py`: clean.
- CI command `ruff check backend domains tests scripts source_bot`: still **41
  pre-existing errors** in the same 8 files reported by WP-30.16 and WP-30.17. None
  is in a file changed by this WP. The debt stays open and untouched.

A second pre-existing failure was observed and is recorded, not fixed:

- `tests/test_sqlite_portability.py::test_no_new_postgres_only_now_defaults`
  fails because the untracked migration file
  `db/migrations/versions/wp052_jobrun_retry_lease_attempt_history.py` uses
  `server_default=sa.text('now()')` twice. That file existed before this WP
  (migration count was 93 at baseline and is 93 now); it is not part of this
  change. Fixing it would need a migration edit, which this WP may not do.

The seven WP-30.12 Known Findings remain untouched and traceable.

## 13. `dev.db` unchanged

SHA-256 and size are identical at start and end:
`e8905d23…10ebbf`, 2,469,888 bytes. The WP-28AR-G SQLite guard is unchanged and
its tests pass.

## 14. PostgreSQL unchanged

No connection was opened in this WP. The last read-only probe (WP-30.17) recorded
`on`/`on`, head `044a27d01525`, 0/0/0 rows. Nothing in this WP writes, creates or
drops a database. The fail-closed probes stopped before connecting.

## 15. No migration, DDL or DML

- Migration file count stays 93; no migration file was created or edited.
- No `alembic` command ran.
- No `CREATE`, `DROP`, `ALTER` or `DELETE` ran against any real database.
- The only cleanup code that exists is guarded and was exercised with fake
  sessions only.

## 16. Remaining limitations

- Lane D is **ENVIRONMENT_BLOCKED**: no disposable PostgreSQL test database
  exists. The guard is ready, but a real destructive run is unverified.
- The CI change is unverified until a remote workflow run happens.
- Lane C remains CI-only; its tests were skipped locally as before.
- The guard knows the configured protected names and hosts. A live database with
  a completely different name and host, not in the protected lists, would pass.
  Operators must keep `TEST_PROTECTED_DATABASES`/`TEST_PROTECTED_HOSTS` current.
- The pre-existing ruff debt and the SQLite portability failure remain open.

## 17. Next WP proposal

`WP-30.19 — Disposable PostgreSQL Test Lane Provisioning (owner-approved)`:
provision one disposable database (for example `gi_test_lane` on a separate port
or container), run Alembic there, run Lane D through `clean_pg_tables`, and prove
after the run that the protected targets were never touched. That WP needs an
explicit owner authorization for creating and dropping that one test database.

## Can the project now run PostgreSQL tests only on an isolated disposable test DB?

- The harness and guard are ready: yes.
- A destructive run was **not** executed, because no disposable database exists
  and this WP may not create one. Status: `ENVIRONMENT_BLOCKED`.
- A test run can no longer fall back to `DATABASE_URL`, and `gi_postgres` or the
  project database are refused closed: yes, tested.

## Final rule check

- Destructive fixtures identified: **yes**
- Test target separate from production: **yes**
- No fallback to the main database: **yes**
- Protected targets refused closed: **yes**
- Guard before every cleanup or write: **yes**
- Read-only reader unchanged: **yes**
- New and changed files ruff-clean, compile ok: **yes**
- `dev.db`, PostgreSQL, HEAD unchanged: **yes**
- No database creation, migration, DDL or DML: **yes**
