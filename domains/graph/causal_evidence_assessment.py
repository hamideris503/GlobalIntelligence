"""Causal Evidence Assessment — pure domain logic (WP-30.16).

This module answers one narrow question:

    Which parts of a causal hypothesis have linked evidence, and what is still
    unknown?

It does **not** answer "what caused what". It produces no causal confidence,
probability of causality, effect size, treatment effect, counterfactual, causal
ranking or causal strength. Those names are blocked on purpose
(``FORBIDDEN_METRIC_NAMES``).

Rules enforced here:

- An assignment is a *declared structural link*, never a text-similarity guess.
  There is no NLP, regex, LLM or semantic matching in this module.
- Evidence direction against a *claim* is kept separate from evidence direction
  against a *hypothesis component*.
- Contradicting evidence is never dropped, reweighted or disabled.
- Absence of evidence is not a negative finding about the world.
- Evidence on both endpoints of an edge is not evidence for the edge.
- Source independence comes from the existing helper. A publisher count is not
  an independence proof. After all the merge or dedup work done in a mature
  graph, unknown independence stays UNKNOWN.
- Unknown time stays unknown. Publication time is never used as event time.
- Missing and unknown are different codes.
- Input order does not change the output. One digest covers the result.

Reused project logic: ``causal_hypothesis`` (contract and DAG validation),
``causal_hypothesis_adapter`` (``AdapterResult``), ``temporal`` (time parsing),
``provenance`` (independence and canonical digest), and
``causal_specification_persistence`` (versioned specification record).

Pure functions and dataclasses only. No database, no migration, no I/O.
"""

from __future__ import annotations

from collections.abc import Iterable, Sequence
from dataclasses import dataclass, field
from datetime import datetime
from typing import Any

from domains.graph.causal_hypothesis import (
    DIRECTION_CONTRADICTS,
    DIRECTION_SUPPORTS,
    DIRECTION_UNKNOWN,
    ROLE_EXPOSURE,
    ROLE_OUTCOME,
    AlternativeExplanation,
    CausalEdge,
    CausalHypothesis,
    CausalNode,
    FalsificationCondition,
    validate_dag,
    validate_question,
)
from domains.graph.causal_specification_persistence import (
    SPEC_STATUS_ACCEPTED,
    CausalSpecificationRecord,
    validate_specification_record,
)
from domains.graph.provenance import canonical_digest, classify_independence
from domains.graph.temporal import _to_aware

ASSESSMENT_VERSION = "1.0"
ASSESSMENT_INPUT_VERSION = "1.0"

# --- Direction vocabulary. The first five are the WP contract; the last two
# keep "neutral" and "not evaluated" distinct from "unknown".
DIRECTION_NEUTRAL = "neutral"
DIRECTION_NOT_EVALUATED = "not_evaluated"

EVIDENCE_DIRECTIONS = (
    DIRECTION_SUPPORTS,
    DIRECTION_CONTRADICTS,
    DIRECTION_NEUTRAL,
    DIRECTION_UNKNOWN,
    DIRECTION_NOT_EVALUATED,
)

# --- Assignment roles (names follow the WP-30.16 proposal and the Stage 8 terms).
ROLE_EXPOSURE_EVIDENCE = "EXPOSURE_EVIDENCE"
ROLE_OUTCOME_EVIDENCE = "OUTCOME_EVIDENCE"
ROLE_MECHANISM_EVIDENCE = "MECHANISM_EVIDENCE"
ROLE_CONFOUNDER_EVIDENCE = "CONFOUNDER_EVIDENCE"
ROLE_MEDIATOR_EVIDENCE = "MEDIATOR_EVIDENCE"
ROLE_ALTERNATIVE_EVIDENCE = "ALTERNATIVE_EXPLANATION_EVIDENCE"
ROLE_FALSIFICATION_EVIDENCE = "FALSIFICATION_EVIDENCE"
ROLE_CONTEXT_EVIDENCE = "CONTEXT_EVIDENCE"
ROLE_UNCLASSIFIED = "UNCLASSIFIED"

ASSIGNMENT_ROLES = (
    ROLE_EXPOSURE_EVIDENCE,
    ROLE_OUTCOME_EVIDENCE,
    ROLE_MECHANISM_EVIDENCE,
    ROLE_CONFOUNDER_EVIDENCE,
    ROLE_MEDIATOR_EVIDENCE,
    ROLE_ALTERNATIVE_EVIDENCE,
    ROLE_FALSIFICATION_EVIDENCE,
    ROLE_CONTEXT_EVIDENCE,
    ROLE_UNCLASSIFIED,
)

# --- Assignment target kinds.
TARGET_VARIABLE = "VARIABLE"
TARGET_EDGE = "EDGE"
TARGET_POSSIBLE_CONFOUNDER = "POSSIBLE_CONFOUNDER"
TARGET_ALTERNATIVE_EXPLANATION = "ALTERNATIVE_EXPLANATION"
TARGET_FALSIFICATION_CONDITION = "FALSIFICATION_CONDITION"

TARGET_KINDS = (
    TARGET_VARIABLE,
    TARGET_EDGE,
    TARGET_POSSIBLE_CONFOUNDER,
    TARGET_ALTERNATIVE_EXPLANATION,
    TARGET_FALSIFICATION_CONDITION,
)

ASSIGNMENT_ORIGINS = ("explicit_caller", "explicit_record", "fixture")

# --- Component coverage statuses (§5).
COVERAGE_EVIDENCE_PRESENT = "EVIDENCE_PRESENT"
COVERAGE_PARTIAL_EVIDENCE = "PARTIAL_EVIDENCE"
COVERAGE_NO_LINKED_EVIDENCE = "NO_LINKED_EVIDENCE"
COVERAGE_CONTRADICTORY = "CONTRADICTORY_EVIDENCE"
COVERAGE_UNKNOWN = "UNKNOWN"
COVERAGE_NOT_ASSESSED = "NOT_ASSESSED"
COVERAGE_NOT_APPLICABLE = "NOT_APPLICABLE"

COVERAGE_STATUSES = (
    COVERAGE_EVIDENCE_PRESENT,
    COVERAGE_PARTIAL_EVIDENCE,
    COVERAGE_NO_LINKED_EVIDENCE,
    COVERAGE_CONTRADICTORY,
    COVERAGE_UNKNOWN,
    COVERAGE_NOT_ASSESSED,
    COVERAGE_NOT_APPLICABLE,
)

# --- Temporal statuses (§7).
TEMPORAL_WITHIN = "WITHIN_TIME_WINDOW"
TEMPORAL_OUTSIDE = "OUTSIDE_TIME_WINDOW"
TEMPORAL_PARTIAL_OVERLAP = "PARTIALLY_OVERLAPPING"
TEMPORAL_INSUFFICIENT = "TEMPORAL_INFORMATION_INSUFFICIENT"
TEMPORAL_UNKNOWN = "TIME_UNKNOWN"
TEMPORAL_NOT_ASSESSED = "NOT_ASSESSED"

TEMPORAL_STATUSES = (
    TEMPORAL_WITHIN,
    TEMPORAL_OUTSIDE,
    TEMPORAL_PARTIAL_OVERLAP,
    TEMPORAL_INSUFFICIENT,
    TEMPORAL_UNKNOWN,
    TEMPORAL_NOT_ASSESSED,
)

# --- Specification and DAG status.
SPEC_VALID = "VALID"
SPEC_INSUFFICIENT = "INSUFFICIENT_SPECIFICATION"
SPEC_INVALID = "INVALID_SPECIFICATION"

DAG_VALID = "VALID"
DAG_INVALID = "INVALID"
DAG_NOT_ASSESSED = "NOT_ASSESSED"

# --- Overall assessment status (§9).
OVERALL_NOT_ASSESSED = "NOT_ASSESSED"
OVERALL_INSUFFICIENT_EVIDENCE = "INSUFFICIENT_EVIDENCE"
OVERALL_PARTIALLY_ASSESSED = "PARTIALLY_ASSESSED"
OVERALL_CONTRADICTORY = "CONTRADICTORY_EVIDENCE_PRESENT"
OVERALL_COMPLETE_WITH_LIMITATIONS = "ASSESSMENT_COMPLETE_WITH_LIMITATIONS"
OVERALL_INVALID_INPUT = "INVALID_INPUT"

OVERALL_STATUSES = (
    OVERALL_NOT_ASSESSED,
    OVERALL_INSUFFICIENT_EVIDENCE,
    OVERALL_PARTIALLY_ASSESSED,
    OVERALL_CONTRADICTORY,
    OVERALL_COMPLETE_WITH_LIMITATIONS,
    OVERALL_INVALID_INPUT,
)

# --- Provenance statuses are reused from provenance.py vocabulary.
PROV_COMPLETE = "COMPLETE"
PROV_PARTIAL = "PARTIAL"
PROV_UNKNOWN = "UNKNOWN"
PROV_INVALID = "INVALID"

# --- Attribution types that never create an independent source.
DERIVED_ATTRIBUTION_TYPES = (
    "republishing",
    "wire_service",
    "aggregation",
    "shared_primary_document",
    "translation",
    "mirror",
    "syndication",
)

# Names that must never exist as a field on a result object.
FORBIDDEN_METRIC_NAMES = (
    "causal_confidence",
    "probability_of_causality",
    "causal_effect",
    "effect_size",
    "average_treatment_effect",
    "counterfactual",
    "causal_ranking",
    "cause_confirmed",
    "causal_strength",
)


# ---------------------------------------------------------------------------
# Input contract
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class EvidenceInput:
    """One evidence record, as already loaded by a reader. Read-only view."""

    evidence_id: str | None
    claim_id: str | None = None
    source_id: str | None = None
    document_id: str | None = None
    publisher_id: str | None = None
    origin_publisher_id: str | None = None
    direction: str = DIRECTION_UNKNOWN  # direction of this evidence against its claim
    attribution_type: str | None = None
    evidence_type: str | None = None
    occurred_at: datetime | str | None = None  # valid/event time of the evidence
    valid_from: datetime | str | None = None
    valid_to: datetime | str | None = None
    observed_at: datetime | str | None = None
    published_at: datetime | str | None = None
    retrieved_at: datetime | str | None = None


@dataclass(frozen=True)
class ClaimInput:
    """Minimal claim view: identity and its declared source list."""

    claim_id: str | None
    source_ids: tuple[str, ...] = ()
    verification_status: str | None = None
    occurred_at: datetime | str | None = None


@dataclass(frozen=True)
class EvidenceAssignmentInput:
    """A declared link between one evidence record and one hypothesis part."""

    evidence_id: str | None
    target_kind: str
    target_id: str | None
    role: str
    claim_id: str | None = None
    direct: bool = True
    origin: str = "explicit_caller"
    declared_direction: str | None = None
    note: str | None = None


@dataclass(frozen=True)
class CausalEvidenceAssessmentInput:
    """Versioned, validated input for one assessment."""

    hypothesis: CausalHypothesis
    specification: CausalSpecificationRecord | None = None
    evidence: tuple[EvidenceInput, ...] = ()
    claims: tuple[ClaimInput, ...] = ()
    assignments: tuple[EvidenceAssignmentInput, ...] = ()
    assignment_set_provided: bool = True
    contract_version: str = ASSESSMENT_INPUT_VERSION


# ---------------------------------------------------------------------------
# Result types
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class Finding:
    """One auditable observation. Codes are stable; details are not parsed."""

    code: str
    target: str | None = None
    detail: str | None = None

    def to_dict(self) -> dict[str, Any]:
        return {"code": self.code, "target": self.target, "detail": self.detail}


@dataclass
class DirectionSummary:
    supports: list[str] = field(default_factory=list)
    contradicts: list[str] = field(default_factory=list)
    neutral: list[str] = field(default_factory=list)
    unknown: list[str] = field(default_factory=list)
    not_evaluated: list[str] = field(default_factory=list)

    def counts(self) -> dict[str, int]:
        return {
            DIRECTION_SUPPORTS: len(self.supports),
            DIRECTION_CONTRADICTS: len(self.contradicts),
            DIRECTION_NEUTRAL: len(self.neutral),
            DIRECTION_UNKNOWN: len(self.unknown),
            DIRECTION_NOT_EVALUATED: len(self.not_evaluated),
        }


@dataclass
class ComponentCoverage:
    component_kind: str
    target_id: str
    role: str | None
    status: str
    reasons: list[str] = field(default_factory=list)
    evidence_ids: list[str] = field(default_factory=list)
    supporting_evidence_ids: list[str] = field(default_factory=list)
    contradicting_evidence_ids: list[str] = field(default_factory=list)
    contextual_evidence_ids: list[str] = field(default_factory=list)
    unknown_evidence_ids: list[str] = field(default_factory=list)
    direct_evidence_ids: list[str] = field(default_factory=list)
    indirect_evidence_ids: list[str] = field(default_factory=list)


@dataclass
class ProvenanceAssessment:
    status: str
    evidence_statuses: dict[str, str] = field(default_factory=dict)
    complete_ids: list[str] = field(default_factory=list)
    partial_ids: list[str] = field(default_factory=list)
    unknown_ids: list[str] = field(default_factory=list)
    invalid_ids: list[str] = field(default_factory=list)
    reasons: list[str] = field(default_factory=list)


@dataclass
class IndependenceAssessment:
    status: str
    source_ids: list[str] = field(default_factory=list)
    publisher_ids: list[str] = field(default_factory=list)
    evidence_count: int = 0
    distinct_source_count: int = 0
    reasons: list[str] = field(default_factory=list)


@dataclass
class TemporalEvidenceResult:
    evidence_id: str
    status: str
    time_basis: str | None = None
    reasons: list[str] = field(default_factory=list)


@dataclass
class TemporalAssessment:
    window_from: str | None = None
    window_to: str | None = None
    status: str = TEMPORAL_NOT_ASSESSED
    results: list[TemporalEvidenceResult] = field(default_factory=list)
    counts: dict[str, int] = field(default_factory=dict)
    late_arriving_evidence_ids: list[str] = field(default_factory=list)
    reasons: list[str] = field(default_factory=list)


@dataclass
class AlternativeExplanationAssessment:
    text: str
    evidence_ids: list[str] = field(default_factory=list)
    status: str = COVERAGE_NO_LINKED_EVIDENCE
    data_status: str = "NO_EVIDENCE"
    reasons: list[str] = field(default_factory=list)


@dataclass
class FalsificationAssessment:
    text: str
    observable: bool = True
    evidence_ids: list[str] = field(default_factory=list)
    status: str = COVERAGE_NO_LINKED_EVIDENCE
    data_status: str = "NO_EVIDENCE"
    testable: bool = False
    reasons: list[str] = field(default_factory=list)


@dataclass
class EvidenceAssessment:
    """Deterministic, audit-friendly result. No score of any kind."""

    hypothesis_id: str | None
    specification_status: str
    specification_reasons: list[str] = field(default_factory=list)
    dag_status: str = DAG_NOT_ASSESSED
    dag_errors: list[str] = field(default_factory=list)
    dag_warnings: list[str] = field(default_factory=list)
    direction_summary: DirectionSummary = field(default_factory=DirectionSummary)
    component_coverage: list[ComponentCoverage] = field(default_factory=list)
    contradiction_summary: dict[str, list[str]] = field(default_factory=dict)
    provenance: ProvenanceAssessment = field(
        default_factory=lambda: ProvenanceAssessment(status=PROV_UNKNOWN)
    )
    independence: IndependenceAssessment = field(
        default_factory=lambda: IndependenceAssessment(status="UNKNOWN")
    )
    temporal: TemporalAssessment = field(default_factory=TemporalAssessment)
    alternative_assessments: list[AlternativeExplanationAssessment] = field(
        default_factory=list
    )
    falsification_assessments: list[FalsificationAssessment] = field(
        default_factory=list
    )
    assignment_count: int = 0
    assigned_evidence_ids: list[str] = field(default_factory=list)
    unclassified_evidence_ids: list[str] = field(default_factory=list)
    unresolved_evidence_ids: list[str] = field(default_factory=list)
    unresolved_claim_ids: list[str] = field(default_factory=list)
    unknowns: list[str] = field(default_factory=list)
    missing_information: list[str] = field(default_factory=list)
    findings: list[Finding] = field(default_factory=list)
    overall_status: str = OVERALL_NOT_ASSESSED
    assessment_version: str = ASSESSMENT_VERSION
    input_contract_version: str = ASSESSMENT_INPUT_VERSION
    digest: str | None = None

    def to_audit_dict(self) -> dict[str, Any]:
        """Content-light, order-independent view. This is the digest payload."""
        return {
            "assessment_version": self.assessment_version,
            "input_contract_version": self.input_contract_version,
            "hypothesis_id": self.hypothesis_id,
            "overall_status": self.overall_status,
            "specification": {
                "status": self.specification_status,
                "reasons": sorted(self.specification_reasons),
            },
            "dag": {
                "status": self.dag_status,
                "errors": sorted(self.dag_errors),
                "warnings": sorted(self.dag_warnings),
            },
            "direction_summary": self.direction_summary.counts(),
            "component_coverage": [
                {
                    "kind": c.component_kind,
                    "target": c.target_id,
                    "role": c.role,
                    "status": c.status,
                    "reasons": sorted(c.reasons),
                    "evidence": sorted(c.evidence_ids),
                    "supports": sorted(c.supporting_evidence_ids),
                    "contradicts": sorted(c.contradicting_evidence_ids),
                }
                for c in sorted(
                    self.component_coverage, key=lambda c: (c.component_kind, c.target_id)
                )
            ],
            "contradiction_summary": {
                key: sorted(value) for key, value in sorted(self.contradiction_summary.items())
            },
            "provenance": {
                "status": self.provenance.status,
                "complete": sorted(self.provenance.complete_ids),
                "partial": sorted(self.provenance.partial_ids),
                "unknown": sorted(self.provenance.unknown_ids),
                "invalid": sorted(self.provenance.invalid_ids),
                "reasons": sorted(self.provenance.reasons),
            },
            "independence": {
                "status": self.independence.status,
                "sources": sorted(self.independence.source_ids),
                "publishers": sorted(self.independence.publisher_ids),
                "evidence_count": self.independence.evidence_count,
                "distinct_source_count": self.independence.distinct_source_count,
                "reasons": sorted(self.independence.reasons),
            },
            "temporal": {
                "window_from": self.temporal.window_from,
                "window_to": self.temporal.window_to,
                "status": self.temporal.status,
                "counts": dict(sorted(self.temporal.counts.items())),
                "results": [
                    {
                        "evidence": r.evidence_id,
                        "status": r.status,
                        "basis": r.time_basis,
                        "reasons": sorted(r.reasons),
                    }
                    for r in sorted(self.temporal.results, key=lambda r: r.evidence_id)
                ],
                "late_arriving": sorted(self.temporal.late_arriving_evidence_ids),
                "reasons": sorted(self.temporal.reasons),
            },
            "alternative_explanations": [
                {
                    "text": a.text,
                    "evidence": sorted(a.evidence_ids),
                    "status": a.status,
                    "data_status": a.data_status,
                    "reasons": sorted(a.reasons),
                }
                for a in sorted(self.alternative_assessments, key=lambda a: a.text)
            ],
            "falsification_conditions": [
                {
                    "text": f.text,
                    "observable": f.observable,
                    "evidence": sorted(f.evidence_ids),
                    "status": f.status,
                    "data_status": f.data_status,
                    "testable": f.testable,
                    "reasons": sorted(f.reasons),
                }
                for f in sorted(self.falsification_assessments, key=lambda f: f.text)
            ],
            "assignments": {
                "count": self.assignment_count,
                "assigned_evidence": sorted(self.assigned_evidence_ids),
                "unclassified": sorted(self.unclassified_evidence_ids),
                "unresolved_evidence": sorted(self.unresolved_evidence_ids),
                "unresolved_claims": sorted(self.unresolved_claim_ids),
            },
            "unknowns": sorted(self.unknowns),
            "missing_information": sorted(self.missing_information),
            "findings": sorted(
                [f.to_dict() for f in self.findings],
                key=lambda d: (d["code"], d["target"] or "", d["detail"] or ""),
            ),
        }

    def canonical_digest(self) -> str:
        return canonical_digest(self.to_audit_dict())


# ---------------------------------------------------------------------------
# Small helpers
# ---------------------------------------------------------------------------


def normalize_direction(raw: Any) -> str:
    """Map stored spellings to the five contract directions."""
    text = (str(raw) if raw is not None else "").strip().lower()
    if text == "supports":
        return DIRECTION_SUPPORTS
    if text == "contradicts":
        return DIRECTION_CONTRADICTS
    if text in ("neutral", "context"):
        return DIRECTION_NEUTRAL
    if text in ("not_evaluated", "not-evaluated"):
        return DIRECTION_NOT_EVALUATED
    return DIRECTION_UNKNOWN


def edge_key(edge: CausalEdge) -> str:
    return f"{edge.from_variable}->{edge.to_variable}"


def _ids(values: Iterable[Any]) -> list[str]:
    out = [str(v) for v in values if v is not None and str(v).strip()]
    return sorted(set(out))


def _uniq_sorted(values: Iterable[str]) -> list[str]:
    return sorted({v for v in values if v})


def _iso(value: Any) -> str | None:
    aware = _to_aware(value)
    return aware.isoformat() if aware is not None else None


# ---------------------------------------------------------------------------
# Specification bridge
# ---------------------------------------------------------------------------


def specification_record_from_hypothesis(
    hypothesis: CausalHypothesis,
    *,
    specification_id: str,
    spec_version: int = 1,
    status: str = SPEC_STATUS_ACCEPTED,
    author_id: str | None = None,
    supersedes_id: str | None = None,
) -> CausalSpecificationRecord:
    """Express a validated hypothesis as the WP-30.15 specification record.

    This is a bridge, not a second validator: the record is still checked by
    ``validate_specification_record`` by the caller or by the assessment input.
    """
    from domains.graph.causal_specification_persistence import CONTRACT_FIELDS

    record = CausalSpecificationRecord(
        specification_id=specification_id,
        hypothesis_id=str(hypothesis.hypothesis_id or ""),
        exposure=hypothesis.question.exposure or "",
        outcome=hypothesis.question.outcome or "",
        time_scope_from=_iso(hypothesis.question.time_scope_from) or "",
        time_scope_to=_iso(hypothesis.question.time_scope_to) or "",
        domain=hypothesis.question.domain or "",
        variables=tuple(sorted(n.variable_id for n in hypothesis.nodes)),
        spec_version=spec_version,
        status=status,
        population=hypothesis.question.population,
        edges=tuple(
            sorted((e.from_variable, e.to_variable) for e in hypothesis.edges)
        ),
        assumptions=tuple(sorted(a.text for a in hypothesis.assumptions)),
        possible_confounders=tuple(sorted(hypothesis.possible_confounders)),
        observation_time=_iso(hypothesis.time.observation_time),
        analysis_time=_iso(hypothesis.time.analysis_time),
        supersedes_id=supersedes_id,
        source_kind="explicit_caller",
        author_id=author_id,
        created_at=_iso(hypothesis.time.transaction_time),
    )
    payload = record.to_row()
    digest = canonical_digest({key: payload[key] for key in CONTRACT_FIELDS})
    return CausalSpecificationRecord(**{**payload, "content_digest": digest})


# ---------------------------------------------------------------------------
# Input validation and indexes
# ---------------------------------------------------------------------------


@dataclass
class _Index:
    evidence: dict[str, EvidenceInput] = field(default_factory=dict)
    claims: dict[str, ClaimInput] = field(default_factory=dict)
    variable_ids: set[str] = field(default_factory=set)
    edge_keys: set[str] = field(default_factory=set)
    confounders: set[str] = field(default_factory=set)
    alternatives: dict[str, AlternativeExplanation] = field(default_factory=dict)
    falsifications: dict[str, FalsificationCondition] = field(default_factory=dict)


def _build_index(data: CausalEvidenceAssessmentInput) -> _Index:
    hypothesis = data.hypothesis
    index = _Index(
        evidence={
            str(e.evidence_id): e
            for e in data.evidence
            if e.evidence_id is not None and str(e.evidence_id).strip()
        },
        claims={
            str(c.claim_id): c
            for c in data.claims
            if c.claim_id is not None and str(c.claim_id).strip()
        },
        variable_ids={n.variable_id for n in hypothesis.nodes if n.variable_id},
        edge_keys={edge_key(e) for e in hypothesis.edges},
        confounders={
            c
            for c in (
                list(hypothesis.known_confounders) + list(hypothesis.possible_confounders)
            )
            if c
        },
        alternatives={a.text: a for a in hypothesis.alternative_explanations if a.text},
        falsifications={f.text: f for f in hypothesis.falsification_conditions if f.text},
    )
    return index


def _target_exists(index: _Index, kind: str, target_id: str | None) -> bool:
    if not target_id:
        return False
    if kind == TARGET_VARIABLE:
        return target_id in index.variable_ids
    if kind == TARGET_EDGE:
        return target_id in index.edge_keys
    if kind == TARGET_POSSIBLE_CONFOUNDER:
        return target_id in index.confounders
    if kind == TARGET_ALTERNATIVE_EXPLANATION:
        return target_id in index.alternatives
    if kind == TARGET_FALSIFICATION_CONDITION:
        return target_id in index.falsifications
    return False


@dataclass
class _Assignment:
    evidence: EvidenceInput
    target_kind: str
    target_id: str
    role: str
    claim_id: str | None
    direct: bool
    origin: str


def _resolve_assignments(
    data: CausalEvidenceAssessmentInput, index: _Index
) -> tuple[list[_Assignment], list[Finding], list[str], list[str]]:
    """Validate and normalise assignments. Invalid ones are reported, not dropped."""
    resolved: list[_Assignment] = []
    findings: list[Finding] = []
    unresolved_evidence: list[str] = []
    unresolved_claims: list[str] = []
    seen: set[tuple[str, str, str, str, str]] = set()

    for item in data.assignments:
        evidence_id = str(item.evidence_id) if item.evidence_id is not None else ""
        if not evidence_id.strip():
            findings.append(Finding("assignment_missing_evidence_id", item.target_id))
            continue
        if item.role not in ASSIGNMENT_ROLES:
            findings.append(
                Finding("invalid_assignment_role", f"{evidence_id}:{item.role}")
            )
            continue
        if item.target_kind not in TARGET_KINDS:
            findings.append(
                Finding("invalid_target_kind", f"{evidence_id}:{item.target_kind}")
            )
            continue
        if item.origin not in ASSIGNMENT_ORIGINS:
            findings.append(
                Finding("invalid_assignment_origin", f"{evidence_id}:{item.origin}")
            )
            continue
        if not _target_exists(index, item.target_kind, item.target_id):
            findings.append(
                Finding(
                    "unresolved_target",
                    f"{item.target_kind}:{item.target_id or ''}",
                )
            )
            continue
        evidence = index.evidence.get(evidence_id)
        if evidence is None:
            unresolved_evidence.append(evidence_id)
            findings.append(Finding("unresolved_evidence_reference", evidence_id))
            continue
        claim_id = str(item.claim_id) if item.claim_id is not None else None
        if claim_id is not None and index.claims and claim_id not in index.claims:
            unresolved_claims.append(claim_id)
            findings.append(Finding("unresolved_claim_reference", claim_id))

        key = (
            evidence_id,
            item.target_kind,
            str(item.target_id),
            item.role,
            claim_id or "",
        )
        if key in seen:
            findings.append(
                Finding("duplicate_assignment", f"{evidence_id}:{item.target_kind}:{item.target_id}")
            )
            continue
        seen.add(key)

        declared = (
            normalize_direction(item.declared_direction)
            if item.declared_direction is not None
            else None
        )
        stored = normalize_direction(evidence.direction)
        if declared is not None and stored != DIRECTION_UNKNOWN and declared != stored:
            # The stored record wins. The disagreement stays visible.
            findings.append(
                Finding(
                    "assignment_direction_conflict",
                    f"{evidence_id}:{stored}:{declared}",
                )
            )

        resolved.append(
            _Assignment(
                evidence=evidence,
                target_kind=item.target_kind,
                target_id=str(item.target_id),
                role=item.role,
                claim_id=claim_id,
                direct=bool(item.direct),
                origin=item.origin,
            )
        )

    resolved.sort(
        key=lambda a: (a.target_kind, a.target_id, a.role, str(a.evidence.evidence_id))
    )
    return resolved, findings, unresolved_evidence, unresolved_claims


# ---------------------------------------------------------------------------
# Coverage
# ---------------------------------------------------------------------------


def coverage_status_for_directions(
    directions: Sequence[str], *, direct_flags: Sequence[bool]
) -> tuple[str, list[str]]:
    """Describe coverage only. Never a causal verdict."""
    if not directions:
        return COVERAGE_NO_LINKED_EVIDENCE, []
    unique = set(directions)
    reasons: list[str] = []
    if DIRECTION_SUPPORTS in unique and DIRECTION_CONTRADICTS in unique:
        return COVERAGE_CONTRADICTORY, ["both_supporting_and_contradicting"]
    if DIRECTION_CONTRADICTS in unique:
        return COVERAGE_CONTRADICTORY, ["contradicting_evidence_only"]
    if DIRECTION_SUPPORTS in unique:
        status = COVERAGE_EVIDENCE_PRESENT
        if direct_flags and not any(direct_flags):
            status = COVERAGE_PARTIAL_EVIDENCE
            reasons.append("indirect_assignment_only")
        return status, reasons
    if DIRECTION_NEUTRAL in unique:
        return COVERAGE_PARTIAL_EVIDENCE, ["context_evidence_only"]
    return COVERAGE_UNKNOWN, ["evidence_direction_unknown"]


def _component(
    *,
    kind: str,
    target_id: str,
    role: str | None,
    evidence_ids: Sequence[str],
    index: _Index,
    assignment_set_provided: bool,
    direct_ids: Sequence[str] | None = None,
) -> ComponentCoverage:
    resolved = [index.evidence[eid] for eid in _ids(evidence_ids) if eid in index.evidence]
    if not resolved:
        status = (
            COVERAGE_NO_LINKED_EVIDENCE if assignment_set_provided else COVERAGE_NOT_ASSESSED
        )
        return ComponentCoverage(
            component_kind=kind, target_id=target_id, role=role, status=status
        )

    component = ComponentCoverage(
        component_kind=kind, target_id=target_id, role=role, status=COVERAGE_UNKNOWN
    )
    directions: list[str] = []
    for evidence in resolved:
        eid = str(evidence.evidence_id)
        direction = normalize_direction(evidence.direction)
        directions.append(direction)
        component.evidence_ids.append(eid)
        if direction == DIRECTION_SUPPORTS:
            component.supporting_evidence_ids.append(eid)
        elif direction == DIRECTION_CONTRADICTS:
            component.contradicting_evidence_ids.append(eid)
        elif direction == DIRECTION_NEUTRAL:
            component.contextual_evidence_ids.append(eid)
        else:
            component.unknown_evidence_ids.append(eid)

    # Explicitly declared evidence (contract or assignment) counts as direct.
    direct_set = set(direct_ids or [])
    flags: list[bool] = []
    for evidence in resolved:
        eid = str(evidence.evidence_id)
        direct = eid in direct_set if direct_ids is not None else True
        flags.append(direct)
        (component.direct_evidence_ids if direct else component.indirect_evidence_ids).append(eid)

    status, reasons = coverage_status_for_directions(directions, direct_flags=flags)
    component.status = status
    component.reasons = sorted(set(reasons))
    for name in (
        "evidence_ids",
        "supporting_evidence_ids",
        "contradicting_evidence_ids",
        "contextual_evidence_ids",
        "unknown_evidence_ids",
        "direct_evidence_ids",
        "indirect_evidence_ids",
    ):
        setattr(component, name, sorted(set(getattr(component, name))))
    return component


def assess_component_coverage(
    data: CausalEvidenceAssessmentInput,
    index: _Index,
    assignments: Sequence[_Assignment],
) -> list[ComponentCoverage]:
    """Coverage for nodes, edges, confounders, alternatives and falsifications."""
    hypothesis = data.hypothesis
    by_target: dict[tuple[str, str], list[_Assignment]] = {}
    for assignment in assignments:
        by_target.setdefault((assignment.target_kind, assignment.target_id), []).append(
            assignment
        )

    components: list[ComponentCoverage] = []

    nodes: list[CausalNode] = list(hypothesis.nodes)
    if not any(n.role == ROLE_EXPOSURE for n in nodes) and hypothesis.question.exposure:
        nodes.append(CausalNode(hypothesis.question.exposure, ROLE_EXPOSURE))
    if not any(n.role == ROLE_OUTCOME for n in nodes) and hypothesis.question.outcome:
        nodes.append(CausalNode(hypothesis.question.outcome, ROLE_OUTCOME))

    for node in sorted(nodes, key=lambda n: (n.role, n.variable_id)):
        linked = by_target.get((TARGET_VARIABLE, node.variable_id), [])
        components.append(
            _component(
                kind="variable",
                target_id=node.variable_id,
                role=node.role,
                evidence_ids=[str(a.evidence.evidence_id) for a in linked],
                index=index,
                assignment_set_provided=data.assignment_set_provided,
                direct_ids=[str(a.evidence.evidence_id) for a in linked if a.direct],
            )
        )

    for edge in sorted(hypothesis.edges, key=edge_key):
        key = edge_key(edge)
        linked = by_target.get((TARGET_EDGE, key), [])
        # Edge evidence is explicit only: declared in the contract, or assigned to
        # the edge. Endpoint evidence is never promoted to edge evidence.
        component = _component(
            kind="edge",
            target_id=key,
            role=None,
            evidence_ids=[str(a.evidence.evidence_id) for a in linked]
            + list(edge.evidence_ids),
            index=index,
            assignment_set_provided=data.assignment_set_provided,
            direct_ids=_direct_ids_for_edge(linked, edge),
        )
        components.append(component)

    for confounder in sorted(index.confounders):
        linked = by_target.get((TARGET_POSSIBLE_CONFOUNDER, confounder), [])
        components.append(
            _component(
                kind="confounder",
                target_id=confounder,
                role=None,
                evidence_ids=[str(a.evidence.evidence_id) for a in linked],
                index=index,
                assignment_set_provided=data.assignment_set_provided,
                direct_ids=[str(a.evidence.evidence_id) for a in linked if a.direct],
            )
        )

    for text, alternative in sorted(index.alternatives.items()):
        linked = by_target.get((TARGET_ALTERNATIVE_EXPLANATION, text), [])
        components.append(
            _component(
                kind="alternative_explanation",
                target_id=text,
                role=None,
                evidence_ids=[str(a.evidence.evidence_id) for a in linked]
                + list(alternative.evidence_ids),
                index=index,
                assignment_set_provided=data.assignment_set_provided,
                direct_ids=[str(a.evidence.evidence_id) for a in linked if a.direct]
                + list(alternative.evidence_ids),
            )
        )

    for text, condition in sorted(index.falsifications.items()):
        linked = by_target.get((TARGET_FALSIFICATION_CONDITION, text), [])
        components.append(
            _component(
                kind="falsification_condition",
                target_id=text,
                role=None,
                evidence_ids=[str(a.evidence.evidence_id) for a in linked]
                + list(condition.evidence_ids),
                index=index,
                assignment_set_provided=data.assignment_set_provided,
                direct_ids=[str(a.evidence.evidence_id) for a in linked if a.direct]
                + list(condition.evidence_ids),
            )
        )

    components.sort(key=lambda c: (c.component_kind, c.target_id))
    return components


def _direct_ids_for_edge(linked: Sequence[_Assignment], edge: CausalEdge) -> list[str]:
    """Direct ids for an edge: its own declared ids plus direct assignments."""
    return [str(a.evidence.evidence_id) for a in linked if a.direct] + list(
        edge.evidence_ids
    )


# ---------------------------------------------------------------------------
# Provenance and independence
# ---------------------------------------------------------------------------


def assess_provenance(evidence: Sequence[EvidenceInput]) -> ProvenanceAssessment:
    """Completeness per evidence row. Incomplete never becomes complete."""
    result = ProvenanceAssessment(status=PROV_UNKNOWN)
    for item in sorted(evidence, key=lambda e: str(e.evidence_id)):
        eid = str(item.evidence_id) if item.evidence_id is not None else ""
        if not eid.strip():
            eid = "<missing>"
            status = PROV_INVALID
        elif item.source_id and item.document_id:
            status = PROV_COMPLETE
        elif item.source_id or item.document_id:
            status = PROV_PARTIAL
        else:
            status = PROV_UNKNOWN

        result.evidence_statuses[eid] = status
        if status == PROV_COMPLETE:
            result.complete_ids.append(eid)
        elif status == PROV_PARTIAL:
            result.partial_ids.append(eid)
        elif status == PROV_INVALID:
            result.invalid_ids.append(eid)
        else:
            result.unknown_ids.append(eid)

    for name in (
        "complete_ids",
        "partial_ids",
        "unknown_ids",
        "invalid_ids",
    ):
        setattr(result, name, sorted(set(getattr(result, name))))

    statuses = set(result.evidence_statuses.values())
    if not result.evidence_statuses:
        result.status = PROV_UNKNOWN
        result.reasons = ["no_evidence"]
    elif statuses == {PROV_COMPLETE}:
        result.status = PROV_COMPLETE
    elif PROV_INVALID in statuses:
        result.status = PROV_INVALID
        result.reasons = ["invalid_evidence_reference"]
    elif statuses == {PROV_UNKNOWN}:
        result.status = PROV_UNKNOWN
        result.reasons = ["no_source_or_document_reference"]
    else:
        result.status = PROV_PARTIAL
        result.reasons = ["some_evidence_has_incomplete_provenance"]
    return result


def assess_independence(
    evidence: Sequence[EvidenceInput], claims: Sequence[ClaimInput] = ()
) -> IndependenceAssessment:
    """Use the project helper. Multiple publishers prove nothing by themselves."""
    rows = [e for e in evidence if e.evidence_id is not None]
    source_ids_all = [str(e.source_id) for e in rows if e.source_id]
    claim_sources = [str(s) for c in claims for s in c.source_ids if s]
    all_sources = source_ids_all + claim_sources

    shared = sorted({s for s in all_sources if all_sources.count(s) > 1})
    status = classify_independence(all_sources, shared or None)

    publisher_ids = _uniq_sorted(
        [str(e.publisher_id) for e in rows if e.publisher_id]
        + [str(e.origin_publisher_id) for e in rows if e.origin_publisher_id]
    )
    reasons: list[str] = []

    distinct_sources = sorted(set(all_sources))
    if len(publisher_ids) > len(distinct_sources) > 0:
        reasons.append("publisher_count_is_not_independence")

    attribution = {
        (e.attribution_type or "").strip().lower() for e in rows if e.attribution_type
    }
    derived_hits = sorted(attribution.intersection(DERIVED_ATTRIBUTION_TYPES))
    if derived_hits:
        reasons.append("derived_attribution:" + ",".join(derived_hits))
        if status == "INDEPENDENT":
            status = "SHARED_SOURCE"

    documents = [str(e.document_id) for e in rows if e.document_id]
    if len(rows) > 1 and len(set(documents)) == 1:
        reasons.append("shared_document")
        if status == "INDEPENDENT":
            status = "DERIVED"

    if shared:
        reasons.append("repeated_source_id")

    if status == "INDEPENDENT" and len(distinct_sources) >= 2:
        origins = {str(e.origin_publisher_id) for e in rows if e.origin_publisher_id}
        if len(origins) == 1 and len(distinct_sources) > 1:
            status = "SHARED_SOURCE"
            reasons.append("shared_origin_publisher")

    return IndependenceAssessment(
        status=status,
        source_ids=distinct_sources,
        publisher_ids=publisher_ids,
        evidence_count=len(rows),
        distinct_source_count=len(distinct_sources),
        reasons=sorted(set(reasons)),
    )


# ---------------------------------------------------------------------------
# Temporal assessment
# ---------------------------------------------------------------------------


def _window(hypothesis: CausalHypothesis) -> tuple[datetime | None, datetime | None]:
    question = hypothesis.question
    return _to_aware(question.time_scope_from), _to_aware(question.time_scope_to)


def classify_temporal(
    start: datetime | None,
    end: datetime | None,
    window_from: datetime | None,
    window_to: datetime | None,
) -> str:
    """Interval vs window. Unknown bounds never produce a definitive status."""
    if start is None and end is None:
        return TEMPORAL_UNKNOWN
    if window_from is None and window_to is None:
        return TEMPORAL_INSUFFICIENT
    lo = start or end
    hi = end or start
    if lo is None or hi is None:
        return TEMPORAL_UNKNOWN
    if window_from is not None and hi < window_from:
        return TEMPORAL_OUTSIDE
    if window_to is not None and lo > window_to:
        return TEMPORAL_OUTSIDE
    if window_from is not None and window_to is not None:
        if lo >= window_from and hi <= window_to:
            return TEMPORAL_WITHIN
        return TEMPORAL_PARTIAL_OVERLAP
    return TEMPORAL_INSUFFICIENT


def assess_temporal(data: CausalEvidenceAssessmentInput) -> TemporalAssessment:
    """Five time dimensions stay separate. Publication is never event time."""
    hypothesis = data.hypothesis
    window_from, window_to = _window(hypothesis)
    result = TemporalAssessment(
        window_from=_iso(window_from),
        window_to=_iso(window_to),
        status=TEMPORAL_NOT_ASSESSED,
    )
    evidence = [e for e in data.evidence if e.evidence_id is not None]
    if not evidence:
        result.reasons = ["no_evidence"]
        return result

    reference_time = _to_aware(hypothesis.time.analysis_time) or _to_aware(
        hypothesis.time.transaction_time
    )

    for item in sorted(evidence, key=lambda e: str(e.evidence_id)):
        eid = str(item.evidence_id)
        start = _to_aware(item.valid_from) or _to_aware(item.occurred_at)
        end = _to_aware(item.valid_to) or _to_aware(item.occurred_at)
        reasons: list[str] = []
        basis: str | None = None

        if item.valid_from or item.valid_to:
            basis = "valid_interval"
        elif item.occurred_at is not None:
            basis = "occurred_at"
        elif item.observed_at is not None or item.published_at is not None:
            reasons.append("publication_or_observation_is_not_event_time")
            basis = None
        else:
            reasons.append("event_time_missing")

        status = classify_temporal(start, end, window_from, window_to)

        occurred = _to_aware(item.occurred_at)
        published = _to_aware(item.published_at)
        if occurred is not None and published is not None and occurred > published:
            reasons.append("occurred_after_publication_conflict")

        retrieved = _to_aware(item.retrieved_at) or _to_aware(item.observed_at)
        if retrieved is not None and reference_time is not None and retrieved > reference_time:
            reasons.append("evidence_retrieved_after_hypothesis_analysis_time")
            result.late_arriving_evidence_ids.append(eid)

        result.results.append(
            TemporalEvidenceResult(
                evidence_id=eid,
                status=status,
                time_basis=basis,
                reasons=sorted(set(reasons)),
            )
        )

    result.late_arriving_evidence_ids = sorted(set(result.late_arriving_evidence_ids))
    counts: dict[str, int] = {}
    for row in result.results:
        counts[row.status] = counts.get(row.status, 0) + 1
    result.counts = dict(sorted(counts.items()))

    statuses = set(counts)
    if statuses == {TEMPORAL_WITHIN}:
        result.status = TEMPORAL_WITHIN
    elif statuses <= {TEMPORAL_WITHIN, TEMPORAL_OUTSIDE} and TEMPORAL_OUTSIDE in statuses:
        result.status = TEMPORAL_OUTSIDE
    elif TEMPORAL_OUTSIDE in statuses and statuses - {TEMPORAL_OUTSIDE}:
        result.status = TEMPORAL_PARTIAL_OVERLAP
    elif TEMPORAL_PARTIAL_OVERLAP in statuses:
        result.status = TEMPORAL_PARTIAL_OVERLAP
    elif statuses <= {TEMPORAL_UNKNOWN}:
        result.status = TEMPORAL_UNKNOWN
    else:
        result.status = TEMPORAL_INSUFFICIENT

    if result.late_arriving_evidence_ids:
        result.reasons.append("late_arriving_evidence_present")
    if any("occurred_after_publication_conflict" in r.reasons for r in result.results):
        result.reasons.append("temporal_order_conflict_present")
    if window_from is None or window_to is None:
        result.reasons.append("hypothesis_time_window_incomplete")
    result.reasons = sorted(set(result.reasons))
    return result


# ---------------------------------------------------------------------------
# Alternatives and falsification
# ---------------------------------------------------------------------------


def _data_status(evidence_ids: Sequence[str], index: _Index) -> str:
    if not evidence_ids:
        return "NO_EVIDENCE"
    if any(str(eid) in index.evidence for eid in evidence_ids):
        return "EVIDENCE_PRESENT"
    return "UNRESOLVED_EVIDENCE"


def assess_alternatives(
    data: CausalEvidenceAssessmentInput,
    index: _Index,
    assignments: Sequence[_Assignment],
) -> list[AlternativeExplanationAssessment]:
    out: list[AlternativeExplanationAssessment] = []
    for text, alternative in sorted(index.alternatives.items()):
        assignment_ids = [
            str(a.evidence.evidence_id)
            for a in assignments
            if a.target_kind == TARGET_ALTERNATIVE_EXPLANATION and a.target_id == text
        ]
        ids = _uniq_sorted(list(alternative.evidence_ids) + assignment_ids)
        data_status = _data_status(ids, index)
        reasons: list[str] = []
        if data_status == "NO_EVIDENCE":
            status = COVERAGE_NO_LINKED_EVIDENCE
            reasons.append("alternative_has_no_linked_evidence")
        elif data_status == "UNRESOLVED_EVIDENCE":
            status = COVERAGE_UNKNOWN
            reasons.append("alternative_evidence_unresolved")
        else:
            status = COVERAGE_EVIDENCE_PRESENT
        out.append(
            AlternativeExplanationAssessment(
                text=text,
                evidence_ids=ids,
                status=status,
                data_status=data_status,
                reasons=sorted(reasons),
            )
        )
    return out


def assess_falsifications(
    data: CausalEvidenceAssessmentInput,
    index: _Index,
    assignments: Sequence[_Assignment],
) -> list[FalsificationAssessment]:
    out: list[FalsificationAssessment] = []
    for text, condition in sorted(index.falsifications.items()):
        assignment_ids = [
            str(a.evidence.evidence_id)
            for a in assignments
            if a.target_kind == TARGET_FALSIFICATION_CONDITION and a.target_id == text
        ]
        ids = _uniq_sorted(list(condition.evidence_ids) + assignment_ids)
        data_status = _data_status(ids, index)
        reasons: list[str] = []
        # Data presence is not a test result. Never "refuted" or "confirmed".
        if data_status == "NO_EVIDENCE":
            status = COVERAGE_NO_LINKED_EVIDENCE
            reasons.append("no_evidence_for_condition")
        elif data_status == "UNRESOLVED_EVIDENCE":
            status = COVERAGE_UNKNOWN
            reasons.append("falsification_evidence_unresolved")
        else:
            status = COVERAGE_EVIDENCE_PRESENT
            reasons.append("data_present_not_a_test_result")
        if not condition.observable:
            reasons.append("condition_not_observable")
        out.append(
            FalsificationAssessment(
                text=text,
                observable=bool(condition.observable),
                evidence_ids=ids,
                status=status,
                data_status=data_status,
                testable=bool(condition.observable and data_status == "EVIDENCE_PRESENT"),
                reasons=sorted(set(reasons)),
            )
        )
    return out


# ---------------------------------------------------------------------------
# Aggregation
# ---------------------------------------------------------------------------


def _specification_status(
    data: CausalEvidenceAssessmentInput,
) -> tuple[str, list[str], list[Finding]]:
    if data.specification is None:
        return (
            SPEC_INSUFFICIENT,
            ["no_structured_causal_specification"],
            [Finding("insufficient_specification", data.hypothesis.hypothesis_id)],
        )
    problems = validate_specification_record(data.specification)
    findings: list[Finding] = []
    if problems:
        findings.extend(
            Finding("specification_problem", code) for code in problems
        )
        return SPEC_INVALID, problems, findings
    reasons: list[str] = []
    if str(data.specification.hypothesis_id) != str(data.hypothesis.hypothesis_id or ""):
        reasons.append("specification_hypothesis_mismatch")
    if (data.specification.exposure or "") != (data.hypothesis.question.exposure or ""):
        reasons.append("specification_exposure_mismatch")
    if (data.specification.outcome or "") != (data.hypothesis.question.outcome or ""):
        reasons.append("specification_outcome_mismatch")
    if reasons:
        findings.extend(Finding("specification_problem", reason) for reason in reasons)
        return SPEC_INVALID, reasons, findings
    return SPEC_VALID, [], findings


def _unclassified(
    data: CausalEvidenceAssessmentInput, assignments: Sequence[_Assignment]
) -> list[str]:
    assigned = {str(a.evidence.evidence_id) for a in assignments}
    return sorted(
        {
            str(e.evidence_id)
            for e in data.evidence
            if e.evidence_id is not None and str(e.evidence_id) not in assigned
        }
    )


def _direction_summary(evidence: Sequence[EvidenceInput]) -> DirectionSummary:
    summary = DirectionSummary()
    for item in evidence:
        eid = str(item.evidence_id) if item.evidence_id is not None else ""
        if not eid:
            continue
        direction = normalize_direction(item.direction)
        if direction == DIRECTION_SUPPORTS:
            summary.supports.append(eid)
        elif direction == DIRECTION_CONTRADICTS:
            summary.contradicts.append(eid)
        elif direction == DIRECTION_NEUTRAL:
            summary.neutral.append(eid)
        elif direction == DIRECTION_NOT_EVALUATED:
            summary.not_evaluated.append(eid)
        else:
            summary.unknown.append(eid)
    for name in (
        "supports",
        "contradicts",
        "neutral",
        "unknown",
        "not_evaluated",
    ):
        setattr(summary, name, sorted(set(getattr(summary, name))))
    return summary


def _overall_status(
    *,
    input_findings: Sequence[Finding],
    spec_status: str,
    dag_status: str,
    components: Sequence[ComponentCoverage],
    assignment_set_provided: bool,
    evidence_count: int,
) -> str:
    if any(f.code == "invalid_input" for f in input_findings) or spec_status == SPEC_INVALID:
        return OVERALL_INVALID_INPUT
    if dag_status == DAG_INVALID:
        return OVERALL_INVALID_INPUT
    if spec_status == SPEC_INSUFFICIENT:
        return OVERALL_INSUFFICIENT_EVIDENCE
    if not assignment_set_provided and evidence_count == 0:
        return OVERALL_NOT_ASSESSED

    statuses = {c.status for c in components}
    if COVERAGE_CONTRADICTORY in statuses:
        return OVERALL_CONTRADICTORY
    if not components:
        return OVERALL_NOT_ASSESSED
    if COVERAGE_EVIDENCE_PRESENT not in statuses:
        return OVERALL_INSUFFICIENT_EVIDENCE
    if statuses - {COVERAGE_EVIDENCE_PRESENT, COVERAGE_NOT_APPLICABLE}:
        return OVERALL_PARTIALLY_ASSESSED
    return OVERALL_COMPLETE_WITH_LIMITATIONS


def assess_causal_evidence(data: CausalEvidenceAssessmentInput) -> EvidenceAssessment:
    """Run one deterministic assessment. Pure function, no I/O."""
    findings: list[Finding] = []

    if data.contract_version != ASSESSMENT_INPUT_VERSION:
        findings.append(
            Finding("invalid_input", f"contract_version:{data.contract_version}")
        )

    hypothesis = data.hypothesis
    index = _build_index(data)

    spec_status, spec_reasons, spec_findings = _specification_status(data)
    findings.extend(spec_findings)

    dag = validate_dag(hypothesis)
    dag_status = DAG_VALID if dag.valid else DAG_INVALID
    if not hypothesis.nodes or not hypothesis.edges:
        findings.append(Finding("hypothesis_structure_incomplete", hypothesis.hypothesis_id))
    question_reasons = validate_question(hypothesis.question)
    if question_reasons:
        findings.extend(Finding("invalid_question", reason) for reason in question_reasons)
        if dag_status == DAG_VALID:
            dag_status = DAG_NOT_ASSESSED

    assignments, assignment_findings, unresolved_evidence, unresolved_claims = (
        _resolve_assignments(data, index)
    )
    findings.extend(assignment_findings)

    components = assess_component_coverage(data, index, assignments)
    provenance = assess_provenance(data.evidence)
    independence = assess_independence(data.evidence, data.claims)
    temporal = assess_temporal(data)
    alternatives = assess_alternatives(data, index, assignments)
    falsifications = assess_falsifications(data, index, assignments)
    unclassified = _unclassified(data, assignments)

    # Edge safety: endpoint evidence is never edge evidence.
    node_evidence: dict[str, set[str]] = {}
    for component in components:
        if component.component_kind == "variable":
            node_evidence[component.target_id] = set(component.evidence_ids)
    for component in components:
        if component.component_kind != "edge":
            continue
        if component.evidence_ids:
            continue
        left, _, right = component.target_id.partition("->")
        if node_evidence.get(left) and node_evidence.get(right):
            findings.append(
                Finding("endpoint_evidence_does_not_support_edge", component.target_id)
            )
        else:
            findings.append(Finding("edge_without_direct_evidence", component.target_id))

    contradiction_summary: dict[str, list[str]] = {}
    for component in components:
        if component.status == COVERAGE_CONTRADICTORY:
            contradiction_summary[component.target_id] = sorted(
                component.contradicting_evidence_ids
            )
    if contradiction_summary:
        findings.append(
            Finding("contradictory_evidence_present", ",".join(sorted(contradiction_summary)))
        )
    elif not any(component.contradicting_evidence_ids for component in components):
        findings.append(Finding("no_contradicting_evidence_recorded"))

    if independence.status != "INDEPENDENT":
        findings.append(Finding("source_independence_not_established", independence.status))
    if independence.status != "INDEPENDENT" and len(independence.publisher_ids) >= 2:
        findings.append(Finding("publisher_count_is_not_independence", None))
    if provenance.status in (PROV_PARTIAL, PROV_UNKNOWN, PROV_INVALID):
        findings.append(Finding("provenance_incomplete", provenance.status))
    if temporal.status in (
        TEMPORAL_UNKNOWN,
        TEMPORAL_INSUFFICIENT,
        TEMPORAL_OUTSIDE,
        TEMPORAL_PARTIAL_OVERLAP,
    ):
        findings.append(Finding("temporal_coverage_not_complete", temporal.status))
    if any(a.data_status == "NO_EVIDENCE" for a in alternatives):
        findings.append(Finding("alternative_explanation_without_evidence", None))
    if any(not f.testable for f in falsifications):
        findings.append(Finding("falsification_condition_not_tested", None))
    if unclassified:
        findings.append(Finding("unclassified_evidence", ",".join(unclassified)))

    unknowns = sorted(
        {
            *(f"component:{c.target_id}:{c.status}" for c in components if c.status == COVERAGE_UNKNOWN),
            *(f"temporal:{r.evidence_id}:{r.status}" for r in temporal.results if r.status in (TEMPORAL_UNKNOWN, TEMPORAL_INSUFFICIENT)),
            *([f"specification:{reason}" for reason in spec_reasons]),
            *([f"independence:{independence.status}"] if independence.status != "INDEPENDENT" else []),
        }
    )

    missing_information = sorted(
        {
            *(["structured_causal_specification"] if spec_status == SPEC_INSUFFICIENT else []),
            *(["time_scope_from", "time_scope_to"] if temporal.window_from is None or temporal.window_to is None else []),
            *(["evidence_for_edge"] if any(c.component_kind == "edge" and not c.evidence_ids for c in components) else []),
            *(["evidence_for_falsification"] if any(f.data_status == "NO_EVIDENCE" for f in falsifications) else []),
            *(["evidence_for_alternative_explanation"] if any(a.data_status == "NO_EVIDENCE" for a in alternatives) else []),
            *(["independent_sources"] if independence.status != "INDEPENDENT" else []),
            *(["complete_provenance"] if provenance.status != PROV_COMPLETE else []),
        }
    )

    direction_summary = _direction_summary(data.evidence)

    overall = _overall_status(
        input_findings=findings,
        spec_status=spec_status,
        dag_status=dag_status,
        components=components,
        assignment_set_provided=data.assignment_set_provided,
        evidence_count=len(index.evidence),
    )

    assessment = EvidenceAssessment(
        hypothesis_id=hypothesis.hypothesis_id,
        specification_status=spec_status,
        specification_reasons=sorted(spec_reasons),
        dag_status=dag_status,
        dag_errors=sorted(dag.errors),
        dag_warnings=sorted(dag.warnings),
        direction_summary=direction_summary,
        component_coverage=components,
        contradiction_summary={
            key: sorted(value) for key, value in sorted(contradiction_summary.items())
        },
        provenance=provenance,
        independence=independence,
        temporal=temporal,
        alternative_assessments=alternatives,
        falsification_assessments=falsifications,
        assignment_count=len(assignments),
        assigned_evidence_ids=sorted({str(a.evidence.evidence_id) for a in assignments}),
        unclassified_evidence_ids=unclassified,
        unresolved_evidence_ids=sorted(set(unresolved_evidence)),
        unresolved_claim_ids=sorted(set(unresolved_claims)),
        unknowns=unknowns,
        missing_information=missing_information,
        findings=sorted(
            {(f.code, f.target, f.detail): f for f in findings}.values(),
            key=lambda f: (f.code, f.target or "", f.detail or ""),
        ),
        overall_status=overall,
    )
    assessment.digest = assessment.canonical_digest()
    return assessment


def summarize_assessment(assessment: EvidenceAssessment) -> dict[str, Any]:
    """Content-light counts for reporting."""
    return {
        "overall_status": assessment.overall_status,
        "components": len(assessment.component_coverage),
        "components_with_evidence": sum(
            1
            for c in assessment.component_coverage
            if c.status in (COVERAGE_EVIDENCE_PRESENT, COVERAGE_PARTIAL_EVIDENCE)
        ),
        "components_contradictory": sum(
            1
            for c in assessment.component_coverage
            if c.status == COVERAGE_CONTRADICTORY
        ),
        "assignments": assessment.assignment_count,
        "evidence": sum(assessment.direction_summary.counts().values()),
        "independence": assessment.independence.status,
        "provenance": assessment.provenance.status,
        "temporal": assessment.temporal.status,
        "unknowns": len(assessment.unknowns),
        "digest": assessment.digest,
    }


__all__ = [
    "ASSESSMENT_INPUT_VERSION",
    "ASSESSMENT_VERSION",
    "ASSIGNMENT_ROLES",
    "ASSIGNMENT_ORIGINS",
    "AlternativeExplanationAssessment",
    "ClaimInput",
    "ComponentCoverage",
    "CausalEvidenceAssessmentInput",
    "DIRECTION_NEUTRAL",
    "DIRECTION_NOT_EVALUATED",
    "DAG_INVALID",
    "DAG_NOT_ASSESSED",
    "DAG_VALID",
    "DirectionSummary",
    "EVIDENCE_DIRECTIONS",
    "EvidenceAssessment",
    "EvidenceAssignmentInput",
    "EvidenceInput",
    "FORBIDDEN_METRIC_NAMES",
    "FalsificationAssessment",
    "Finding",
    "IndependenceAssessment",
    "OVERALL_COMPLETE_WITH_LIMITATIONS",
    "OVERALL_CONTRADICTORY",
    "OVERALL_INSUFFICIENT_EVIDENCE",
    "OVERALL_INVALID_INPUT",
    "OVERALL_NOT_ASSESSED",
    "OVERALL_PARTIALLY_ASSESSED",
    "PROV_COMPLETE",
    "PROV_INVALID",
    "PROV_PARTIAL",
    "PROV_UNKNOWN",
    "ProvenanceAssessment",
    "ROLE_ALTERNATIVE_EVIDENCE",
    "ROLE_CONFOUNDER_EVIDENCE",
    "ROLE_CONTEXT_EVIDENCE",
    "ROLE_EXPOSURE_EVIDENCE",
    "ROLE_FALSIFICATION_EVIDENCE",
    "ROLE_MECHANISM_EVIDENCE",
    "ROLE_MEDIATOR_EVIDENCE",
    "ROLE_OUTCOME_EVIDENCE",
    "ROLE_UNCLASSIFIED",
    "SPEC_INSUFFICIENT",
    "SPEC_INVALID",
    "SPEC_VALID",
    "TARGET_ALTERNATIVE_EXPLANATION",
    "TARGET_EDGE",
    "TARGET_FALSIFICATION_CONDITION",
    "TARGET_KINDS",
    "TARGET_POSSIBLE_CONFOUNDER",
    "TARGET_VARIABLE",
    "TEMPORAL_INSUFFICIENT",
    "TEMPORAL_NOT_ASSESSED",
    "TEMPORAL_OUTSIDE",
    "TEMPORAL_PARTIAL_OVERLAP",
    "TEMPORAL_UNKNOWN",
    "TEMPORAL_WITHIN",
    "TemporalAssessment",
    "TemporalEvidenceResult",
    "assess_alternatives",
    "assess_causal_evidence",
    "assess_component_coverage",
    "assess_falsifications",
    "assess_independence",
    "assess_provenance",
    "assess_temporal",
    "classify_temporal",
    "coverage_status_for_directions",
    "edge_key",
    "normalize_direction",
    "specification_record_from_hypothesis",
    "summarize_assessment",
]
