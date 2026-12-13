"""WP-30.16 — Causal Evidence Assessment: pure logic and explicit mapping tests.

All tests are pure: no database, no engine, no fixture file, no network.
"""

from __future__ import annotations

from dataclasses import replace
from datetime import UTC, datetime

import pytest

from domains.graph.causal_evidence_assessment import (
    ASSESSMENT_INPUT_VERSION,
    COVERAGE_CONTRADICTORY,
    COVERAGE_EVIDENCE_PRESENT,
    COVERAGE_NO_LINKED_EVIDENCE,
    COVERAGE_NOT_ASSESSED,
    COVERAGE_PARTIAL_EVIDENCE,
    COVERAGE_UNKNOWN,
    DIRECTION_NEUTRAL,
    DIRECTION_NOT_EVALUATED,
    FORBIDDEN_METRIC_NAMES,
    OVERALL_COMPLETE_WITH_LIMITATIONS,
    OVERALL_CONTRADICTORY,
    OVERALL_INSUFFICIENT_EVIDENCE,
    OVERALL_INVALID_INPUT,
    OVERALL_NOT_ASSESSED,
    OVERALL_PARTIALLY_ASSESSED,
    PROV_COMPLETE,
    PROV_INVALID,
    PROV_PARTIAL,
    PROV_UNKNOWN,
    ROLE_EXPOSURE_EVIDENCE,
    ROLE_OUTCOME_EVIDENCE,
    SPEC_INSUFFICIENT,
    SPEC_INVALID,
    SPEC_VALID,
    TARGET_EDGE,
    TARGET_POSSIBLE_CONFOUNDER,
    TARGET_VARIABLE,
    TEMPORAL_INSUFFICIENT,
    TEMPORAL_OUTSIDE,
    TEMPORAL_PARTIAL_OVERLAP,
    TEMPORAL_UNKNOWN,
    TEMPORAL_WITHIN,
    CausalEvidenceAssessmentInput,
    ClaimInput,
    EvidenceAssessment,
    EvidenceAssignmentInput,
    EvidenceInput,
    assess_causal_evidence,
    assess_falsifications,
    assess_independence,
    assess_provenance,
    assess_temporal,
    coverage_status_for_directions,
    edge_key,
    normalize_direction,
    specification_record_from_hypothesis,
    summarize_assessment,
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
    CausalHypothesis,
    CausalNode,
    CausalQuestion,
    FalsificationCondition,
    TimeMetadata,
)

T0 = datetime(2026, 1, 1, tzinfo=UTC)
T1 = datetime(2026, 3, 1, tzinfo=UTC)
T2 = datetime(2026, 5, 1, tzinfo=UTC)
T3 = datetime(2026, 6, 1, tzinfo=UTC)
T4 = datetime(2026, 7, 1, tzinfo=UTC)

HYP = "11111111-1111-4111-8111-111111111111"
SPEC_ID = "99999999-9999-4999-8999-999999999999"
CLAIM_A = "22222222-2222-4222-8222-222222222222"
CLAIM_B = "33333333-3333-4333-8333-333333333333"
EV_A = "aaaaaaa1-aaaa-4aaa-8aaa-aaaaaaaaaaa1"
EV_B = "aaaaaaa2-aaaa-4aaa-8aaa-aaaaaaaaaaa2"
EV_C = "aaaaaaa3-aaaa-4aaa-8aaa-aaaaaaaaaaa3"
SRC_A = "bbbbbbb1-bbbb-4bbb-8bbb-bbbbbbbbbbb1"
SRC_B = "bbbbbbb2-bbbb-4bbb-8bbb-bbbbbbbbbbb2"
SRC_C = "bbbbbbb3-bbbb-4bbb-8bbb-bbbbbbbbbbb3"
DOC_A = "ccccccc1-cccc-4ccc-8ccc-ccccccccccc1"
DOC_B = "ccccccc2-cccc-4ccc-8ccc-ccccccccccc2"
DOC_C = "ccccccc3-cccc-4ccc-8ccc-ccccccccccc3"

ALT_TEXT = "global demand shock instead of policy"
FALS_TEXT = "inflation does not fall after twelve months"


def _hypothesis(
    *,
    edges: list[CausalEdge] | None = None,
    alternatives: list[AlternativeExplanation] | None = None,
    falsifications: list[FalsificationCondition] | None = None,
    nodes: list[CausalNode] | None = None,
) -> CausalHypothesis:
    return CausalHypothesis(
        hypothesis_id=HYP,
        question=CausalQuestion(
            exposure="rate_hike",
            outcome="inflation",
            time_scope_from=T0,
            time_scope_to=T3,
            domain="macro",
            population="euro area",
        ),
        nodes=nodes
        if nodes is not None
        else [
            CausalNode("rate_hike", ROLE_EXPOSURE),
            CausalNode("inflation", ROLE_OUTCOME),
            CausalNode("credit", ROLE_MEDIATOR),
            CausalNode("oil_supply", ROLE_CONFOUNDER),
        ],
        edges=edges
        if edges is not None
        else [
            CausalEdge("rate_hike", "credit", mechanism="credit channel"),
            CausalEdge("credit", "inflation"),
        ],
        known_confounders=["oil_supply"],
        possible_confounders=["fiscal_policy"],
        assumptions=[Assumption("policy transmission is stable", resolved=False)],
        alternative_explanations=alternatives or [AlternativeExplanation(ALT_TEXT)],
        falsification_conditions=falsifications
        or [FalsificationCondition(FALS_TEXT, observable=True)],
        time=TimeMetadata(
            valid_from=T0,
            valid_to=T3,
            transaction_time=T0,
            observation_time=T2,
            analysis_time=T2,
        ),
    )


def _spec(hypothesis: CausalHypothesis | None = None):
    return specification_record_from_hypothesis(
        hypothesis or _hypothesis(), specification_id=SPEC_ID
    )


def _ev(evidence_id: str = EV_A, **overrides) -> EvidenceInput:
    base = {
        "evidence_id": evidence_id,
        "claim_id": CLAIM_A,
        "source_id": SRC_A,
        "document_id": DOC_A,
        "publisher_id": "pub-a",
        "direction": DIRECTION_SUPPORTS,
        "occurred_at": T1,
        "published_at": T1,
        "retrieved_at": T1,
    }
    base.update(overrides)
    return EvidenceInput(**base)


def _asg(
    evidence_id: str = EV_A,
    target_kind: str = TARGET_VARIABLE,
    target_id: str = "rate_hike",
    role: str = ROLE_EXPOSURE_EVIDENCE,
    **overrides,
) -> EvidenceAssignmentInput:
    base = {
        "evidence_id": evidence_id,
        "target_kind": target_kind,
        "target_id": target_id,
        "role": role,
        "claim_id": CLAIM_A,
    }
    base.update(overrides)
    return EvidenceAssignmentInput(**base)


def _input(**overrides) -> CausalEvidenceAssessmentInput:
    hypothesis = overrides.pop("hypothesis", None) or _hypothesis()
    base = {
        "hypothesis": hypothesis,
        "specification": overrides.pop("specification", _spec(hypothesis)),
        "evidence": (),
        "claims": (),
        "assignments": (),
        "assignment_set_provided": True,
    }
    base.update(overrides)
    return CausalEvidenceAssessmentInput(**base)


def _component(assessment: EvidenceAssessment, kind: str, target: str):
    for component in assessment.component_coverage:
        if component.component_kind == kind and component.target_id == target:
            return component
    raise AssertionError(f"component not found: {kind}:{target}")


def _codes(assessment: EvidenceAssessment) -> set[str]:
    return {finding.code for finding in assessment.findings}


def _full_input() -> CausalEvidenceAssessmentInput:
    """Every component has direct, supporting, in-window, complete evidence."""
    evidence = (
        _ev(EV_A, source_id=SRC_A, document_id=DOC_A, publisher_id="pub-a"),
        _ev(EV_B, source_id=SRC_B, document_id=DOC_B, publisher_id="pub-b"),
        _ev(EV_C, source_id=SRC_C, document_id=DOC_C, publisher_id="pub-c"),
    )
    assignments = tuple(
        _asg(evidence_id=eid, target_kind=kind, target_id=target, role=role, claim_id=None)
        for eid, kind, target, role in (
            (EV_A, TARGET_VARIABLE, "rate_hike", ROLE_EXPOSURE_EVIDENCE),
            (EV_A, TARGET_VARIABLE, "inflation", ROLE_OUTCOME_EVIDENCE),
            (EV_B, TARGET_VARIABLE, "credit", "MEDIATOR_EVIDENCE"),
            (EV_C, TARGET_VARIABLE, "oil_supply", "CONFOUNDER_EVIDENCE"),
            (EV_A, TARGET_EDGE, "rate_hike->credit", "MECHANISM_EVIDENCE"),
            (EV_B, TARGET_EDGE, "credit->inflation", "MECHANISM_EVIDENCE"),
            (EV_C, TARGET_POSSIBLE_CONFOUNDER, "oil_supply", "CONFOUNDER_EVIDENCE"),
            (EV_C, TARGET_POSSIBLE_CONFOUNDER, "fiscal_policy", "CONFOUNDER_EVIDENCE"),
        )
    )
    hypothesis = _hypothesis(
        alternatives=[AlternativeExplanation(ALT_TEXT, evidence_ids=[EV_A])],
        falsifications=[FalsificationCondition(FALS_TEXT, evidence_ids=[EV_B])],
    )
    return CausalEvidenceAssessmentInput(
        hypothesis=hypothesis,
        specification=_spec(hypothesis),
        evidence=evidence,
        assignments=assignments,
    )


# ---------------------------------------------------------------------------
# 1. Input contract
# ---------------------------------------------------------------------------


def test_minimal_input_is_versioned() -> None:
    data = _input()
    assert data.contract_version == ASSESSMENT_INPUT_VERSION == "1.0"


def test_missing_specification_yields_insufficient_specification() -> None:
    assessment = assess_causal_evidence(_input(specification=None, evidence=(_ev(),)))
    assert assessment.specification_status == SPEC_INSUFFICIENT
    assert assessment.overall_status == OVERALL_INSUFFICIENT_EVIDENCE
    assert "insufficient_specification" in _codes(assessment)
    assert "no_structured_causal_specification" in assessment.specification_reasons


def test_invalid_specification_is_reported_and_blocks_assessment() -> None:
    broken = replace(_spec(), status="MAYBE")
    assessment = assess_causal_evidence(_input(specification=broken))
    assert assessment.specification_status == SPEC_INVALID
    assert assessment.overall_status == OVERALL_INVALID_INPUT
    assert "specification_problem" in _codes(assessment)


def test_specification_for_another_hypothesis_is_rejected() -> None:
    other = _hypothesis()
    other.hypothesis_id = "88888888-8888-4888-8888-888888888888"
    assessment = assess_causal_evidence(_input(specification=replace(_spec(), hypothesis_id=other.hypothesis_id)))
    assert assessment.specification_status == SPEC_INVALID
    assert "specification_hypothesis_mismatch" in assessment.specification_reasons


def test_unknown_contract_version_is_invalid_input() -> None:
    assessment = assess_causal_evidence(_input(contract_version="0.9"))
    assert assessment.overall_status == OVERALL_INVALID_INPUT
    assert "invalid_input" in _codes(assessment)


def test_valid_specification_is_recognised() -> None:
    assert assess_causal_evidence(_input()).specification_status == SPEC_VALID


# ---------------------------------------------------------------------------
# 2. Evidence assignment contract
# ---------------------------------------------------------------------------


def test_valid_assignment_is_counted_and_linked() -> None:
    assessment = assess_causal_evidence(
        _input(evidence=(_ev(),), assignments=(_asg(),))
    )
    assert assessment.assignment_count == 1
    assert assessment.assigned_evidence_ids == [EV_A]
    assert _component(assessment, "variable", "rate_hike").evidence_ids == [EV_A]


def test_assignment_without_evidence_id_is_reported() -> None:
    assessment = assess_causal_evidence(_input(evidence=(_ev(),), assignments=(_asg(None),)))
    assert assessment.assignment_count == 0
    assert "assignment_missing_evidence_id" in _codes(assessment)


def test_unknown_evidence_reference_is_not_silently_dropped() -> None:
    ghost = "dddddddd-dddd-4ddd-8ddd-dddddddddddd"
    assessment = assess_causal_evidence(
        _input(evidence=(_ev(),), assignments=(_asg(ghost),))
    )
    assert assessment.assignment_count == 0
    assert assessment.unresolved_evidence_ids == [ghost]
    assert "unresolved_evidence_reference" in _codes(assessment)


def test_invalid_role_is_rejected() -> None:
    assessment = assess_causal_evidence(
        _input(evidence=(_ev(),), assignments=(_asg(role="CONFIRMS_EVERYTHING"),))
    )
    assert assessment.assignment_count == 0
    assert "invalid_assignment_role" in _codes(assessment)


def test_invalid_target_kind_is_rejected() -> None:
    assessment = assess_causal_evidence(
        _input(evidence=(_ev(),), assignments=(_asg(target_kind="SCORE"),))
    )
    assert "invalid_target_kind" in _codes(assessment)


def test_unknown_target_is_rejected_with_its_name() -> None:
    assessment = assess_causal_evidence(
        _input(
            evidence=(_ev(),),
            assignments=(_asg(target_id="not_a_variable"),),
        )
    )
    assert "unresolved_target" in _codes(assessment)
    assert any("not_a_variable" in (f.target or "") for f in assessment.findings)


def test_duplicate_assignment_is_counted_once() -> None:
    assignment = _asg()
    assessment = assess_causal_evidence(
        _input(evidence=(_ev(),), assignments=(assignment, assignment))
    )
    assert assessment.assignment_count == 1
    assert "duplicate_assignment" in _codes(assessment)


def test_shared_evidence_across_two_components_is_kept_on_both() -> None:
    assessment = assess_causal_evidence(
        _input(
            evidence=(_ev(),),
            assignments=(
                _asg(target_kind=TARGET_VARIABLE, target_id="rate_hike"),
                _asg(
                    target_kind=TARGET_EDGE,
                    target_id="rate_hike->credit",
                    role="MECHANISM_EVIDENCE",
                ),
            ),
        )
    )
    assert _component(assessment, "variable", "rate_hike").evidence_ids == [EV_A]
    assert _component(assessment, "edge", "rate_hike->credit").evidence_ids == [EV_A]


def test_shared_evidence_between_two_hypotheses_is_not_a_second_source() -> None:
    first = assess_causal_evidence(
        _input(evidence=(_ev(),), assignments=(_asg(),))
    )
    second = assess_causal_evidence(
        _input(
            evidence=(_ev(),),
            assignments=(_asg(target_id="inflation", role=ROLE_OUTCOME_EVIDENCE),),
        )
    )
    assert first.direction_summary.counts() == second.direction_summary.counts()
    assert second.independence.evidence_count == 1
    assert second.independence.status == "UNKNOWN"


def test_indirect_assignment_is_marked_partial() -> None:
    assessment = assess_causal_evidence(
        _input(evidence=(_ev(),), assignments=(_asg(direct=False),))
    )
    component = _component(assessment, "variable", "rate_hike")
    assert component.status == COVERAGE_PARTIAL_EVIDENCE
    assert "indirect_assignment_only" in component.reasons
    assert component.indirect_evidence_ids == [EV_A]


def test_direct_assignment_is_not_partial() -> None:
    assessment = assess_causal_evidence(
        _input(evidence=(_ev(),), assignments=(_asg(direct=True),))
    )
    assert _component(assessment, "variable", "rate_hike").status == COVERAGE_EVIDENCE_PRESENT


def test_unclassified_evidence_is_listed() -> None:
    assessment = assess_causal_evidence(
        _input(evidence=(_ev(EV_A), _ev(EV_B)), assignments=(_asg(EV_A),))
    )
    assert assessment.unclassified_evidence_ids == [EV_B]
    assert "unclassified_evidence" in _codes(assessment)


def test_assignment_cannot_override_stored_direction() -> None:
    assessment = assess_causal_evidence(
        _input(
            evidence=(_ev(direction=DIRECTION_SUPPORTS),),
            assignments=(_asg(declared_direction=DIRECTION_CONTRADICTS),),
        )
    )
    assert "assignment_direction_conflict" in _codes(assessment)
    assert _component(assessment, "variable", "rate_hike").supporting_evidence_ids == [EV_A]


def test_unresolved_claim_reference_is_reported() -> None:
    assessment = assess_causal_evidence(
        _input(
            evidence=(_ev(),),
            claims=(ClaimInput(CLAIM_A),),
            assignments=(_asg(claim_id=CLAIM_B),),
        )
    )
    assert assessment.unresolved_claim_ids == [CLAIM_B]
    assert "unresolved_claim_reference" in _codes(assessment)


# ---------------------------------------------------------------------------
# 3. Evidence direction semantics
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        ("supports", DIRECTION_SUPPORTS),
        ("contradicts", DIRECTION_CONTRADICTS),
        ("neutral", DIRECTION_NEUTRAL),
        ("context", DIRECTION_NEUTRAL),
        ("unknown", "unknown"),
        ("not_evaluated", DIRECTION_NOT_EVALUATED),
        ("", "unknown"),
        (None, "unknown"),
    ],
)
def test_direction_normalisation(raw, expected) -> None:
    assert normalize_direction(raw) == expected


def test_supporting_claim_evidence_gives_present_coverage() -> None:
    assessment = assess_causal_evidence(
        _input(evidence=(_ev(),), assignments=(_asg(),))
    )
    assert _component(assessment, "variable", "rate_hike").status == COVERAGE_EVIDENCE_PRESENT
    assert assessment.direction_summary.supports == [EV_A]


def test_contradicting_evidence_is_kept_and_flagged() -> None:
    assessment = assess_causal_evidence(
        _input(evidence=(_ev(direction=DIRECTION_CONTRADICTS),), assignments=(_asg(),))
    )
    component = _component(assessment, "variable", "rate_hike")
    assert component.status == COVERAGE_CONTRADICTORY
    assert component.contradicting_evidence_ids == [EV_A]
    assert assessment.direction_summary.contradicts == [EV_A]
    assert assessment.contradiction_summary == {"rate_hike": [EV_A]}


def test_neutral_evidence_is_partial_coverage_only() -> None:
    assessment = assess_causal_evidence(
        _input(evidence=(_ev(direction=DIRECTION_NEUTRAL),), assignments=(_asg(),))
    )
    component = _component(assessment, "variable", "rate_hike")
    assert component.status == COVERAGE_PARTIAL_EVIDENCE
    assert component.contextual_evidence_ids == [EV_A]


def test_unknown_direction_stays_unknown() -> None:
    assessment = assess_causal_evidence(
        _input(evidence=(_ev(direction="unknown"),), assignments=(_asg(),))
    )
    assert _component(assessment, "variable", "rate_hike").status == COVERAGE_UNKNOWN


def test_not_evaluated_direction_is_not_unknown() -> None:
    assessment = assess_causal_evidence(
        _input(evidence=(_ev(direction=DIRECTION_NOT_EVALUATED),), assignments=(_asg(),))
    )
    assert assessment.direction_summary.not_evaluated == [EV_A]
    assert assessment.direction_summary.unknown == []
    assert _component(assessment, "variable", "rate_hike").status == COVERAGE_UNKNOWN


def test_supporting_and_contradicting_evidence_conflict() -> None:
    assessment = assess_causal_evidence(
        _input(
            evidence=(_ev(EV_A), _ev(EV_B, direction=DIRECTION_CONTRADICTS)),
            assignments=(_asg(EV_A), _asg(EV_B, role=ROLE_OUTCOME_EVIDENCE, target_id="inflation")),
        )
    )
    assert assessment.overall_status == OVERALL_CONTRADICTORY
    assert _component(assessment, "variable", "rate_hike").status == COVERAGE_EVIDENCE_PRESENT
    assert _component(assessment, "variable", "inflation").status == COVERAGE_CONTRADICTORY


def test_no_evidence_is_not_a_negative_finding() -> None:
    assessment = assess_causal_evidence(_input())
    assert _component(assessment, "variable", "rate_hike").status == COVERAGE_NO_LINKED_EVIDENCE
    assert not hasattr(assessment, "refuted")
    assert not hasattr(assessment, "negative_relation")


def test_direction_summary_counts_are_complete() -> None:
    assessment = assess_causal_evidence(
        _input(
            evidence=(
                _ev(EV_A),
                _ev(EV_B, direction=DIRECTION_CONTRADICTS),
                _ev(EV_C, direction=DIRECTION_NEUTRAL),
            ),
            assignments=(_asg(EV_A),),
        )
    )
    assert assessment.direction_summary.counts() == {
        "supports": 1,
        "contradicts": 1,
        "neutral": 1,
        "unknown": 0,
        "not_evaluated": 0,
    }


def test_coverage_status_helper_never_returns_a_causal_verdict() -> None:
    status, reasons = coverage_status_for_directions(
        [DIRECTION_SUPPORTS, DIRECTION_CONTRADICTS], direct_flags=[True, True]
    )
    assert status == COVERAGE_CONTRADICTORY
    assert reasons == ["both_supporting_and_contradicting"]


# ---------------------------------------------------------------------------
# 4. Component coverage
# ---------------------------------------------------------------------------


def test_exposure_and_outcome_components_exist() -> None:
    assessment = assess_causal_evidence(_input())
    kinds = {(c.component_kind, c.target_id, c.role) for c in assessment.component_coverage}
    assert ("variable", "rate_hike", ROLE_EXPOSURE) in kinds
    assert ("variable", "inflation", ROLE_OUTCOME) in kinds


def test_mediator_component_keeps_its_role() -> None:
    assessment = assess_causal_evidence(_input())
    assert _component(assessment, "variable", "credit").role == ROLE_MEDIATOR


def test_confounder_component_is_assessed_from_explicit_assignment() -> None:
    assessment = assess_causal_evidence(
        _input(
            evidence=(_ev(),),
            assignments=(
                _asg(
                    target_kind=TARGET_POSSIBLE_CONFOUNDER,
                    target_id="fiscal_policy",
                    role="CONFOUNDER_EVIDENCE",
                ),
            ),
        )
    )
    component = _component(assessment, "confounder", "fiscal_policy")
    assert component.status == COVERAGE_EVIDENCE_PRESENT


def test_edge_without_explicit_evidence_is_no_linked_evidence() -> None:
    assessment = assess_causal_evidence(_input(evidence=(_ev(),), assignments=()))
    edge = _component(assessment, "edge", "rate_hike->credit")
    assert edge.status == COVERAGE_NO_LINKED_EVIDENCE
    assert "edge_without_direct_evidence" in _codes(assessment)


def test_endpoint_evidence_never_supports_the_edge() -> None:
    assessment = assess_causal_evidence(
        _input(
            evidence=(_ev(EV_A), _ev(EV_B)),
            assignments=(
                _asg(EV_A, target_id="rate_hike"),
                _asg(EV_B, target_id="credit", role="MEDIATOR_EVIDENCE"),
            ),
        )
    )
    edge = _component(assessment, "edge", "rate_hike->credit")
    assert edge.status == COVERAGE_NO_LINKED_EVIDENCE
    assert edge.evidence_ids == []
    assert "endpoint_evidence_does_not_support_edge" in _codes(assessment)


def test_edge_with_explicit_assignment_is_present() -> None:
    assessment = assess_causal_evidence(
        _input(
            evidence=(_ev(),),
            assignments=(
                _asg(
                    target_kind=TARGET_EDGE,
                    target_id="rate_hike->credit",
                    role="MECHANISM_EVIDENCE",
                ),
            ),
        )
    )
    assert _component(assessment, "edge", "rate_hike->credit").status == COVERAGE_EVIDENCE_PRESENT


def test_edge_declared_evidence_ids_are_used() -> None:
    hypothesis = _hypothesis(
        edges=[CausalEdge("rate_hike", "credit", evidence_ids=[EV_A])]
    )
    assessment = assess_causal_evidence(
        _input(hypothesis=hypothesis, evidence=(_ev(),))
    )
    assert _component(assessment, "edge", "rate_hike->credit").status == COVERAGE_EVIDENCE_PRESENT


def test_alternative_component_uses_declared_evidence() -> None:
    hypothesis = _hypothesis(
        alternatives=[AlternativeExplanation(ALT_TEXT, evidence_ids=[EV_A])]
    )
    assessment = assess_causal_evidence(
        _input(hypothesis=hypothesis, evidence=(_ev(),))
    )
    component = _component(assessment, "alternative_explanation", ALT_TEXT)
    assert component.status == COVERAGE_EVIDENCE_PRESENT


def test_falsification_component_uses_declared_evidence() -> None:
    hypothesis = _hypothesis(
        falsifications=[FalsificationCondition(FALS_TEXT, evidence_ids=[EV_A])]
    )
    assessment = assess_causal_evidence(
        _input(hypothesis=hypothesis, evidence=(_ev(),))
    )
    component = _component(assessment, "falsification_condition", FALS_TEXT)
    assert component.status == COVERAGE_EVIDENCE_PRESENT


def test_missing_assignment_set_gives_not_assessed_coverage() -> None:
    assessment = assess_causal_evidence(_input(assignment_set_provided=False))
    assert _component(assessment, "variable", "rate_hike").status == COVERAGE_NOT_ASSESSED
    assert assessment.overall_status == OVERALL_NOT_ASSESSED


def test_question_exposure_and_outcome_exist_without_nodes() -> None:
    hypothesis = _hypothesis(nodes=[], edges=[])
    assessment = assess_causal_evidence(_input(hypothesis=hypothesis, specification=None))
    targets = {c.target_id for c in assessment.component_coverage}
    assert {"rate_hike", "inflation"} <= targets


def test_summary_counts_are_consistent() -> None:
    assessment = assess_causal_evidence(_full_input())
    summary = summarize_assessment(assessment)
    assert summary["components"] == len(assessment.component_coverage)
    assert summary["evidence"] == 3
    assert summary["components_with_evidence"] >= 1
    assert summary["digest"] == assessment.digest


# ---------------------------------------------------------------------------
# 5. Provenance and independence
# ---------------------------------------------------------------------------


def test_two_sources_with_complete_provenance_are_independent() -> None:
    assessment = assess_causal_evidence(_full_input())
    assert assessment.independence.status == "INDEPENDENT"
    assert assessment.independence.distinct_source_count == 3
    assert assessment.provenance.status == PROV_COMPLETE


def test_many_publishers_with_one_source_are_not_independent() -> None:
    assessment = assess_causal_evidence(
        _input(
            evidence=(
                _ev(EV_A, source_id=SRC_A, publisher_id="pub-a"),
                _ev(EV_B, source_id=SRC_A, publisher_id="pub-b"),
            ),
            assignments=(_asg(EV_A),),
        )
    )
    assert assessment.independence.status == "SHARED_SOURCE"
    assert "repeated_source_id" in assessment.independence.reasons
    assert "publisher_count_is_not_independence" in _codes(assessment)


def test_republishing_attribution_breaks_independence() -> None:
    assessment = assess_causal_evidence(
        _input(
            evidence=(
                _ev(EV_A, source_id=SRC_A, attribution_type="republishing"),
                _ev(EV_B, source_id=SRC_B),
            ),
            assignments=(_asg(EV_A),),
        )
    )
    assert assessment.independence.status == "SHARED_SOURCE"
    assert "derived_attribution:republishing" in assessment.independence.reasons


def test_translation_and_syndication_break_independence() -> None:
    assessment = assess_causal_evidence(
        _input(
            evidence=(
                _ev(EV_A, source_id=SRC_A, attribution_type="translation"),
                _ev(EV_B, source_id=SRC_B, attribution_type="syndication"),
            ),
            assignments=(_asg(EV_A),),
        )
    )
    assert assessment.independence.status == "SHARED_SOURCE"
    reasons = " ".join(assessment.independence.reasons)
    assert "translation" in reasons
    assert "syndication" in reasons


def test_mirror_and_shared_document_become_derived() -> None:
    assessment = assess_causal_evidence(
        _input(
            evidence=(
                _ev(EV_A, source_id=SRC_A, document_id=DOC_A),
                _ev(EV_B, source_id=SRC_B, document_id=DOC_A),
            ),
            assignments=(_asg(EV_A),),
        )
    )
    assert assessment.independence.status == "DERIVED"
    assert "shared_document" in assessment.independence.reasons


def test_duplicate_evidence_does_not_add_a_source() -> None:
    assessment = assess_causal_evidence(
        _input(
            evidence=(_ev(EV_A), _ev(EV_A)),
            assignments=(_asg(EV_A),),
        )
    )
    # The row is repeated, the source is not: no new independent corroboration.
    assert assessment.independence.distinct_source_count == 1
    assert assessment.independence.status != "INDEPENDENT"
    assert _component(assessment, "variable", "rate_hike").evidence_ids == [EV_A]


def test_shared_origin_publisher_is_shared_source() -> None:
    assessment = assess_causal_evidence(
        _input(
            evidence=(
                                    _ev(
                        EV_A,
                        source_id=SRC_A,
                        document_id=DOC_A,
                        origin_publisher_id="same-publisher",
                    ),
                    _ev(
                        EV_B,
                        source_id=SRC_B,
                        document_id=DOC_B,
                        origin_publisher_id="same-publisher",
                    ),
            ),
            assignments=(_asg(EV_A),),
        )
    )
    assert assessment.independence.status == "SHARED_SOURCE"
    assert "shared_origin_publisher" in assessment.independence.reasons


def test_single_source_keeps_independence_unknown() -> None:
    independence = assess_independence([_ev()])
    assert independence.status == "UNKNOWN"
    assert independence.distinct_source_count == 1


def test_partial_provenance_stays_partial() -> None:
    assessment = assess_causal_evidence(
        _input(
            evidence=(_ev(EV_A, document_id=None),),
            assignments=(_asg(EV_A),),
        )
    )
    assert assessment.provenance.status == PROV_PARTIAL
    assert assessment.provenance.partial_ids == [EV_A]


def test_missing_provenance_stays_unknown() -> None:
    assessment = assess_causal_evidence(
        _input(
            evidence=(_ev(EV_A, source_id=None, document_id=None),),
            assignments=(_asg(EV_A),),
        )
    )
    assert assessment.provenance.status == PROV_UNKNOWN
    assert assessment.provenance.unknown_ids == [EV_A]


def test_invalid_evidence_reference_is_invalid_provenance() -> None:
    provenance = assess_provenance([EvidenceInput(evidence_id=None)])
    assert provenance.status == PROV_INVALID
    assert provenance.invalid_ids == ["<missing>"]


# ---------------------------------------------------------------------------
# 6. Temporal assessment
# ---------------------------------------------------------------------------


def test_evidence_inside_window() -> None:
    assessment = assess_causal_evidence(
        _input(evidence=(_ev(),), assignments=(_asg(),))
    )
    assert assessment.temporal.results[0].status == TEMPORAL_WITHIN
    assert assessment.temporal.status == TEMPORAL_WITHIN


def test_evidence_outside_window() -> None:
    assessment = assess_causal_evidence(
        _input(
            evidence=(_ev(occurred_at=T4, published_at=T4),),
            assignments=(_asg(),),
        )
    )
    assert assessment.temporal.results[0].status == TEMPORAL_OUTSIDE
    assert assessment.temporal.status == TEMPORAL_OUTSIDE


def test_partially_overlapping_interval() -> None:
    assessment = assess_causal_evidence(
        _input(
            evidence=(_ev(occurred_at=None, valid_from=T2, valid_to=T4),),
            assignments=(_asg(),),
        )
    )
    assert assessment.temporal.results[0].status == TEMPORAL_PARTIAL_OVERLAP


def test_unknown_valid_time_is_not_filled() -> None:
    assessment = assess_causal_evidence(
        _input(
            evidence=(_ev(occurred_at=None, published_at=T1),),
            assignments=(_asg(),),
        )
    )
    result = assessment.temporal.results[0]
    assert result.status == TEMPORAL_UNKNOWN
    assert "publication_or_observation_is_not_event_time" in result.reasons


def test_publication_time_is_not_used_as_event_time() -> None:
    assessment = assess_causal_evidence(
        _input(
            evidence=(_ev(occurred_at=None, observed_at=None, published_at=T1),),
            assignments=(_asg(),),
        )
    )
    assert assessment.temporal.status == TEMPORAL_UNKNOWN
    assert "temporal_coverage_not_complete" in _codes(assessment)


def test_late_arriving_evidence_is_flagged_not_dropped() -> None:
    assessment = assess_causal_evidence(
        _input(evidence=(_ev(retrieved_at=T4),), assignments=(_asg(),))
    )
    assert assessment.temporal.late_arriving_evidence_ids == [EV_A]
    assert "late_arriving_evidence_present" in assessment.temporal.reasons
    assert assessment.assignment_count == 1


def test_temporal_order_conflict_is_reported() -> None:
    assessment = assess_causal_evidence(
        _input(
            evidence=(_ev(occurred_at=T3, published_at=T1),),
            assignments=(_asg(),),
        )
    )
    reasons = assessment.temporal.results[0].reasons
    assert "occurred_after_publication_conflict" in reasons
    assert "temporal_order_conflict_present" in assessment.temporal.reasons


def test_unknown_window_gives_insufficient_information() -> None:
    hypothesis = _hypothesis()
    hypothesis.question.time_scope_from = None
    hypothesis.question.time_scope_to = None
    assessment = assess_causal_evidence(
        _input(hypothesis=hypothesis, specification=_spec(hypothesis), evidence=(_ev(),))
    )
    assert assessment.temporal.results[0].status == TEMPORAL_INSUFFICIENT
    assert assessment.temporal.status == TEMPORAL_INSUFFICIENT
    assert "hypothesis_time_window_incomplete" in assessment.temporal.reasons


def test_temporal_result_is_deterministic() -> None:
    data = _input(evidence=(_ev(),), assignments=(_asg(),))
    assert assess_temporal(data).results[0].status == assess_temporal(data).results[0].status


# ---------------------------------------------------------------------------
# 7. Alternative explanations and falsification
# ---------------------------------------------------------------------------


def test_alternative_with_evidence_is_present() -> None:
    hypothesis = _hypothesis(
        alternatives=[AlternativeExplanation(ALT_TEXT, evidence_ids=[EV_A])]
    )
    assessment = assess_causal_evidence(
        _input(hypothesis=hypothesis, evidence=(_ev(),))
    )
    item = assessment.alternative_assessments[0]
    assert item.status == COVERAGE_EVIDENCE_PRESENT
    assert item.data_status == "EVIDENCE_PRESENT"


def test_alternative_without_evidence_is_reported() -> None:
    assessment = assess_causal_evidence(_input())
    item = assessment.alternative_assessments[0]
    assert item.status == COVERAGE_NO_LINKED_EVIDENCE
    assert "alternative_has_no_linked_evidence" in item.reasons
    assert "alternative_explanation_without_evidence" in _codes(assessment)


def test_multiple_alternatives_are_all_kept_without_a_winner() -> None:
    hypothesis = _hypothesis(
        alternatives=[
            AlternativeExplanation("demand shock", evidence_ids=[EV_A]),
            AlternativeExplanation("supply shock"),
        ]
    )
    assessment = assess_causal_evidence(
        _input(hypothesis=hypothesis, evidence=(_ev(),))
    )
    assert [a.text for a in assessment.alternative_assessments] == [
        "demand shock",
        "supply shock",
    ]
    assert not hasattr(assessment, "chosen_explanation")
    assert not hasattr(assessment, "winner")


def test_falsification_with_data_is_testable_but_not_a_result() -> None:
    hypothesis = _hypothesis(
        falsifications=[FalsificationCondition(FALS_TEXT, evidence_ids=[EV_A])]
    )
    assessment = assess_causal_evidence(
        _input(hypothesis=hypothesis, evidence=(_ev(),))
    )
    item = assessment.falsification_assessments[0]
    assert item.data_status == "EVIDENCE_PRESENT"
    assert item.testable is True
    assert "data_present_not_a_test_result" in item.reasons
    assert not hasattr(item, "falsified")


def test_untested_falsification_is_not_false() -> None:
    assessment = assess_causal_evidence(_input())
    item = assessment.falsification_assessments[0]
    assert item.data_status == "NO_EVIDENCE"
    assert item.testable is False
    assert "falsification_condition_not_tested" in _codes(assessment)


def test_falsification_with_unresolved_evidence_is_unknown() -> None:
    hypothesis = _hypothesis(
        falsifications=[
            FalsificationCondition(
                FALS_TEXT, evidence_ids=["eeeeeeee-eeee-4eee-8eee-eeeeeeeeeeee"]
            )
        ]
    )
    assessment = assess_causal_evidence(_input(hypothesis=hypothesis))
    item = assessment.falsification_assessments[0]
    assert item.data_status == "UNRESOLVED_EVIDENCE"
    assert item.status == COVERAGE_UNKNOWN


def test_unobservable_condition_cannot_be_testable() -> None:
    hypothesis = _hypothesis(
        falsifications=[
            FalsificationCondition(FALS_TEXT, observable=False, evidence_ids=[EV_A])
        ]
    )
    assessment = assess_causal_evidence(
        _input(hypothesis=hypothesis, evidence=(_ev(),))
    )
    item = assessment.falsification_assessments[0]
    assert item.testable is False
    assert "condition_not_observable" in item.reasons


def test_falsification_helper_is_deterministic() -> None:
    data = _input()
    assert (
        assess_falsifications(data, _build(data), ())
        == assess_falsifications(data, _build(data), ())
    )


def _build(data: CausalEvidenceAssessmentInput):
    from domains.graph.causal_evidence_assessment import _build_index

    return _build_index(data)


# ---------------------------------------------------------------------------
# 8. Aggregation and determinism
# ---------------------------------------------------------------------------


def test_complete_assessment_keeps_limitations_name() -> None:
    assessment = assess_causal_evidence(_full_input())
    assert assessment.overall_status == OVERALL_COMPLETE_WITH_LIMITATIONS
    assert assessment.dag_status == "VALID"
    assert assessment.overall_status not in ("CONFIRMED", "CAUSALLY_CONFIRMED")


def test_partial_assessment_status() -> None:
    assessment = assess_causal_evidence(
        _input(
            evidence=(_ev(),),
            assignments=(_asg(),),
        )
    )
    assert assessment.overall_status == OVERALL_PARTIALLY_ASSESSED


def test_contradiction_dominates_overall_status() -> None:
    assessment = assess_causal_evidence(
        _input(
            evidence=(_ev(EV_A), _ev(EV_B, direction=DIRECTION_CONTRADICTS)),
            assignments=(_asg(EV_A), _asg(EV_B)),
        )
    )
    assert assessment.overall_status == OVERALL_CONTRADICTORY


def test_invalid_dag_is_invalid_input() -> None:
    hypothesis = _hypothesis(
        edges=[
            CausalEdge("rate_hike", "credit"),
            CausalEdge("credit", "rate_hike"),
        ]
    )
    assessment = assess_causal_evidence(
        _input(hypothesis=hypothesis, specification=None)
    )
    assert assessment.dag_status == "INVALID"
    assert assessment.overall_status == OVERALL_INVALID_INPUT
    assert any(error.startswith("cycle:") for error in assessment.dag_errors)


def test_not_assessed_without_assignments_or_evidence() -> None:
    assessment = assess_causal_evidence(_input(assignment_set_provided=False))
    assert assessment.overall_status == OVERALL_NOT_ASSESSED


def test_unknowns_are_preserved_in_details() -> None:
    assessment = assess_causal_evidence(
        _input(evidence=(_ev(direction="unknown"),), assignments=(_asg(),))
    )
    assert any("rate_hike" in unknown for unknown in assessment.unknowns)
    assert assessment.unknowns == sorted(assessment.unknowns)


def test_input_order_does_not_change_output() -> None:
    data = _full_input()
    shuffled = replace(
        data,
        evidence=tuple(reversed(data.evidence)),
        assignments=tuple(reversed(data.assignments)),
    )
    first = assess_causal_evidence(data)
    second = assess_causal_evidence(shuffled)
    assert first.to_audit_dict() == second.to_audit_dict()
    assert first.digest == second.digest


def test_digest_is_stable_across_runs() -> None:
    assert assess_causal_evidence(_full_input()).digest == assess_causal_evidence(
        _full_input()
    ).digest


def test_audit_dict_has_no_causal_metric() -> None:
    audit = assess_causal_evidence(_full_input()).to_audit_dict()
    text = repr(audit).lower()
    for name in FORBIDDEN_METRIC_NAMES:
        assert name not in text


def test_audit_dict_has_no_float() -> None:
    audit = assess_causal_evidence(_full_input()).to_audit_dict()

    def walk(value) -> list:
        if isinstance(value, dict):
            return [item for nested in value.values() for item in walk(nested)]
        if isinstance(value, (list, tuple)):
            return [item for nested in value for item in walk(nested)]
        return [value]

    assert not any(isinstance(value, float) for value in walk(audit))


def test_missing_and_unknown_are_separate_lists() -> None:
    assessment = assess_causal_evidence(_input())
    assert "structured_causal_specification" not in assessment.unknowns
    assert isinstance(assessment.missing_information, list)
    assert isinstance(assessment.unknowns, list)
    assert set(assessment.unknowns).isdisjoint(set(assessment.missing_information))


def test_edge_key_is_stable() -> None:
    assert edge_key(CausalEdge("a", "b")) == "a->b"


# ---------------------------------------------------------------------------
# 9. Causal safety guarantees
# ---------------------------------------------------------------------------


def test_safety_1_endpoint_evidence_does_not_support_edge() -> None:
    assessment = assess_causal_evidence(
        _input(
            evidence=(_ev(EV_A), _ev(EV_B)),
            assignments=(
                _asg(EV_A, target_id="rate_hike"),
                _asg(EV_B, target_id="credit", role="MEDIATOR_EVIDENCE"),
            ),
        )
    )
    assert _component(assessment, "edge", "rate_hike->credit").status != COVERAGE_EVIDENCE_PRESENT


def test_safety_2_supporting_claim_evidence_is_not_a_confirmed_hypothesis() -> None:
    assessment = assess_causal_evidence(_full_input())
    assert assessment.overall_status == OVERALL_COMPLETE_WITH_LIMITATIONS
    assert "confirmed" not in repr(assessment.to_audit_dict()).lower()
    assert not hasattr(assessment, "confirmed")


def test_safety_3_many_evidence_rows_do_not_create_confidence() -> None:
    evidence = tuple(_ev(f"aaaaaaa{i}-aaaa-4aaa-8aaa-aaaaaaaaaaa{i}") for i in range(1, 8))
    assignments = tuple(
        _asg(e.evidence_id, target_id="rate_hike") for e in evidence
    )
    assessment = assess_causal_evidence(_input(evidence=evidence, assignments=assignments))
    assert len(assessment.assigned_evidence_ids) == 7
    assert not any("confidence" in name for name in dir(EvidenceAssessment))


def test_safety_4_publisher_count_is_not_independence() -> None:
    independence = assess_independence(
        [
            _ev(EV_A, source_id=SRC_A, publisher_id="pub-a"),
            _ev(EV_B, source_id=SRC_A, publisher_id="pub-b"),
            _ev(EV_C, source_id=SRC_A, publisher_id="pub-c"),
        ]
    )
    assert independence.status != "INDEPENDENT"
    assert independence.distinct_source_count == 1


def test_safety_5_temporal_precedence_is_not_evidence() -> None:
    hypothesis = _hypothesis(edges=[CausalEdge("oil_supply", "inflation")])
    assessment = assess_causal_evidence(
        _input(
            hypothesis=hypothesis,
            specification=_spec(hypothesis),
            evidence=(_ev(occurred_at=T0, retrieved_at=None),)
        )
    )
    assert _component(assessment, "edge", "oil_supply->inflation").status == (
        COVERAGE_NO_LINKED_EVIDENCE
    )


def test_safety_6_association_is_not_evidence() -> None:
    assessment = assess_causal_evidence(_input())
    assert assessment.overall_status in (OVERALL_INSUFFICIENT_EVIDENCE, OVERALL_PARTIALLY_ASSESSED)
    assert _component(assessment, "edge", "rate_hike->credit").status == (
        COVERAGE_NO_LINKED_EVIDENCE
    )


def test_safety_7_actor_overlap_is_not_evidence() -> None:
    claims = (
        ClaimInput(CLAIM_A, source_ids=(SRC_A,)),
        ClaimInput(CLAIM_B, source_ids=(SRC_B,)),
    )
    assessment = assess_causal_evidence(
        _input(claims=claims, evidence=(_ev(EV_A), _ev(EV_B)))
    )
    assert assessment.assignment_count == 0
    assert assessment.overall_status in (OVERALL_INSUFFICIENT_EVIDENCE, OVERALL_NOT_ASSESSED)
    assert _component(assessment, "variable", "rate_hike").status == COVERAGE_NO_LINKED_EVIDENCE


def test_safety_8_absence_of_evidence_is_not_absence_of_causality() -> None:
    assessment = assess_causal_evidence(_input(assignment_set_provided=False))
    assert assessment.overall_status == OVERALL_NOT_ASSESSED
    assert not hasattr(assessment, "no_causal_relation")


def test_safety_9_contradicting_evidence_is_never_removed() -> None:
    assessment = assess_causal_evidence(
        _input(
            evidence=(_ev(EV_A), _ev(EV_B, direction=DIRECTION_CONTRADICTS)),
            assignments=(_asg(EV_A), _asg(EV_B)),
        )
    )
    assert EV_B in assessment.direction_summary.contradicts
    assert EV_B in _component(assessment, "variable", "rate_hike").contradicting_evidence_ids
    assert assessment.contradiction_summary == {"rate_hike": [EV_B]}


def test_safety_10_registered_alternative_is_not_hidden() -> None:
    assessment = assess_causal_evidence(_full_input())
    assert any(a.text == ALT_TEXT for a in assessment.alternative_assessments)


def test_safety_11_untested_falsification_is_not_false() -> None:
    assessment = assess_causal_evidence(_input())
    item = assessment.falsification_assessments[0]
    assert item.testable is False
    assert not hasattr(item, "falsified")
    assert not hasattr(item, "is_false")


def test_safety_12_not_refuted_is_not_proof() -> None:
    assessment = assess_causal_evidence(_full_input())
    assert assessment.overall_status != "PROVEN"
    assert assessment.overall_status in (
        OVERALL_COMPLETE_WITH_LIMITATIONS,
        OVERALL_PARTIALLY_ASSESSED,
        OVERALL_INSUFFICIENT_EVIDENCE,
    )
    assert not hasattr(assessment, "proven")


def test_safety_13_complete_assessment_is_not_confirmed_causality() -> None:
    assessment = assess_causal_evidence(_full_input())
    assert assessment.overall_status == OVERALL_COMPLETE_WITH_LIMITATIONS
    assert "confirmation" not in repr(assessment.to_audit_dict()).lower()


def test_safety_14_structural_validity_is_not_sufficiency() -> None:
    assessment = assess_causal_evidence(_input())
    assert assessment.dag_status == "VALID"
    assert _component(assessment, "variable", "rate_hike").status == COVERAGE_NO_LINKED_EVIDENCE


def test_safety_15_evidence_sufficiency_is_not_identification() -> None:
    assessment = assess_causal_evidence(_full_input())
    assert not hasattr(assessment, "identification_strategy")
    assert not hasattr(assessment, "treatment_effect")
    assert assessment.overall_status == OVERALL_COMPLETE_WITH_LIMITATIONS


def test_forbidden_metric_names_are_absent_from_results() -> None:
    assessment = assess_causal_evidence(_full_input())
    for name in FORBIDDEN_METRIC_NAMES:
        assert not hasattr(assessment, name)
        assert not hasattr(assessment.provenance, name)
        assert not hasattr(assessment.independence, name)


def test_spec_bridge_produces_a_valid_record() -> None:
    from domains.graph.causal_specification_persistence import validate_specification_record

    record = _spec()
    assert validate_specification_record(record) == []
    assert record.hypothesis_id == HYP
    assert record.exposure == "rate_hike"
