# WP-30.15 — PostgreSQL Read-Only Reader and Causal Specification Persistence Preflight

Status: **VERIFIED_WITH_FINDINGS**

Three separate states, never merged:

| State | Result |
|---|---|
| `READER_IMPLEMENTED` | **YES** — `domains/graph/causal_hypothesis_postgres_reader.py` |
| `POSTGRESQL_READ_ONLY_ACCESS_VERIFIED` | **YES** — proven on the real local PostgreSQL 16.16 |
| `REAL_HYPOTHESIS_MAPPING_VERIFIED` | **NO** — no real Hypothesis row exists in PostgreSQL (0 rows) and none in `dev.db` (0 rows) |

No migration file, no DDL/DML, no seed, no backfill, no schema change, no commit,
no push, no reset/checkout/clean/stash.

## 1. Baseline (start and end)

| Item | Start | End |
|---|---|---|
| `git rev-parse HEAD` | `190ea0e10da6280762879bcccb572ac1273214e1` | unchanged |
| `dev.db` SHA-256 | `e8905d2369bbd49d95bab5b82a6c495c3213ae5ee636e99f7d036febff10ebbf` | unchanged |
| `dev.db` size | 2,469,888 bytes | unchanged |
| Migration files in `db/migrations/versions` | 93 | 93 |
| `dev.db` alembic head | `wp38aiusagedomain` | unchanged |
| PostgreSQL alembic head | `044a27d01525` | unchanged |
| Working tree entries (untracked) | 1609 (1502) | 1613 (1506) |

The four new working-tree entries are the reader module, its test file, the pure
preflight module, its test file. This report is the fifth.

## 2. PostgreSQL target

- Container `gi_postgres`, image PostgreSQL 16.16, bound to `127.0.0.1:15432`.
- Connection was read-only at the session level, not only by convention.
- `alembic_version` in that database: `044a27d01525`; `dev.db` is at a different
  head (`wp38aiusagedomain`).
- No external network connection was used.

## 3. Read-only proof (Track A, real PostgreSQL)

Three independent layers:

1. libpq session option `-c default_transaction_read_only=on` from
   `readonly_connect_args()`.
2. `SET TRANSACTION READ ONLY` on the opened transaction.
3. `prove_read_only()`, which reads `SHOW default_transaction_read_only`,
   `SHOW transaction_read_only` and `SHOW server_version`. If either value is not
   `on`, it raises `ReadOnlyGuaranteeError` and **no query is sent**.

Observed on the real server:

- `default_transaction_read_only` = `on`
- `transaction_read_only` = `on`
- `CREATE TEMP TABLE` rejected with SQLSTATE `25006`
  (`ReadOnlySqlTransaction`); no temp table was created afterwards.

Also implemented:

- `postgres_url()` rejects SQLite / MySQL / empty URLs (`UnsupportedDatabaseError`).
- `create_readonly_engine()` uses `NullPool` and defaults the driver to
  `postgresql+psycopg`. A pooled connection could outlive the proof, so no pool.
- `readonly_connection()` refuses a non-PostgreSQL dialect **before** any
  PostgreSQL-specific statement, so a wrong URL fails closed.
- The connection is always rolled back and closed. No `commit()` call exists in
  the module.

## 4. Reader design

`domains/graph/causal_hypothesis_postgres_reader.py`

- Loads the same columns as the WP-30.14 SQLite loader
  (`HYPOTHESIS_COLUMNS`, `CLAIM_COLUMNS`, `EVIDENCE_COLUMNS`).
- Selects through the ORM columns of `Hypothesis`, `Claim`, `Evidence`, so the
  dialect converts the `Uuid` type. No hex-vs-dashed guessing, and no SQL string
  is built from user input.
- Hypothesis → Claim → Evidence path is identical to WP-30.14: declared
  `claim_ids` are resolved, evidence is loaded by `claim_id`, then declared but
  unresolved evidence ids are fetched by `id`.
- `load_and_adapt_pg()` hands the rows to `adapt_records()` from WP-30.14.
  Domain mapping, eligibility, temporal safety, provenance, independence and
  digests stay in one place. The reader does not re-implement any of them.

## 5. Cross-backend contract

One small change was needed in WP-30.14 code to make the two backends produce the
same domain result and the same digest:

`normalize_record_row()` now normalises both **ids** (dashed UUID text) and
**times** (`created_at`, `updated_at`, `last_reviewed_at`, `claimed_at`,
`occurred_at`, `last_verified_at`) to ISO-8601 UTC text.

Reason: SQLite returns `Uuid` as 32 hex chars and datetimes as text with a space
separator, while PostgreSQL returns a real UUID and `datetime` objects. Without
this, the same fixture produced different audit dicts and different digests on the
two backends. This is a normalisation only: no value is invented, no unknown time
is filled.

Verified locally: the reader's SQLite path and the WP-30.14 SQLite loader now
return equal record dicts, equal `to_audit_dict()` output and equal digests.

The PostgreSQL side of the same assertion is written as a CI-gated test
(`test_pg_cross_backend_contract`), not run locally (see §9).

## 6. Schema compatibility (read-only inspection)

Compared table by table between `dev.db` (SQLite) and the real PostgreSQL:

| Aspect | Result |
|---|---|
| `hypotheses` columns | identical |
| `claims` columns | identical set; physical order differs only |
| `evidence` columns | identical |
| Foreign keys | 5/5 identical: `claims.event_id→events`, `evidence.claim_id→claims` (CASCADE), `evidence.document_id→documents`, `evidence.source_id→sources`, `evidence.origin_publisher_id→publishers` |
| Indexes on the three tables | identical |

No schema difference blocks the read path.

## 7. Real data on both backends (read-only counts)

| Table | `dev.db` | PostgreSQL |
|---|---|---|
| hypotheses | 0 | 0 |
| claims | 26 | 0 |
| evidence | 27 (all `supports`) | 0 |
| sources | 476 | 0 |
| events | 8 | 0 |

`dev.db` counts were read through `connect_readonly` (`PRAGMA query_only=1`), and
the file hash was identical before and after.

Consequence: **`REAL_HYPOTHESIS_MAPPING_VERIFIED` = NO**. There is no real
hypothesis to map on either backend. This is data absence, not a code failure, and
it is not worked around with a fabricated row.

## 8. Track A tests

`tests/test_wp_30_15_postgres_reader.py` — 27 tests total.

- Local run: **20 passed, 7 skipped**.
- The 7 skipped tests need a live PostgreSQL and are gated on a `DATABASE_URL`
  that contains `postgres` (the CI pg lane). Nothing was deleted, weakened or
  skipped by hand.
- Coverage: URL validation, connect-args policy, NullPool, fail-closed proof on a
  non-PostgreSQL backend, refusal to run the body without a proof, reader vs
  SQLite-loader equality, identical digests, contradicting evidence kept,
  unresolved reference preservation, free text never becoming a DAG, no commit
  call, determinism, empty database, hypothesis filter, no temporal fabrication.
- CI-only coverage: read-only proof, `default_transaction_read_only` and
  `transaction_read_only` = `on`, write rejection with SQLSTATE `25006`,
  real-row load, cross-backend digest equality, writer session untouched,
  hypothesis filter, empty result.

## 9. Why the PostgreSQL tests were not run locally

`tests/conftest.py` has an autouse `_clean_tables` fixture that deletes rows. With
`DATABASE_URL` pointing at PostgreSQL it would delete rows on a real database.
Running the local lane against `gi_postgres` is therefore forbidden by this
work package. The tests are the same tests; only their trigger is the CI
environment.

## 10. Track B — persistence options compared

Three options were compared, all additive, all without backfill:

| Option | Versioned | Immutable | Typed columns | Mutates `hypotheses` | Weighted score |
|---|---|---|---|---|---|
| A — columns on `hypotheses` | no | no | yes | yes | 0.40 |
| B — new append-only table | yes | yes | yes | no | 1.00 |
| C — single JSON document table | yes | yes | no | no | 0.85 |

Scores are review inputs on a 0/0.5/1 scale with fixed weights, not measurements.
A is rejected because it can hold only the current specification and an update
rewrites history in place. C is rejected because exposure, outcome and time scope
lose type-level integrity.

**Recommended: Option B** — `causal_specifications`, one immutable row per
specification version, with `supersedes_id` and `content_digest`.

## 11. Track B — contract

`domains/graph/causal_specification_persistence.py` (pure; imports no engine and
opens no connection).

`CausalSpecificationRecord` fields: `specification_id`, `hypothesis_id`,
`exposure`, `outcome`, `time_scope_from`, `time_scope_to`, `population`, `domain`,
`variables`, `edges`, `assumptions`, `possible_confounders`,
`observation_time`, `analysis_time`, `spec_version`, `supersedes_id`, `status`,
`source_kind`, `author_id`, `created_at`, `content_digest`.

`validate_specification_record()` is fail-closed and returns problem codes:
missing field (named), bad UUID, inverted or equal time scope, exposure equal to
outcome, unknown status, version < 1, self-supersede, forbidden source.

`source_kind` may not be `title`, `statement` or `claim_snapshot`. Free text is
never a specification source.

`row_to_record()` refuses an unknown key instead of dropping it.

## 12. Track B — migration preflight (design only)

- One `CREATE TABLE causal_specifications`, additive.
- Constraints: `UNIQUE (hypothesis_id, spec_version)`,
  `CHECK (time_scope_to > time_scope_from)`,
  `CHECK (supersedes_id IS NULL OR supersedes_id <> specification_id)`,
  `CHECK (status IN (...))`, index on `(hypothesis_id, status)`, FK to
  `hypotheses(id)`.
- `requires_backfill = False`, `mutates_existing_table = False`,
  `destructive = False`, `reversible = True`, rollback = `DROP TABLE`.
- `ddl_executed = False`, `ready_to_execute = False` by design even when an owner
  flag is set; `review_signoff_pending` stays in `blocking_reasons`.
- No migration file was written. No statement was executed.

## 13. Track B — owner authorization matrix (independent)

Seven decisions, each with an owner role, an approval rule and the evidence the
owner needs:

| Decision | Owner role | Status |
|---|---|---|
| accept the persistence option | Data Platform Owner | PENDING |
| approve the schema change | Database Owner (+1 reviewer) | PENDING |
| execute the migration | Release Manager (staging first) | PENDING |
| backfill specifications | Domain Owner (causal) | NOT_REQUIRED |
| write path for specifications | Application Owner | PENDING |
| use production read-only credentials | Security Owner | PENDING |
| publish the report | Program Owner | PENDING |

`EXECUTION_AUTHORIZED = False`. A recommendation is not an authorization.

## 14. Track B tests

`tests/test_wp_30_15_causal_spec_preflight.py` — **30 passed**.

Coverage: three options compared, all additive, A cannot keep history, C has no
typed columns, unknown option refused, deterministic ranking, recommended option
ranks first, scores in range, recommendation is not an authorization, contract
validation for each problem code, all statuses known, row round-trip, unknown key
refused, preflight executes nothing, single additive table, named constraints,
reversible, rollback statement, owner flag alone does not make a plan ready,
authorization matrix covers every decision, backfill not required, no owner has
granted anything, verdict is preflight-ready but not executable.

## 15. New test results (exact)

| Command | Result |
|---|---|
| `pytest tests/test_wp_30_15_postgres_reader.py -q` | 20 passed, 7 skipped |
| `pytest tests/test_wp_30_15_causal_spec_preflight.py -q` | 30 passed |
| both files together | 50 passed, 7 skipped |

First run of the reader test file was 13 passed / 7 failed / 6 skipped. The
failures were test-environment defects, not hidden: UUID binding of dashed text
against SQLite's hex `Uuid` storage, a `SET` statement sent to SQLite before the
dialect guard, and a text-vs-datetime difference between backends. They were fixed
at the cause (§5, §3); no assertion was weakened. Two test expectations were
corrected where the expected status was wrong: the engine test now checks
NullPool and the psycopg driver (the connect args are covered directly by
`readonly_connect_args`), and a hypothesis with no claims now expects
`INSUFFICIENT_EVIDENCE` from the evaluator while eligibility stays
`ELIGIBLE_FOR_CAUSAL_MAPPING` and no temporal value is fabricated. One new
CI-gated test asserts the session default is `on`.

## 16. Regression results

| Lane | Result |
|---|---|
| `pytest tests/test_wp_30_13*.py tests/test_wp_30_14_causal_hypothesis_adapter.py -q` | 99 passed |
| `pytest tests/test_wp_30_*.py -q` (graph lane) | 216 passed, 7 skipped |
| WP-30.14 adapter file alone | 49 passed |
| independence lane (4 files, see §17) | 58 passed |
| `ruff check domains/graph/ <two test files>` | clean |
| `compileall` on both new modules | ok |

Previous baselines: graph lane 166 passed (WP-30.14) → 216 passed now (+30
preflight, +20 local reader, and the 7 CI-gated skips).

## 17. Test lane count difference (documented, not hidden)

The WP-30.13 report recorded **76 passed, 4 skipped** for
`pytest tests -k "independence or corroborat" -q`. This WP ran the four explicit
files (`test_independence.py`, `test_claim_independence_correctness.py`,
`test_d3b_claim_independence_policy.py`, `test_d3c_claim_independence_hardening.py`)
and got **58 passed**. Both commands are correct; they select different files. The
`-k` expression also matches files outside those four. No test was removed.

## 18. Limitations and what is still only contract

- `REAL_HYPOTHESIS_MAPPING_VERIFIED` is not reached: zero hypotheses on both
  backends. The adapter and the reader are verified on fixtures and on the
  cross-backend contract, not on a real hypothesis.
- The PostgreSQL lane is not proven in this local session; it is proven at the
  connection level by the Track A probe (SQLSTATE `25006`) and is asserted by the
  CI-gated tests.
- The persistence contract is a design. There is no table, no writer, no
  migration, and no authorization.
- `dev.db` and the local PostgreSQL hold different schema heads; that is a known
  pre-existing condition, not changed here.
- The 7 Known Findings of WP-30.12 stay open and untouched.

## What is really connected

Connected and proven: the read-only PostgreSQL path, the fail-closed proof, the
typed row loading, and the shared adapter that turns rows into the WP-30.13
contract with matching digests across backends.

Only contract or fixture: every causal mapping result (no real hypothesis),
the whole persistence layer, and the migration plan.

## Verdict

`VERIFIED_WITH_FINDINGS`.

Reason: the reader is implemented and the PostgreSQL read-only access is verified
at connection and transaction level (SQLSTATE `25006`). Real hypothesis mapping is
not verifiable because no real hypothesis exists. Track B is a complete, tested
preflight and is not authorized for execution.

## Final rule check

- No migration file: **yes**
- No DDL/DML/seed/backfill/schema change: **yes**
- PostgreSQL access read-only and proven: **yes**
- `dev.db` unchanged (hash and size): **yes**
- No external network connection: **yes**
- No commit/push/reset/checkout/clean/stash: **yes**
- No test weakened, deleted or skipped by hand: **yes**
- Three states kept separate: **yes**
