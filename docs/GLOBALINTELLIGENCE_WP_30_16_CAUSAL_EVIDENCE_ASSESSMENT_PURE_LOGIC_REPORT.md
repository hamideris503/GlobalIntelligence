# WP-30.16 — Causal Evidence Assessment: Pure Domain Logic & Explicit Evidence Mapping

Status: **VERIFIED_WITH_FINDINGS**

Scope delivered: a pure, versioned, deterministic assessment layer that says
*which part of a causal hypothesis has which evidence, and what is still unknown*.
It produces no causal confidence, no probability of causality, no causal effect,
no effect size, no counterfactual, no causal ranking and no "cause confirmed".

No migration, no DDL/DML, no seed, no backfill, no schema change, no API, no UI,
no background job, no provider call, no commit, no push, no reset/checkout/clean/stash.

## 1. Baseline (start and end)

Measured twice, before any edit and after all checks:

| Item | Start | End |
|---|---|---|
| `git rev-parse HEAD` | `190ea0e10da6280762879bcccb572ac1273214e1` | unchanged |
| Working tree entries | 1614 (1507 untracked) | 1617 (1510 untracked) |
| `dev.db` SHA-256 | `e8905d2369bbd49d95bab5b82a6c495c3213ae5ee636e99f7d036febff10ebbf` | unchanged |
| `dev.db` size | 2,469,888 bytes | unchanged |
| Migration files | 93 | 93 |
| `dev.db` alembic rows | `wp38aiusagedomain`, `wp42temporalmemories`, `wp28aq_dataset_lifecycle` | unchanged |

The three new working-tree entries are the new module, its test file and this
report (1616/1509 after the code and tests, 1617/1510 after the report). No other
file was added, moved or edited by this WP; the pre-existing modifications under
`domains/` and `tests/` were already there at the start.

PostgreSQL baseline, checked read-only through the WP-30.15 reader:

- server 16.16, `default_transaction_read_only=on`, `transaction_read_only=on`,
  `prove_read_only` returned proven = true;
- alembic head `044a27d01525`;
- hypotheses = 0, claims = 0, evidence = 0.

No drift against the WP-30.15 report. `REAL_HYPOTHESIS_MAPPING_VERIFIED` stays
**NO** (still no real hypothesis anywhere).

## 2. Existing architecture reused

| Need | Reused from |
|---|---|
| Hypothesis, question, nodes, edges, alternative explanations, falsification conditions, directions, DAG and question validation | `domains/graph/causal_hypothesis.py` |
| Real Hypothesis/Claim/Evidence → contract (eligibility, claim/evidence links, temporal notes) | `domains/graph/causal_hypothesis_adapter.py` |
| Versioned specification record and its validation | `domains/graph/causal_specification_persistence.py` (bridge `specification_record_from_hypothesis`) |
| Source independence classification | `domains/graph/provenance.py::classify_independence` |
| Canonical digest | `domains/graph/provenance.py::canonical_digest` |
| Time parsing and five time dimensions | `domains/graph/temporal.py::_to_aware`, `TimeMetadata` |
| Read-only row loading | `domains/graph/causal_hypothesis_postgres_reader.py` (not re-implemented) |

No parallel graph, provenance, independence or temporal engine was created. No new
database reader, repository or persistence layer was created.

## 3. Evidence Assignment Contract

`EvidenceAssignmentInput` declares one link:

- `evidence_id` (required, must resolve to an input evidence row)
- `claim_id` (optional; checked when a claim list is supplied)
- `target_kind` ∈ `VARIABLE | EDGE | POSSIBLE_CONFOUNDER | ALTERNATIVE_EXPLANATION | FALSIFICATION_CONDITION`
- `target_id` (variable id, `from->to`, confounder text, or explanation text)
- `role` ∈ `EXPOSURE_EVIDENCE | OUTCOME_EVIDENCE | MECHANISM_EVIDENCE | CONFOUNDER_EVIDENCE | MEDIATOR_EVIDENCE | ALTERNATIVE_EXPLANATION_EVIDENCE | FALSIFICATION_EVIDENCE | CONTEXT_EVIDENCE | UNCLASSIFIED`
- `direct` (true = direct link, false = indirect)
- `origin` (explicit caller / explicit record / fixture)
- `declared_direction` (optional; the stored evidence direction wins on a clash)

Rules enforced:

- An assignment is a declared structural link. There is no NLP, regex, LLM or
  similarity matching. Free text of the hypothesis never creates a link.
- Unknown role, unknown target kind, unknown target, missing evidence id,
  unresolved evidence, unresolved claim, duplicate assignment and bad origin are
  reported as findings. An invalid assignment is reported, never silently used.
- A duplicate `(evidence, target, role, claim)` is counted once.
- One evidence row may be assigned to several components; it stays one row.
- If `declared_direction` conflicts with the stored direction, the stored value is
  used and `assignment_direction_conflict` is recorded.

## 4. Evidence Direction Semantics

Directions kept: `supports`, `contradicts`, `neutral` (stored `context` maps here),
`unknown`, `not_evaluated`.

- The direction of an evidence row is the direction **against its claim**.
- The assessment never converts "evidence supports a claim" into "evidence
  supports the causal hypothesis". The component result only says which evidence
  is linked and in which stored direction.
- Supporting and contradicting evidence are held in separate lists.
- A component with both directions gets `CONTRADICTORY_EVIDENCE`; one direction is
  never chosen automatically.
- Contradicting evidence is never dropped, down-weighted or disabled.
- No evidence is not a contradiction and not a negative relation.

## 5. Component Coverage Assessment

Coverage is computed per component: every variable (with its role), every edge,
every known/possible confounder, every alternative explanation and every
falsification condition.

Statuses: `EVIDENCE_PRESENT`, `PARTIAL_EVIDENCE`, `NO_LINKED_EVIDENCE`,
`CONTRADICTORY_EVIDENCE`, `UNKNOWN`, `NOT_ASSESSED`, (`NOT_APPLICABLE` reserved).

Assignment rules:

- All supporting and direct → `EVIDENCE_PRESENT`.
- Only indirect assignments → `PARTIAL_EVIDENCE` (`indirect_assignment_only`).
- Only neutral/context → `PARTIAL_EVIDENCE` (`context_evidence_only`).
- Only unknown / not evaluated → `UNKNOWN`.
- No assignment, assignment set supplied → `NO_LINKED_EVIDENCE`.
- Assignment set not supplied → `NOT_ASSESSED` (missing is not "no evidence").

Edge safety, enforced and tested:

- Edge coverage uses only evidence assigned to the edge or declared in
  `CausalEdge.evidence_ids`.
- Evidence on both endpoints never counts for the edge. The edge stays
  `NO_LINKED_EVIDENCE` and `endpoint_evidence_does_not_support_edge` is recorded.

## 6. Provenance and Independence

Provenance per evidence row, reusing the project vocabulary:

- `COMPLETE` (source + document), `PARTIAL` (one of them), `UNKNOWN` (neither),
  `INVALID` (missing evidence reference). Incomplete never becomes complete.

Independence uses `classify_independence` over evidence source ids plus claim
source ids, and then only *downgrades*:

- repeated source id → `SHARED_SOURCE`;
- derived attribution (`republishing`, `wire_service`, `aggregation`,
  `shared_primary_document`, `translation`, `mirror`, `syndication`) → never
  `INDEPENDENT`;
- one shared document across several evidence rows → `DERIVED`;
- one shared `origin_publisher_id` across distinct sources → `SHARED_SOURCE`;
- a publisher count above the source count is recorded as
  `publisher_count_is_not_independence`; it never raises independence;
- one source stays `UNKNOWN` (the helper's own rule), not "independent".

No new independence algorithm was written.

## 7. Temporal Assessment

Five dimensions stay separate (`valid`, `transaction`, `observation`,
`publication`, `analysis`). Per evidence:

- statuses `WITHIN_TIME_WINDOW`, `OUTSIDE_TIME_WINDOW`,
  `PARTIALLY_OVERLAPPING`, `TEMPORAL_INFORMATION_INSUFFICIENT`, `TIME_UNKNOWN`,
  `NOT_ASSESSED`;
- event time comes from `valid_from/valid_to` or `occurred_at` only;
- publication or observation time is never used as event time
  (`publication_or_observation_is_not_event_time`);
- a missing event time stays `TIME_UNKNOWN`; `now()` is never inserted;
- an incomplete hypothesis window gives `TEMPORAL_INFORMATION_INSUFFICIENT`, not a
  yes/no answer;
- retrieved/observed time after the hypothesis analysis time marks late-arriving
  evidence and is kept, not excluded;
- `occurred_at` after `published_at` records a temporal-order conflict;
- precedence is never used as causal evidence.

## 8. Alternative Explanations and Falsification

- Each registered alternative is listed with its evidence ids, coverage status and
  `data_status`. Several alternatives are all kept; no winner is selected.
- An alternative without evidence is `NO_LINKED_EVIDENCE` and is not hidden.
- Each falsification condition reports its evidence, coverage, `data_status` and
  `testable`. Data presence gives `EVIDENCE_PRESENT` plus
  `data_present_not_a_test_result`; it is not a refutation and not a confirmation.
- An untested condition is `testable = false` with no boolean result field at all.
- An unobservable condition can never be testable.
- Not refuted is never treated as proven.

## 9. Aggregation and Status Semantics

`EvidenceAssessment` carries: specification status, DAG status, assignment count,
assigned/unclassified/unresolved references, direction summary, component coverage,
contradiction summary, provenance, independence, temporal coverage, alternative and
falsification assessments, unknowns, missing information, findings, version and
digest.

Overall status precedence:

1. `INVALID_INPUT` — bad contract version, invalid specification, structural DAG
   failure.
2. `INSUFFICIENT_EVIDENCE` — specification missing, or no component has evidence.
3. `NOT_ASSESSED` — no assignment set and no evidence.
4. `CONTRADICTORY_EVIDENCE_PRESENT` — any component with both directions.
5. `PARTIALLY_ASSESSED` — some components covered, others not.
6. `ASSESSMENT_COMPLETE_WITH_LIMITATIONS` — every component has direct evidence;
   the name itself refuses "confirmed causality".

Contradictions and unknowns are never hidden in a single simple status: they stay
in `contradiction_summary`, `unknowns`, `missing_information` and `findings`.
`unknowns` and `missing_information` are separate lists with disjoint entries in the
tested cases.

## 10. Determinism and Auditability

- Every list in the result and in `to_audit_dict()` is sorted.
- Input order does not change the result: reversed evidence and assignment order
  gives an identical audit dict and an identical digest (tested).
- The digest is `canonical_digest(to_audit_dict())`, using the existing helper.
- Real references are preserved; shared evidence is kept on every component;
  contradictions are kept; no parent digest is invented.
- No parallel ledger or manifest was created.

## 11. Causal Safety Guarantees

All 15 guarantees of §10 have their own test:

| # | Guarantee | Test |
|---|---|---|
| 1 | endpoint evidence does not support an edge | `test_safety_1_...` |
| 2 | claim support is not hypothesis confirmation | `test_safety_2_...` |
| 3 | many evidence rows do not create confidence | `test_safety_3_...` |
| 4 | publisher count is not independence | `test_safety_4_...` |
| 5 | temporal precedence is not evidence | `test_safety_5_...` |
| 6 | association is not evidence | `test_safety_6_...` |
| 7 | actor overlap is not evidence | `test_safety_7_...` |
| 8 | no evidence is not absence of causality | `test_safety_8_...` |
| 9 | contradicting evidence is never removed | `test_safety_9_...` |
| 10 | registered alternative is not hidden | `test_safety_10_...` |
| 11 | untested falsification is not false | `test_safety_11_...` |
| 12 | not refuted is not proof | `test_safety_12_...` |
| 13 | complete assessment is not confirmed causality | `test_safety_13_...` |
| 14 | structural validity is not sufficiency | `test_safety_14_...` |
| 15 | evidence sufficiency is not identification | `test_safety_15_...` |

Two extra guards test that no forbidden metric name exists on a result object, and
that the audit dict contains no float (no hidden score).

## 12. New and changed files

New:

- `domains/graph/causal_evidence_assessment.py`
- `tests/test_wp_30_16_causal_evidence_assessment.py` (106 tests)
- this report

Changed: none. No existing module, model, router, migration or config was edited.

## 13. New tests and exact results

Command: `cd /j/Documents/GlobalIntelligence && PYTHONPATH=backend python -m pytest tests/test_wp_30_16_causal_evidence_assessment.py -q`
Result: **106 passed**.

Coverage groups: input contract and specification status, assignment validation
(valid, missing, unresolved, invalid role/kind/target, duplicate, shared across
components and hypotheses, direct vs indirect, unclassified, direction clash,
unresolved claim), direction semantics (all five plus conflicts), component coverage
(exposure, outcome, mediator, confounder, alternative, falsification, edge with and
without explicit evidence, endpoint-only case, NOT_ASSESSED), provenance and
independence (independent pair, repeated publisher/source, republishing, translation
and syndication, mirror/shared document, duplicate row, shared origin, unknown,
partial, unknown, invalid), temporal (inside, outside, overlapping, unknown event
time, publication not event time, late arriving, order conflict, unknown window,
determinism), alternatives and falsification (with/without evidence, several
alternatives with no winner, data-present-but-not-a-result, untested, unresolved,
unobservable, determinism), aggregation (complete, partial, contradictory, invalid
input, invalid DAG, not assessed, unknowns preserved, reversed order, stable digest,
no float, no forbidden metric), and all 15 safety guarantees.

## 14. Regression results

Each lane run separately:

| Lane | Command | Result |
|---|---|---|
| WP-30.13 causal hypothesis | `pytest tests/test_wp_30_13_causal_hypothesis.py -q` | 50 passed |
| WP-30.14 adapter | `pytest tests/test_wp_30_14_causal_hypothesis_adapter.py -q` | 49 passed |
| WP-30.15 reader + preflight | `pytest tests/test_wp_30_15_postgres_reader.py tests/test_wp_30_15_causal_spec_preflight.py -q` | 50 passed, 7 skipped |
| Temporal | `pytest tests/test_wp_30_5_temporal.py -q` | 9 passed |
| Provenance | `pytest tests/test_wp_30_6_provenance.py -q` | 11 passed |
| Event graph | `pytest tests/test_wp_30_7_event_graph.py -q` | 10 passed |
| Claim-Evidence | `pytest tests/test_wp_30_8_claim_evidence_graph.py -q` | 10 passed |
| Source independence | 4 files listed in WP-30.15 §17 | 58 passed |
| Graph lane | `pytest tests/test_wp_30_*.py -q` | 322 passed, 7 skipped |
| WP-30.16 | new file | 106 passed |
| Compile | `python -m compileall -q domains/graph` | exit 0 |

The 7 skips are the CI-only PostgreSQL tests of WP-30.15. Nothing was skipped by hand.

Ruff, CI command `ruff check backend domains tests scripts source_bot`: **41
pre-existing errors** in 8 files, none touched by this WP
(`backend/database/models/__init__.py` plus seven `tests/test_wp_product_07_*`
files). `ruff check domains/graph tests/test_wp_30_16_causal_evidence_assessment.py`
is clean. The pre-existing errors were not fixed or hidden here (out of scope).

## 15. Existing limitations

- No real Hypothesis exists (0 rows in `dev.db` and in PostgreSQL), so nothing here
  was exercised on real hypothesis data.
- All mapping is explicit: without a declared assignment, no coverage is produced.
  That is by design, and it means real data needs assignments from the future
  persistence/write path (WP-30.15 Track B) or an explicit caller.
- The five time dimensions are taken from the input records; where records lack
  them, results stay unknown.
- `NOT_APPLICABLE` is defined and reserved but not produced yet.
- Independence is only as good as the stored `source_id`, `origin_publisher_id`,
  `attribution_type` and `document_id`; missing values give `UNKNOWN`.
- The 41 pre-existing ruff errors above keep the local CI-command check red.

## 16. Known Findings

The seven WP-30.12 residual findings are untouched: no test file was edited, no
test was skipped, weakened or removed to make this WP green.

## 17. Database confirmation

- `dev.db` SHA-256 and size identical before and after
  (`e8905d23…10ebbf`, 2,469,888 bytes).
- PostgreSQL read-only probe before the work: `on`/`on`, head `044a27d01525`,
  0/0/0 rows. Only `SELECT`/`SHOW` ran; the connection was rolled back and closed.
- No INSERT, UPDATE, DELETE, seed or backfill. No table created or altered.

## 18. Migration confirmation

- No migration file created; count stays 93.
- No `alembic` command ran. No DDL executed.
- The WP-30.15 Track B authorizations remain ungranted; this WP did not touch them.

## 19. Next WP proposal

`WP-30.17 — Explicit Assessment Wiring & Real-Data Trial (design + fixture only)`:
connect the assessment to real Hypothesis/Claim/Evidence rows through the existing
read-only adapter, produce assignments from an explicit, versioned specification
(WP-30.15 Track B contract), and report only coverage and unknowns. It must keep
database writes, persistence, migration and any causal score out of scope until the
owners grant the listed authorizations.

## What is really implemented, and what still needs data or authorization

Implemented and tested: the input contract, assignment validation, direction
semantics, component coverage (including the edge rule), provenance and independence
reporting, temporal safety, alternative and falsification coverage, deterministic
aggregation, and the 15 safety guarantees.

Still needs real data or separate owner authorization: a persisted causal
specification, a writer that stores assignments, any API/UI, and any evaluation on
real hypotheses. None of these was built, and no causal score of any kind exists.

## Final rule check

- No migration / DDL / DML / seed / backfill / schema change: **yes**
- `dev.db` and PostgreSQL unchanged: **yes**
- No API, UI, job, provider or network call: **yes**
- No commit/push/reset/checkout/clean/stash: **yes**
- No test weakened, deleted or skipped by hand: **yes**
- No causal confidence, effect or ranking produced: **yes**
- Git HEAD unchanged: **yes**
