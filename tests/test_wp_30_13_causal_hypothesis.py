"""WP-30.13 — Causal Hypothesis Graph pure logic (no DB, no migration)."""

from __future__ import annotations

from datetime import UTC, datetime

from domains.graph.causal_hypothesis import (
    CAUSAL_HYPOTHESIS_VERSION,
    DIRECTION_CONTRADICTS,
    DIRECTION_SUPPORTS,
    DIRECTION_UNKNOWN,
    EDGE_TYPE,
    EPISTEMIC_CANDIDATE_MECHANISM,
    EPISTEMIC_CONTRADICTED_HYPOTHESIS,
    EPISTEMIC_SUPPORTED_HYPOTHESIS,
    EPISTEMIC_UNRESOLVED,
    ROLE_CONFOUNDER,
    ROLE_EXPOSURE,
    ROLE_OUTCOME,
    STATUS_CONTRADICTORY_EVIDENCE,
    STATUS_INSUFFICIENT_EVIDENCE,
    STATUS_INSUFFICIENT_TEMPORAL_INFO,
    STATUS_INVALID_STRUCTURE,
    STATUS_STRUCTURALLY_VALID,
    STATUS_UNKNOWN_SOURCE_INDEPENDENCE,
    STATUS_UNRESOLVED_ASSUMPTIONS,
    Assumption,
    CausalEdge,
    CausalHypothesis,
    CausalNode,
    CausalQuestion,
    EvidenceRef,
    TimeMetadata,
    canonical_payload,
    classify_epistemic_level,
    evaluate_hypothesis,
    hypothesis_digest,
    temporal_precedence,
    time_dimensions_complete,
    to_json,
    validate_dag,
    validate_question,
)

# Test-only identifiers. Never presented as real provenance.
T0 = datetime(2026, 1, 1, tzinfo=UTC)
T1 = datetime(2026, 2, 1, tzinfo=UTC)


def _question(exposure="rate_hike", outcome="inflation"):
    return CausalQuestion(
        exposure=exposure,
        outcome=outcome,
        time_scope_from=T0,
        time_scope_to=T1,
        domain="macro",
    )


def _nodes():
    return [
        CausalNode("rate_hike", ROLE_EXPOSURE, "Rate hike"),
        CausalNode("inflation", ROLE_OUTCOME, "Inflation"),
        CausalNode("energy", ROLE_CONFOUNDER, "Energy price"),
    ]


def _full_time():
    return TimeMetadata(
        valid_from=T0,
        valid_to=T1,
        transaction_time=T0,
        observation_time=T0,
        publication_time=T0,
        analysis_time=T0,
    )


def _hypothesis(**over):
    base = dict(
        hypothesis_id="hyp-test-1",
        question=_question(),
        nodes=_nodes(),
        edges=[CausalEdge("rate_hike", "inflation", mechanism="demand channel")],
        evidence=[
            EvidenceRef("ev-test-1", DIRECTION_SUPPORTS, source_id="src-test-1"),
            EvidenceRef("ev-test-2", DIRECTION_SUPPORTS, source_id="src-test-2"),
        ],
        time=_full_time(),
    )
    base.update(over)
    return CausalHypothesis(**base)


# --- Question ---------------------------------------------------------------


def test_question_valid():
    assert validate_question(_question()) == []


def test_question_missing_exposure():
    assert "missing_exposure" in validate_question(
        CausalQuestion(exposure="", outcome="x", time_scope_from=T0, time_scope_to=T1)
    )


def test_question_missing_outcome():
    assert "missing_outcome" in validate_question(
        CausalQuestion(exposure="x", outcome=None, time_scope_from=T0, time_scope_to=T1)
    )


def test_question_missing_time_scope():
    assert "missing_time_scope" in validate_question(
        CausalQuestion(exposure="x", outcome="y")
    )


def test_question_invalid_time_scope():
    q = CausalQuestion(exposure="x", outcome="y", time_scope_from=T1, time_scope_to=T0)
    assert "invalid_time_scope" in validate_question(q)


# --- DAG --------------------------------------------------------------------


def test_valid_dag():
    result = validate_dag(_hypothesis())
    assert result.valid
    assert result.errors == []


def test_self_loop_detected():
    h = _hypothesis(edges=[CausalEdge("rate_hike", "rate_hike")])
    result = validate_dag(h)
    assert not result.valid
    assert any(e.startswith("self_loop") for e in result.errors)


def test_cycle_detected():
    h = _hypothesis(edges=[
        CausalEdge("rate_hike", "inflation"),
        CausalEdge("inflation", "energy"),
        CausalEdge("energy", "rate_hike"),
    ])
    result = validate_dag(h)
    assert not result.valid
    assert any(e.startswith("cycle:") for e in result.errors)


def test_missing_endpoint_detected():
    h = _hypothesis(edges=[CausalEdge("rate_hike", "ghost")])
    result = validate_dag(h)
    assert not result.valid
    assert any("missing_endpoint:ghost" in e for e in result.errors)


def test_duplicate_edge_detected():
    h = _hypothesis(edges=[
        CausalEdge("rate_hike", "inflation"),
        CausalEdge("rate_hike", "inflation"),
    ])
    result = validate_dag(h)
    assert not result.valid
    assert any(e.startswith("duplicate_edge") for e in result.errors)


def test_reverse_edge_forms_cycle():
    # A->B and B->A is a 2-node cycle; it must be rejected, not silently kept.
    h = _hypothesis(edges=[
        CausalEdge("rate_hike", "inflation"),
        CausalEdge("inflation", "rate_hike"),
    ])
    result = validate_dag(h)
    assert not result.valid
    assert any(e.startswith("cycle:") for e in result.errors)


def test_direction_preserved():
    h = _hypothesis(edges=[CausalEdge("inflation", "rate_hike")])
    payload = canonical_payload(h)
    assert payload["edges"][0]["from"] == "inflation"
    assert payload["edges"][0]["to"] == "rate_hike"


def test_invalid_node_role():
    h = _hypothesis(nodes=[CausalNode("x", "not_a_role")])
    assert not validate_dag(h).valid


def test_duplicate_node_id():
    h = _hypothesis(nodes=[
        CausalNode("x", ROLE_EXPOSURE),
        CausalNode("x", ROLE_OUTCOME),
    ])
    assert not validate_dag(h).valid


def test_non_hypothesis_edge_type_rejected():
    h = _hypothesis(edges=[CausalEdge("rate_hike", "inflation", edge_type="CAUSES")])
    assert not validate_dag(h).valid


def test_edge_type_is_never_causes():
    assert EDGE_TYPE != "CAUSES"
    h = _hypothesis()
    assert h.edges[0].edge_type == EDGE_TYPE


# --- Temporal ---------------------------------------------------------------


def test_temporal_precedence_is_not_causation():
    assert temporal_precedence(T0, T1) == "PRECEDED"
    assert temporal_precedence(T1, T0) == "FOLLOWED"
    assert temporal_precedence(T0, T0) == "CONCURRENT"
    # API never returns a causal verdict.
    assert temporal_precedence(T0, T1) not in ("CAUSED", "CAUSES")


def test_temporal_unknown_time():
    assert temporal_precedence(None, T1) == "UNKNOWN"
    assert temporal_precedence(T0, None) == "UNKNOWN"


def test_time_dimensions_kept_separate():
    t = TimeMetadata(valid_from=T0, publication_time=T1)
    missing = time_dimensions_complete(t)
    assert "transaction_time" in missing
    assert "observation_time" in missing
    # publication is not merged into valid time
    assert "publication_time" not in missing


def test_missing_time_not_replaced_with_now():
    h = _hypothesis(time=TimeMetadata())
    payload = canonical_payload(h)
    assert payload["time"]["valid_from"] is None
    assert payload["time"]["transaction_time"] is None


def test_insufficient_temporal_info_status():
    h = _hypothesis(time=TimeMetadata(valid_from=T0))
    ev = evaluate_hypothesis(h)
    assert ev.status == STATUS_INSUFFICIENT_TEMPORAL_INFO


def test_late_arriving_data_preserved():
    t = TimeMetadata(
        valid_from=T0,
        valid_to=T1,
        transaction_time=T1,  # learned later
        observation_time=T1,
        publication_time=T0,
        analysis_time=T1,
    )
    payload = canonical_payload(_hypothesis(time=t))
    assert payload["time"]["transaction_time"] != payload["time"]["publication_time"]


# --- Evidence ---------------------------------------------------------------


def test_supporting_evidence():
    ev = evaluate_hypothesis(_hypothesis())
    assert ev.supporting_evidence_ids == ["ev-test-1", "ev-test-2"]


def test_contradicting_evidence_preserved():
    h = _hypothesis(evidence=[
        EvidenceRef("ev-test-1", DIRECTION_SUPPORTS, source_id="src-test-1"),
        EvidenceRef("ev-test-2", DIRECTION_CONTRADICTS, source_id="src-test-2"),
    ])
    ev = evaluate_hypothesis(h)
    assert ev.supporting_evidence_ids == ["ev-test-1"]
    assert ev.contradicting_evidence_ids == ["ev-test-2"]
    assert ev.status == STATUS_CONTRADICTORY_EVIDENCE


def test_no_evidence_is_insufficient():
    ev = evaluate_hypothesis(_hypothesis(evidence=[]))
    assert ev.status == STATUS_INSUFFICIENT_EVIDENCE
    assert "no_evidence" in ev.reasons


def test_unknown_direction_is_insufficient():
    h = _hypothesis(evidence=[EvidenceRef("ev-x", DIRECTION_UNKNOWN)])
    ev = evaluate_hypothesis(h)
    assert ev.status == STATUS_INSUFFICIENT_EVIDENCE
    assert "unknown_evidence_direction" in ev.reasons


def test_shared_source_not_independent():
    h = _hypothesis(evidence=[
        EvidenceRef("ev-1", DIRECTION_SUPPORTS, source_id="src-same"),
        EvidenceRef("ev-2", DIRECTION_SUPPORTS, source_id="src-same"),
    ])
    ev = evaluate_hypothesis(h)
    assert ev.independence != "INDEPENDENT"
    assert ev.status == STATUS_UNKNOWN_SOURCE_INDEPENDENCE


def test_known_confounders_are_not_hidden():
    h = _hypothesis(possible_confounders=["weather"])
    ev = evaluate_hypothesis(h)
    assert ev.status == STATUS_UNRESOLVED_ASSUMPTIONS
    assert any("possible_confounder:weather" in r for r in ev.reasons)


def test_alternative_explanations_kept():
    from domains.graph.causal_hypothesis import AlternativeExplanation

    h = _hypothesis(alternative_explanations=[AlternativeExplanation("supply shock")])
    payload = canonical_payload(h)
    assert payload["alternative_explanations"][0]["text"] == "supply shock"


def test_falsification_conditions_kept():
    from domains.graph.causal_hypothesis import FalsificationCondition

    h = _hypothesis(falsification_conditions=[FalsificationCondition("inflation falls")])
    payload = canonical_payload(h)
    assert payload["falsification_conditions"][0]["text"] == "inflation falls"
    assert payload["falsification_conditions"][0]["observable"] is True


# --- Status / epistemic -----------------------------------------------------


def test_valid_hypothesis_is_structurally_valid_only():
    ev = evaluate_hypothesis(_hypothesis())
    assert ev.status == STATUS_STRUCTURALLY_VALID
    assert ev.canonically_valid is True
    # Never a causal confirmation field/value.
    assert not hasattr(ev, "causally_confirmed")
    assert ev.status != "CAUSALLY_CONFIRMED"


def test_support_alone_does_not_reach_calibrated_model():
    ev = evaluate_hypothesis(_hypothesis())
    assert ev.epistemic_level == EPISTEMIC_SUPPORTED_HYPOTHESIS
    assert ev.epistemic_level != "calibrated_causal_model"


def test_contradiction_dominates():
    h = _hypothesis(evidence=[
        EvidenceRef("ev-1", DIRECTION_SUPPORTS, source_id="s1"),
        EvidenceRef("ev-2", DIRECTION_CONTRADICTS, source_id="s2"),
    ])
    ev = evaluate_hypothesis(h)
    assert ev.epistemic_level == EPISTEMIC_CONTRADICTED_HYPOTHESIS


def test_association_never_becomes_causal_level():
    # No mechanism -> candidate mechanism at most, never supported/calibrated.
    h = _hypothesis(edges=[CausalEdge("rate_hike", "inflation")])
    ev = evaluate_hypothesis(h)
    assert ev.epistemic_level == EPISTEMIC_CANDIDATE_MECHANISM


def test_no_evidence_level_unresolved():
    level = classify_epistemic_level(
        supports=0, contradicts=0, mechanism=None, temporal_precedence_known=False
    )
    assert level == EPISTEMIC_UNRESOLVED


def test_invalid_structure_status():
    h = _hypothesis(edges=[CausalEdge("rate_hike", "ghost")])
    assert evaluate_hypothesis(h).status == STATUS_INVALID_STRUCTURE


def test_unknown_not_false():
    ev = evaluate_hypothesis(_hypothesis(evidence=[], time=TimeMetadata()))
    assert ev.status != STATUS_STRUCTURALLY_VALID
    assert ev.epistemic_level == EPISTEMIC_UNRESOLVED


# --- Causal safety negative tests ------------------------------------------


def test_association_creates_no_causal_edge():
    # A hypothesis with nodes only, no edges, produces no CausalEdge.
    h = _hypothesis(edges=[])
    assert h.edges == []
    assert validate_dag(h).valid


def test_preceded_never_becomes_causes():
    # We can observe precedence but the module exposes no CAUSES relation.
    assert temporal_precedence(T0, T1) == "PRECEDED"
    h = _hypothesis()
    for edge in h.edges:
        assert edge.edge_type != "CAUSES"


def test_cooccurrence_is_not_confirmation():
    h = _hypothesis(edges=[], evidence=[])
    ev = evaluate_hypothesis(h)
    assert ev.status == STATUS_INSUFFICIENT_EVIDENCE


def test_supporting_evidence_does_not_remove_contradicting():
    h = _hypothesis(evidence=[
        EvidenceRef("ev-a", DIRECTION_SUPPORTS, source_id="s1"),
        EvidenceRef("ev-b", DIRECTION_CONTRADICTS, source_id="s2"),
    ])
    ev = evaluate_hypothesis(h)
    assert ev.contradicting_evidence_ids == ["ev-b"]


def test_structurally_valid_is_not_causal_confirmation():
    ev = evaluate_hypothesis(_hypothesis())
    assert ev.canonically_valid is True
    assert "CONFIRMED" not in ev.status
    assert ev.status == STATUS_STRUCTURALLY_VALID


def test_missing_data_is_not_no_effect():
    ev = evaluate_hypothesis(_hypothesis(evidence=[]))
    assert "no_evidence" in ev.reasons
    assert not hasattr(ev, "effect_size")


# --- Determinism ------------------------------------------------------------


def test_digest_stable():
    h1 = _hypothesis()
    h2 = _hypothesis()
    assert hypothesis_digest(h1) == hypothesis_digest(h2)


def test_digest_order_independent():
    h1 = _hypothesis(evidence=[
        EvidenceRef("ev-1", DIRECTION_SUPPORTS, source_id="s1"),
        EvidenceRef("ev-2", DIRECTION_SUPPORTS, source_id="s2"),
    ])
    h2 = _hypothesis(evidence=[
        EvidenceRef("ev-2", DIRECTION_SUPPORTS, source_id="s2"),
        EvidenceRef("ev-1", DIRECTION_SUPPORTS, source_id="s1"),
    ])
    assert hypothesis_digest(h1) == hypothesis_digest(h2)


def test_digest_changes_with_content():
    h1 = _hypothesis()
    h2 = _hypothesis(possible_confounders=["weather"])
    assert hypothesis_digest(h1) != hypothesis_digest(h2)


def test_canonical_json_includes_version():
    h = _hypothesis()
    assert '"version": "1.0"' in to_json(h)
    assert h.version == CAUSAL_HYPOTHESIS_VERSION


def test_to_json_is_deterministic():
    h = _hypothesis()
    assert to_json(h) == to_json(_hypothesis())


def test_assumption_unresolved_status():
    h = _hypothesis(assumptions=[Assumption("no reverse causality", resolved=False)])
    ev = evaluate_hypothesis(h)
    assert ev.status == STATUS_UNRESOLVED_ASSUMPTIONS


def test_resolved_assumption_does_not_block():
    # A resolved assumption alone must not force the unresolved status.
    from domains.graph.causal_hypothesis import Assumption as A

    h = _hypothesis(assumptions=[A("checked", resolved=True)])
    ev = evaluate_hypothesis(h)
    assert ev.status == STATUS_STRUCTURALLY_VALID
