# WP-30.13 — Causal Hypothesis Graph: Pure Domain Logic & Validation

## 1. Verdict

**VERIFIED**

Pure causal-hypothesis contract delivered: typed question, variable roles, DAG validation, temporal safety, evidence/provenance reuse, status semantics, canonicalization. 50 new tests pass; graph suite 151 passed (baseline 101 preserved); independence regression 76 passed; ruff and compile clean. No migration, no DB write, no causal confirmation or effect estimate produced.

## 2. Baseline Before/After

| Item | Before | After |
|---|---|---|
| Git HEAD | 190ea0e10da6280762879bcccb572ac1273214e1 | unchanged |
| dev.db SHA-256 | e8905d23...ff10ebbf | unchanged |
| Migrations | 93 | unchanged |
| Working tree | 1602 entries | 1605 entries (+1 module, +1 test, +1 report) |

No Baseline drift.

## 3. Existing Architecture Reviewed

Reused (no parallel implementation):
- `domains/graph/resolution.py` — entity resolution.
- `domains/graph/temporal.py` — `_to_aware`, interval helpers.
- `domains/graph/provenance.py` — `canonical_digest`, `classify_independence`.
- `domains/graph/claim_evidence_graph.py` — evidence direction model.
- `domains/graph/event_graph.py` — event/actor graph.
- Existing `Hypothesis`, `Claim`, `Evidence` models and HypothesisStatus.
- Stage 8 docs (architecture, temporal, test strategy, roadmap, dependency map, risk).

No new Graph Engine, Source Registry, Provenance Ledger or Temporal Engine was created.

## 4. Files Created

- `domains/graph/causal_hypothesis.py` — pure domain module.
- `tests/test_wp_30_13_causal_hypothesis.py` — 50 tests.
- this report.

## 5. Domain & Graph Contract

- `CausalQuestion`: exposure, outcome, optional time scope, domain, population.
- `CausalNode`: variable_id, role in {exposure, outcome, confounder, mediator, collider, context}, optional entity ref.
- `CausalEdge`: from, to, `edge_type = HYPOTHESIS_INFLUENCES` (never `CAUSES`), sign, mechanism, time lag, evidence ids.
- `CausalHypothesis`: nodes, edges, known/possible confounders, assumptions, data/identification limitations, alternative explanations, falsification conditions, evidence refs, five time dimensions, version `1.0`.
- Roles are explicit input; never inferred from text, actors or co-occurrence.

## 6. DAG Validation

`validate_dag` rejects: empty/duplicate node ids, invalid roles, missing endpoints, self-loops, duplicate edges, non-hypothesis edge types, and directed cycles (DFS). Opposite-direction edges on the same pair form a cycle and are rejected. A valid DAG is structural consistency only, not causal proof.

## 7. Temporal Safety

- Five time dimensions kept separate: valid, transaction, observation, publication, analysis.
- Unknown time stays `None`; no `now()` fabrication.
- `temporal_precedence` returns `PRECEDED / FOLLOWED / CONCURRENT / UNKNOWN`, never a causal verdict.
- Missing time yields `INSUFFICIENT_TEMPORAL_INFO`, not a fabricated timestamp.

## 8. Evidence & Provenance Integration

- Evidence refs use existing project ids (`evidence_id`, `claim_id`, `source_id`, `document_id`); no ids are generated.
- Supporting and contradicting evidence are both kept.
- Contradiction is not auto-resolved and produces `CONTRADICTORY_EVIDENCE`.
- Source independence uses `classify_independence`; shared/unknown independence yields `UNKNOWN_SOURCE_INDEPENDENCE`, never assumed independent.
- No new evidence or provenance is created.

## 9. Causal Safety Guarantees

- Association, co-occurrence, shared actors, precedence and supporting claims never create a causal edge.
- Only `HYPOTHESIS_INFLUENCES` edges are accepted; `CAUSES` is rejected.
- Status `STRUCTURALLY_VALID` is not `CAUSALLY_CONFIRMED`.
- No causal confidence, effect, effect size, ATE, counterfactual or “cause of event” is produced.
- Missing data stays missing, not “no effect”.
- Epistemic levels capped below calibrated model.

## 10. Canonicalization & Versioning

- `canonical_payload` sorts nodes, edges, evidence, assumptions, confounders, alternatives and falsification conditions.
- `hypothesis_digest` is stable and order-independent.
- Version `1.0` included in payload. Reuses `canonical_digest`. No parallel manifest.

## 11. Tests and Results

Command: `cd backend && PYTHONPATH=. python -m pytest ../tests/test_wp_30_13_causal_hypothesis.py -q`
Result: **50 passed**.

Coverage: question validation, DAG (valid, cycle, self-loop, duplicate, missing endpoint, roles, reverse edge), temporal (precedence, unknown, dimensions, missing not now, late data), evidence (support/contradict/shared/missing/unknown direction), status semantics, causal safety negatives, determinism.

## 12. Regression Results

Command: graph + WP-30.1..30.8 + WP-30.13 tests.
Result: **151 passed** (101 baseline + 50 new).

Command: `pytest ../tests -k "independence or corroborat" -q`
Result: **76 passed, 4 skipped**.

Ruff: clean. Compile: ok.

Known Findings from WP-30.12 (7 residual failures) remain documented and were not touched or hidden.

## 13. Limitations & Known Findings

- Pure logic only: no persistence, API, UI or jobs.
- No causal inference, effect estimation, counterfactual, do-calculus or confounder discovery.
- Bitemporal persistence still requires a migration (owner authorization).
- 7 WP-30.12 residual test failures remain (known, unrelated).

## 14. Database & Migration

No DDL/DML/seed/backfill. No migration created or executed. `dev.db` and PostgreSQL unchanged. Git HEAD unchanged.

## 15. Next WP Proposal

**WP-30.14 — Causal Hypothesis Evidence Binding (read-only integration).**
Goal: connect existing `Hypothesis`/`Claim`/`Evidence` rows to `CausalHypothesis` views without schema change, plus an as-of evaluation helper. No inference, no persistence.

## 16. Built vs Design-only

Built: domain types, DAG validator, temporal safety, evidence binding contract, status semantics, canonical digest, tests.
Design-only: persistence, causal inference, effect estimation, transmission graph, analytics, API/UI.
