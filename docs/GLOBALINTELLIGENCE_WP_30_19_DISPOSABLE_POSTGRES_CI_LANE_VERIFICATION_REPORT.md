# WP-30.19 — Disposable PostgreSQL CI Lane Enablement & Safety Verification

Status: **VERIFIED_WITH_FINDINGS**

Lane D now has an independent CI job with a PostgreSQL service that exists only
for that job. Before the first destructive statement the harness proves the live
identity of the target with read-only queries against the WP-30.18 guard. The
lane was **not executed in this session**: CI did not run, and local destructive
PostgreSQL work is forbidden by this WP. The lane is therefore prepared and
statically verified, not observed green.

## 1. Baseline

| Item | Start | End |
|---|---|---|
| `git rev-parse HEAD` | `190ea0e10da6280762879bcccb572ac1273214e1` | unchanged |
| Working tree entries | 1626 (1517 untracked) | 1630 (1521 untracked) |
| `dev.db` SHA-256 | `e8905d2369bbd49d95bab5b82a6c495c3213ae5ee636e99f7d036febff10ebbf` | unchanged |
| `dev.db` size | 2,469,888 bytes | unchanged |
| Migration files | 93 | 93 |
| PostgreSQL | unchanged (no connection this WP) | unchanged |

Pre-existing changes from WP-30.18 were kept: `tests/conftest.py`,
`.github/workflows/ci.yml`, `.env.example`, `backend/database/pg_test_guard.py`,
`tests/_pg_lane.py`, `tests/test_wp_30_18_pg_test_guard.py`. No reset, checkout,
clean, stash or overwrite was used.

New in this WP: `scripts/verify_test_database_identity.py`,
`scripts/test_lane_report.py`, `tests/test_wp_30_19_pg_ci_lane.py`,
`tests/test_wp_30_19_pg_lane_smoke.py`, this report.

## 2. CI PostgreSQL service before this WP

`ci.yml` already had one service in the `backend` job: `postgres:16-alpine`,
database `gi_test_ci`, mapped to host port 5432, health-checked with
`pg_isready -U gi_user -d gi_test_ci`. The WP-30.18 environment already set
`TEST_DATABASE_URL` and `ALLOW_DESTRUCTIVE_PG_TESTS=1` for that job, so the full
suite ran there with destructive per-test cleanup on an ephemeral service.

Gap: there was no independent proof lane. A green full suite did not show that
the guard and the identity check ran, and it did not separate Lane C (read-only
contract) from Lane D (destructive integration).

## 3. Ephemeral service architecture

New job `pg-destructive-lane`:

- own PostgreSQL service, `postgres:16-alpine`, database `gi_test_ci`, user
  `gi_user`, password `gi_password` (CI-only throwaway, not a real credential);
- host ports `5433:5432`, so it cannot collide with the other job and cannot be
  the compose service;
- health check `pg_isready -U gi_user -d gi_test_ci`;
- the guard receives `127.0.0.1:5433/gi_test_ci`;
- the service container is created and destroyed by the CI job. Nothing outside
  that job can reach it.

The job never names `globalintelligence`, `gi_postgres` or
`gi_staging_postgres`, and it uses no repository secret (`${{ secrets.` does not
appear in it).

## 4. Test database URL and guard

- `TEST_DATABASE_URL=postgresql+psycopg://gi_user:gi_password@127.0.0.1:5433/gi_test_ci`
- `ALLOW_DESTRUCTIVE_PG_TESTS=1`
- `DATABASE_URL` points at the same disposable service, because app settings
  need a URL. It never selects the lane; the harness reads only
  `TEST_DATABASE_URL`.
- The guard still refuses a missing test URL, a protected host, a protected
  database name, a remote host, a non-PostgreSQL driver, a non-test name, a
  missing opt-in, and an engine that differs from the approved target.

## 5. Destination identity proof

Added to `backend/database/pg_test_guard.py`:

- `IDENTITY_SQL` — one read-only statement: `current_database()`,
  `current_user`, `inet_server_addr()`, `inet_server_port()`,
  `current_setting('transaction_read_only')`, `current_setting('server_version')`.
- `PgIdentity` — safe descriptor, no user name and no password in logs.
- `verify_live_identity(connection, target)` — refuses when:
  - the connected database differs from the approved test database;
  - the server address is not loopback;
  - the server port differs from the approved port;
  - the session is read-only (the destructive lane must not reuse the read-only
    lane);
  - the server version or `current_user` is unreadable.

Added to `tests/_pg_lane.py`:

- `ensure_identity(...)` verifies once per process per target and caches the
  result; `reset_identity_cache()` clears it.
- `clean_pg_tables` calls the guard, then `ensure_identity` for a real
  PostgreSQL engine, and only then runs `ALTER`/`DELETE`. Fake engines used by
  the WP-30.18 unit tests have no dialect, so they keep testing only the
  validation contract.

New `scripts/verify_test_database_identity.py`: CI step that builds the guard,
connects once, runs the identity probe and prints the safe descriptor. It prints
`REFUSED: ...` and exits 1 for every unsafe configuration.

Observed locally (no connection made):
- no `TEST_DATABASE_URL` → exit 1, "destructive PostgreSQL tests are disabled";
- `gi_postgres` → exit 1, "test database host is protected";
- `globalintelligence` → exit 1, "test database name is protected";
- valid test URL without opt-in → exit 1, "ALLOW_DESTRUCTIVE_PG_TESTS=1".

## 6. Real destructive lane execution

Not executed. `pg-destructive-lane` is written and passes static checks, but no
CI run happened in this session. Local destructive PostgreSQL work is forbidden
by this WP, and the only permitted target (the CI service) cannot be reached from
here.

Lane D local state: `tests/test_wp_30_19_pg_lane_smoke.py` collected 4 tests and
skipped all 4, because `TEST_DATABASE_URL` is not set locally.

## 7. Security tests

`tests/test_wp_30_19_pg_ci_lane.py`: 26 passed, all with fake sessions/engines.

Covered: identity accepted on the disposable target; identity SQL is read-only;
wrong database refused; non-local address refused; wrong port refused; read-only
session refused; missing version refused; no credential in identity errors;
identity cached once and reset; identity runs before the first `ALTER` and
before the first `DELETE`; guard failure stops the lane before any SQL; a
disagreeing identity stops cleanup before `DELETE`; workflow job exists and is
independent; port and host are the disposable ones; the job never names the
project database; only ephemeral credentials; identity script runs before
pytest; lane report is wired for all four lanes; the normal SQLite job enables
nothing destructive; lane report pass/fail/blocked logic and exit codes.

WP-30.18 guard tests: 42 passed (unchanged).

## 8. Lanes A/B/C/D

| Lane | Where | Local result |
|---|---|---|
| A — Unit / Pure | local + CI `backend` | 457 passed, 11 skipped (graph lane) |
| B — SQLite Test Integration | local + CI `backend-sqlite` | 74 passed, 1 skipped, 1 pre-existing failure (§11) |
| C — PostgreSQL Read-Only | CI `backend` only (`pg_only`) | 7 skipped locally; 20 other tests passed |
| D — PostgreSQL Destructive | CI `pg-destructive-lane` only | 4 skipped locally; **not run** in CI |

Lane D can only be `PASS` on a real disposable PostgreSQL service. Here it is
`NOT RUN`, so this report does not claim a green destructive run.

## 9. Read-only regression

Unchanged: `default_transaction_read_only=on`, `SET TRANSACTION READ ONLY`,
`prove_read_only()`, `NullPool`, rollback and close. The identity check refuses a
read-only session for the destructive lane, so the two lanes cannot be mixed.
WP-30.15 file: 20 passed, 7 skipped (CI-only).

## 10. Exact counts

| Run | Result |
|---|---|
| `tests/test_wp_30_19_pg_ci_lane.py` | 26 passed |
| `tests/test_wp_30_18_pg_test_guard.py` | 42 passed |
| `tests/test_wp_30_19_pg_lane_smoke.py` (local) | 4 skipped |
| WP-30.13 | 50 passed |
| WP-30.14 | 49 passed |
| WP-30.15 | 20 passed, 7 skipped |
| WP-30.16 | 106 passed |
| WP-30.17 | 67 passed |
| Graph lane (`tests/test_wp_30_*.py`) | 457 passed, 11 skipped |
| Existing SQLite guards | 46 passed, 3 skipped |
| SQLite isolation lane | 74 passed, 1 skipped, 1 pre-existing failure |
| Compile (`compileall`) | exit 0 |

The other regression lanes (event, claim-evidence, provenance, independence,
temporal) were not re-run in this WP; they do not touch test-harness code and
were reported by earlier WPs.

## 11. Ruff and known findings

- Ruff on all new and changed files: clean.
- `ruff check backend domains tests scripts source_bot`: still 41 pre-existing
  errors in the same 8 files. Not touched.
- SQLite known finding still present:
  `tests/test_sqlite_portability.py::test_no_new_postgres_only_now_defaults`
  fails on the untracked migration
  `db/migrations/versions/wp052_jobrun_retry_lease_attempt_history.py`
  (`server_default=sa.text('now()')`). The file predates this WP (93 migrations
  before and after). A fix needs a migration edit, which this WP may not do.
- The seven WP-30.12 known findings are untouched.

## 12. `dev.db` unchanged

SHA-256 `e8905d23…10ebbf`, size 2,469,888 bytes, identical before and after.

## 13. Main PostgreSQL unchanged

No connection to `gi_postgres` or `gi_staging_postgres` was opened in this WP.
The identity script refused those targets before connecting. No query, DDL or
DML reached them.

## 14. Production unchanged

No production host, credential or secret was used. The CI job uses only the
throwaway service credentials created with that service. No data was read from
or written to any production database.

## 15. No migration on real databases

No migration file was created or edited (93 before and after). `alembic` ran
nowhere in this session. The CI workflow runs `alembic upgrade head` only inside
the disposable job; that step is written but was not executed here.

## 16. Remaining limits

- Lane D has not run. The first real CI run is the acceptance test. Until then
  the lane is `NOT RUN`, and this WP is `VERIFIED_WITH_FINDINGS`.
- The identity probe reads `inet_server_addr()`, which can be empty behind a
  proxy or Unix socket; an empty value is accepted, and the database-name check
  still applies.
- Port `5433` on the GitHub runner is fixed; a runner conflict would fail the
  job loudly, not silently.
- The `backend` full-suite job also runs destructive cleanup on its own ephemeral
  service. That is intentional and documented, but it is not a substitute for
  the isolated Lane D job.
- The 41 ruff errors and the SQLite portability failure stay open.

## 17. Next WP proposal

`WP-30.20 — First Observed Lane D Run & Causal Persistence Integration`:
merge the workflow, watch the `pg-destructive-lane` job, attach its lane report
and log, then add the Causal Hypothesis persistence integration tests on that
same disposable service. No new service or credential is needed.

## Answer to the final question

Are destructive PostgreSQL tests now really executed in a fully disposable,
isolated environment?

- Locally: **no**. Not permitted, and not done.
- In CI: **the lane is ready and isolated, but no run was observed** in this
  session. So the answer is: the infrastructure and its guard are verified, the
  destructive run itself is not.
