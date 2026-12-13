"""Read-only Causal Hypothesis adapter (WP-30.14).

Maps **existing** Hypothesis / Claim / Evidence records to the pure contract of
``domains.graph.causal_hypothesis`` (WP-30.13).

Rules enforced here:

- Only reads. No INSERT / UPDATE / DELETE / DDL / flush / commit.
- Free text (``title`` / ``statement``) never becomes exposure, outcome or a DAG.
  A causal specification must be supplied explicitly by the caller; the current
  schema has no column for it.
- No causal edge is derived from claim co-membership, event precedence,
  association or supporting evidence.
- Missing / unknown values stay missing. No ``now()`` fabrication.
- Evidence direction, provenance, source ids and digests come from real records.
- ``STRUCTURALLY_VALID`` is not causal confirmation.

Nothing is written back to the caller's session.
"""

from __future__ import annotations

import json
import uuid
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path
from typing import Any

from domains.graph.causal_hypothesis import (
    DIRECTION_CONTEXT,
    DIRECTION_CONTRADICTS,
    DIRECTION_SUPPORTS,
    DIRECTION_UNKNOWN,
    EDGE_TYPE,
    STATUS_NOT_EVALUATED,
    Assumption,
    CausalEdge,
    CausalHypothesis,
    CausalNode,
    CausalQuestion,
    EvidenceRef,
    HypothesisEvaluation,
    TimeMetadata,
    evaluate_hypothesis,
    validate_question,
)
from domains.graph.provenance import canonical_digest, classify_independence
from domains.graph.temporal import _to_aware

ADAPTER_VERSION = "1.0"

# --- Eligibility statuses (fail-closed; WP-30.13 naming style). ---------------
ELIGIBLE_FOR_CAUSAL_MAPPING = "ELIGIBLE_FOR_CAUSAL_MAPPING"
INCOMPLETE_CAUSAL_SPECIFICATION = "INCOMPLETE_CAUSAL_SPECIFICATION"
NOT_CAUSAL_HYPOTHESIS = "NOT_CAUSAL_HYPOTHESIS"
AMBIGUOUS = "AMBIGUOUS"
MISSING_REQUIRED_LINKS = "MISSING_REQUIRED_LINKS"
INSUFFICIENT_TEMPORAL_INFORMATION = "INSUFFICIENT_TEMPORAL_INFORMATION"
UNKNOWN = "UNKNOWN"

ELIGIBILITY_STATUSES = (
    ELIGIBLE_FOR_CAUSAL_MAPPING,
    INCOMPLETE_CAUSAL_SPECIFICATION,
    NOT_CAUSAL_HYPOTHESIS,
    AMBIGUOUS,
    MISSING_REQUIRED_LINKS,
    INSUFFICIENT_TEMPORAL_INFORMATION,
    UNKNOWN,
)

# --- Relationship states (WP §7). Never collapsed into False / negative. -----
REL_NO_RELATION = "NO_RELATION"
REL_UNKNOWN_RELATION = "UNKNOWN_RELATION"
REL_MISSING_REFERENCE = "MISSING_REFERENCE"
REL_INSUFFICIENT_EVIDENCE = "INSUFFICIENT_EVIDENCE"
REL_CONTRADICTORY_EVIDENCE = "CONTRADICTORY_EVIDENCE"
REL_SUPPORTED_CLAIM = "SUPPORTED_CLAIM"
REL_CONTRADICTED_CLAIM = "CONTRADICTED_CLAIM"
REL_NOT_EVALUATED = "NOT_EVALUATED"

# --- Provenance completeness for one evidence row. ---------------------------
PROV_COMPLETE = "COMPLETE"
PROV_PARTIAL = "PARTIAL"
PROV_UNKNOWN = "UNKNOWN"
PROV_INVALID = "INVALID"


# ---------------------------------------------------------------------------
# Domain inputs
# ---------------------------------------------------------------------------


@dataclass
class CausalSpecification:
    """Explicit, structured causal specification for one hypothesis.

    The repository schema has no column for exposure / outcome / time window /
    variables, so this must be supplied by an explicit caller (or a fixture).
    It is never parsed out of ``title`` or ``statement``.
    """

    exposure: str | None = None
    outcome: str | None = None
    time_scope_from: datetime | None = None
    time_scope_to: datetime | None = None
    domain: str | None = None
    population: str | None = None
    variables: list[CausalNode] = field(default_factory=list)
    edges: list[CausalEdge] = field(default_factory=list)
    assumptions: list[str] = field(default_factory=list)
    possible_confounders: list[str] = field(default_factory=list)
    observation_time: datetime | None = None
    analysis_time: datetime | None = None
    declared_causal: bool = True


@dataclass
class EligibilityResult:
    status: str
    reasons: list[str] = field(default_factory=list)
    missing: list[str] = field(default_factory=list)

    @property
    def eligible(self) -> bool:
        return self.status == ELIGIBLE_FOR_CAUSAL_MAPPING


@dataclass
class ClaimLink:
    claim_id: str
    direct: bool = True
    resolved: bool = True
    relationship_state: str = REL_NOT_EVALUATED
    evidence_ids: list[str] = field(default_factory=list)
    supporting_evidence_ids: list[str] = field(default_factory=list)
    contradicting_evidence_ids: list[str] = field(default_factory=list)
    contextual_evidence_ids: list[str] = field(default_factory=list)
    unknown_evidence_ids: list[str] = field(default_factory=list)
    event_id: str | None = None
    occurred_at: datetime | None = None
    occurred_at_precision: str | None = None
    claimed_at: datetime | None = None
    verification_status: str | None = None
    source_ids: list[str] = field(default_factory=list)
    provenance_status: str = PROV_UNKNOWN


@dataclass
class EvidenceLink:
    evidence_id: str | None
    claim_id: str | None
    direction: str = DIRECTION_UNKNOWN
    source_id: str | None = None
    document_id: str | None = None
    attribution_type: str | None = None
    weight: float | None = None
    provenance_status: str = PROV_UNKNOWN
    resolved: bool = True
    listed_in_record: bool = False


@dataclass
class AdapterResult:
    hypothesis_id: str | None
    eligibility: EligibilityResult
    causal_hypothesis: CausalHypothesis | None = None
    evaluation: HypothesisEvaluation | None = None
    claim_links: list[ClaimLink] = field(default_factory=list)
    evidence_links: list[EvidenceLink] = field(default_factory=list)
    temporal: TimeMetadata = field(default_factory=TimeMetadata)
    temporal_notes: list[str] = field(default_factory=list)
    data_limitations: list[str] = field(default_factory=list)
    unresolved_claim_refs: list[str] = field(default_factory=list)
    unresolved_evidence_refs: list[str] = field(default_factory=list)
    duplicate_refs: list[str] = field(default_factory=list)
    independence: str = "UNKNOWN"
    digest: str | None = None

    @property
    def validation_status(self) -> str:
        if self.evaluation is None:
            return STATUS_NOT_EVALUATED
        return self.evaluation.status

    @property
    def structurally_valid(self) -> bool:
        """Structure only. Never a causal confirmation."""
        return bool(self.evaluation and self.evaluation.canonically_valid)

    def to_audit_dict(self) -> dict[str, Any]:
        """Deterministic, content-light audit view (ids and counts only)."""
        return {
            "adapter_version": ADAPTER_VERSION,
            "hypothesis_id": self.hypothesis_id,
            "eligibility": {
                "status": self.eligibility.status,
                "reasons": sorted(self.eligibility.reasons),
                "missing": sorted(self.eligibility.missing),
            },
            "validation_status": self.validation_status,
            "structurally_valid": self.structurally_valid,
            "epistemic_level": self.evaluation.epistemic_level if self.evaluation else None,
            "claims": {
                "linked": sorted(c.claim_id for c in self.claim_links),
                "direct": sorted(c.claim_id for c in self.claim_links if c.direct),
                "indirect": sorted(c.claim_id for c in self.claim_links if not c.direct),
                "states": sorted({c.claim_id + ":" + c.relationship_state for c in self.claim_links}),
            },
            "evidence": {
                "linked": sorted(str(e.evidence_id) for e in self.evidence_links),
                "supports": sorted(
                    str(e.evidence_id)
                    for e in self.evidence_links
                    if e.direction == DIRECTION_SUPPORTS
                ),
                "contradicts": sorted(
                    str(e.evidence_id)
                    for e in self.evidence_links
                    if e.direction == DIRECTION_CONTRADICTS
                ),
                "context": sorted(
                    str(e.evidence_id)
                    for e in self.evidence_links
                    if e.direction == DIRECTION_CONTEXT
                ),
                "unknown_direction": sorted(
                    str(e.evidence_id)
                    for e in self.evidence_links
                    if e.direction == DIRECTION_UNKNOWN
                ),
            },
            "unresolved_claim_refs": sorted(self.unresolved_claim_refs),
            "unresolved_evidence_refs": sorted(self.unresolved_evidence_refs),
            "duplicate_refs": sorted(self.duplicate_refs),
            "independence": self.independence,
            "temporal": {
                "valid_from": _iso(self.temporal.valid_from),
                "valid_to": _iso(self.temporal.valid_to),
                "transaction_time": _iso(self.temporal.transaction_time),
                "observation_time": _iso(self.temporal.observation_time),
                "publication_time": _iso(self.temporal.publication_time),
                "analysis_time": _iso(self.temporal.analysis_time),
            },
            "temporal_notes": sorted(self.temporal_notes),
            "data_limitations": sorted(self.data_limitations),
        }


# ---------------------------------------------------------------------------
# Small accessors (work on ORM objects and on plain dict rows)
# ---------------------------------------------------------------------------


def _get(obj: Any, name: str) -> Any:
    if obj is None:
        return None
    if isinstance(obj, Mapping):
        return obj.get(name)
    return getattr(obj, name, None)


def _norm_id(value: Any) -> str:
    """Canonical UUID text when possible; other identifiers pass through."""
    text = str(value)
    try:
        return str(uuid.UUID(text))
    except (ValueError, AttributeError, TypeError):
        return text


def _sid(obj: Any) -> str | None:
    value = _get(obj, "id")
    return _norm_id(value) if value is not None else None


def _json_list(raw: Any) -> list[str]:
    """Parse a JSON list column. Invalid / empty values become an empty list."""
    if raw is None:
        return []
    if isinstance(raw, (list, tuple, set)):
        return [_norm_id(x) for x in raw if x is not None]
    if isinstance(raw, str):
        text = raw.strip()
        if not text:
            return []
        try:
            parsed = json.loads(text)
        except (TypeError, ValueError):
            return []
        if isinstance(parsed, list):
            return [_norm_id(x) for x in parsed if x is not None]
    return []


def _dedupe(values: Iterable[str]) -> tuple[list[str], list[str]]:
    """Return (unique sorted, duplicates)."""
    seen: set[str] = set()
    duplicates: set[str] = set()
    for value in values:
        if value in seen:
            duplicates.add(value)
        seen.add(value)
    return sorted(seen), sorted(duplicates)


def _iso(dt: datetime | None) -> str | None:
    aware = _to_aware(dt)
    return aware.isoformat() if aware is not None else None


def _direction(raw: Any) -> str:
    text = (str(raw) if raw is not None else "").strip().lower()
    if text == "supports":
        return DIRECTION_SUPPORTS
    if text == "contradicts":
        return DIRECTION_CONTRADICTS
    if text in ("context", "neutral"):
        return DIRECTION_CONTEXT
    return DIRECTION_UNKNOWN


# ---------------------------------------------------------------------------
# Eligibility
# ---------------------------------------------------------------------------


def classify_eligibility(
    record: Any,
    *,
    spec: CausalSpecification | None = None,
    resolved_claim_ids: Sequence[str] = (),
    resolved_evidence_ids: Sequence[str] = (),
) -> EligibilityResult:
    """Fail-closed classification. Never promotes a record by inference."""
    if record is None:
        return EligibilityResult(status=UNKNOWN, reasons=["missing_record"])

    hypothesis_id = _sid(record)
    if not hypothesis_id:
        return EligibilityResult(status=UNKNOWN, reasons=["missing_hypothesis_id"])

    if spec is None:
        return EligibilityResult(
            status=INCOMPLETE_CAUSAL_SPECIFICATION,
            reasons=["no_structured_causal_specification"],
            missing=["exposure", "outcome", "time_window", "variables"],
        )

    if not spec.declared_causal:
        return EligibilityResult(
            status=NOT_CAUSAL_HYPOTHESIS, reasons=["explicitly_declared_non_causal"]
        )

    missing: list[str] = []
    if not (spec.exposure or "").strip():
        missing.append("exposure")
    if not (spec.outcome or "").strip():
        missing.append("outcome")
    if not spec.variables:
        missing.append("variables")

    declared_claim_ids = _json_list(_get(record, "claim_ids"))
    declared_evidence_ids = _json_list(_get(record, "evidence_ids"))

    question = CausalQuestion(
        exposure=spec.exposure,
        outcome=spec.outcome,
        time_scope_from=spec.time_scope_from,
        time_scope_to=spec.time_scope_to,
        domain=spec.domain,
        population=spec.population,
    )
    question_reasons = validate_question(question)
    if "invalid_time_scope" in question_reasons:
        missing.append("time_window_order")

    if missing:
        return EligibilityResult(
            status=INCOMPLETE_CAUSAL_SPECIFICATION,
            reasons=sorted(set(question_reasons)) or ["specification_incomplete"],
            missing=sorted(set(missing)),
        )

    # Ambiguity: cannot pick one exposure / one outcome without guessing.
    if (spec.exposure or "").strip() == (spec.outcome or "").strip():
        return EligibilityResult(
            status=AMBIGUOUS, reasons=["exposure_equals_outcome"]
        )
    roles = [n.role for n in spec.variables]
    if roles.count("exposure") > 1:
        return EligibilityResult(
            status=AMBIGUOUS, reasons=["multiple_exposure_nodes"]
        )
    if roles.count("outcome") > 1:
        return EligibilityResult(
            status=AMBIGUOUS, reasons=["multiple_outcome_nodes"]
        )
    if len({n.variable_id for n in spec.variables}) != len(spec.variables):
        return EligibilityResult(
            status=AMBIGUOUS, reasons=["duplicate_variable_ids"]
        )

    if "invalid_time_scope" in question_reasons:
        return EligibilityResult(
            status=INCOMPLETE_CAUSAL_SPECIFICATION, reasons=["invalid_time_scope"]
        )

    # Real links that the record claims to have but cannot be resolved.
    if declared_claim_ids and not resolved_claim_ids:
        return EligibilityResult(
            status=MISSING_REQUIRED_LINKS,
            reasons=["unresolved_claim_references"],
            missing=["claim_link"],
        )
    if declared_evidence_ids and not resolved_evidence_ids:
        return EligibilityResult(
            status=MISSING_REQUIRED_LINKS,
            reasons=["unresolved_evidence_references"],
            missing=["evidence_link"],
        )

    if spec.time_scope_from is None and spec.time_scope_to is None:
        return EligibilityResult(
            status=INSUFFICIENT_TEMPORAL_INFORMATION,
            reasons=["missing_time_scope"],
            missing=["time_window"],
        )

    return EligibilityResult(status=ELIGIBLE_FOR_CAUSAL_MAPPING, reasons=["causal_specification_present"])


# ---------------------------------------------------------------------------
# Adapter
# ---------------------------------------------------------------------------


def _evidence_of(claim: Any) -> list[Any]:
    raw = _get(claim, "evidence")
    return list(raw) if raw else []


def _build_claim_link(claim: Any, evidence_rows: list[Any], *, direct: bool) -> ClaimLink:
    link = ClaimLink(
        claim_id=_sid(claim) or "",
        direct=direct,
        resolved=True,
        event_id=str(_get(claim, "event_id")) if _get(claim, "event_id") is not None else None,
        occurred_at=_to_aware(_get(claim, "occurred_at")),
        occurred_at_precision=_get(claim, "occurred_at_precision"),
        claimed_at=_to_aware(_get(claim, "claimed_at")),
        verification_status=_get(claim, "verification_status"),
        source_ids=sorted(set(_json_list(_get(claim, "sources")))),
    )

    for ev in evidence_rows:
        eid = _sid(ev) or ""
        direction = _direction(_get(ev, "direction"))
        link.evidence_ids.append(eid)
        if direction == DIRECTION_SUPPORTS:
            link.supporting_evidence_ids.append(eid)
        elif direction == DIRECTION_CONTRADICTS:
            link.contradicting_evidence_ids.append(eid)
        elif direction == DIRECTION_CONTEXT:
            link.contextual_evidence_ids.append(eid)
        else:
            link.unknown_evidence_ids.append(eid)

    for name in (
        "evidence_ids",
        "supporting_evidence_ids",
        "contradicting_evidence_ids",
        "contextual_evidence_ids",
        "unknown_evidence_ids",
    ):
        setattr(link, name, sorted(set(getattr(link, name))))

    if link.supporting_evidence_ids and link.contradicting_evidence_ids:
        link.relationship_state = REL_CONTRADICTORY_EVIDENCE
    elif link.supporting_evidence_ids:
        link.relationship_state = REL_SUPPORTED_CLAIM
    elif link.contradicting_evidence_ids:
        link.relationship_state = REL_CONTRADICTED_CLAIM
    elif link.unknown_evidence_ids:
        link.relationship_state = REL_UNKNOWN_RELATION
    elif link.contextual_evidence_ids:
        link.relationship_state = REL_UNKNOWN_RELATION
    else:
        link.relationship_state = REL_INSUFFICIENT_EVIDENCE

    has_source = bool(link.source_ids) or any(_get(e, "source_id") for e in evidence_rows)
    has_document = any(_get(e, "document_id") for e in evidence_rows)
    if link.evidence_ids and has_source and has_document:
        link.provenance_status = PROV_COMPLETE
    elif link.evidence_ids and (has_source or has_document):
        link.provenance_status = PROV_PARTIAL
    elif link.evidence_ids:
        link.provenance_status = PROV_UNKNOWN
    else:
        link.provenance_status = PROV_UNKNOWN
    return link


def _provenance_status(ev: Any) -> str:
    if _sid(ev) is None:
        return PROV_INVALID
    if _get(ev, "source_id") is not None and _get(ev, "document_id") is not None:
        return PROV_COMPLETE
    if _get(ev, "source_id") is not None or _get(ev, "document_id") is not None:
        return PROV_PARTIAL
    return PROV_UNKNOWN


def _build_time_metadata(
    record: Any, spec: CausalSpecification, claims: list[Any], notes: list[str]
) -> TimeMetadata:
    """Keep the five time dimensions separate. Unknown stays None."""
    meta = TimeMetadata(
        valid_from=_to_aware(spec.time_scope_from),
        valid_to=_to_aware(spec.time_scope_to),
        transaction_time=_to_aware(_get(record, "created_at")),
        observation_time=_to_aware(spec.observation_time),
        publication_time=None,
        analysis_time=(
            _to_aware(spec.analysis_time)
            if spec.analysis_time is not None
            else _to_aware(_get(record, "last_reviewed_at"))
        ),
    )

    claimed = [_to_aware(_get(c, "claimed_at")) for c in claims]
    claimed = [c for c in claimed if c is not None]
    if claimed:
        # Publication of the underlying claims. Never used as occurrence time.
        meta.publication_time = max(claimed)
        notes.append("publication_time_from_claim_claimed_at")

    if meta.valid_from is None and meta.valid_to is None:
        notes.append("valid_time_unknown")
    elif meta.valid_to is None:
        notes.append("valid_to_open_ended")
    if meta.transaction_time is None:
        notes.append("transaction_time_unknown")
    if meta.observation_time is None:
        notes.append("observation_time_not_recorded")
    if meta.publication_time is None:
        notes.append("publication_time_unknown")
    if meta.analysis_time is None:
        notes.append("analysis_time_unknown")

    if (
        meta.transaction_time is not None
        and meta.publication_time is not None
        and meta.publication_time > meta.transaction_time
    ):
        notes.append("publication_after_transaction_time_late_data")

    occurred = [_to_aware(_get(c, "occurred_at")) for c in claims]
    occurred = [o for o in occurred if o is not None]
    if occurred and meta.publication_time is not None and max(occurred) > meta.publication_time:
        notes.append("occurred_after_publication_conflict")
    if not occurred and claims:
        notes.append("occurred_at_unknown")
    if any((_get(c, "occurred_at_precision") or "") == "approximate" for c in claims):
        notes.append("approximate_occurred_at")
    return meta


def adapt_hypothesis(
    record: Any,
    *,
    spec: CausalSpecification | None = None,
    claims: Sequence[Any] | None = None,
    evidence: Sequence[Any] | None = None,
) -> AdapterResult:
    """Map one real hypothesis record (plus its real claims/evidence) read-only."""
    if record is None:
        return AdapterResult(hypothesis_id=None, eligibility=classify_eligibility(None))

    hypothesis_id = _sid(record)
    declared_claim_ids = _json_list(_get(record, "claim_ids"))
    declared_evidence_ids = _json_list(_get(record, "evidence_ids"))
    unique_claim_ids, dup_claims = _dedupe(declared_claim_ids)
    unique_evidence_ids, dup_evidence = _dedupe(declared_evidence_ids)

    claim_rows = list(claims) if claims is not None else []
    claim_map = {_sid(c): c for c in claim_rows if _sid(c) is not None}

    evidence_rows = list(evidence) if evidence is not None else []
    if evidence is None:
        for claim in claim_rows:
            evidence_rows.extend(_evidence_of(claim))
    evidence_map = {_sid(e): e for e in evidence_rows if _sid(e) is not None}

    linked_claims = [claim_map[cid] for cid in unique_claim_ids if cid in claim_map]
    resolved_claim_ids = [_sid(c) or "" for c in linked_claims]
    unresolved_claim_refs = [cid for cid in unique_claim_ids if cid not in claim_map]

    linked_evidence: dict[str, Any] = {}
    for eid in unique_evidence_ids:
        if eid in evidence_map:
            linked_evidence[eid] = evidence_map[eid]
    for claim in linked_claims:
        for ev in _evidence_of(claim):
            eid = _sid(ev)
            if eid is not None:
                linked_evidence.setdefault(eid, ev)
    unresolved_evidence_refs = [eid for eid in unique_evidence_ids if eid not in evidence_map]

    eligibility = classify_eligibility(
        record,
        spec=spec,
        resolved_claim_ids=resolved_claim_ids,
        resolved_evidence_ids=sorted(linked_evidence),
    )

    claim_links: list[ClaimLink] = []
    for claim in linked_claims:
        cid = _sid(claim) or ""
        own = list(_evidence_of(claim))
        if not own:
            own = [
                ev
                for ev in linked_evidence.values()
                if _sid(_get(ev, "claim_id")) == cid
            ]
        claim_links.append(_build_claim_link(claim, own, direct=True))
    claim_links.sort(key=lambda c: c.claim_id)

    evidence_links: list[EvidenceLink] = []
    seen_evidence: set[str] = set()
    for eid in sorted(linked_evidence):
        ev = linked_evidence[eid]
        claim_id = _norm_id(_get(ev, "claim_id")) if _get(ev, "claim_id") is not None else None
        evidence_links.append(
            EvidenceLink(
                evidence_id=eid,
                claim_id=claim_id,
                direction=_direction(_get(ev, "direction")),
                source_id=str(_get(ev, "source_id")) if _get(ev, "source_id") is not None else None,
                document_id=(
                    str(_get(ev, "document_id")) if _get(ev, "document_id") is not None else None
                ),
                attribution_type=_get(ev, "attribution_type"),
                weight=_get(ev, "weight"),
                provenance_status=_provenance_status(ev),
                resolved=True,
                listed_in_record=eid in unique_evidence_ids,
            )
        )
        seen_evidence.add(eid)

    data_limitations: list[str] = []
    temporal_notes: list[str] = []
    time_meta = TimeMetadata()
    if spec is not None:
        time_meta = _build_time_metadata(record, spec, linked_claims, temporal_notes)
    else:
        time_meta = TimeMetadata(
            transaction_time=_to_aware(_get(record, "created_at")),
            observation_time=None,
            publication_time=None,
            analysis_time=_to_aware(_get(record, "last_reviewed_at")),
        )
        temporal_notes.append("no_structured_causal_specification")
        temporal_notes.append("valid_time_unknown")

    if unresolved_claim_refs:
        data_limitations.append("unresolved_claim_reference")
    if unresolved_evidence_refs:
        data_limitations.append("unresolved_evidence_reference")
    if dup_claims or dup_evidence:
        data_limitations.append("duplicate_reference_in_record")
    if not claim_links:
        data_limitations.append("no_linked_claims")
    if not evidence_links:
        data_limitations.append("no_linked_evidence")
        data_limitations.append("absence_of_evidence_is_not_absence_of_causality")
    if any(e.provenance_status != PROV_COMPLETE for e in evidence_links):
        data_limitations.append("incomplete_evidence_provenance")
    if not evidence_links and not claim_links:
        data_limitations.append("no_relation_is_not_a_negative_relation")

    source_ids = sorted({e.source_id for e in evidence_links if e.source_id})
    independence = classify_independence(source_ids)
    if not source_ids:
        independence = "UNKNOWN"

    causal_hypothesis: CausalHypothesis | None = None
    evaluation: HypothesisEvaluation | None = None
    if eligibility.eligible and spec is not None:
        evidence_refs = [
            EvidenceRef(
                evidence_id=e.evidence_id,
                direction=(
                    e.direction
                    if e.direction in (DIRECTION_SUPPORTS, DIRECTION_CONTRADICTS)
                    else DIRECTION_CONTEXT
                    if e.direction == DIRECTION_CONTEXT
                    else DIRECTION_UNKNOWN
                ),
                claim_id=e.claim_id,
                source_id=e.source_id,
                document_id=e.document_id,
            )
            for e in evidence_links
        ]
        causal_hypothesis = CausalHypothesis(
            hypothesis_id=hypothesis_id,
            question=CausalQuestion(
                exposure=spec.exposure,
                outcome=spec.outcome,
                time_scope_from=_to_aware(spec.time_scope_from),
                time_scope_to=_to_aware(spec.time_scope_to),
                domain=spec.domain or _get(record, "domain"),
                population=spec.population,
            ),
            nodes=list(spec.variables),
            edges=list(spec.edges),
            known_confounders=[],
            possible_confounders=sorted(set(spec.possible_confounders)),
            assumptions=[Assumption(text=t) for t in spec.assumptions],
            data_limitations=sorted(set(data_limitations)),
            identification_limitations=[],
            alternative_explanations=[],
            falsification_conditions=[],
            evidence=evidence_refs,
            time=time_meta,
        )
        evaluation = evaluate_hypothesis(causal_hypothesis)

    result = AdapterResult(
        hypothesis_id=hypothesis_id,
        eligibility=eligibility,
        causal_hypothesis=causal_hypothesis,
        evaluation=evaluation,
        claim_links=claim_links,
        evidence_links=evidence_links,
        temporal=time_meta,
        temporal_notes=sorted(set(temporal_notes)),
        data_limitations=sorted(set(data_limitations)),
        unresolved_claim_refs=unresolved_claim_refs,
        unresolved_evidence_refs=unresolved_evidence_refs,
        duplicate_refs=sorted(set(dup_claims) | set(dup_evidence)),
        independence=independence,
    )

    audit = result.to_audit_dict()
    digest_input = dict(audit)
    digest_input.pop("structurally_valid", None)
    result.digest = canonical_digest(digest_input)
    return result


def adapt_records(
    records: Mapping[str, Sequence[Any]],
    *,
    specs: Mapping[str, CausalSpecification] | None = None,
) -> list[AdapterResult]:
    """Adapt a set of already-loaded read-only rows (see ``load_records_readonly``)."""
    hypotheses = list(records.get("hypotheses") or [])
    claims = list(records.get("claims") or [])
    evidence = list(records.get("evidence") or [])
    specs = specs or {}

    results: list[AdapterResult] = []
    for hyp in sorted(hypotheses, key=lambda h: str(_sid(h))):
        hid = _sid(hyp)
        claim_ids = set(_json_list(_get(hyp, "claim_ids")))
        own_claims = [c for c in claims if _sid(c) in claim_ids]
        own_claim_ids = {_sid(c) for c in own_claims}
        declared_evidence = set(_json_list(_get(hyp, "evidence_ids")))
        own_evidence = [
            e
            for e in evidence
            if (
                _sid(e) in declared_evidence
                or (_get(e, "claim_id") is not None and _norm_id(_get(e, "claim_id")) in own_claim_ids)
            )
        ]
        results.append(
            adapt_hypothesis(
                hyp,
                spec=specs.get(hid or ""),
                claims=own_claims,
                evidence=own_evidence,
            )
        )
    return results


def summarize(results: Sequence[AdapterResult]) -> dict[str, Any]:
    """Content-light counts for reporting."""
    by_status: dict[str, int] = {status: 0 for status in ELIGIBILITY_STATUSES}
    for result in results:
        by_status[result.eligibility.status] = by_status.get(result.eligibility.status, 0) + 1
    return {
        "records": len(results),
        "eligibility": dict(sorted(by_status.items())),
        "eligible": sum(1 for r in results if r.eligibility.eligible),
        "validated": sum(1 for r in results if r.evaluation is not None),
        "structurally_valid": sum(1 for r in results if r.structurally_valid),
        "claims_linked": sum(len(r.claim_links) for r in results),
        "evidence_linked": sum(len(r.evidence_links) for r in results),
    }


# ---------------------------------------------------------------------------
# Read-only loading
# ---------------------------------------------------------------------------


HYPOTHESIS_COLUMNS = (
    "id",
    "title",
    "statement",
    "status",
    "confidence",
    "falsification_criteria",
    "claim_ids",
    "evidence_ids",
    "source_ids",
    "domain",
    "generated_by",
    "version",
    "last_reviewed_at",
    "created_at",
    "updated_at",
)

CLAIM_COLUMNS = (
    "id",
    "event_id",
    "subject",
    "predicate",
    "object",
    "claim_type",
    "claimed_at",
    "sources",
    "verification_status",
    "polarity",
    "epistemic_class",
    "occurred_at",
    "occurred_at_precision",
    "last_verified_at",
)

EVIDENCE_COLUMNS = (
    "id",
    "claim_id",
    "direction",
    "source_id",
    "document_id",
    "weight",
    "confidence",
    "attribution_type",
    "origin_publisher_id",
    "evidence_type",
    "quote_hash",
)


RECORD_ID_COLUMNS = (
    "claim_id",
    "event_id",
    "source_id",
    "document_id",
    "origin_publisher_id",
)

RECORD_TIME_COLUMNS = (
    "created_at",
    "updated_at",
    "last_reviewed_at",
    "claimed_at",
    "occurred_at",
    "last_verified_at",
)


def normalize_record_row(data: dict[str, Any]) -> dict[str, Any]:
    """Canonical spelling shared by the SQLite and PostgreSQL readers.

    SQLite stores ``Uuid`` as 32 hex chars and returns datetime columns as
    text, while PostgreSQL returns a real UUID and datetime objects. Ids are
    normalised to dashed text and times to ISO-8601 UTC text, so the domain
    result and its digest are backend-independent.
    """
    if data.get("id") is not None:
        data["id"] = _norm_id(data["id"])
    for key in RECORD_ID_COLUMNS:
        if data.get(key) is not None:
            data[key] = _norm_id(data[key])
    for key in RECORD_TIME_COLUMNS:
        value = data.get(key)
        if value is None:
            continue
        aware = _to_aware(value)
        if aware is not None:
            data[key] = aware.isoformat()
    return data


def _rows(connection: Any, sql: str, params: Sequence[Any] = ()) -> list[dict[str, Any]]:
    cursor = connection.execute(sql, tuple(params))
    names = [d[0] for d in cursor.description]
    out = []
    for row in cursor.fetchall():
        out.append(normalize_record_row(dict(zip(names, row, strict=True))))
    return out


def _id_variants(ids: Iterable[str]) -> list[str]:
    """SQLite stores ``Uuid`` as 32 hex chars; JSON columns carry dashed ids.

    Query both spellings so a mismatch cannot hide a real row.
    """
    out: list[str] = []
    for value in ids:
        out.append(value)
        try:
            out.append(uuid.UUID(value).hex)
        except (ValueError, AttributeError, TypeError):
            continue
    return out


def load_records_readonly(
    database: str | Path, *, hypothesis_id: str | None = None
) -> dict[str, list[dict[str, Any]]]:
    """Read Hypothesis / Claim / Evidence rows through a read-only SQLite handle.

    Uses the project's shared policy ``backend.database.sqlite_policy``
    (``mode=ro`` + ``PRAGMA query_only=ON``). No write, no ORM session, no DDL.
    """
    from backend.database.sqlite_policy import connect_readonly

    connection = connect_readonly(database)
    try:
        sql = f"SELECT {', '.join(HYPOTHESIS_COLUMNS)} FROM hypotheses"
        params: tuple[Any, ...] = ()
        if hypothesis_id is not None:
            variants = _id_variants([hypothesis_id])
            marks = ", ".join("?" for _ in variants)
            sql += f" WHERE id IN ({marks})"
            params = tuple(variants)
        hypotheses = _rows(connection, sql, params)

        claim_ids: set[str] = set()
        evidence_ids: set[str] = set()
        for hyp in hypotheses:
            claim_ids.update(_json_list(hyp.get("claim_ids")))
            evidence_ids.update(_json_list(hyp.get("evidence_ids")))

        claims: list[dict[str, Any]] = []
        if claim_ids:
            ordered = sorted(set(_id_variants(claim_ids)))
            marks = ", ".join("?" for _ in ordered)
            claims = _rows(
                connection,
                f"SELECT {', '.join(CLAIM_COLUMNS)} FROM claims WHERE id IN ({marks})",
                ordered,
            )

        found_claim_ids = {str(c["id"]) for c in claims}
        wanted: set[str] = set(evidence_ids)
        evidence: list[dict[str, Any]] = []

        if found_claim_ids:
            ordered = sorted(set(_id_variants(found_claim_ids)))
            marks = ", ".join("?" for _ in ordered)
            evidence = _rows(
                connection,
                f"SELECT {', '.join(EVIDENCE_COLUMNS)} FROM evidence "
                f"WHERE claim_id IN ({marks})",
                ordered,
            )
            wanted.update(str(e["id"]) for e in evidence)

        missing = sorted(wanted - {str(e["id"]) for e in evidence})
        if missing:
            variants = sorted(set(_id_variants(missing)))
            marks = ", ".join("?" for _ in variants)
            evidence.extend(
                _rows(
                    connection,
                    f"SELECT {', '.join(EVIDENCE_COLUMNS)} FROM evidence WHERE id IN ({marks})",
                    variants,
                )
            )

        return {
            "hypotheses": hypotheses,
            "claims": claims,
            "evidence": sorted(evidence, key=lambda e: str(e["id"])),
        }
    finally:
        connection.close()


__all__ = [
    "ADAPTER_VERSION",
    "AMBIGUOUS",
    "AdapterResult",
    "CausalSpecification",
    "ClaimLink",
    "EDGE_TYPE",
    "ELIGIBLE_FOR_CAUSAL_MAPPING",
    "EligibilityResult",
    "EvidenceLink",
    "ELIGIBILITY_STATUSES",
    "EVIDENCE_COLUMNS",
    "HYPOTHESIS_COLUMNS",
    "CLAIM_COLUMNS",
    "RECORD_TIME_COLUMNS",
    "INCOMPLETE_CAUSAL_SPECIFICATION",
    "INSUFFICIENT_TEMPORAL_INFORMATION",
    "MISSING_REQUIRED_LINKS",
    "NOT_CAUSAL_HYPOTHESIS",
    "REL_CONTRADICTED_CLAIM",
    "REL_CONTRADICTORY_EVIDENCE",
    "REL_INSUFFICIENT_EVIDENCE",
    "REL_MISSING_REFERENCE",
    "REL_NOT_EVALUATED",
    "REL_NO_RELATION",
    "REL_SUPPORTED_CLAIM",
    "REL_UNKNOWN_RELATION",
    "UNKNOWN",
    "adapt_hypothesis",
    "adapt_records",
    "classify_eligibility",
    "load_records_readonly",
    "normalize_record_row",
    "parse_id_list",
    "summarize",
]


# Public alias: readers on other backends must not re-implement JSON-list parsing.
parse_id_list = _json_list
