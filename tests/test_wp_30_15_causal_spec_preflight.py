"""WP-30.15 Track B — pure preflight tests for causal specification persistence.

No database, no engine, no migration. The tests only check the design contract,
the comparison, the preflight plan and the authorization matrix.
"""

from __future__ import annotations

import uuid

import pytest

from domains.graph.causal_specification_persistence import (
    AUTHORIZATION_MATRIX,
    CONTRACT_FIELDS,
    EXECUTION_AUTHORIZED,
    OPTION_A_COLUMNS_ON_HYPOTHESES,
    OPTION_B_VERSIONED_TABLE,
    OPTION_C_JSON_DOCUMENT,
    PERSISTENCE_OPTIONS,
    RECOMMENDED_OPTION,
    SPEC_PERSISTENCE_PREFLIGHT_READY,
    SPEC_STATUS_ACCEPTED,
    SPEC_STATUSES,
    TABLE_NAME,
    CausalSpecificationRecord,
    authorization_gaps,
    build_migration_preflight,
    option_by_id,
    preflight_verdict,
    rank_options,
    recommend,
    row_to_record,
    score_option,
    validate_specification_record,
)

T0 = "2026-01-01T00:00:00+00:00"
T3 = "2026-06-01T00:00:00+00:00"


def _record(**overrides) -> CausalSpecificationRecord:
    base = {
        "specification_id": str(uuid.uuid4()),
        "hypothesis_id": str(uuid.uuid4()),
        "exposure": "rate_hike",
        "outcome": "inflation",
        "time_scope_from": T0,
        "time_scope_to": T3,
        "domain": "macro",
        "variables": ("rate_hike", "inflation"),
        "spec_version": 1,
        "status": SPEC_STATUS_ACCEPTED,
    }
    base.update(overrides)
    return CausalSpecificationRecord(**base)


# ---------------------------------------------------------------------------
# 1. Options
# ---------------------------------------------------------------------------


def test_three_options_are_compared() -> None:
    assert len(PERSISTENCE_OPTIONS) == 3
    assert {o.option_id for o in PERSISTENCE_OPTIONS} == {
        OPTION_A_COLUMNS_ON_HYPOTHESES,
        OPTION_B_VERSIONED_TABLE,
        OPTION_C_JSON_DOCUMENT,
    }


def test_every_option_is_additive_and_needs_no_backfill() -> None:
    for option in PERSISTENCE_OPTIONS:
        assert option.backfill_required is False
        assert "DROP" not in option.schema_change.upper()
        assert "RENAME" not in option.schema_change.upper()


def test_a_columns_option_cannot_keep_history() -> None:
    option = option_by_id(OPTION_A_COLUMNS_ON_HYPOTHESES)
    assert option.versioned is False
    assert option.immutable is False


def test_json_option_has_no_typed_columns() -> None:
    option = option_by_id(OPTION_C_JSON_DOCUMENT)
    assert option.columns_typed is False
    assert option.versioned is True


def test_unknown_option_is_rejected() -> None:
    with pytest.raises(KeyError):
        option_by_id("OPTION_Z_DO_NOTHING")


# ---------------------------------------------------------------------------
# 2. Comparison and recommendation
# ---------------------------------------------------------------------------


def test_ranking_is_deterministic_and_ordered() -> None:
    first = rank_options()
    second = rank_options()
    assert first == second
    scores = [score for _, score in first]
    assert scores == sorted(scores, reverse=True)


def test_recommended_option_ranks_first() -> None:
    assert rank_options()[0][0] == RECOMMENDED_OPTION == OPTION_B_VERSIONED_TABLE


def test_scores_stay_in_range() -> None:
    for option in PERSISTENCE_OPTIONS:
        assert 0.0 <= score_option(option.option_id) <= 1.0


def test_recommendation_is_not_an_authorization() -> None:
    decision = recommend()
    assert decision.recommended == OPTION_B_VERSIONED_TABLE
    assert decision.execution_authorized is False
    assert EXECUTION_AUTHORIZED is False
    assert decision.state == "RECOMMENDED_ONLY"
    assert len(decision.rationale) >= 3


# ---------------------------------------------------------------------------
# 3. Contract
# ---------------------------------------------------------------------------


def test_valid_record_has_no_problems() -> None:
    assert validate_specification_record(_record()) == []


def test_missing_required_field_is_reported_by_name() -> None:
    problems = validate_specification_record(_record(outcome=""))
    assert "MISSING_FIELD:outcome" in problems


def test_non_uuid_ids_are_rejected() -> None:
    problems = validate_specification_record(_record(hypothesis_id="not-a-uuid"))
    assert "BAD_ID:hypothesis_id" in problems


def test_inverted_time_scope_is_rejected() -> None:
    problems = validate_specification_record(
        _record(time_scope_from=T3, time_scope_to=T0)
    )
    assert "BAD_TIME_SCOPE" in problems


def test_equal_exposure_and_outcome_is_a_conflict() -> None:
    problems = validate_specification_record(_record(exposure="inflation"))
    assert "EXPOSURE_EQUALS_OUTCOME" in problems


def test_bad_status_and_version_are_rejected() -> None:
    problems = validate_specification_record(_record(status="MAYBE", spec_version=0))
    assert "BAD_STATUS" in problems
    assert "BAD_VERSION" in problems


def test_self_supersede_is_rejected() -> None:
    sid = str(uuid.uuid4())
    problems = validate_specification_record(
        _record(specification_id=sid, supersedes_id=sid)
    )
    assert "SELF_SUPERSEDES" in problems


def test_free_text_is_not_an_allowed_source() -> None:
    problems = validate_specification_record(_record(source_kind="statement"))
    assert "FORBIDDEN_SOURCE" in problems


def test_all_statuses_are_known() -> None:
    for status in SPEC_STATUSES:
        assert validate_specification_record(_record(status=status)) == []


def test_row_round_trip_keeps_every_field() -> None:
    record = _record()
    row = record.to_row()
    assert list(row) == list(CONTRACT_FIELDS)
    assert row_to_record(row) == record


def test_row_with_unknown_field_is_refused() -> None:
    row = _record().to_row()
    row["causal_strength"] = "high"
    with pytest.raises(ValueError, match="UNKNOWN_FIELD"):
        row_to_record(row)


# ---------------------------------------------------------------------------
# 4. Migration preflight
# ---------------------------------------------------------------------------


def test_preflight_executes_nothing() -> None:
    plan = build_migration_preflight()
    assert plan.ddl_executed is False
    assert plan.owner_authorized is False
    assert plan.ready_to_execute is False
    assert plan.table_name == TABLE_NAME


def test_preflight_creates_one_table_and_names_its_constraints() -> None:
    plan = build_migration_preflight()
    assert len(plan.ddl_statements) == 1
    assert plan.ddl_statements[0].startswith(f"CREATE TABLE {TABLE_NAME}")
    assert any("UNIQUE" in c for c in plan.constraints)
    assert any("time_scope_to > time_scope_from" in c for c in plan.constraints)


def test_preflight_is_additive_and_reversible() -> None:
    plan = build_migration_preflight()
    assert plan.mutates_existing_table is False
    assert plan.requires_backfill is False
    assert plan.destructive is False
    assert plan.reversible is True
    assert plan.rollback_statement == f"DROP TABLE {TABLE_NAME}"


def test_authorization_alone_does_not_make_a_plan_ready() -> None:
    plan = build_migration_preflight(owner_authorized=True)
    assert "review_signoff_pending" in plan.blocking_reasons
    assert plan.ready_to_execute is False


def test_columns_option_preflight_is_flagged() -> None:
    plan = build_migration_preflight(OPTION_A_COLUMNS_ON_HYPOTHESES)
    assert plan.mutates_existing_table is True
    assert "option_not_recommended" in plan.blocking_reasons


def test_preflight_audit_dict_is_content_light() -> None:
    audit = build_migration_preflight().to_audit_dict()
    assert audit["statement_count"] == 1
    assert audit["ddl_executed"] is False
    assert audit["ready_to_execute"] is False
    assert "ddl_statements" not in audit


# ---------------------------------------------------------------------------
# 5. Owner authorization matrix and verdict
# ---------------------------------------------------------------------------


def test_authorization_matrix_covers_every_decision() -> None:
    decisions = {row.decision for row in AUTHORIZATION_MATRIX}
    assert "accept the persistence option" in decisions
    assert "approve the schema change" in decisions
    assert "execute the migration" in decisions
    assert "backfill specifications" in decisions
    assert "use production read-only credentials" in decisions
    for row in AUTHORIZATION_MATRIX:
        assert row.owner_role
        assert row.must_approve
        assert row.required_evidence


def test_backfill_is_not_required() -> None:
    row = next(r for r in AUTHORIZATION_MATRIX if r.decision == "backfill specifications")
    assert row.status == "NOT_REQUIRED"


def test_no_owner_has_granted_anything_yet() -> None:
    assert authorization_gaps() == [
        "accept the persistence option",
        "approve the schema change",
        "execute the migration",
    ]


def test_verdict_is_preflight_ready_but_blocked_for_execution() -> None:
    verdict = preflight_verdict()
    assert verdict.verdict == SPEC_PERSISTENCE_PREFLIGHT_READY
    assert verdict.blocked is False
    assert verdict.execution_authorized is False
    assert verdict.reasons == ["owner_authorization_pending", "review_signoff_pending"]
