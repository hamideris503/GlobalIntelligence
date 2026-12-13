"""WP-30.17 — Causal Assessment Orchestrator: end-to-end workflow tests.

All fixtures are test-only. No database, no engine, no file, no network.
"""

from __future__ import annotations

import json
from dataclasses import replace
from datetime import UTC, datetime
from pathlib import Path

from domains.graph.causal_assessment_orchestrator import (
    REFERENCE_SCOPE_REAL,
    REFERENCE_SCOPE_TEST_ONLY,
    STAGE_AUDIT,
    STAGE_COMPLETED,
    STAGE_DAG,
    STAGE_ELIGIBILITY,
    STAGE_FAILED,
    STAGE_SKIPPED,
    STAGE_SPECIFICATION,
    STAGES,
    WORKFLOW_BLOCKED,
    WORKFLOW_COMPLETED,
    WORKFLOW_INPUT_VERSION,
    WORKFLOW_INSUFFICIENT_SPECIFICATION,
    WORKFLOW_INVALID_INPUT,
    WORKFLOW_NOT_EVALUATED,
    WORKFLOW_PARTIALLY_COMPLETED,
    WORKFLOW_STATUSES,
    CausalAssessmentRequest,
    run_causal_assessment,
    summarize_workflow,
)
from domains.graph.causal_evidence_assessment import (
    COVERAGE_NO_LINKED_EVIDENCE,
    FORBIDDEN_METRIC_NAMES,
    ROLE_EXPOSURE_EVIDENCE,
    ROLE_OUTCOME_EVIDENCE,
    TARGET_EDGE,
    TARGET_POSSIBLE_CONFOUNDER,
    TARGET_VARIABLE,
    ClaimInput,
    EvidenceAssignmentInput,
    EvidenceInput,
    specification_record_from_hypothesis,
)
from domains.graph.causal_hypothesis import (
    DIRECTION_CONTRADICTS,
    DIRECTION_SUPPORTS,
    ROLE_CONFOUNDER,
    ROLE_EXPOSURE,
    ROLE_MEDIATOR,
    ROLE_OUTCOME,
    AlternativeExplanation,
    Assumption,
    CausalEdge,
    CausalNode,
    FalsificationCondition,
)
from domains.graph.causal_hypothesis_adapter import (
    ELIGIBLE_FOR_CAUSAL_MAPPING,
    AdapterResult,
    CausalSpecification,
    EligibilityResult,
    adapt_hypothesis,
)
from domains.graph.causal_specification_persistence import CausalSpecificationRecord

T0 = datetime(2026, 1, 1, tzinfo=UTC)
T1 = datetime(2026, 3, 1, tzinfo=UTC)
T2 = datetime(2026, 5, 1, tzinfo=UTC)
T3 = datetime(2026, 6, 1, tzinfo=UTC)

HYP = "11111111-1111-4111-8111-111111111111"
SPEC_ID = "99999999-9999-4999-8999-999999999999"
CLAIM_A = "22222222-2222-4222-8222-222222222222"
CLAIM_B = "33333333-3333-4333-8333-333333333333"
CLAIM_GHOST = "dddddddd-dddd-4ddd-8ddd-dddddddddddd"
EV_A = "aaaaaaa1-aaaa-4aaa-8aaa-aaaaaaaaaaa1"
EV_B = "aaaaaaa2-aaaa-4aaa-8aaa-aaaaaaaaaaa2"
EV_C = "aaaaaaa3-aaaa-4aaa-8aaa-aaaaaaaaaaa3"
EV_GHOST = "aaaaaaa9-aaaa-4aaa-8aaa-aaaaaaaaaaa9"
SRC_A = "bbbbbbb1-bbbb-4bbb-8bbb-bbbbbbbbbbb1"
SRC_B = "bbbbbbb2-bbbb-4bbb-8bbb-bbbbbbbbbbb2"
SRC_C = "bbbbbbb3-bbbb-4bbb-8bbb-bbbbbbbbbbb3"
DOC_A = "ccccccc1-cccc-4ccc-8ccc-ccccccccccc1"
DOC_B = "ccccccc2-cccc-4ccc-8ccc-ccccccccccc2"
DOC_C = "ccccccc3-cccc-4ccc-8ccc-ccccccccccc3"

ALT = "global demand shock instead of policy"
FALS = "inflation does not fall after twelve months"


# ---------------------------------------------------------------------------
# Fixtures (test-only identifiers, clearly marked)
# ---------------------------------------------------------------------------


def _spec(**overrides) -> CausalSpecification:
    base = {
        "exposure": "rate_hike",
        "outcome": "inflation",
        "time_scope_from": T0,
        "time_scope_to": T3,
        "domain": "macro",
        "population": "euro area",
        "variables": [
            CausalNode("rate_hike", ROLE_EXPOSURE),
            CausalNode("inflation", ROLE_OUTCOME),
            CausalNode("credit", ROLE_MEDIATOR),
            CausalNode("oil_supply", ROLE_CONFOUNDER),
        ],
        "edges": [
            CausalEdge("rate_hike", "credit", mechanism="credit channel"),
            CausalEdge("credit", "inflation"),
        ],
        "assumptions": [Assumption("policy transmission is stable", resolved=False)],
        "possible_confounders": ["fiscal_policy"],
        "observation_time": T2,
        "analysis_time": T2,
    }
    base.update(overrides)
    return CausalSpecification(**base)


def _claim_row(claim_id: str, source_id: str) -> dict:
    return {
        "id": claim_id,
        "event_id": None,
        "subject": "central bank",
        "predicate": "changed",
        "object": "policy",
        "claim_type": None,
        "claimed_at": T1,
        "sources": json.dumps([source_id]),
        "verification_status": "verified",
        "polarity": None,
        "epistemic_class": None,
        "occurred_at": T0,
        "occurred_at_precision": "exact",
        "last_verified_at": None,
    }


def _evidence_row(eid: str, claim_id: str, source_id: str, doc_id: str) -> dict:
    return {
        "id": eid,
        "claim_id": claim_id,
        "direction": "supports",
        "source_id": source_id,
        "document_id": doc_id,
        "weight": 0.7,
        "confidence": 0.8,
        "attribution_type": None,
        "origin_publisher_id": None,
        "evidence_type": "quote",
        "quote_hash": "a" * 64,
    }


def _claim_inputs() -> tuple[ClaimInput, ...]:
    return (
        ClaimInput(CLAIM_A, source_ids=(), verification_status="verified", occurred_at=T0),
        ClaimInput(CLAIM_B, source_ids=(), verification_status="verified", occurred_at=T0),
    )


def _evidence_inputs() -> tuple[EvidenceInput, ...]:
    return (
        EvidenceInput(
            evidence_id=EV_A,
            claim_id=CLAIM_A,
            source_id=SRC_A,
            document_id=DOC_A,
            direction=DIRECTION_SUPPORTS,
            occurred_at=T1,
            published_at=T1,
            retrieved_at=T1,
        ),
        EvidenceInput(
            evidence_id=EV_B,
            claim_id=CLAIM_B,
            source_id=SRC_B,
            document_id=DOC_B,
            direction=DIRECTION_SUPPORTS,
            occurred_at=T1,
            published_at=T1,
            retrieved_at=T1,
        ),
        EvidenceInput(
            evidence_id=EV_C,
            claim_id=CLAIM_B,
            source_id=SRC_C,
            document_id=DOC_C,
            direction=DIRECTION_SUPPORTS,
            occurred_at=T1,
            published_at=T1,
            retrieved_at=T1,
        ),
    )


def _assignment(
    evidence_id: str,
    target_kind: str,
    target_id: str,
    role: str,
    claim_id: str | None,
    *,
    direct: bool = True,
) -> EvidenceAssignmentInput:
    return EvidenceAssignmentInput(
        evidence_id=evidence_id,
        target_kind=target_kind,
        target_id=target_id,
        role=role,
        claim_id=claim_id,
        direct=direct,
        origin="explicit_caller",
    )


def _assignments() -> tuple[EvidenceAssignmentInput, ...]:
    return (
        _assignment(EV_A, TARGET_VARIABLE, "rate_hike", ROLE_EXPOSURE_EVIDENCE, CLAIM_A),
        _assignment(EV_B, TARGET_VARIABLE, "inflation", ROLE_OUTCOME_EVIDENCE, CLAIM_B),
        _assignment(EV_C, TARGET_VARIABLE, "credit", "MEDIATOR_EVIDENCE", CLAIM_B),
        _assignment(EV_C, TARGET_VARIABLE, "oil_supply", "CONFOUNDER_EVIDENCE", CLAIM_B),
        _assignment(EV_A, TARGET_EDGE, "rate_hike->credit", "MECHANISM_EVIDENCE", CLAIM_A),
        _assignment(EV_B, TARGET_EDGE, "credit->inflation", "MECHANISM_EVIDENCE", CLAIM_B),
        _assignment(
            EV_B,
            TARGET_POSSIBLE_CONFOUNDER,
            "fiscal_policy",
            "CONFOUNDER_EVIDENCE",
            CLAIM_B,
        ),
    )


def _adapter(
    *,
    spec: CausalSpecification | None | object = ...,
    claim_ids: tuple[str, ...] = (CLAIM_A, CLAIM_B),
    evidence_ids: tuple[str, ...] = (EV_A, EV_B, EV_C),
    claims: tuple[dict, ...] | None = None,
    evidence: tuple[dict, ...] | None = None,
) -> AdapterResult:
    if spec is ...:
        spec = _spec()
    claim_rows = (
        claims
        if claims is not None
        else (_claim_row(CLAIM_A, SRC_A), _claim_row(CLAIM_B, SRC_B))
    )
    evidence_rows = (
        evidence
        if evidence is not None
        else (
            _evidence_row(EV_A, CLAIM_A, SRC_A, DOC_A),
            _evidence_row(EV_B, CLAIM_B, SRC_B, DOC_B),
            _evidence_row(EV_C, CLAIM_B, SRC_C, DOC_C),
        )
    )
    record = {
        "id": HYP,
        "title": "rates and inflation",
        "statement": "Free text only.",
        "status": "hypothesis",
        "confidence": None,
        "falsification_criteria": None,
        "claim_ids": json.dumps(list(claim_ids)),
        "evidence_ids": json.dumps(list(evidence_ids)),
        "source_ids": "[]",
        "domain": "macro",
        "generated_by": "test",
        "version": 1,
        "last_reviewed_at": T2,
        "created_at": T0,
        "updated_at": T0,
    }
    return adapt_hypothesis(record, spec=spec, claims=list(claim_rows), evidence=list(evidence_rows))


_UNSET = object()


def _request(**overrides) -> CausalAssessmentRequest:
    result = overrides.pop("hypothesis_result", None) or _adapter()
    spec = overrides.pop("specification", _UNSET)
    if spec is _UNSET:
        spec = (
            specification_record_from_hypothesis(
                result.causal_hypothesis, specification_id=SPEC_ID
            )
            if result.causal_hypothesis is not None
            else None
        )
    has_evidence = result.causal_hypothesis is not None and bool(result.evidence_links)
    base = {
        "hypothesis_result": result,
        "specification": spec,
        "evidence": _evidence_inputs() if has_evidence else (),
        "claims": _claim_inputs(),
        "assignments": _assignments() if has_evidence else (),
        "alternative_explanations": (AlternativeExplanation(ALT, evidence_ids=[EV_A]),),
        "falsification_conditions": (FalsificationCondition(FALS, evidence_ids=[EV_B]),),
        "reference_scope": REFERENCE_SCOPE_TEST_ONLY,
    }
    base.update(overrides)
    return CausalAssessmentRequest(**base)


def _run(**overrides):
    return run_causal_assessment(_request(**overrides))


def _stage(audit, name: str):
    for stage in audit.stages:
        if stage.stage == name:
            return stage
    raise AssertionError(f"stage missing: {name}")


def _codes(audit) -> set[str]:
    return {finding.code for finding in audit.findings}


def _blocking_codes(audit) -> set[str]:
    return {finding.code for finding in audit.findings if finding.blocking}


# ---------------------------------------------------------------------------
# 1. Contract and full valid flow
# ---------------------------------------------------------------------------


def test_request_contract_is_versioned() -> None:
    assert _request().contract_version == WORKFLOW_INPUT_VERSION == "1.0"


def test_all_stages_are_present_in_order() -> None:
    audit = _run()
    assert [stage.stage for stage in audit.stages] == list(STAGES)
    assert [stage.stage for stage in audit.stages][0] == STAGE_ELIGIBILITY
    assert [stage.stage for stage in audit.stages][-1] == STAGE_AUDIT


def test_full_valid_flow_completes() -> None:
    audit = _run()
    assert audit.workflow_status == WORKFLOW_COMPLETED
    assert audit.workflow_status in WORKFLOW_STATUSES
    assert audit.assessment is not None
    assert audit.assessment.overall_status == "ASSESSMENT_COMPLETE_WITH_LIMITATIONS"
    assert all(stage.outcome == STAGE_COMPLETED for stage in audit.stages)


def test_full_flow_audit_contains_required_sections() -> None:
    payload = _run().to_audit_dict()
    for key in (
        "workflow_version",
        "hypothesis_reference",
        "specification",
        "inputs",
        "stages",
        "findings",
        "workflow_status",
        "assessment",
        "reference_scope",
        "unresolved",
    ):
        assert key in payload
    assert payload["hypothesis_reference"] == HYP
    assert payload["specification"]["version"] == 1
    assert payload["specification"]["digest"]
    assert payload["reference_scope"] == REFERENCE_SCOPE_TEST_ONLY


def test_assessment_sections_are_kept() -> None:
    payload = _run().to_audit_dict()["assessment"]
    for key in (
        "component_coverage",
        "direction_summary",
        "contradiction_summary",
        "provenance",
        "independence",
        "temporal",
        "alternative_explanations",
        "falsification_conditions",
        "unknowns",
        "missing_information",
        "findings",
    ):
        assert key in payload


def test_summary_counts_are_consistent() -> None:
    audit = _run()
    summary = summarize_workflow(audit)
    assert summary["workflow_status"] == WORKFLOW_COMPLETED
    assert summary["stages_completed"] == len(STAGES)
    assert summary["stages_failed"] == 0
    assert summary["blocking_findings"] == 0
    assert summary["digest"] == audit.digest


# ---------------------------------------------------------------------------
# 2. Stage A — eligibility
# ---------------------------------------------------------------------------


def test_missing_adapter_result_is_invalid_input() -> None:
    audit = run_causal_assessment(
        CausalAssessmentRequest(hypothesis_result=None)  # type: ignore[arg-type]
    )
    assert audit.workflow_status == WORKFLOW_INVALID_INPUT
    assert "missing_hypothesis_result" in _codes(audit)
    assert audit.assessment is None


def test_ineligible_hypothesis_blocks_the_flow() -> None:
    result = _adapter(spec=None)
    audit = run_causal_assessment(_request(hypothesis_result=result, specification=None))
    assert audit.workflow_status == WORKFLOW_INSUFFICIENT_SPECIFICATION
    assert _stage(audit, STAGE_ELIGIBILITY).outcome == STAGE_FAILED
    assert _stage(audit, STAGE_DAG).outcome == STAGE_SKIPPED
    assert audit.assessment is None


def test_ambiguous_hypothesis_is_blocked() -> None:
    result = _adapter(spec=_spec(exposure="inflation", outcome="inflation"))
    audit = run_causal_assessment(_request(hypothesis_result=result, specification=None))
    assert audit.workflow_status == WORKFLOW_BLOCKED
    assert "hypothesis_not_eligible" in _codes(audit)


def test_unresolved_adapter_reference_blocks_assessment() -> None:
    result = _adapter(claim_ids=(CLAIM_A, CLAIM_GHOST), evidence_ids=(EV_A, EV_B, EV_C))
    audit = run_causal_assessment(_request(hypothesis_result=result))
    assert audit.workflow_status in (WORKFLOW_BLOCKED, WORKFLOW_INVALID_INPUT)
    assert audit.assessment is None


def test_eligible_without_causal_hypothesis_is_invalid() -> None:
    result = AdapterResult(
        hypothesis_id=HYP,
        eligibility=EligibilityResult(status=ELIGIBLE_FOR_CAUSAL_MAPPING),
        causal_hypothesis=None,
    )
    audit = run_causal_assessment(_request(hypothesis_result=result))
    assert audit.workflow_status == WORKFLOW_INVALID_INPUT
    assert "missing_causal_hypothesis" in _codes(audit)


def test_missing_hypothesis_id_is_invalid() -> None:
    result = _adapter()
    result.hypothesis_id = None
    audit = run_causal_assessment(_request(hypothesis_result=result))
    assert audit.workflow_status == WORKFLOW_INVALID_INPUT
    assert "missing_hypothesis_reference" in _codes(audit)


# ---------------------------------------------------------------------------
# 3. Stage B — specification
# ---------------------------------------------------------------------------


def test_missing_specification_stops_before_dag() -> None:
    audit = _run(specification=None)
    assert audit.workflow_status == WORKFLOW_INSUFFICIENT_SPECIFICATION
    assert _stage(audit, STAGE_SPECIFICATION).outcome == STAGE_FAILED
    assert _stage(audit, STAGE_DAG).outcome == STAGE_SKIPPED
    assert "specification_not_provided" in _codes(audit)
    assert audit.assessment is None


def test_specification_of_another_hypothesis_is_invalid() -> None:
    other = "88888888-8888-4888-8888-888888888888"
    audit = _run(specification=replace(_request().specification, hypothesis_id=other))
    assert audit.workflow_status == WORKFLOW_INVALID_INPUT
    assert "specification_hypothesis_mismatch" in _codes(audit)


def test_specification_digest_must_be_reproducible() -> None:
    spec = replace(_request().specification, content_digest="0" * 64)
    audit = _run(specification=spec)
    assert audit.workflow_status == WORKFLOW_INVALID_INPUT
    assert "specification_digest_problem" in _codes(audit)


def test_invalid_specification_status_is_rejected() -> None:
    audit = _run(specification=replace(_request().specification, status="MAYBE"))
    assert audit.workflow_status == WORKFLOW_INVALID_INPUT
    assert "specification_problem" in _codes(audit)


def test_exposure_mismatch_is_rejected() -> None:
    audit = _run(specification=replace(_request().specification, exposure="other"))
    assert audit.workflow_status == WORKFLOW_INVALID_INPUT
    assert "specification_exposure_mismatch" in _codes(audit)


def test_time_window_must_be_ordered() -> None:
    result = _adapter()
    hypothesis = result.causal_hypothesis
    inverted = replace(
        hypothesis,
        question=replace(hypothesis.question, time_scope_from=T3, time_scope_to=T0),
    )
    bad_spec = specification_record_from_hypothesis(inverted, specification_id=SPEC_ID)
    audit = run_causal_assessment(
        _request(hypothesis_result=result, specification=bad_spec)
    )
    assert audit.workflow_status == WORKFLOW_INVALID_INPUT
    assert "specification_problem" in _codes(audit)


# ---------------------------------------------------------------------------
# 4. Stage C — DAG
# ---------------------------------------------------------------------------


def test_invalid_dag_is_invalid_input() -> None:
    result = _adapter(
        spec=_spec(
            edges=[
                CausalEdge("rate_hike", "credit"),
                CausalEdge("credit", "rate_hike"),
            ]
        )
    )
    audit = run_causal_assessment(_request(hypothesis_result=result))
    assert audit.workflow_status == WORKFLOW_INVALID_INPUT
    assert _stage(audit, STAGE_DAG).outcome == STAGE_FAILED
    assert any(f.code == "invalid_dag" for f in audit.findings)
    assert audit.assessment is None


def test_invalid_variable_role_is_reported() -> None:
    result = _adapter(
        spec=_spec(
            variables=[
                CausalNode("rate_hike", "treatment"),
                CausalNode("inflation", ROLE_OUTCOME),
            ]
        )
    )
    audit = run_causal_assessment(_request(hypothesis_result=result))
    assert audit.workflow_status == WORKFLOW_INVALID_INPUT
    assert "invalid_variable_role" in _codes(audit)


# ---------------------------------------------------------------------------
# 5. Stage D — reference integrity
# ---------------------------------------------------------------------------


def test_missing_claim_input_is_invalid() -> None:
    audit = _run(claims=(ClaimInput(CLAIM_A),))
    assert audit.workflow_status == WORKFLOW_INVALID_INPUT
    assert "claim_not_provided" in _codes(audit)
    assert audit.assessment is None


def test_missing_evidence_input_is_invalid() -> None:
    pair = (_evidence_inputs()[0], _evidence_inputs()[1])
    audit = _run(evidence=pair)
    assert audit.workflow_status == WORKFLOW_INVALID_INPUT
    assert "evidence_not_provided" in _codes(audit)


def test_evidence_direction_mismatch_is_invalid() -> None:
    evidence = tuple(
        replace(item, direction=DIRECTION_CONTRADICTS) if item.evidence_id == EV_A else item
        for item in _evidence_inputs()
    )
    audit = _run(evidence=evidence)
    assert audit.workflow_status == WORKFLOW_INVALID_INPUT
    assert "evidence_direction_mismatch" in _codes(audit)


def test_evidence_provenance_mismatch_is_invalid() -> None:
    evidence = tuple(
        replace(item, source_id=SRC_C) if item.evidence_id == EV_A else item
        for item in _evidence_inputs()
    )
    audit = _run(evidence=evidence)
    assert audit.workflow_status == WORKFLOW_INVALID_INPUT
    assert "evidence_provenance_mismatch" in _codes(audit)


def test_extra_claim_is_reported_and_not_used() -> None:
    audit = _run(claims=_claim_inputs() + (ClaimInput(CLAIM_GHOST),))
    assert "claim_outside_hypothesis" in _codes(audit)
    assert CLAIM_GHOST in audit.input_claim_ids
    assert CLAIM_GHOST not in audit.used_claim_ids
    assert audit.workflow_status == WORKFLOW_COMPLETED


def test_extra_evidence_is_reported_and_not_used() -> None:
    extra = EvidenceInput(
        evidence_id=EV_GHOST,
        claim_id=CLAIM_A,
        source_id=SRC_A,
        document_id=DOC_A,
        direction=DIRECTION_SUPPORTS,
        occurred_at=T1,
        published_at=T1,
        retrieved_at=T1,
    )
    audit = _run(evidence=_evidence_inputs() + (extra,))
    assert "evidence_outside_hypothesis" in _codes(audit)
    assert EV_GHOST in audit.input_evidence_ids
    assert EV_GHOST not in audit.used_evidence_ids
    assert all(f.code != "evidence_not_provided" for f in audit.findings)


def test_duplicate_claim_input_is_deduplicated() -> None:
    audit = _run(claims=_claim_inputs() + (_claim_inputs()[0],))
    assert audit.input_claim_ids == sorted([CLAIM_A, CLAIM_B])
    assert audit.workflow_status == WORKFLOW_COMPLETED


# ---------------------------------------------------------------------------
# 6. Stage E — assignment integrity
# ---------------------------------------------------------------------------


def test_assignment_for_foreign_evidence_is_excluded() -> None:
    bad = _assignment(EV_GHOST, TARGET_VARIABLE, "rate_hike", ROLE_EXPOSURE_EVIDENCE, CLAIM_A)
    audit = _run(assignments=_assignments() + (bad,))
    assert "assignment_evidence_not_in_hypothesis" in _codes(audit)
    assert any(
        item.evidence_id == EV_GHOST for item in audit.excluded_assignments
    )
    assert audit.workflow_status == WORKFLOW_PARTIALLY_COMPLETED


def test_assignment_claim_mismatch_is_excluded() -> None:
    bad = _assignment(EV_A, TARGET_VARIABLE, "inflation", ROLE_OUTCOME_EVIDENCE, CLAIM_B)
    audit = _run(assignments=_assignments() + (bad,))
    assert "assignment_claim_mismatch" in _codes(audit)
    assert any(item.reason == "assignment_claim_mismatch" for item in audit.excluded_assignments)
    assert audit.workflow_status == WORKFLOW_PARTIALLY_COMPLETED


def test_assignment_to_missing_node_is_not_used() -> None:
    audit = _run(
        assignments=_assignments()
        + (
            _assignment(
                EV_A, TARGET_VARIABLE, "not_a_variable", ROLE_EXPOSURE_EVIDENCE, CLAIM_A
            ),
        )
    )
    assert audit.assessment is not None
    assert any(
        finding.code == "unresolved_target"
        for finding in audit.assessment.findings
    )
    assert audit.workflow_status == WORKFLOW_PARTIALLY_COMPLETED


def test_assignment_to_missing_edge_is_not_used() -> None:
    audit = _run(
        assignments=_assignments()
        + (
            _assignment(EV_A, TARGET_EDGE, "credit->oil_supply", "MECHANISM_EVIDENCE", CLAIM_A),
        )
    )
    assert any(
        finding.code == "unresolved_target"
        for finding in audit.assessment.findings
    )


def test_indirect_edge_assignment_is_excluded() -> None:
    bad = _assignment(
        EV_A, TARGET_EDGE, "rate_hike->credit", "MECHANISM_EVIDENCE", CLAIM_A, direct=False
    )
    audit = _run(
        assignments=tuple(
            item for item in _assignments() if item.target_kind != TARGET_EDGE
        )
        + (bad,)
    )
    assert "indirect_edge_assignment" in _codes(audit)
    assert audit.workflow_status == WORKFLOW_PARTIALLY_COMPLETED


def test_duplicate_assignment_is_excluded_once() -> None:
    audit = _run(assignments=_assignments() + (_assignments()[0],))
    assert "duplicate_assignment" in _codes(audit)
    assert any(item.reason == "duplicate_assignment" for item in audit.excluded_assignments)
    assert audit.workflow_status == WORKFLOW_PARTIALLY_COMPLETED


def test_mixed_direct_and_indirect_on_one_target_is_excluded() -> None:
    direct = _assignment(EV_A, TARGET_VARIABLE, "rate_hike", ROLE_EXPOSURE_EVIDENCE, CLAIM_A)
    indirect = _assignment(
        EV_A, TARGET_VARIABLE, "rate_hike", ROLE_EXPOSURE_EVIDENCE, CLAIM_A, direct=False
    )
    audit = _run(assignments=(direct, indirect))
    assert "mixed_direct_and_indirect" in _codes(audit)
    assert all(
        item.reason == "mixed_direct_and_indirect" for item in audit.excluded_assignments
    )


def test_mixed_reference_scope_is_invalid() -> None:
    audit = _run(declared_real_reference_ids=frozenset({EV_A}))
    assert audit.workflow_status == WORKFLOW_INVALID_INPUT
    assert "mixed_reference_scope" in _codes(audit)


def test_invalid_reference_scope_is_invalid() -> None:
    audit = _run(reference_scope="PRODUCTION")
    assert audit.workflow_status == WORKFLOW_INVALID_INPUT
    assert "invalid_reference_scope" in _codes(audit)


def test_real_reference_scope_is_accepted() -> None:
    audit = _run(reference_scope=REFERENCE_SCOPE_REAL)
    assert audit.workflow_status == WORKFLOW_COMPLETED
    assert audit.to_audit_dict()["reference_scope"] == REFERENCE_SCOPE_REAL


# ---------------------------------------------------------------------------
# 7. Stage F/G — assessment integration and partial results
# ---------------------------------------------------------------------------


def test_contradictory_evidence_is_partial_and_kept() -> None:
    evidence = tuple(
        replace(item, direction=DIRECTION_CONTRADICTS) if item.evidence_id == EV_A else item
        for item in _evidence_inputs()
    )
    claims = _claim_inputs()
    adapter = _adapter(
        evidence=(
            dict(_evidence_row(EV_A, CLAIM_A, SRC_A, DOC_A), direction="contradicts"),
            _evidence_row(EV_B, CLAIM_B, SRC_B, DOC_B),
            _evidence_row(EV_C, CLAIM_B, SRC_C, DOC_C),
        )
    )
    audit = run_causal_assessment(
        _request(hypothesis_result=adapter, evidence=evidence, claims=claims)
    )
    assert audit.workflow_status == WORKFLOW_PARTIALLY_COMPLETED
    assert audit.assessment.overall_status == "CONTRADICTORY_EVIDENCE_PRESENT"
    assert EV_A in audit.assessment.direction_summary.contradicts


def test_incomplete_provenance_is_reported_and_partial() -> None:
    """Complete coverage with partial provenance is still not a completed flow."""
    evidence = tuple(
        replace(item, document_id=None) if item.evidence_id == EV_A else item
        for item in _evidence_inputs()
    )
    adapter = _adapter(
        evidence=(
            dict(_evidence_row(EV_A, CLAIM_A, SRC_A, DOC_A), document_id=None),
            _evidence_row(EV_B, CLAIM_B, SRC_B, DOC_B),
            _evidence_row(EV_C, CLAIM_B, SRC_C, DOC_C),
        )
    )
    audit = run_causal_assessment(_request(hypothesis_result=adapter, evidence=evidence))
    assert audit.assessment.provenance.status == "PARTIAL"
    assert audit.workflow_status == WORKFLOW_PARTIALLY_COMPLETED


def test_unknown_independence_is_preserved() -> None:
    evidence = tuple(
        replace(item, source_id=SRC_A) if item.evidence_id != EV_A else item
        for item in _evidence_inputs()
    )
    adapter = _adapter(
        evidence=(
            _evidence_row(EV_A, CLAIM_A, SRC_A, DOC_A),
            _evidence_row(EV_B, CLAIM_B, SRC_A, DOC_B),
            _evidence_row(EV_C, CLAIM_B, SRC_A, DOC_C),
        )
    )
    audit = run_causal_assessment(_request(hypothesis_result=adapter, evidence=evidence))
    assert audit.assessment.independence.status != "INDEPENDENT"
    assert audit.workflow_status == WORKFLOW_PARTIALLY_COMPLETED


def test_unknown_temporal_metadata_is_preserved() -> None:
    evidence = tuple(
        replace(item, occurred_at=None) if item.evidence_id == EV_A else item
        for item in _evidence_inputs()
    )
    audit = _run(evidence=evidence)
    unknown = next(
        item for item in audit.assessment.temporal.results if item.evidence_id == EV_A
    )
    assert unknown.status == "TIME_UNKNOWN"
    assert audit.workflow_status == WORKFLOW_PARTIALLY_COMPLETED


def test_alternative_without_evidence_stays_visible() -> None:
    audit = _run(alternative_explanations=(AlternativeExplanation(ALT),))
    assert audit.assessment.alternative_assessments[0].data_status == "NO_EVIDENCE"
    assert ALT in [a.text for a in audit.assessment.alternative_assessments]
    assert audit.workflow_status == WORKFLOW_PARTIALLY_COMPLETED


def test_untested_falsification_is_not_a_refutation() -> None:
    audit = _run(falsification_conditions=(FalsificationCondition(FALS),))
    item = audit.assessment.falsification_assessments[0]
    assert item.data_status == "NO_EVIDENCE"
    assert item.testable is False
    assert not hasattr(item, "falsified")
    assert audit.workflow_status == WORKFLOW_PARTIALLY_COMPLETED


def test_no_evidence_workflow_is_not_evaluated() -> None:
    adapter = _adapter(spec=_spec(variables=[CausalNode("rate_hike", ROLE_EXPOSURE),
                                             CausalNode("inflation", ROLE_OUTCOME)],
                                edges=[]),
                       claim_ids=(),
                       evidence_ids=(),
                       claims=(),
                       evidence=())
    audit = run_causal_assessment(
        _request(
            hypothesis_result=adapter,
            evidence=(),
            claims=(),
            assignments=(),
            assignment_set_provided=False,
            alternative_explanations=(),
            falsification_conditions=(),
        )
    )
    assert audit.workflow_status == WORKFLOW_NOT_EVALUATED
    assert audit.assessment is not None
    assert audit.assessment.overall_status == "NOT_ASSESSED"


def test_partial_workflow_is_not_reported_as_complete() -> None:
    audit = _run(assignments=(_assignments()[0],))
    assert audit.workflow_status != WORKFLOW_COMPLETED
    assert audit.workflow_status == WORKFLOW_PARTIALLY_COMPLETED
    assert audit.assessment.overall_status != "ASSESSMENT_COMPLETE_WITH_LIMITATIONS"


def test_blocked_workflow_has_no_assessment() -> None:
    audit = _run(specification=None)
    assert audit.assessment is None
    assert audit.workflow_status != WORKFLOW_COMPLETED


# ---------------------------------------------------------------------------
# 8. Determinism and auditability
# ---------------------------------------------------------------------------


def test_digest_is_stable_across_runs() -> None:
    first = _run()
    second = _run()
    assert first.digest == second.digest
    assert first.to_audit_dict() == second.to_audit_dict()


def test_input_order_does_not_change_output() -> None:
    base = _request()
    shuffled = replace(
        base,
        evidence=tuple(reversed(base.evidence)),
        claims=tuple(reversed(base.claims)),
        assignments=tuple(reversed(base.assignments)),
    )
    first = run_causal_assessment(base)
    second = run_causal_assessment(shuffled)
    assert first.to_audit_dict() == second.to_audit_dict()
    assert first.digest == second.digest


def test_digest_matches_canonical_payload() -> None:
    audit = _run()
    assert audit.digest == audit.canonical_digest()


def test_audit_dict_has_no_float() -> None:
    audit = _run().to_audit_dict()

    def walk(value) -> list:
        if isinstance(value, dict):
            return [item for nested in value.values() for item in walk(nested)]
        if isinstance(value, (list, tuple)):
            return [item for nested in value for item in walk(nested)]
        return [value]

    assert not any(isinstance(value, float) for value in walk(audit))


def test_audit_dict_has_no_forbidden_metric() -> None:
    text = repr(_run().to_audit_dict()).lower()
    for name in FORBIDDEN_METRIC_NAMES:
        assert name not in text


def test_two_runs_preserve_conflict_and_unknown() -> None:
    first = _run(assignments=(_assignments()[0],))
    second = _run(assignments=(_assignments()[0],))
    assert first.assessment.unknowns == second.assessment.unknowns
    assert first.assessment.missing_information == second.assessment.missing_information
    assert first.assessment.component_coverage[0].status == (
        second.assessment.component_coverage[0].status
    )


# ---------------------------------------------------------------------------
# 9. Read-only guarantee
# ---------------------------------------------------------------------------


def test_orchestrator_source_has_no_database_code() -> None:
    source = Path("domains/graph/causal_assessment_orchestrator.py").read_text(encoding="utf-8")
    for forbidden in (
        "sqlalchemy",
        "backend.database",
        "create_engine",
        "sessionmaker",
        "connect_readonly",
        ".commit(",
        ".execute(",
        "INSERT ",
        "DELETE FROM",
        "UPDATE ",
    ):
        assert forbidden not in source


def test_workflow_runs_with_database_entry_points_disabled(monkeypatch) -> None:
    import backend.database.session as session_module
    import backend.database.sqlite_policy as policy_module

    def _fail(*args, **kwargs):
        raise AssertionError("orchestrator must not open a database connection")

    monkeypatch.setattr(session_module, "get_engine", _fail)
    monkeypatch.setattr(policy_module, "connect_readonly", _fail)
    audit = _run()
    assert audit.workflow_status == WORKFLOW_COMPLETED


# ---------------------------------------------------------------------------
# 10. Causal safety at orchestration level
# ---------------------------------------------------------------------------


def test_safety_valid_hypothesis_is_not_confirmation() -> None:
    audit = _run()
    assert audit.workflow_status == WORKFLOW_COMPLETED
    assert audit.assessment.overall_status == "ASSESSMENT_COMPLETE_WITH_LIMITATIONS"
    assert "confirmed" not in repr(audit.to_audit_dict()).lower()


def test_safety_valid_dag_is_not_proof() -> None:
    audit = _run()
    assert audit.to_audit_dict()["stages"][2]["valid"] is True
    assert not hasattr(audit, "cause_confirmed")


def test_safety_claim_support_is_not_causality() -> None:
    audit = _run()
    assert audit.assessment.direction_summary.supports
    assert not any(name in dir(audit) for name in FORBIDDEN_METRIC_NAMES)


def test_safety_endpoint_evidence_does_not_support_edge() -> None:
    assignments = tuple(
        item for item in _assignments() if item.target_kind != TARGET_EDGE
    )
    audit = _run(assignments=assignments)
    edge = next(
        c
        for c in audit.assessment.component_coverage
        if c.component_kind == "edge" and c.target_id == "rate_hike->credit"
    )
    assert edge.status == COVERAGE_NO_LINKED_EVIDENCE


def test_safety_temporal_precedence_is_not_causal() -> None:
    assignments = tuple(
        item for item in _assignments() if item.target_kind != TARGET_EDGE
    )
    audit = _run(assignments=assignments)
    assert audit.assessment.temporal.status == "WITHIN_TIME_WINDOW"
    assert all(
        c.status == COVERAGE_NO_LINKED_EVIDENCE
        for c in audit.assessment.component_coverage
        if c.component_kind == "edge"
    )


def test_safety_contradicting_evidence_is_not_dropped() -> None:
    evidence = tuple(
        replace(item, direction=DIRECTION_CONTRADICTS) if item.evidence_id == EV_A else item
        for item in _evidence_inputs()
    )
    adapter = _adapter(
        evidence=(
            dict(_evidence_row(EV_A, CLAIM_A, SRC_A, DOC_A), direction="contradicts"),
            _evidence_row(EV_B, CLAIM_B, SRC_B, DOC_B),
            _evidence_row(EV_C, CLAIM_B, SRC_C, DOC_C),
        )
    )
    audit = run_causal_assessment(_request(hypothesis_result=adapter, evidence=evidence))
    assert EV_A in audit.assessment.direction_summary.contradicts
    assert audit.to_audit_dict()["assessment"]["direction_summary"]["contradicts"] == 1
    assert audit.assessment.contradiction_summary


def test_safety_publisher_count_is_not_independence() -> None:
    evidence = tuple(
        replace(item, source_id=SRC_A, publisher_id=f"pub-{index}")
        for index, item in enumerate(_evidence_inputs())
    )
    adapter = _adapter(
        evidence=(
            _evidence_row(EV_A, CLAIM_A, SRC_A, DOC_A),
            _evidence_row(EV_B, CLAIM_B, SRC_A, DOC_B),
            _evidence_row(EV_C, CLAIM_B, SRC_A, DOC_C),
        )
    )
    audit = run_causal_assessment(_request(hypothesis_result=adapter, evidence=evidence))
    assert audit.assessment.independence.status != "INDEPENDENT"
    assert audit.assessment.independence.distinct_source_count == 1
    assert len(audit.assessment.independence.publisher_ids) == 3


def test_safety_absence_of_evidence_is_not_negative() -> None:
    audit = _run(assignments=(), assignment_set_provided=False)
    assert audit.workflow_status in (
        WORKFLOW_PARTIALLY_COMPLETED,
        WORKFLOW_NOT_EVALUATED,
    )
    assert not hasattr(audit.assessment, "no_causal_relation")


def test_safety_alternative_is_not_removed() -> None:
    audit = _run(alternative_explanations=(AlternativeExplanation(ALT),))
    assert ALT in [a.text for a in audit.assessment.alternative_assessments]


def test_safety_untested_falsification_is_not_refutation() -> None:
    audit = _run(falsification_conditions=(FalsificationCondition(FALS),))
    item = audit.assessment.falsification_assessments[0]
    assert item.testable is False
    assert not hasattr(item, "refuted")


def test_safety_complete_is_not_identification() -> None:
    audit = _run()
    assert audit.workflow_status == WORKFLOW_COMPLETED
    assert not hasattr(audit, "identification_strategy")
    assert FORBIDDEN_METRIC_NAMES
    for name in FORBIDDEN_METRIC_NAMES:
        assert name not in repr(audit.to_audit_dict()).lower()


# ---------------------------------------------------------------------------
# 11. Reference integrity edge cases
# ---------------------------------------------------------------------------


def test_excluded_assignments_are_visible_and_not_counted() -> None:
    bad = _assignment(EV_GHOST, TARGET_VARIABLE, "rate_hike", ROLE_EXPOSURE_EVIDENCE, CLAIM_A)
    audit = _run(assignments=(bad,))
    accepted_ids = {
        item.evidence_id
        for item in audit.excluded_assignments
    }
    assert accepted_ids == {EV_GHOST}
    assert audit.accepted_assignment_count == 0
    assert audit.assessment.assignment_count == 0


def test_causal_specification_record_round_trip_stays_valid() -> None:
    record = _request().specification
    assert isinstance(record, CausalSpecificationRecord)
    assert record.exposure == "rate_hike"
    assert record.outcome == "inflation"
