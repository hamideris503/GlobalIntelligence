# WP-30.17 — End-to-End Causal Assessment Orchestrator & Workflow Integration

Status: **VERIFIED_WITH_FINDINGS**

Delivered: one in-memory, deterministic workflow that runs an existing hypothesis
through eligibility, specification validation, DAG validation, reference integrity,
explicit evidence assignment validation, the WP-30.16 assessment, aggregation and a
single audit result.

It produces no causal confidence, probability of causality, causal effect, effect
size, treatment effect, counterfactual, causal ranking or "cause confirmed".

No migration, DDL/DML, seed, backfill, schema change, database write, persistence,
API, UI, job, provider call or network call. No commit, push, reset, checkout,
clean or stash.

## 1. Baseline (start and end)

| Item | Start | End |
|---|---|---|
| `git rev-parse HEAD` | `190ea0e10da6280762879bcccb572ac1273214e1` | unchanged |
| Working tree entries | 1617 (1510 untracked) | 1620 (1513 untracked) |
| `dev.db` SHA-256 | `e8905d2369bbd49d95bab5b82a6c495c3213ae5ee636e99f7d036febff10ebbf` | unchanged |
| `dev.db` size | 2,469,888 bytes | unchanged |
| Migration files | 93 | 93 |
| `dev.db` alembic rows | `wp38aiusagedomain`, `wp42temporalmemories`, `wp28aq_dataset_lifecycle` | unchanged |

The three new entries are the orchestrator, its test file and this report
(1619/1512 after code and tests). No other file was added, moved or edited. The
pre-existing modifications under `domains/` and `tests/` were already there.

PostgreSQL baseline, checked read-only through the WP-30.15 reader:

- server 16.16, `default_transaction_read_only=on`, `transaction_read_only=on`,
  `prove_read_only` = proven;
- alembic head `044a27d01525`; hypotheses = 0, claims = 0, evidence = 0.

No drift. No unexplained change, so the work continued.

## 2. Existing architecture and reused components

Searched first: there is no existing graph orchestrator or workflow module
(`domains/**/*orchestr*.py` returns nothing). The existing graph services are pure
modules with functions, so the orchestrator follows that shape and adds no parallel
service layer.

| Stage need | Reused module |
|---|---|
| Hypothesis eligibility, claim/evidence resolution, proven relation state | `causal_hypothesis_adapter` (`AdapterResult`) |
| Specification record and validation | `causal_specification_persistence` |
| DAG and question validation | `causal_hypothesis.validate_dag/validate_question` |
| Evidence assignment contract, coverage, direction, provenance, independence, temporal, alternatives, falsification, aggregation | `causal_evidence_assessment` |
| Canonical digest | `provenance.canonical_digest` |
| Time parsing | `temporal._to_aware` |

Not re-implemented anywhere: DAG logic, coverage logic, independence logic,
temporal classification, claim/evidence mapping, repository, database reader.

## 3. Orchestration contract

`CausalAssessmentRequest` (version `1.0`) carries:

- `hypothesis_result` — the real WP-30.14 `AdapterResult`;
- `specification` — the WP-30.15 `CausalSpecificationRecord` or `None`;
- `evidence`, `claims` — the explicit rows already loaded/declared by the caller;
- `assignments` — WP-30.16 `EvidenceAssignmentInput` values;
- `alternative_explanations`, `falsification_conditions` — WP-30.13 types;
- `assignment_set_provided`;
- `reference_scope` (`TEST_ONLY` / `REAL`) and `declared_real_reference_ids`;
- `contract_version`.

The orchestrator creates no identifier, reference or provenance value. Every
value comes from the caller. No record is built from free text.

## 4. Workflow stages

Executed in this order, each recorded with `outcome` (`COMPLETED` / `FAILED` /
`SKIPPED`), `valid` (`True` / `False` / `None`) and its own findings:

- A `HYPOTHESIS_ELIGIBILITY`
- B `SPECIFICATION_VALIDATION`
- C `DAG_VALIDATION`
- D `CLAIM_EVIDENCE_RESOLUTION`
- E `EVIDENCE_ASSIGNMENT_VALIDATION`
- F `EVIDENCE_ASSESSMENT`
- G `AGGREGATION`
- H `AUDIT_RESULT`

A failed stage marks every later stage `SKIPPED` with the reason
`blocked_by:previous_stage` (or the exact blocking stage). Information from earlier
stages stays in the audit. No stage is skipped silently.

## 5. Reference integrity

Stage D proves that every reference of the adapter result is supplied and
consistent:

- every adapter claim id must be present in the request claims
  (`claim_not_provided`);
- every adapter evidence id must be present in the request evidence
  (`evidence_not_provided`);
- evidence must carry the same `claim_id`, `direction`, `source_id` and
  `document_id` as the adapter link
  (`evidence_claim_mismatch`, `evidence_direction_mismatch`,
  `evidence_provenance_mismatch`);
- evidence that points to a claim outside the hypothesis is rejected
  (`evidence_claim_outside_hypothesis`);
- extra claims or evidence are listed (`claim_outside_hypothesis`,
  `evidence_outside_hypothesis`) and marked "not used"; they never enter the
  assessment;
- unresolved adapter references block the workflow
  (`unresolved_reference_blocks_assessment`).

Stage E rejects an assignment when its evidence is not part of the hypothesis
(`assignment_evidence_not_in_hypothesis`), when its claim is outside the hypothesis
(`claim_outside_hypothesis`), when assignment and evidence disagree on the claim
(`assignment_claim_mismatch`), when an edge gets an indirect assignment
(`indirect_edge_assignment`), when the same assignment is repeated
(`duplicate_assignment`), or when one evidence/target pair mixes direct and
indirect (`mixed_direct_and_indirect`).

Every rejected assignment is excluded from coverage and stays visible in
`excluded_assignments` with a reason. Nothing is silently repaired or replaced.

## 6. Specification and DAG validation

Stage B uses the WP-30.15 validator plus workflow-owned consistency checks:

- 30.15 problem codes (missing field, bad status, version, time scope, forbidden
  source);
- specification must belong to the workflow hypothesis
  (`specification_hypothesis_mismatch`);
- exposure and outcome must match the hypothesis question;
- time window must be parseable and ordered (`invalid_time_scope`);
- `content_digest` must be reproducible from the record fields
  (`specification_digest_problem`) — a tampered digest is refused.

Stage C calls the WP-30.13 `validate_dag` and `validate_question` only. It adds no
graph algorithm. It reports `invalid_dag`, `invalid_question`, invalid variable
roles and a missing exposure/outcome role.

## 7. Evidence resolution and assignments

The assessment receives only the resolved evidence, the resolved claims and the
accepted assignments. `assessment_count` and `accepted_assignment_count` in the
audit show what really entered stage F. Excluded assignments appear in
`excluded_assignments` and are never counted as evidence coverage.

## 8. Assessment integration

Stage F calls `assess_causal_evidence` with the filtered input. All WP-30.16
outputs are preserved unchanged in the audit: component coverage, direction
summary, contradiction summary, provenance, independence, temporal, alternatives,
falsification, unknowns, missing information and its findings.

Stage G only builds a workflow-level view (contradictory components, counts) and
adds `contradictory_evidence_present` when it applies. It does not recompute
coverage or invent a new evidence status.

## 9. Failure and partial assessment semantics

Workflow statuses: `COMPLETED`, `PARTIALLY_COMPLETED`, `BLOCKED`,
`INVALID_INPUT`, `INSUFFICIENT_SPECIFICATION`, `NOT_EVALUATED`.

- `INVALID_INPUT`: bad contract version, missing or inconsistent hypothesis
  reference, invalid/mismatched/tampered specification, invalid DAG, broken
  reference integrity, invalid reference scope.
- `INSUFFICIENT_SPECIFICATION`: no specification, or the adapter eligibility says
  the causal specification is incomplete.
- `BLOCKED`: the adapter marks the hypothesis not eligible for another reason
  (ambiguous, not causal, missing required links).
- `NOT_EVALUATED`: the assessment ran but had nothing to assess.
- `PARTIALLY_COMPLETED`: the assessment ran but is not complete, or any
  assignment was excluded, or provenance is not complete, or sources are not
  independent, or the timeline is not fully inside the window, or the assessment
  itself reports a resolution problem.
- `COMPLETED`: all of the above are clean. It still says nothing about causality.

A partial or blocked run never reports `COMPLETED`; a missing assessment is never
shown as a negative result.

## 10. Audit result contract

`CausalAssessmentAudit.to_audit_dict()` contains: workflow version, input contract
version, hypothesis reference, reference scope, workflow status, input ships
(claims, claims used, evidence, evidence used, accepted/excluded assignments),
specification version and digest, every stage result with findings and reason,
all findings with a blocking flag, unresolved references, and the full WP-30.16
assessment dict. `digest = canonical_digest(audit_dict)`.

Nothing sensitive is recorded: no titles, statements, quotes or document text; ids
and counts only. Test-only identifiers stay recognisable because the audit records
`reference_scope` and the request rejects a test-only request that names declared
real identifiers (`mixed_reference_scope`).

Determinism: all lists are sorted, findings are deduplicated and sorted, and the
digest is stable under reversed evidence, claim and assignment order (tested).
The audit dict contains no float and no forbidden metric name (tested).

## 11. Causal safety tests

Orchestration-level tests prove:

1. a valid hypothesis plus `COMPLETED` is not confirmation;
2. a valid DAG is not proof;
3. claim-supporting evidence is not causality;
4. endpoint evidence does not support an edge;
5. temporal precedence inside the window is not causal evidence;
6. association is not converted into an edge;
7. contradicting evidence stays in the summary and the conflict section;
8. publisher count does not create independence (3 publishers, 1 source → not
   independent);
9. absence of evidence is not a negative relation;
10. a registered alternative is not removed;
11. an untested falsification is not a refutation;
12. a complete assessment is not causal identification.

No result object has a causal metric field, and the audit dict is scanned for all
forbidden names.

## 12. End-to-end test scenarios

The main fixture is test-only and real-shaped: a valid adapter result from the real
WP-30.14 `adapt_hypothesis`, a valid specification record from the bridge, four
variables (exposure, outcome, mediator, confounder), two edges, two confounders,
two claims, three evidence rows with source and document, seven assignments, one
alternative explanation with evidence and one falsification condition with
evidence. It ends in `COMPLETED` with the six WP-30.16 sections intact.

Partial and failure scenarios: missing specification, ineligible hypothesis,
ambiguous hypothesis, unresolved adapter references, invalid specification,
foreign specification, tampered digest, exposure mismatch, inverted window, invalid
DAG, invalid variable role, missing claim, missing evidence, direction mismatch,
provenance mismatch, extra claim/evidence, foreign assignment, assignment claim
mismatch, missing node, missing edge, indirect edge, duplicate assignment, mixed
direct/indirect, mixed scope, invalid scope, partial coverage, contradictions,
partial provenance, unknown independence, unknown time, alternative without
evidence, untested falsification, and no-evidence run.

Real adapter integration: every test builds the adapter result through the real
WP-30.14 code path. No database-backed integration ran (see §17).

## 13. New tests and exact results

Command: `cd /j/Documents/GlobalIntelligence && PYTHONPATH=backend python -m pytest tests/test_wp_30_17_causal_assessment_orchestrator.py -q`
Result: **67 passed**.

Includes contract and stage order, all workflow statuses, reference integrity,
specification and DAG checks, assignment exclusions, partial/blocked semantics,
determinism, read-only negatives, 12 causal safety checks and audit content checks.

Read-only negative proof:

- the module source contains no `sqlalchemy`, `backend.database`, `create_engine`,
  `sessionmaker`, `connect_readonly`, `.commit(`, `.execute(`, `INSERT `,
  `DELETE FROM` or `UPDATE `;
- the full flow still completes with `backend.database.session.get_engine` and
  `backend.database.sqlite_policy.connect_readonly` monkeypatched to raise.

## 14. Regression results

| Lane | Result |
|---|---|
| WP-30.13 causal hypothesis | 50 passed |
| WP-30.14 adapter | 49 passed |
| WP-30.15 reader + preflight | 50 passed, 7 skipped |
| WP-30.16 evidence assessment | 106 passed |
| WP-30.17 orchestrator | 67 passed |
| Temporal | 9 passed |
| Provenance | 11 passed |
| Event graph | 10 passed |
| Claim-Evidence graph | 10 passed |
| Source independence (4 files) | 58 passed |
| Graph lane `tests/test_wp_30_*.py` | 389 passed, 7 skipped |
| `compileall domains/graph` | exit 0 |

The 7 skips are the CI-only PostgreSQL tests of WP-30.15; nothing was skipped by
hand.

## 15. Ruff status (new files clean, old debt open)

- `ruff check domains/graph/causal_assessment_orchestrator.py tests/test_wp_30_17_causal_assessment_orchestrator.py`: clean.
- `ruff check domains/graph`: clean.
- CI command `ruff check backend domains tests scripts source_bot`: **41
  pre-existing errors** in the same 8 files reported by WP-30.16
  (`backend/database/models/__init__.py` and seven `tests/test_wp_product_07_*`
  files). None of them belongs to this WP. None was fixed, hidden or touched.

This open debt is the main reason for `VERIFIED_WITH_FINDINGS`.

## 16. Known Findings

The seven WP-30.12 residual findings remain untouched and traceable: no test file
was edited, no test skipped, weakened or removed.

## 17. Connection to real data

- The end-to-end flow was proven with test-only fixtures only.
- `dev.db` and PostgreSQL contain 0 hypotheses, so no real hypothesis can enter the
  workflow.
- No SQLite or PostgreSQL integration test ran for the orchestrator. A safe
  database-backed run needs a disposable database; the existing `conftest`
  deletes rows and must not run against `gi_postgres`.
- No INSERT or seed created a hypothesis anywhere.

## 18. Database confirmation

- `dev.db` SHA-256 and size unchanged (`e8905d23…10ebbf`, 2,469,888 bytes).
- PostgreSQL: read-only proof `on`/`on`, head `044a27d01525`, 0/0/0 rows; only
  `SELECT`/`SHOW` ran.
- No INSERT, UPDATE, DELETE, DDL, seed or backfill.

## 19. Migration confirmation

- No migration file created; count stays 93.
- No alembic command ran; no DDL executed.
- The WP-30.15 Track B owner authorizations remain ungranted and untouched.

## 20. Remaining capabilities and next WP proposal

Connected and proven now: adapter result → eligibility → specification checks →
DAG check → reference integrity → explicit assignments → evidence assessment →
audit result, all in memory and deterministic.

Only fixture-proven: every end-to-end scenario, because no real hypothesis exists.

Still needs data or separate owner authorization:

- a persisted causal specification (WP-30.15 Track B is still a design);
- a persisted assignment store and a write path;
- a real disposable database lane for integration tests;
- any API/UI surface;
- any evaluation against real hypotheses.

Proposed next WP: `WP-30.18 — Disposable Test-Database Integration Lane &
Real-Row Trial (read-only)`: create an isolated, disposable database, load
test-only rows there, and run the same workflow end to end without touching
`dev.db` or `gi_postgres`, still with no causal score and no persistence of
specifications.

## Final rule check

- Orchestration contract versioned and explicit: **yes**
- No duplicated domain logic: **yes**
- Reference integrity checked, invalid assignments unused and visible: **yes**
- Partial/blocked never reported as complete: **yes**
- Deterministic audit and digest: **yes**
- Causal safety preserved at workflow level: **yes**
- No migration, DDL, DML, seed or database write: **yes**
- `dev.db`, PostgreSQL and Git HEAD unchanged: **yes**
- No commit, push, reset, checkout, clean or stash: **yes**
