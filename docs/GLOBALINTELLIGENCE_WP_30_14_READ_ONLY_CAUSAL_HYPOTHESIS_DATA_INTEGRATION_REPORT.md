# WP-30.14 — Read-Only Causal Hypothesis Integration with Existing Hypothesis, Claim & Evidence Records

**Status:** COMPLETE
**Verdict:** `VERIFIED_WITH_FINDINGS`
**Date:** 2026-12-12
**Scope:** Existing-data integration + read-only adapter. No migration, no DDL/DML, no seed, no backfill, no causal inference.

---

## 1. Baseline (start and end)

| Item | Start | End | Changed |
|---|---|---|---|
| Git HEAD | `190ea0e10da6280762879bcccb572ac1273214e1` | `190ea0e10da6280762879bcccb572ac1273214e1` | No |
| Working tree entries | 1606 | 1609 | +3 (this WP's new files only) |
| `dev.db` size | 2,469,888 B | 2,469,888 B | No |
| `dev.db` SHA-256 | `e8905d23…10ebbf` | `e8905d23…10ebbf` | No |
| Migration files | 93 | 93 | No |
| `alembic_version` in `dev.db` | `wp38aiusagedomain` | `wp38aiusagedomain` | No |

No checkout, reset, clean or stash was used. No earlier change was removed or rewritten.
`db/migrations` shows 18 pre-existing entries in `git status`. This WP created no migration and touched no file under `db/migrations`.

New files in this WP:

- `domains/graph/causal_hypothesis_adapter.py`
- `tests/test_wp_30_14_causal_hypothesis_adapter.py`
- `docs/GLOBALINTELLIGENCE_WP_30_14_READ_ONLY_CAUSAL_HYPOTHESIS_DATA_INTEGRATION_REPORT.md`

---

## 2. Real Hypothesis / Claim / Evidence model

Extracted from code, not guessed.

### `hypotheses` (`backend/database/models/hypothesis.py`)

| Column | Type | Meaning |
|---|---|---|
| `id` | Uuid PK | identity |
| `title`, `statement` | String(512) / Text | free text |
| `status` | String(32) | `hypothesis` / `supported` / `contradicted` / `insufficient_evidence` |
| `confidence` | Float nullable | not a causal effect |
| `falsification_criteria` | Text | free text |
| `claim_ids` | Text (JSON list) | **no FK** — soft link to `claims.id` |
| `evidence_ids` | Text (JSON list) | **no FK** — soft link to `evidence.id` |
| `source_ids`, `product_ids`, `publisher_ids` | Text (JSON list) | soft links (G02) |
| `claim_snapshot` | Text (JSON) | point-in-time snapshot at generation |
| `domain` | String(64) | analytical label |
| `generated_by` | String(64) | `deterministic` / model name |
| `version` | Integer | record version |
| `last_reviewed_at` | DateTime tz | last evidence review |
| `created_at`, `updated_at` | DateTime tz | `TimestampMixin` |

There is **no column** for exposure, outcome, time window, variables, mechanism or any causal specification.

### `claims` (`backend/database/models/claim.py`)

`id` (Uuid PK), `event_id` (**FK → `events.id`, ON DELETE SET NULL**), `subject`, `predicate`, `object`, `claim_type`, `claimed_at`, `sources` (JSON), `confidence`, `verification_status`, `evidence_extracted`, `evidence_attempts`, `supporting_source_count`, `independent_source_count`, `source_independence`, `verification_history`, `evidence_outcome`, `polarity`, `criterion`, `epistemic_class`, `last_verified_at`, `occurred_at`, `occurred_at_precision`, `location`, `created_at`, `updated_at`.
ORM relation: `Claim.evidence` (**one-to-many**), `Claim.event`.

### `evidence`

`id` (Uuid PK), `claim_id` (**FK → `claims.id`, ON DELETE CASCADE, NOT NULL**), `direction` (`supports` / `contradicts` / `context` / `neutral`), `summary`, `source_id` (**FK → `sources.id`**), `document_id` (**FK → `documents.id`**), `weight`, `confidence`, `attribution_type`, `origin_reference`, `origin_publisher_id` (FK → `publishers.id`), `evidence_type`, `locator`, `quote_hash`, `created_at`, `updated_at`.

**There is no Hypothesis↔Claim↔Evidence FK chain.** The only hard links are `evidence.claim_id` and `claim.event_id`. Hypothesis linkage is a JSON list, so it can contain stale or invalid ids.

---

## 3. Mapping Inventory

| Concept | Real model / table | Real relation | Status |
|---|---|---|---|
| Hypothesis identity | `hypotheses.id` (Uuid) | — | Verified |
| Hypothesis causal specification | none | — | **Missing (no column)** |
| Claim linkage | `hypotheses.claim_ids` (JSON) → `claims.id` | soft, no FK | Verified |
| Claim → Event | `claims.event_id` FK → `events.id` | hard | Verified |
| Evidence linkage | `hypotheses.evidence_ids` (JSON) + `evidence.claim_id` FK | soft + hard | Verified |
| Evidence → Source | `evidence.source_id` FK → `sources.id` | hard | Verified |
| Evidence → Document | `evidence.document_id` FK → `documents.id` | hard | Verified |
| Provenance | `source_id` / `document_id` / `attribution_type` / `origin_reference` / `quote_hash` | partial by design | Verified |
| Source independence | `claims.source_independence`, `independent_source_count` + `classify_independence` | present but often NULL/0 | Verified |
| Valid time | `hypotheses` has none; `claims.occurred_at` (+`occurred_at_precision`) | partial | Verified |
| Transaction time | `created_at` (row insert) | present | Verified |
| Observation time | none in Claim / Evidence | **Missing** | Verified |
| Publication time | `claims.claimed_at` | present | Verified |
| Analysis time | `hypotheses.last_reviewed_at` | present | Verified |

---

## 4. Visible and eligible records (`dev.db`, read-only)

Measured with `mode=ro` + `PRAGMA query_only=ON`:

| Table | Rows |
|---|---|
| `hypotheses` | **0** |
| `claims` | 26 |
| `evidence` | 27 |
| `sources` | 476 |
| `events` | 8 |

- Claims with at least one evidence row: 23 of 26.
- Claims with no evidence carrying a `source_id`: 3 of 26.
- Evidence directions: `supports` 27, `contradicts` 0, `context`/`neutral` 0.
- Adaptation over `dev.db`: 0 records, 0 eligible, 0 validated, 0 structurally valid.

**Reason:** there is no Hypothesis row to adapt. Claim and Evidence rows exist, but no causal mapping can start without a Hypothesis record. No record was created, promoted or back-filled.

---

## 5. Why hypotheses are rejected or incomplete

Eligibility is fail-closed and ordered:

1. `UNKNOWN` — no record, or a record without an id.
2. `INCOMPLETE_CAUSAL_SPECIFICATION` — no structured specification; or exposure, outcome or variables missing; or an invalid time scope.
3. `NOT_CAUSAL_HYPOTHESIS` — the specification explicitly declares `declared_causal=False`.
4. `AMBIGUOUS` — exposure == outcome, more than one exposure node, more than one outcome node, or duplicate variable ids.
5. `MISSING_REQUIRED_LINKS` — the record declares claim or evidence ids and none resolve.
6. `INSUFFICIENT_TEMPORAL_INFORMATION` — specification is complete but has no time window.
7. `ELIGIBLE_FOR_CAUSAL_MAPPING` — all of the above pass.

Because the schema has no causal-specification columns, **every real Hypothesis row would classify as `INCOMPLETE_CAUSAL_SPECIFICATION`** unless a caller passes an explicit specification. `title` and `statement` are never parsed. No regex, NLP, LLM or semantic guess is used.

---

## 6. Adapter architecture

`domains/graph/causal_hypothesis_adapter.py` (new, 1.0):

- `CausalSpecification` — explicit structured input: exposure, outcome, time scope, population, variables (`CausalNode`), edges (`CausalEdge`), assumptions, possible confounders, optional `observation_time` / `analysis_time`, `declared_causal`.
- `classify_eligibility(record, spec=…, resolved_claim_ids=…, resolved_evidence_ids=…)` — the fail-closed classifier above.
- `adapt_hypothesis(record, spec=…, claims=…, evidence=…)` — read-only mapping of one record. Accepts ORM objects or plain dict rows.
- `adapt_records(records, specs=…)` — maps loaded row sets.
- `load_records_readonly(path, hypothesis_id=None)` — SELECT-only loading through the project's shared policy `backend.database.sqlite_policy.connect_readonly` (`mode=ro` + `PRAGMA query_only=ON`).
- `summarize(results)` — content-light counts.

No parallel Graph, Evidence Governance, Provenance or Repository capability was created. Provenance uses `canonical_digest` and `classify_independence`; temporal uses `_to_aware`.

The adapter exposes no write method: no `add`, `flush`, `commit`, `delete`, `update` or DDL path.

Path:

```
existing Hypothesis row
  → classify_eligibility
  → read-only claim/evidence resolution (JSON ids + real FKs)
  → adapt_hypothesis
  → evaluate_hypothesis (WP-30.13)
  → read-only validation result / audit dict
```

---

## 7. Connection to WP-30.13

The adapter imports and calls only the existing contract:

- `CausalHypothesis`, `CausalQuestion`, `CausalNode`, `CausalEdge`, `EvidenceRef`, `Assumption`, `TimeMetadata`
- `validate_question`, `evaluate_hypothesis`
- `canonical_digest`

DAG logic, temporal safety, provenance classification and validation are **not** re-implemented. `edges` are copied only from `CausalSpecification.edges`; nothing else can create an edge. `edge_type` stays `HYPOTHESIS_INFLUENCES`.

`STRUCTURALLY_VALID` remains structure only. No causal confidence, effect size or `CAUSALLY_CONFIRMED` value is produced anywhere.

---

## 8. Claim and Evidence mapping status

Per claim, one relationship state is kept, and states are never collapsed:

- `SUPPORTED_CLAIM` — has ≥1 `supports` evidence
- `CONTRADICTED_CLAIM` — has ≥1 `contradicts` evidence and no `supports`
- `CONTRADICTORY_EVIDENCE` — both present
- `INSUFFICIENT_EVIDENCE` — no evidence row
- `UNKNOWN_RELATION` — only `context`/`neutral`/unknown directions

Evidence rules applied:

- Support and contradict evidence are stored separately and both kept.
- Evidence shared by two hypotheses is linked to both, and independence stays `SHARED_SOURCE` or `UNKNOWN` — never `INDEPENDENT`.
- Shared claims stay shared; no duplication and no causal edge.
- Duplicate ids in `evidence_ids` are de-duplicated and reported in `duplicate_refs`.
- Ids that do not resolve are reported in `unresolved_claim_refs` / `unresolved_evidence_refs`; they are not turned into evidence.
- Missing provenance stays `UNKNOWN`/`PARTIAL`; nothing is fabricated.
- Evidence present on a linked claim but absent from `evidence_ids` is still linked and marked `listed_in_record=False`.

---

## 9. Temporal and provenance handling

| Dimension | Source | Rule |
|---|---|---|
| Valid time | `spec.time_scope_from/to` | None stays None; open end noted |
| Transaction time | `hypotheses.created_at` | None stays None, never `now()` |
| Observation time | `spec.observation_time` only | Not stored in Claim/Evidence; usually None |
| Publication time | `max(claims.claimed_at)` | Never used as occurrence time |
| Analysis time | `spec.analysis_time` or `last_reviewed_at` | None stays None |

Notes emitted when relevant: `valid_time_unknown`, `valid_to_open_ended`, `transaction_time_unknown`, `observation_time_not_recorded`, `publication_time_unknown`, `analysis_time_unknown`, `publication_after_transaction_time_late_data`, `occurred_after_publication_conflict`, `occurred_at_unknown`, `approximate_occurred_at`.

Approximate occurrence stays `approximate`. Late-arriving publication is flagged, not deleted.

---

## 10. Read-only guarantees

- `load_records_readonly` uses `connect_readonly` (`mode=ro` + `PRAGMA query_only=ON`, FK policy applied by the shared module). SELECT only.
- The adapter never receives a writable session and never assigns to a record attribute.
- Test `test_adapter_does_not_modify_records`: every mapped column of Hypothesis, Claim and Evidence is identical before and after; `session.dirty` and `session.deleted` stay empty.
- Test `test_adapter_does_not_commit_session`: `commit` is patched and never called.
- Test `test_readonly_connection_rejects_writes`: `DELETE` on the read-only connection raises `sqlite3.OperationalError`.
- Test `test_load_records_readonly_does_not_change_file` and `test_loaded_rows_adapt_to_real_records`: file SHA-256 identical before and after loading and adapting.
- The `dev.db` audit confirmed SHA-256 `e8905d23…10ebbf` before and after, size unchanged.

---

## 11. New tests and exact results

File: `tests/test_wp_30_14_causal_hypothesis_adapter.py` — **49 tests, 49 passed**.

Coverage by group:

- Eligibility (12): eligible, missing exposure, missing outcome, missing variables, missing time window, explicitly non-causal, free text without spec, exposure == outcome, multiple exposure nodes, missing record, unresolved claim refs, fail-closed classifier.
- Claim/Evidence (12): supporting evidence, contradicting evidence kept, no evidence, conflicting evidence, unknown direction, shared evidence not independent, shared claim, incomplete provenance, unknown independence, unresolved evidence ref, duplicate evidence ref, invalid claim ref.
- Temporal (8): publication from `claimed_at`, observation stays None, unknown transaction time not filled with now, open-ended valid_to, late data, invalid time scope, occurred after publication, approximate precision.
- Causal safety (9): free text gives no DAG, shared claim gives no edge, supporting evidence is not confirmation, contradicting evidence never dropped, event precedence gives no edge, association gives no edge, absence of evidence is not negative causality, adapter does not modify records, adapter does not commit.
- Determinism/audit (3): digest order-independent, audit dict has ids only (no claim text), summarize counts.
- Read-only (5): file hash unchanged, loaded rows adapt to real records, write rejected, empty DB, id filter.

Command:

```
PYTHONPATH=backend python -m pytest tests/test_wp_30_14_causal_hypothesis_adapter.py -q
→ 49 passed
```

---

## 12. Regression results

| Lane | Command | Result |
|---|---|---|
| Causal Hypothesis (WP-30.13) | `pytest tests/test_wp_30_13_causal_hypothesis.py -q` | 50 passed (included in the lane below) |
| Graph lane WP-30.2 … WP-30.13 | `pytest tests/test_wp_30_*.py -q --ignore=tests/test_wp_30_14_causal_hypothesis_adapter.py` | **117 passed**, 49 deselected |
| Graph lane incl. WP-30.14 | `pytest tests/test_wp_30_*.py -q` | **166 passed** |
| Source independence lane | `pytest tests/test_independence.py tests/test_claim_independence_correctness.py tests/test_d3b_claim_independence_policy.py tests/test_d3c_claim_independence_hardening.py -q` | **58 passed** |
| Ruff | `ruff check --no-cache` on both new files | All checks passed |
| Compile | `compileall` on both new files | OK |

**Baseline note:** the WP-30.13 report recorded "graph 151 passed" and "independence 76 passed / 4 skipped". The present lane selections give 117 and 58. The difference comes from the selected file set, not from a regression: every selected test passed and no test was removed or skipped by this WP. The exact commands are above so the numbers can be reproduced.

---

## 13. Known Findings

The 7 Known Findings of WP-30.12 are unchanged and were not re-run in this WP. They remain open:

1. `ROLE_MATRIX.md` missing 14 band endpoints.
2. `safe_get` returns `redirect_loop` instead of `too_many_redirects`.
3. Migration `wp052_jobrun_retry_lease_attempt_history.py` uses `server_default=now()`.
4. Registry page count 32 vs 31 in `test_ui_routing_contract`.
5. Multiprocess lock acquires 3/4 on Windows.
6. `test_wp17_migration_triggers_and_revision_columns` expects an older head.
7. `test_wp_p5_production_legacy_rejected` expects `GI_OWNER_AUTH_MANIFEST_PARENT`.

New findings from this WP:

8. `hypotheses` has no causal-specification column, so no stored Hypothesis can reach `ELIGIBLE_FOR_CAUSAL_MAPPING` without caller-supplied structure.
9. `dev.db` has **0** Hypothesis rows, so live linkage to real Causal Hypothesis input cannot be proven here.
10. `dev.db` evidence is 100% `supports`; no `contradicts` row exists, so the contradicting path is proven only with test fixtures.
11. Observation time is not stored in Claim or Evidence. The WP-30.13 validator therefore returns `INSUFFICIENT_TEMPORAL_INFO` for records without a caller-supplied observation time.
12. `publication_time` is taken from `claims.claimed_at` (a convention). It is flagged in `temporal_notes`.

---

## 14. Database and migration confirmation

- No `INSERT`, `UPDATE`, `DELETE`, DDL, seed or backfill ran anywhere.
- No migration file was created; `db/migrations` count stays 93.
- `dev.db` opened only with `file:dev.db?mode=ro` + `PRAGMA query_only=ON`; SHA-256 and size identical before and after.
- PostgreSQL was **not** contacted. A read-only PostgreSQL path was not added or exercised; the adapter works on loaded rows, so a PG loader stays a documented gap rather than an untested claim.
- No service, container or scheduler was stopped or restarted.
- No commit, push, reset, checkout, clean or stash.

---

## 15. Remaining limitations

1. No Hypothesis rows exist in `dev.db`. Real end-to-end proof (real record → eligible → validated) is **not** claimed; it was proven only on disposable ORM fixtures and a temp SQLite file built from the real models.
2. There is no causal-specification storage. Eligibility for real data will stay `INCOMPLETE_CAUSAL_SPECIFICATION` until an owner-authorized schema change or an explicit caller-supplied specification exists.
3. PostgreSQL read-only access is not implemented in this WP.
4. Observation time has no source column; it must come from an explicit specification.
5. `CausalSpecification` is a plain dataclass, not persisted, not versioned, and has no parallel manifest — by design.

---

## 16. What is really connected, and what is only contract or fixture

| Item | State |
|---|---|
| Real tables, columns and FKs of Hypothesis / Claim / Evidence | **Connected** (read) |
| Real `dev.db` read-only loading path | **Connected** (returns 0 hypotheses) |
| Claim → Evidence linkage through `evidence.claim_id` | **Connected** in fixtures; no hypothesis row to bind in `dev.db` |
| Hypothesis → Claim/Evidence JSON linkage | **Connected** in fixtures; not exercised on real data |
| Provenance / independence helpers | **Connected** (existing code reused) |
| WP-30.13 validator | **Connected** and called |
| Eligibility for real `dev.db` records | **Not exercised** (0 hypotheses) |
| Causal specification | **Contract only** (no storage) |
| Contradicting-evidence path | **Fixture only** (no such row in `dev.db`) |
| PostgreSQL read-only path | **Not implemented** |

---

## 17. Next WP proposal

**WP-30.15 — Causal Specification Storage Decision Gate (owner-authorized).**

Goal: decide and, only with explicit owner authorization, add a minimal, additive storage for exposure / outcome / time window / variables, plus a read-only PostgreSQL loader for the adapter. Until that gate passes, WP-30.14 stays at `VERIFIED_WITH_FINDINGS` and no Hypothesis may be promoted to a causal mapping by inference.

---

## Final rule check

The chain Hypothesis → Claim → Evidence → Causal Hypothesis Graph is now traceable by id and digest, read-only, with no fabricated provenance and no causal claim derived from association, precedence or supporting evidence. No real record was modified, and no causal hypothesis is presented as proven.
