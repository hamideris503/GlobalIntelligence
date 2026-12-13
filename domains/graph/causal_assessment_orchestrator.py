"""Causal Assessment Orchestrator (WP-30.17).

One in-memory, deterministic workflow that connects the existing layers:

    AdapterResult (WP-30.14)
    -> Hypothesis eligibility (WP-30.14)
    -> Specification validation (WP-30.15)
    -> DAG validation (WP-30.13)
    -> Claim/Evidence reference integrity (WP-30.14 result)
    -> Explicit evidence assignments (WP-30.16)
    -> Causal evidence assessment (WP-30.16)
    -> Aggregation and audit result (this module)

This module adds *orchestration only*. It does not validate DAGs, classify
independence, parse time, map claims, or compute coverage; it calls the modules
that already do. It opens no database connection and writes nothing.

Rules:

- Fail closed. A reference that cannot be proven consistent blocks the full
  assessment; the workflow status says so.
- A partial or blocked run is never reported as complete.
- An invalid assignment is excluded from coverage and stays visible in the audit.
- No causal confidence, effect, ranking or confirmation is produced.
- Same input (in any order) gives the same audit dict and the same digest.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field, replace
from datetime import datetime
from typing import Any

from domains.graph.causal_evidence_assessment import (
    COVERAGE_CONTRADICTORY,
    CausalEvidenceAssessmentInput,
    ClaimInput,
    EvidenceAssessment,
    EvidenceAssignmentInput,
    EvidenceInput,
    assess_causal_evidence,
)
from domains.graph.causal_hypothesis import (
    ROLE_EXPOSURE,
    ROLE_OUTCOME,
    VARIABLE_ROLES,
    AlternativeExplanation,
    CausalHypothesis,
    FalsificationCondition,
    validate_dag,
    validate_question,
)
from domains.graph.causal_hypothesis_adapter import (
    ELIGIBLE_FOR_CAUSAL_MAPPING,
    INCOMPLETE_CAUSAL_SPECIFICATION,
    AdapterResult,
)
from domains.graph.causal_specification_persistence import (
    CONTRACT_FIELDS,
    CausalSpecificationRecord,
    validate_specification_record,
)
from domains.graph.provenance import canonical_digest

WORKFLOW_VERSION = "1.0"
WORKFLOW_INPUT_VERSION = "1.0"

# --- Stages, in execution order (§5). ----------------------------------------
STAGE_ELIGIBILITY = "HYPOTHESIS_ELIGIBILITY"
STAGE_SPECIFICATION = "SPECIFICATION_VALIDATION"
STAGE_DAG = "DAG_VALIDATION"
STAGE_RESOLUTION = "CLAIM_EVIDENCE_RESOLUTION"
STAGE_ASSIGNMENTS = "EVIDENCE_ASSIGNMENT_VALIDATION"
STAGE_ASSESSMENT = "EVIDENCE_ASSESSMENT"
STAGE_AGGREGATION = "AGGREGATION"
STAGE_AUDIT = "AUDIT_RESULT"

STAGES = (
    STAGE_ELIGIBILITY,
    STAGE_SPECIFICATION,
    STAGE_DAG,
    STAGE_RESOLUTION,
    STAGE_ASSIGNMENTS,
    STAGE_ASSESSMENT,
    STAGE_AGGREGATION,
    STAGE_AUDIT,
)

# --- Stage outcomes. ---------------------------------------------------------
STAGE_COMPLETED = "COMPLETED"
STAGE_SKIPPED = "SKIPPED"
STAGE_FAILED = "FAILED"

# --- Workflow statuses (§6). -------------------------------------------------
WORKFLOW_COMPLETED = "COMPLETED"
WORKFLOW_PARTIALLY_COMPLETED = "PARTIALLY_COMPLETED"
WORKFLOW_BLOCKED = "BLOCKED"
WORKFLOW_INVALID_INPUT = "INVALID_INPUT"
WORKFLOW_INSUFFICIENT_SPECIFICATION = "INSUFFICIENT_SPECIFICATION"
WORKFLOW_NOT_EVALUATED = "NOT_EVALUATED"

WORKFLOW_STATUSES = (
    WORKFLOW_COMPLETED,
    WORKFLOW_PARTIALLY_COMPLETED,
    WORKFLOW_BLOCKED,
    WORKFLOW_INVALID_INPUT,
    WORKFLOW_INSUFFICIENT_SPECIFICATION,
    WORKFLOW_NOT_EVALUATED,
)

# --- Reference scope. Test-only identifiers must stay recognisable. -----------
REFERENCE_SCOPE_TEST_ONLY = "TEST_ONLY"
REFERENCE_SCOPE_REAL = "REAL"
REFERENCE_SCOPES = (REFERENCE_SCOPE_TEST_ONLY, REFERENCE_SCOPE_REAL)

DIRECTION_UNKNOWN = "unknown"


# ---------------------------------------------------------------------------
# Input contract
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class CausalAssessmentRequest:
    """Explicit, versioned input for one end-to-end assessment.

    ``hypothesis_result`` must come from the real WP-30.14 adapter. This module
    never builds records, claims, evidence or provenance on its own.
    """

    hypothesis_result: AdapterResult
    specification: CausalSpecificationRecord | None = None
    evidence: tuple[EvidenceInput, ...] = ()
    claims: tuple[ClaimInput, ...] = ()
    assignments: tuple[EvidenceAssignmentInput, ...] = ()
    alternative_explanations: tuple[AlternativeExplanation, ...] = ()
    falsification_conditions: tuple[FalsificationCondition, ...] = ()
    assignment_set_provided: bool = True
    reference_scope: str = REFERENCE_SCOPE_TEST_ONLY
    declared_real_reference_ids: frozenset[str] = frozenset()
    contract_version: str = WORKFLOW_INPUT_VERSION


# ---------------------------------------------------------------------------
# Findings, stages and audit result
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class OrchestrationFinding:
    stage: str
    code: str
    target: str | None = None
    detail: str | None = None
    blocking: bool = False

    def to_dict(self) -> dict[str, Any]:
        return {
            "stage": self.stage,
            "code": self.code,
            "target": self.target,
            "detail": self.detail,
            "blocking": self.blocking,
        }


@dataclass
class StageResult:
    stage: str
    outcome: str = STAGE_SKIPPED
    valid: bool | None = None
    findings: list[OrchestrationFinding] = field(default_factory=list)
    reason: str | None = None

    @property
    def executed(self) -> bool:
        return self.outcome != STAGE_SKIPPED

    def to_dict(self) -> dict[str, Any]:
        return {
            "stage": self.stage,
            "outcome": self.outcome,
            "valid": self.valid,
            "reason": self.reason,
            "findings": sorted(
                (f.to_dict() for f in self.findings),
                key=lambda d: (d["code"], d["target"] or "", d["detail"] or ""),
            ),
        }


@dataclass
class ExcludedAssignment:
    evidence_id: str | None
    target_kind: str
    target_id: str | None
    role: str
    reason: str

    def to_dict(self) -> dict[str, Any]:
        return {
            "evidence_id": self.evidence_id,
            "target_kind": self.target_kind,
            "target_id": self.target_id,
            "role": self.role,
            "reason": self.reason,
        }


@dataclass
class CausalAssessmentAudit:
    """Final, deterministic result of one workflow run."""

    hypothesis_id: str | None
    workflow_status: str
    stages: list[StageResult] = field(default_factory=list)
    findings: list[OrchestrationFinding] = field(default_factory=list)
    assessment: EvidenceAssessment | None = None
    specification_version: int | None = None
    specification_digest: str | None = None
    reference_scope: str = REFERENCE_SCOPE_TEST_ONLY
    input_claim_ids: list[str] = field(default_factory=list)
    input_evidence_ids: list[str] = field(default_factory=list)
    used_claim_ids: list[str] = field(default_factory=list)
    used_evidence_ids: list[str] = field(default_factory=list)
    accepted_assignment_count: int = 0
    excluded_assignments: list[ExcludedAssignment] = field(default_factory=list)
    unresolved_claim_ids: list[str] = field(default_factory=list)
    unresolved_evidence_ids: list[str] = field(default_factory=list)
    workflow_version: str = WORKFLOW_VERSION
    input_contract_version: str = WORKFLOW_INPUT_VERSION
    digest: str | None = None

    @property
    def completed(self) -> bool:
        return self.workflow_status == WORKFLOW_COMPLETED

    def to_audit_dict(self) -> dict[str, Any]:
        """Content-light, order-independent payload. No float, no score."""
        assessment = self.assessment
        payload: dict[str, Any] = {
            "workflow_version": self.workflow_version,
            "input_contract_version": self.input_contract_version,
            "hypothesis_reference": self.hypothesis_id,
            "reference_scope": self.reference_scope,
            "workflow_status": self.workflow_status,
            "inputs": {
                "claims": sorted(self.input_claim_ids),
                "claims_used": sorted(self.used_claim_ids),
                "evidence": sorted(self.input_evidence_ids),
                "evidence_used": sorted(self.used_evidence_ids),
                "assignments_accepted": self.accepted_assignment_count,
                "assignments_excluded": [
                    item.to_dict()
                    for item in sorted(
                        self.excluded_assignments,
                        key=lambda e: (
                            e.target_kind,
                            e.target_id or "",
                            e.role,
                            e.evidence_id or "",
                            e.reason,
                        ),
                    )
                ],
            },
            "specification": {
                "version": self.specification_version,
                "digest": self.specification_digest,
            },
            "stages": [stage.to_dict() for stage in self.stages],
            "findings": sorted(
                (f.to_dict() for f in self.findings),
                key=lambda d: (d["stage"], d["code"], d["target"] or "", d["detail"] or ""),
            ),
            "unresolved": {
                "claims": sorted(self.unresolved_claim_ids),
                "evidence": sorted(self.unresolved_evidence_ids),
            },
        }
        if assessment is None:
            payload["assessment"] = None
        else:
            payload["assessment"] = assessment.to_audit_dict()
        return payload

    def canonical_digest(self) -> str:
        return canonical_digest(self.to_audit_dict())


# ---------------------------------------------------------------------------
# Internal helpers
# ---------------------------------------------------------------------------


def _is_test_only_scope(request: CausalAssessmentRequest) -> bool:
    return request.reference_scope == REFERENCE_SCOPE_TEST_ONLY


def _ids_text(values: Sequence[Any]) -> list[str]:
    return sorted({str(v) for v in values if v is not None and str(v).strip()})


def _finding(
    stage: str,
    code: str,
    target: str | None = None,
    detail: str | None = None,
    *,
    blocking: bool = False,
) -> OrchestrationFinding:
    return OrchestrationFinding(
        stage=stage, code=code, target=target, detail=detail, blocking=blocking
    )


def _digest_problem(record: CausalSpecificationRecord) -> str | None:
    """Recompute the WP-30.15 content digest and compare. None means consistent."""
    if record.content_digest is None:
        return "missing_content_digest"
    row = record.to_row()
    row["content_digest"] = None
    expected = canonical_digest({key: row[key] for key in CONTRACT_FIELDS})
    return None if expected == record.content_digest else "digest_not_reproducible"


def _parse_time(value: Any) -> datetime | None:
    from domains.graph.temporal import _to_aware

    return _to_aware(value)


def _specification_problems(
    record: CausalSpecificationRecord,
    hypothesis_id: str | None,
    question: Any | None = None,
) -> tuple[list[OrchestrationFinding], list[str]]:
    """Stage B: WP-30.15 validation plus workflow-owned consistency checks."""
    findings: list[OrchestrationFinding] = []
    reasons: list[str] = []

    for problem in validate_specification_record(record):
        findings.append(_finding(STAGE_SPECIFICATION, "specification_problem", problem, blocking=True))

    if str(record.hypothesis_id) != str(hypothesis_id or ""):
        findings.append(
            _finding(
                STAGE_SPECIFICATION,
                "specification_hypothesis_mismatch",
                f"{record.hypothesis_id}",
                f"workflow hypothesis {hypothesis_id}",
                blocking=True,
            )
        )
    if record.spec_version < 1:
        findings.append(_finding(STAGE_SPECIFICATION, "invalid_specification_version", blocking=True))

    if question is not None:
        if (record.exposure or "") != (question.exposure or ""):
            findings.append(
                _finding(
                    STAGE_SPECIFICATION,
                    "specification_exposure_mismatch",
                    record.exposure,
                    str(question.exposure),
                    blocking=True,
                )
            )
        if (record.outcome or "") != (question.outcome or ""):
            findings.append(
                _finding(
                    STAGE_SPECIFICATION,
                    "specification_outcome_mismatch",
                    record.outcome,
                    str(question.outcome),
                    blocking=True,
                )
            )

    started = _parse_time(record.time_scope_from)
    ended = _parse_time(record.time_scope_to)
    if started is None or ended is None:
        reasons.append("time_window_not_parseable")
    elif ended <= started:
        reasons.append("time_window_not_ordered")
    if reasons:
        findings.extend(
            _finding(STAGE_SPECIFICATION, "invalid_time_scope", reason, blocking=True)
            for reason in reasons
        )

    digest_problem = _digest_problem(record)
    if digest_problem is not None:
        findings.append(
            _finding(STAGE_SPECIFICATION, "specification_digest_problem", digest_problem, blocking=True)
        )
    return findings, reasons


def _hypothesis_id_problem(result: AdapterResult) -> str | None:
    if result is None:
        return "missing_hypothesis_result"
    if not (result.hypothesis_id or "").strip():
        return "missing_hypothesis_reference"
    return None


def _stage_a(result: AdapterResult) -> tuple[StageResult, bool]:
    """Stage A: eligibility only. Never promotes an ineligible record."""
    stage = StageResult(stage=STAGE_ELIGIBILITY)
    problem = _hypothesis_id_problem(result)
    if problem is not None:
        stage.outcome = STAGE_FAILED
        stage.valid = False
        stage.reason = problem
        stage.findings.append(
            _finding(STAGE_ELIGIBILITY, problem, blocking=True)
        )
        return stage, False

    eligibility = result.eligibility
    if eligibility.status != ELIGIBLE_FOR_CAUSAL_MAPPING:
        stage.outcome = STAGE_FAILED
        stage.valid = False
        stage.reason = f"eligibility:{eligibility.status}"
        stage.findings.append(
            _finding(
                STAGE_ELIGIBILITY,
                "hypothesis_not_eligible",
                eligibility.status,
                ",".join(sorted(eligibility.reasons)),
                blocking=True,
            )
        )
        return stage, False

    if result.causal_hypothesis is None:
        stage.outcome = STAGE_FAILED
        stage.valid = False
        stage.reason = "eligible_without_causal_hypothesis"
        stage.findings.append(
            _finding(STAGE_ELIGIBILITY, "missing_causal_hypothesis", blocking=True)
        )
        return stage, False

    stage.outcome = STAGE_COMPLETED
    stage.valid = True
    for ref in result.unresolved_claim_refs:
        stage.findings.append(
            _finding(STAGE_ELIGIBILITY, "unresolved_claim_reference", ref)
        )
    for ref in result.unresolved_evidence_refs:
        stage.findings.append(
            _finding(STAGE_ELIGIBILITY, "unresolved_evidence_reference", ref)
        )
    if result.unresolved_claim_refs or result.unresolved_evidence_refs:
        stage.outcome = STAGE_FAILED
        stage.valid = False
        stage.reason = "unresolved_references_in_adapter_result"
        stage.findings.append(
            _finding(STAGE_ELIGIBILITY, "unresolved_reference_blocks_assessment", blocking=True)
        )
    return stage, stage.valid is True


def _stage_dag(hypothesis: CausalHypothesis) -> StageResult:
    """Stage C: reuse the WP-30.13 validator. No local graph logic."""
    stage = StageResult(stage=STAGE_DAG)
    dag = validate_dag(hypothesis)
    question_reasons = validate_question(hypothesis.question)
    stage.valid = dag.valid and not question_reasons
    stage.outcome = STAGE_COMPLETED if stage.valid else STAGE_FAILED
    if not dag.valid:
        stage.findings.extend(
            _finding(STAGE_DAG, "invalid_dag", error, blocking=True) for error in dag.errors
        )
    if question_reasons:
        stage.findings.extend(
            _finding(STAGE_DAG, "invalid_question", reason, blocking=True)
            for reason in question_reasons
        )
    for error in dag.errors:
        if error.startswith("invalid_role:"):
            stage.findings.append(
                _finding(STAGE_DAG, "invalid_variable_role", error, blocking=True)
            )

    declared_roles = {node.role for node in hypothesis.nodes}
    variable_ids = {node.variable_id for node in hypothesis.nodes}
    for role in declared_roles - set(VARIABLE_ROLES):
        stage.findings.append(
            _finding(STAGE_DAG, "invalid_variable_role", role, blocking=True)
        )
    has_exposure = ROLE_EXPOSURE in declared_roles or (
        hypothesis.question.exposure in variable_ids
    )
    has_outcome = ROLE_OUTCOME in declared_roles or (
        hypothesis.question.outcome in variable_ids
    )
    if not has_exposure or not has_outcome:
        stage.findings.append(
            _finding(STAGE_DAG, "missing_question_role", None, blocking=True)
        )
        stage.valid = False
        stage.outcome = STAGE_FAILED

    if dag.warnings:
        stage.findings.extend(
            _finding(STAGE_DAG, "dag_warning", warning) for warning in dag.warnings
        )
    return stage


@dataclass
class _Resolution:
    claims: list[ClaimInput]
    evidence: list[EvidenceInput]
    findings: list[OrchestrationFinding]
    unresolved_claims: list[str]
    unresolved_evidence: list[str]
    missing_claims: list[str]
    missing_evidence: list[str]
    blocking: bool = False


def _stage_resolution(
    result: AdapterResult, request: CausalAssessmentRequest
) -> _Resolution:
    """Stage D: prove that every reference of the adapter result is supplied."""
    findings: list[OrchestrationFinding] = []
    adapter_claims = {link.claim_id for link in result.claim_links if link.claim_id}
    adapter_evidence = {
        str(link.evidence_id) for link in result.evidence_links if link.evidence_id
    }

    claim_map = {
        str(c.claim_id): c for c in request.claims if c.claim_id is not None and str(c.claim_id)
    }
    evidence_map = {
        str(e.evidence_id): e
        for e in request.evidence
        if e.evidence_id is not None and str(e.evidence_id)
    }

    missing_claims = sorted(adapter_claims - set(claim_map))
    missing_evidence = sorted(adapter_evidence - set(evidence_map))
    if missing_claims:
        findings.append(
            _finding(
                STAGE_RESOLUTION,
                "claim_not_provided",
                ",".join(missing_claims),
                blocking=True,
            )
        )
    if missing_evidence:
        findings.append(
            _finding(
                STAGE_RESOLUTION,
                "evidence_not_provided",
                ",".join(missing_evidence),
                blocking=True,
            )
        )

    for link in sorted(result.claim_links, key=lambda c: c.claim_id):
        claim_id = link.claim_id
        if claim_id in claim_map and not link.resolved:
            findings.append(
                _finding(STAGE_RESOLUTION, "unresolved_claim_reference", claim_id, blocking=True)
            )
        if claim_id in claim_map and not claim_map[claim_id].claim_id:
            findings.append(_finding(STAGE_RESOLUTION, "invalid_claim_reference", blocking=True))

    for link in sorted(result.evidence_links, key=lambda e: str(e.evidence_id)):
        evidence_id = str(link.evidence_id)
        evidence = evidence_map.get(evidence_id)
        if evidence is None:
            continue
        if not link.resolved:
            findings.append(
                _finding(
                    STAGE_RESOLUTION, "unresolved_evidence_reference", evidence_id, blocking=True
                )
            )
        if link.claim_id and link.claim_id not in adapter_claims:
            findings.append(
                _finding(
                    STAGE_RESOLUTION,
                    "evidence_claim_outside_hypothesis",
                    evidence_id,
                    link.claim_id,
                    blocking=True,
                )
            )
        if evidence.claim_id is not None and str(evidence.claim_id) != str(link.claim_id or ""):
            findings.append(
                _finding(
                    STAGE_RESOLUTION,
                    "evidence_claim_mismatch",
                    evidence_id,
                    f"input={evidence.claim_id}, adapter={link.claim_id}",
                    blocking=True,
                )
            )
        if evidence.claim_id is not None and str(evidence.claim_id) not in adapter_claims:
            findings.append(
                _finding(
                    STAGE_RESOLUTION,
                    "evidence_claim_outside_hypothesis",
                    evidence_id,
                    str(evidence.claim_id),
                    blocking=True,
                )
            )
        input_direction = (evidence.direction or DIRECTION_UNKNOWN).strip().lower()
        adapter_direction = (link.direction or DIRECTION_UNKNOWN).strip().lower()
        if input_direction != adapter_direction:
            findings.append(
                _finding(
                    STAGE_RESOLUTION,
                    "evidence_direction_mismatch",
                    evidence_id,
                    f"input={input_direction}, adapter={adapter_direction}",
                    blocking=True,
                )
            )
        for name, input_value, adapter_value in (
            ("source_id", evidence.source_id, link.source_id),
            ("document_id", evidence.document_id, link.document_id),
        ):
            if input_value is not None and str(input_value) != str(adapter_value or ""):
                findings.append(
                    _finding(
                        STAGE_RESOLUTION,
                        "evidence_provenance_mismatch",
                        evidence_id,
                        f"{name}: input={input_value}, adapter={adapter_value}",
                        blocking=True,
                    )
                )

    supplied_claims = sorted(set(claim_map) - adapter_claims)
    supplied_evidence = sorted(set(evidence_map) - adapter_evidence)
    if supplied_claims:
        findings.append(
            _finding(
                STAGE_RESOLUTION,
                "claim_outside_hypothesis",
                ",".join(supplied_claims),
                "not used",
            )
        )
    if supplied_evidence:
        findings.append(
            _finding(
                STAGE_RESOLUTION,
                "evidence_outside_hypothesis",
                ",".join(supplied_evidence),
                "not used",
            )
        )

    used_claims = [claim_map[cid] for cid in sorted(adapter_claims) if cid in claim_map]
    used_evidence = [
        evidence_map[eid] for eid in sorted(adapter_evidence) if eid in evidence_map
    ]
    return _Resolution(
        claims=used_claims,
        evidence=used_evidence,
        findings=findings,
        unresolved_claims=sorted(set(result.unresolved_claim_refs)),
        unresolved_evidence=sorted(set(result.unresolved_evidence_refs)),
        missing_claims=missing_claims,
        missing_evidence=missing_evidence,
        blocking=any(f.blocking for f in findings),
    )


@dataclass
class _Assignments:
    accepted: list[EvidenceAssignmentInput]
    excluded: list[ExcludedAssignment]
    findings: list[OrchestrationFinding]
    blocking: bool = False


def _stage_assignments(
    resolution: _Resolution, request: CausalAssessmentRequest
) -> _Assignments:
    """Stage E: workflow-level assignment integrity. WP-30.16 validates types."""
    findings: list[OrchestrationFinding] = []
    excluded: list[ExcludedAssignment] = []
    accepted: list[EvidenceAssignmentInput] = []

    claim_ids = {str(c.claim_id) for c in resolution.claims}
    evidence_by_id = {str(e.evidence_id): e for e in resolution.evidence}
    seen: set[tuple[str, str, str, str]] = set()
    direction_flags: dict[tuple[str, str, str], set[bool]] = {}

    for item in request.assignments:
        evidence_id = str(item.evidence_id) if item.evidence_id is not None else ""
        if not evidence_id:
            findings.append(
                _finding(STAGE_ASSIGNMENTS, "assignment_missing_evidence_id", item.target_id)
            )
            excluded.append(
                ExcludedAssignment(item.evidence_id, item.target_kind, item.target_id, item.role,
                                   "missing_evidence_id")
            )
            continue

        evidence = evidence_by_id.get(evidence_id)
        if evidence is None:
            findings.append(
                _finding(
                    STAGE_ASSIGNMENTS,
                    "assignment_evidence_not_in_hypothesis",
                    evidence_id,
                    item.target_id or "",
                )
            )
            excluded.append(
                ExcludedAssignment(evidence_id, item.target_kind, item.target_id, item.role,
                                   "evidence_not_in_hypothesis")
            )
            continue

        claim_id = str(item.claim_id) if item.claim_id is not None else None
        if claim_id is not None and claim_id not in claim_ids:
            findings.append(
                _finding(
                    STAGE_ASSIGNMENTS,
                    "claim_outside_hypothesis",
                    claim_id,
                    evidence_id,
                )
            )
            excluded.append(
                ExcludedAssignment(evidence_id, item.target_kind, item.target_id, item.role,
                                   "claim_outside_hypothesis")
            )
            continue

        if claim_id is not None and evidence.claim_id is not None and claim_id != str(
            evidence.claim_id
        ):
            findings.append(
                _finding(
                    STAGE_ASSIGNMENTS,
                    "assignment_claim_mismatch",
                    evidence_id,
                    f"assignment={claim_id}, evidence={evidence.claim_id}",
                )
            )
            excluded.append(
                ExcludedAssignment(evidence_id, item.target_kind, item.target_id, item.role,
                                   "assignment_claim_mismatch")
            )
            continue

        if not item.direct and item.target_kind == "EDGE":
            findings.append(
                _finding(
                    STAGE_ASSIGNMENTS,
                    "indirect_edge_assignment",
                    f"{item.target_id}:{evidence_id}",
                    "edge evidence must be direct",
                )
            )
            excluded.append(
                ExcludedAssignment(evidence_id, item.target_kind, item.target_id, item.role,
                                   "indirect_edge_assignment")
            )
            continue

        key = (evidence_id, item.target_kind, str(item.target_id), item.role, str(item.direct))
        if key in seen:
            findings.append(
                _finding(
                    STAGE_ASSIGNMENTS,
                    "duplicate_assignment",
                    f"{item.target_kind}:{item.target_id}",
                    evidence_id,
                )
            )
            excluded.append(
                ExcludedAssignment(evidence_id, item.target_kind, item.target_id, item.role,
                                   "duplicate_assignment")
            )
            continue
        seen.add(key)
        direction_flags.setdefault(
            (evidence_id, item.target_kind, str(item.target_id)), set()
        ).add(bool(item.direct))
        accepted.append(item)

    # Direct and indirect for the same (evidence, target) must not be mixed.
    mixed = {
        key for key, flags in direction_flags.items() if len(flags) > 1
    }
    if mixed:
        kept: list[EvidenceAssignmentInput] = []
        for item in accepted:
            key = (str(item.evidence_id), item.target_kind, str(item.target_id))
            if key in mixed:
                findings.append(
                    _finding(
                        STAGE_ASSIGNMENTS,
                        "mixed_direct_and_indirect",
                        f"{item.target_kind}:{item.target_id}",
                        str(item.evidence_id),
                    )
                )
                excluded.append(
                    ExcludedAssignment(
                        item.evidence_id,
                        item.target_kind,
                        item.target_id,
                        item.role,
                        "mixed_direct_and_indirect",
                    )
                )
                continue
            kept.append(item)
        accepted = kept

    if _is_test_only_scope(request) and request.declared_real_reference_ids:
        referenced = set(claim_ids) | set(evidence_by_id)
        referenced |= {
            str(item.evidence_id) for item in request.assignments if item.evidence_id is not None
        }
        overlap = sorted(referenced.intersection(request.declared_real_reference_ids))
        if overlap:
            findings.append(
                _finding(
                    STAGE_ASSIGNMENTS,
                    "mixed_reference_scope",
                    ",".join(overlap),
                    "test-only request references real identifiers",
                    blocking=True,
                )
            )

    return _Assignments(
        accepted=sorted(
            accepted,
            key=lambda a: (
                a.target_kind,
                str(a.target_id),
                a.role,
                str(a.evidence_id),
                str(a.claim_id or ""),
            ),
        ),
        excluded=excluded,
        findings=findings,
        blocking=any(f.blocking for f in findings),
    )


def _final_status(
    *,
    findings: Sequence[OrchestrationFinding],
    specification_provided: bool,
    eligibility_status: str,
    stage_valid: Mapping[str, bool | None],
    assessment: EvidenceAssessment | None,
    excluded_count: int,
) -> str:
    if any(
        f.code in ("input_contract_mismatch", "invalid_reference_scope") for f in findings
    ):
        return WORKFLOW_INVALID_INPUT
    if any(
        f.code
        in (
            "missing_hypothesis_result",
            "missing_hypothesis_reference",
            "missing_causal_hypothesis",
        )
        for f in findings
    ):
        return WORKFLOW_INVALID_INPUT
    if any(f.code == "unresolved_reference_blocks_assessment" for f in findings):
        return WORKFLOW_INVALID_INPUT
    if any(f.code in ("specification_hypothesis_mismatch", "mixed_reference_scope") for f in findings):
        return WORKFLOW_INVALID_INPUT
    if any(f.code == "hypothesis_not_eligible" for f in findings):
        return (
            WORKFLOW_INSUFFICIENT_SPECIFICATION
            if eligibility_status == INCOMPLETE_CAUSAL_SPECIFICATION
            else WORKFLOW_BLOCKED
        )
    if not specification_provided:
        return WORKFLOW_INSUFFICIENT_SPECIFICATION
    if stage_valid.get(STAGE_SPECIFICATION) is False:
        return WORKFLOW_INVALID_INPUT
    if stage_valid.get(STAGE_DAG) is False:
        return WORKFLOW_INVALID_INPUT
    if stage_valid.get(STAGE_RESOLUTION) is False:
        return WORKFLOW_INVALID_INPUT
    if assessment is None:
        return WORKFLOW_NOT_EVALUATED
    if assessment.overall_status == "INVALID_INPUT":
        return WORKFLOW_INVALID_INPUT
    if assessment.overall_status == "NOT_ASSESSED":
        return WORKFLOW_NOT_EVALUATED
    # COMPLETED means: full coverage, no excluded assignment, complete
    # provenance, independent sources and an in-window timeline. Anything less is
    # partial. It never means causal confirmation.
    validation_codes = {
        "unresolved_target",
        "unresolved_evidence_reference",
        "unresolved_claim_reference",
        "assignment_missing_evidence_id",
        "invalid_assignment_role",
        "invalid_target_kind",
        "invalid_assignment_origin",
        "duplicate_assignment",
        "assignment_direction_conflict",
    }
    if (
        assessment.overall_status == "ASSESSMENT_COMPLETE_WITH_LIMITATIONS"
        and excluded_count == 0
        and assessment.provenance.status == "COMPLETE"
        and assessment.independence.status == "INDEPENDENT"
        and assessment.temporal.status == "WITHIN_TIME_WINDOW"
        and not any(f.code in validation_codes for f in assessment.findings)
    ):
        return WORKFLOW_COMPLETED
    return WORKFLOW_PARTIALLY_COMPLETED


def _aggregate(assessment: EvidenceAssessment) -> dict[str, Any]:
    """Workflow-level view. Aggregation logic itself stays in WP-30.16."""
    return {
        "overall_status": assessment.overall_status,
        "contradictory_components": sorted(
            [
                c.target_id
                for c in assessment.component_coverage
                if c.status == COVERAGE_CONTRADICTORY
            ]
        ),
        "components": len(assessment.component_coverage),
        "unknowns": len(assessment.unknowns),
        "missing_information": len(assessment.missing_information),
    }


# ---------------------------------------------------------------------------
# Workflow
# ---------------------------------------------------------------------------


def run_causal_assessment(request: CausalAssessmentRequest) -> CausalAssessmentAudit:
    """Run stages A..H once. Never writes and never opens a connection."""
    findings: list[OrchestrationFinding] = []
    stages: list[StageResult] = [StageResult(stage=name) for name in STAGES]
    by_name = {stage.stage: stage for stage in stages}

    stage_valid: dict[str, bool | None] = {}

    # --- Input contract -----------------------------------------------------
    if request.contract_version != WORKFLOW_INPUT_VERSION:
        findings.append(
            _finding(
                STAGE_ELIGIBILITY,
                "input_contract_mismatch",
                request.contract_version,
                WORKFLOW_INPUT_VERSION,
                blocking=True,
            )
        )
    if request.reference_scope not in REFERENCE_SCOPES:
        findings.append(
            _finding(
                STAGE_ELIGIBILITY,
                "invalid_reference_scope",
                request.reference_scope,
                blocking=True,
            )
        )

    # --- Stage A ------------------------------------------------------------
    stage_a, eligible = _stage_a(request.hypothesis_result)
    by_name[STAGE_ELIGIBILITY] = stage_a
    stages[0] = stage_a
    findings.extend(stage_a.findings)
    stage_valid[STAGE_ELIGIBILITY] = stage_a.valid

    result = request.hypothesis_result
    hypothesis: CausalHypothesis | None = (
        result.causal_hypothesis if result is not None else None
    )
    if hypothesis is not None and (
        request.alternative_explanations or request.falsification_conditions
    ):
        hypothesis = replace(
            hypothesis,
            alternative_explanations=list(request.alternative_explanations)
            or list(hypothesis.alternative_explanations),
            falsification_conditions=list(request.falsification_conditions)
            or list(hypothesis.falsification_conditions),
        )

    # --- Stage B ------------------------------------------------------------
    stage_b = by_name[STAGE_SPECIFICATION]
    specification = request.specification
    if not eligible:
        stage_b.reason = f"blocked_by:{STAGE_ELIGIBILITY}"
    elif specification is None:
        stage_b.outcome = STAGE_FAILED
        stage_b.valid = False
        stage_b.reason = "missing_structured_causal_specification"
        stage_b.findings.append(
            _finding(
                STAGE_SPECIFICATION,
                "specification_not_provided",
                request.hypothesis_result.hypothesis_id,
                blocking=True,
            )
        )
    else:
        question = hypothesis.question if hypothesis is not None else None
        spec_findings, _ = _specification_problems(
            specification,
            result.hypothesis_id if result is not None else None,
            question,
        )
        stage_b.findings.extend(spec_findings)
        stage_b.valid = not spec_findings
        stage_b.outcome = STAGE_COMPLETED if stage_b.valid else STAGE_FAILED
    findings.extend(stage_b.findings)
    stage_valid[STAGE_SPECIFICATION] = stage_b.valid

    # --- Stage C ------------------------------------------------------------
    stage_c = by_name[STAGE_DAG]
    if not eligible or specification is None or stage_b.valid is False:
        stage_c.reason = f"blocked_by:{STAGE_SPECIFICATION if eligible else STAGE_ELIGIBILITY}"
    elif hypothesis is None:
        stage_c.reason = f"blocked_by:{STAGE_ELIGIBILITY}"
    else:
        stage_c = _stage_dag(hypothesis)
        by_name[STAGE_DAG] = stage_c
        stages[2] = stage_c
        findings.extend(stage_c.findings)
    stage_valid[STAGE_DAG] = stage_c.valid

    # --- Stage D ------------------------------------------------------------
    stage_d = StageResult(stage=STAGE_RESOLUTION)
    resolution: _Resolution | None = None
    if not eligible or specification is None or stage_valid[STAGE_DAG] is not True:
        stage_d.reason = "blocked_by:previous_stage"
    else:
        resolution = _stage_resolution(request.hypothesis_result, request)
        stage_d.outcome = STAGE_FAILED if resolution.blocking else STAGE_COMPLETED
        stage_d.valid = not resolution.blocking
        stage_d.findings.extend(resolution.findings)
        findings.extend(resolution.findings)
    stage_valid[STAGE_RESOLUTION] = stage_d.valid
    by_name[STAGE_RESOLUTION] = stage_d
    stages[3] = stage_d

    # --- Stage E ------------------------------------------------------------
    stage_e = StageResult(stage=STAGE_ASSIGNMENTS)
    assignments: _Assignments | None = None
    if resolution is None or resolution.blocking or stage_valid[STAGE_RESOLUTION] is not True:
        stage_e.reason = "blocked_by:previous_stage"
    else:
        assignments = _stage_assignments(resolution, request)
        stage_e.outcome = STAGE_FAILED if assignments.blocking else STAGE_COMPLETED
        stage_e.valid = not assignments.blocking
        stage_e.findings.extend(assignments.findings)
        findings.extend(assignments.findings)
    stage_valid[STAGE_ASSIGNMENTS] = stage_e.valid
    by_name[STAGE_ASSIGNMENTS] = stage_e
    stages[4] = stage_e

    # --- Stage F ------------------------------------------------------------
    stage_f = StageResult(stage=STAGE_ASSESSMENT)
    assessment: EvidenceAssessment | None = None
    if (
        hypothesis is None
        or resolution is None
        or assignments is None
        or specification is None
        or stage_e.valid is not True
    ):
        stage_f.reason = "blocked_by:previous_stage"
    else:
        data = CausalEvidenceAssessmentInput(
            hypothesis=hypothesis,
            specification=specification,
            evidence=tuple(resolution.evidence),
            claims=tuple(resolution.claims),
            assignments=tuple(assignments.accepted),
            assignment_set_provided=request.assignment_set_provided,
        )
        assessment = assess_causal_evidence(data)
        stage_f.outcome = STAGE_COMPLETED
        stage_f.valid = assessment.overall_status != "INVALID_INPUT"
        stage_f.findings.extend(
            _finding(STAGE_ASSESSMENT, finding.code, finding.target, finding.detail)
            for finding in assessment.findings
            if finding.code in ("invalid_input", "specification_problem")
        )
        findings.extend(stage_f.findings)
    stage_valid[STAGE_ASSESSMENT] = stage_f.valid
    by_name[STAGE_ASSESSMENT] = stage_f
    stages[5] = stage_f

    # --- Stage G ------------------------------------------------------------
    stage_g = StageResult(stage=STAGE_AGGREGATION)
    aggregation: dict[str, Any] | None = None
    if assessment is None:
        stage_g.reason = "blocked_by:previous_stage"
    else:
        aggregation = _aggregate(assessment)
        stage_g.outcome = STAGE_COMPLETED
        stage_g.valid = True
        if aggregation["contradictory_components"]:
            stage_g.findings.append(
                _finding(
                    STAGE_AGGREGATION,
                    "contradictory_evidence_present",
                    ",".join(aggregation["contradictory_components"]),
                )
            )
            findings.extend(stage_g.findings)
    stage_valid[STAGE_AGGREGATION] = stage_g.valid
    by_name[STAGE_AGGREGATION] = stage_g
    stages[6] = stage_g

    # --- Stage H ------------------------------------------------------------
    stage_h = by_name[STAGE_AUDIT]
    stage_h.outcome = STAGE_COMPLETED
    stage_h.valid = True
    stage_valid[STAGE_AUDIT] = True

    workflow_status = _final_status(
        findings=findings,
        specification_provided=specification is not None,
        eligibility_status=(
            result.eligibility.status if result is not None else ""
        ),
        stage_valid=stage_valid,
        assessment=assessment,
        excluded_count=len(assignments.excluded) if assignments is not None else 0,
    )

    for stage in stages[1:]:
        if stage.outcome == STAGE_SKIPPED and stage.reason is None:
            stage.reason = "blocked_by:previous_stage"

    excluded = list(assignments.excluded) if assignments is not None else []
    audit = CausalAssessmentAudit(
        hypothesis_id=result.hypothesis_id if result is not None else None,
        workflow_status=workflow_status,
        stages=stages,
        findings=sorted(
            {(f.stage, f.code, f.target, f.detail, f.blocking): f for f in findings}.values(),
            key=lambda f: (f.stage, f.code, f.target or "", f.detail or ""),
        ),
        assessment=assessment,
        specification_version=specification.spec_version if specification is not None else None,
        specification_digest=specification.content_digest if specification is not None else None,
        reference_scope=request.reference_scope,
        input_claim_ids=_ids_text([c.claim_id for c in request.claims]),
        input_evidence_ids=_ids_text([e.evidence_id for e in request.evidence]),
        used_claim_ids=(
            _ids_text([c.claim_id for c in resolution.claims]) if resolution is not None else []
        ),
        used_evidence_ids=(
            _ids_text([e.evidence_id for e in resolution.evidence])
            if resolution is not None
            else []
        ),
        accepted_assignment_count=len(assignments.accepted) if assignments is not None else 0,
        excluded_assignments=sorted(
            excluded,
            key=lambda e: (e.target_kind, e.target_id or "", e.role, e.evidence_id or "", e.reason),
        ),
        unresolved_claim_ids=sorted(
            set(resolution.unresolved_claims if resolution is not None else ())
            | set(result.unresolved_claim_refs if result is not None else ())
        ),
        unresolved_evidence_ids=sorted(
            set(resolution.unresolved_evidence if resolution is not None else ())
            | set(result.unresolved_evidence_refs if result is not None else ())
        ),
    )
    audit.digest = audit.canonical_digest()
    return audit


def summarize_workflow(audit: CausalAssessmentAudit) -> dict[str, Any]:
    """Content-light counts for reporting."""
    return {
        "workflow_status": audit.workflow_status,
        "stages_completed": sum(1 for s in audit.stages if s.outcome == STAGE_COMPLETED),
        "stages_failed": sum(1 for s in audit.stages if s.outcome == STAGE_FAILED),
        "stages_skipped": sum(1 for s in audit.stages if s.outcome == STAGE_SKIPPED),
        "blocking_findings": sum(1 for f in audit.findings if f.blocking),
        "excluded_assignments": len(audit.excluded_assignments),
        "assessment_status": audit.assessment.overall_status if audit.assessment else None,
        "digest": audit.digest,
    }


__all__ = [
    "CausalAssessmentAudit",
    "CausalAssessmentRequest",
    "ExcludedAssignment",
    "OrchestrationFinding",
    "REFERENCE_SCOPE_REAL",
    "REFERENCE_SCOPE_TEST_ONLY",
    "REFERENCE_SCOPES",
    "STAGES",
    "STAGE_AGGREGATION",
    "STAGE_ASSESSMENT",
    "STAGE_ASSIGNMENTS",
    "STAGE_AUDIT",
    "STAGE_COMPLETED",
    "STAGE_DAG",
    "STAGE_ELIGIBILITY",
    "STAGE_FAILED",
    "STAGE_RESOLUTION",
    "STAGE_SKIPPED",
    "STAGE_SPECIFICATION",
    "StageResult",
    "WORKFLOW_BLOCKED",
    "WORKFLOW_COMPLETED",
    "WORKFLOW_INPUT_VERSION",
    "WORKFLOW_INSUFFICIENT_SPECIFICATION",
    "WORKFLOW_INVALID_INPUT",
    "WORKFLOW_NOT_EVALUATED",
    "WORKFLOW_PARTIALLY_COMPLETED",
    "WORKFLOW_STATUSES",
    "WORKFLOW_VERSION",
    "run_causal_assessment",
    "summarize_workflow",
]
