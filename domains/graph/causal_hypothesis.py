"""Causal Hypothesis Graph — pure domain contract (WP-30.13).

This module defines and validates *hypotheses* about causal influence. It never
produces a proven causal relation, a causal effect, or a causal confidence.

Rules:
- A valid DAG means the hypothesis is structurally consistent, NOT that it is
  causally confirmed.
- Temporal precedence, association, co-occurrence, shared actors and supporting
  evidence are never converted into a causal claim.
- Unknown / missing / insufficient / contradictory / not-evaluated are distinct.
- Unknown times stay None. No ``now()`` fabrication.
- Evidence and provenance use existing project helpers; nothing is invented.

Pure functions and dataclasses only. No database, no migration, no I/O.
"""

from __future__ import annotations

import json
from collections.abc import Iterable
from dataclasses import dataclass, field
from datetime import datetime
from typing import Any

from domains.graph.provenance import canonical_digest, classify_independence
from domains.graph.temporal import _to_aware

CAUSAL_HYPOTHESIS_VERSION = "1.0"

# --- Epistemic levels (Stage 8 architecture §1). Level 7 is intentionally absent:
# it requires calibrated data and is out of scope for this pure-logic layer.
EPISTEMIC_OBSERVED_ASSOCIATION = "observed_association"
EPISTEMIC_TEMPORAL_PRECEDENCE = "temporal_precedence"
EPISTEMIC_CANDIDATE_MECHANISM = "candidate_mechanism"
EPISTEMIC_SUPPORTED_HYPOTHESIS = "supported_hypothesis"
EPISTEMIC_CONTRADICTED_HYPOTHESIS = "contradicted_hypothesis"
EPISTEMIC_UNRESOLVED = "unresolved_causal_relationship"

EPISTEMIC_LEVELS = (
    EPISTEMIC_OBSERVED_ASSOCIATION,
    EPISTEMIC_TEMPORAL_PRECEDENCE,
    EPISTEMIC_CANDIDATE_MECHANISM,
    EPISTEMIC_SUPPORTED_HYPOTHESIS,
    EPISTEMIC_CONTRADICTED_HYPOTHESIS,
    EPISTEMIC_UNRESOLVED,
)

# --- Variable roles.
ROLE_EXPOSURE = "exposure"
ROLE_OUTCOME = "outcome"
ROLE_CONFOUNDER = "confounder"
ROLE_MEDIATOR = "mediator"
ROLE_COLLIDER = "collider"
ROLE_CONTEXT = "context"

VARIABLE_ROLES = (
    ROLE_EXPOSURE,
    ROLE_OUTCOME,
    ROLE_CONFOUNDER,
    ROLE_MEDIATOR,
    ROLE_COLLIDER,
    ROLE_CONTEXT,
)

# --- Hypothesis edge type. Never a factual CAUSES relation.
EDGE_TYPE = "HYPOTHESIS_INFLUENCES"

# --- Evaluation statuses.
STATUS_STRUCTURALLY_VALID = "STRUCTURALLY_VALID"
STATUS_INVALID_STRUCTURE = "INVALID_STRUCTURE"
STATUS_INSUFFICIENT_EVIDENCE = "INSUFFICIENT_EVIDENCE"
STATUS_CONTRADICTORY_EVIDENCE = "CONTRADICTORY_EVIDENCE"
STATUS_INSUFFICIENT_TEMPORAL_INFO = "INSUFFICIENT_TEMPORAL_INFO"
STATUS_UNRESOLVED_ASSUMPTIONS = "UNRESOLVED_ASSUMPTIONS"
STATUS_UNKNOWN_SOURCE_INDEPENDENCE = "UNKNOWN_SOURCE_INDEPENDENCE"
STATUS_NOT_EVALUATED = "NOT_EVALUATED"

EVALUATION_STATUSES = (
    STATUS_STRUCTURALLY_VALID,
    STATUS_INVALID_STRUCTURE,
    STATUS_INSUFFICIENT_EVIDENCE,
    STATUS_CONTRADICTORY_EVIDENCE,
    STATUS_INSUFFICIENT_TEMPORAL_INFO,
    STATUS_UNRESOLVED_ASSUMPTIONS,
    STATUS_UNKNOWN_SOURCE_INDEPENDENCE,
    STATUS_NOT_EVALUATED,
)

DIRECTION_SUPPORTS = "supports"
DIRECTION_CONTRADICTS = "contradicts"
DIRECTION_CONTEXT = "context"
DIRECTION_UNKNOWN = "unknown"


# ---------------------------------------------------------------------------
# Domain types
# ---------------------------------------------------------------------------


@dataclass
class CausalQuestion:
    """The explicit causal question a hypothesis answers."""

    exposure: str | None
    outcome: str | None
    time_scope_from: datetime | None = None
    time_scope_to: datetime | None = None
    domain: str | None = None
    population: str | None = None


@dataclass
class CausalNode:
    variable_id: str
    role: str  # one of VARIABLE_ROLES
    label: str | None = None
    entity_id: str | None = None  # optional existing entity reference


@dataclass
class CausalEdge:
    from_variable: str
    to_variable: str
    edge_type: str = EDGE_TYPE
    sign: str = "unknown"  # positive/negative/conditional/unknown
    mechanism: str | None = None
    time_lag: str | None = None
    evidence_ids: list[str] = field(default_factory=list)


@dataclass
class EvidenceRef:
    evidence_id: str | None
    direction: str = DIRECTION_UNKNOWN
    claim_id: str | None = None
    source_id: str | None = None
    document_id: str | None = None


@dataclass
class Assumption:
    text: str
    resolved: bool = False


@dataclass
class AlternativeExplanation:
    text: str
    evidence_ids: list[str] = field(default_factory=list)


@dataclass
class FalsificationCondition:
    text: str
    observable: bool = True
    evidence_ids: list[str] = field(default_factory=list)


@dataclass
class TimeMetadata:
    """Five time dimensions kept separate. None means unknown, never now()."""

    valid_from: datetime | None = None
    valid_to: datetime | None = None
    transaction_time: datetime | None = None
    observation_time: datetime | None = None
    publication_time: datetime | None = None
    analysis_time: datetime | None = None


@dataclass
class CausalHypothesis:
    hypothesis_id: str | None
    question: CausalQuestion
    nodes: list[CausalNode] = field(default_factory=list)
    edges: list[CausalEdge] = field(default_factory=list)
    known_confounders: list[str] = field(default_factory=list)
    possible_confounders: list[str] = field(default_factory=list)
    assumptions: list[Assumption] = field(default_factory=list)
    data_limitations: list[str] = field(default_factory=list)
    identification_limitations: list[str] = field(default_factory=list)
    alternative_explanations: list[AlternativeExplanation] = field(default_factory=list)
    falsification_conditions: list[FalsificationCondition] = field(default_factory=list)
    evidence: list[EvidenceRef] = field(default_factory=list)
    time: TimeMetadata = field(default_factory=TimeMetadata)
    version: str = CAUSAL_HYPOTHESIS_VERSION


@dataclass
class DagValidation:
    valid: bool
    errors: list[str] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)


@dataclass
class HypothesisEvaluation:
    status: str
    epistemic_level: str | None
    structural: DagValidation
    reasons: list[str] = field(default_factory=list)
    supporting_evidence_ids: list[str] = field(default_factory=list)
    contradicting_evidence_ids: list[str] = field(default_factory=list)
    independence: str = "UNKNOWN"
    canonically_valid: bool = False  # STRUCTURALLY_VALID, never CAUSALLY_CONFIRMED
    digest: str | None = None


# ---------------------------------------------------------------------------
# Validation
# ---------------------------------------------------------------------------


def validate_question(question: CausalQuestion) -> list[str]:
    """Return reasons the question is invalid. Empty means valid."""
    reasons: list[str] = []
    if not (question.exposure or "").strip():
        reasons.append("missing_exposure")
    if not (question.outcome or "").strip():
        reasons.append("missing_outcome")
    if question.time_scope_from is None and question.time_scope_to is None:
        reasons.append("missing_time_scope")
    if (question.time_scope_from is not None and question.time_scope_to is not None
            and question.time_scope_to < question.time_scope_from):
        reasons.append("invalid_time_scope")
    return reasons


def validate_nodes(nodes: Iterable[CausalNode]) -> list[str]:
    errors: list[str] = []
    seen: set[str] = set()
    for node in nodes:
        if not (node.variable_id or "").strip():
            errors.append("node_missing_id")
            continue
        if node.variable_id in seen:
            errors.append(f"duplicate_node:{node.variable_id}")
        seen.add(node.variable_id)
        if node.role not in VARIABLE_ROLES:
            errors.append(f"invalid_role:{node.variable_id}:{node.role}")
    return errors


def validate_dag(hypothesis: CausalHypothesis) -> DagValidation:
    """Validate graph structure only. A valid DAG is NOT causal proof."""
    errors: list[str] = list(validate_nodes(hypothesis.nodes))
    warnings: list[str] = []
    node_ids = {n.variable_id for n in hypothesis.nodes if n.variable_id}
    edge_keys: set[tuple[str, str, str]] = set()

    for edge in hypothesis.edges:
        if not edge.from_variable or not edge.to_variable:
            errors.append("edge_missing_endpoint")
            continue
        if edge.from_variable not in node_ids:
            errors.append(f"missing_endpoint:{edge.from_variable}")
        if edge.to_variable not in node_ids:
            errors.append(f"missing_endpoint:{edge.to_variable}")
        if edge.from_variable == edge.to_variable:
            errors.append(f"self_loop:{edge.from_variable}")
        if edge.edge_type != EDGE_TYPE:
            # Only hypothesis-typed edges are accepted in this graph.
            errors.append(f"invalid_edge_type:{edge.edge_type}")
        key = (edge.from_variable, edge.to_variable, edge.edge_type)
        if key in edge_keys:
            errors.append(f"duplicate_edge:{edge.from_variable}->{edge.to_variable}")
        edge_keys.add(key)
        # Same pair in the opposite direction is not a cycle but is ambiguous as
        # a causal hypothesis; keep it visible, do not silently resolve it.
        if (edge.to_variable, edge.from_variable, edge.edge_type) in edge_keys:
            warnings.append(f"bidirectional_edge:{edge.from_variable}<->{edge.to_variable}")

    # Cycle detection (directed). Self-loops already reported.
    adjacency: dict[str, list[str]] = {n: [] for n in node_ids}
    for edge in hypothesis.edges:
        if edge.from_variable in adjacency and edge.to_variable in node_ids:
            adjacency[edge.from_variable].append(edge.to_variable)

    WHITE, GRAY, BLACK = 0, 1, 2
    color = {n: WHITE for n in node_ids}

    def _dfs(node: str, stack: list[str]) -> list[str] | None:
        color[node] = GRAY
        stack.append(node)
        for nxt in adjacency[node]:
            if color.get(nxt) == GRAY:
                start = stack.index(nxt)
                return stack[start:] + [nxt]
            if color.get(nxt) == WHITE:
                found = _dfs(nxt, stack)
                if found:
                    return found
        stack.pop()
        color[node] = BLACK
        return None

    for node in sorted(node_ids):
        if color[node] == WHITE:
            cycle = _dfs(node, [])
            if cycle:
                errors.append("cycle:" + "->".join(cycle))
                break

    return DagValidation(valid=not errors, errors=errors, warnings=warnings)


# ---------------------------------------------------------------------------
# Temporal safety
# ---------------------------------------------------------------------------


def temporal_precedence(a: Any, b: Any) -> str:
    """Return PRECEDED / FOLLOWED / CONCURRENT / UNKNOWN for a relative to b.

    This never returns a causal verdict. Unknown times stay UNKNOWN.
    """
    ta, tb = _to_aware(a), _to_aware(b)
    if ta is None or tb is None:
        return "UNKNOWN"
    if ta < tb:
        return "PRECEDED"
    if ta > tb:
        return "FOLLOWED"
    return "CONCURRENT"


def time_dimensions_complete(time: TimeMetadata) -> list[str]:
    """List which time dimensions are missing. Missing is not 'now'."""
    missing: list[str] = []
    if time.valid_from is None and time.valid_to is None:
        missing.append("valid_time")
    if time.transaction_time is None:
        missing.append("transaction_time")
    if time.observation_time is None:
        missing.append("observation_time")
    if time.publication_time is None:
        missing.append("publication_time")
    if time.analysis_time is None:
        missing.append("analysis_time")
    return missing


def classify_epistemic_level(
    *,
    supports: int,
    contradicts: int,
    mechanism: str | None,
    temporal_precedence_known: bool,
) -> str:
    """Classify into Stage 8 epistemic levels, capped below calibrated model.

    No level is assigned when there is no evidence at all.
    """
    if contradicts > 0 and contradicts >= supports:
        return EPISTEMIC_CONTRADICTED_HYPOTHESIS
    if supports > 0 and contradicts == 0:
        if (mechanism or "").strip():
            return EPISTEMIC_SUPPORTED_HYPOTHESIS
        return EPISTEMIC_CANDIDATE_MECHANISM
    if temporal_precedence_known:
        return EPISTEMIC_TEMPORAL_PRECEDENCE
    if supports > 0:
        return EPISTEMIC_OBSERVED_ASSOCIATION
    return EPISTEMIC_UNRESOLVED


# ---------------------------------------------------------------------------
# Evaluation
# ---------------------------------------------------------------------------


def evaluate_hypothesis(hypothesis: CausalHypothesis) -> HypothesisEvaluation:
    """Evaluate structure, evidence, time and assumptions.

    Never returns a causal confirmation or an effect estimate.
    """
    structural = validate_dag(hypothesis)
    reasons: list[str] = []

    question_reasons = validate_question(hypothesis.question)
    reasons.extend(question_reasons)

    supporting = [e.evidence_id for e in hypothesis.evidence
                  if e.direction == DIRECTION_SUPPORTS and e.evidence_id]
    contradicting = [e.evidence_id for e in hypothesis.evidence
                     if e.direction == DIRECTION_CONTRADICTS and e.evidence_id]
    unknown_ev = [e.evidence_id for e in hypothesis.evidence
                  if e.direction == DIRECTION_UNKNOWN and e.evidence_id]

    # Evidence reference integrity.
    for e in hypothesis.evidence:
        if not (e.evidence_id or "").strip():
            reasons.append("evidence_missing_id")

    # Source independence — never assumed.
    source_ids = [e.source_id for e in hypothesis.evidence if e.source_id]
    independence = classify_independence([str(s) for s in source_ids])

    time_missing = time_dimensions_complete(hypothesis.time)
    unresolved_assumptions = [a.text for a in hypothesis.assumptions if not a.resolved]
    unresolved_confounders = list(hypothesis.possible_confounders)

    mechanism = None
    for edge in hypothesis.edges:
        if (edge.mechanism or "").strip():
            mechanism = edge.mechanism
            break

    # Temporal precedence is informational only.
    precedence_known = hypothesis.time.valid_from is not None or hypothesis.time.valid_to is not None

    level = classify_epistemic_level(
        supports=len(supporting),
        contradicts=len(contradicting),
        mechanism=mechanism,
        temporal_precedence_known=precedence_known and not supporting,
    )

    # Status precedence: structure first, then safety/uncertainty buckets.
    if not structural.valid or question_reasons:
        status = STATUS_INVALID_STRUCTURE
    elif supporting and contradicting:
        status = STATUS_CONTRADICTORY_EVIDENCE
        reasons.append("contradictory_evidence_present")
    elif not hypothesis.evidence and not unknown_ev:
        status = STATUS_INSUFFICIENT_EVIDENCE
        reasons.append("no_evidence")
    elif not supporting and not contradicting:
        status = STATUS_INSUFFICIENT_EVIDENCE
        reasons.append("unknown_evidence_direction")
    elif not supporting:
        status = STATUS_INSUFFICIENT_EVIDENCE
        reasons.append("no_supporting_evidence")
    elif time_missing:
        status = STATUS_INSUFFICIENT_TEMPORAL_INFO
        reasons.extend(f"missing_time:{m}" for m in time_missing)
    elif unresolved_assumptions:
        status = STATUS_UNRESOLVED_ASSUMPTIONS
        reasons.extend(f"unresolved_assumption:{a}" for a in unresolved_assumptions)
    elif unresolved_confounders:
        status = STATUS_UNRESOLVED_ASSUMPTIONS
        reasons.extend(f"possible_confounder:{c}" for c in unresolved_confounders)
    elif independence != "INDEPENDENT":
        status = STATUS_UNKNOWN_SOURCE_INDEPENDENCE
        reasons.append(f"source_independence:{independence}")
    else:
        status = STATUS_STRUCTURALLY_VALID

    digest_input = canonical_payload(hypothesis)
    digest = canonical_digest(digest_input)

    return HypothesisEvaluation(
        status=status,
        epistemic_level=level,
        structural=structural,
        reasons=sorted(set(reasons)),
        supporting_evidence_ids=sorted(supporting),
        contradicting_evidence_ids=sorted(contradicting),
        independence=independence,
        canonically_valid=(status == STATUS_STRUCTURALLY_VALID),
        digest=digest,
    )


# ---------------------------------------------------------------------------
# Canonicalization
# ---------------------------------------------------------------------------


def canonical_payload(hypothesis: CausalHypothesis) -> dict:
    """Deterministic, order-independent payload. Keeps unknown and conflicts."""
    payload = {
        "version": hypothesis.version,
        "hypothesis_id": hypothesis.hypothesis_id,
        "question": {
            "exposure": hypothesis.question.exposure,
            "outcome": hypothesis.question.outcome,
            "time_scope_from": _iso(hypothesis.question.time_scope_from),
            "time_scope_to": _iso(hypothesis.question.time_scope_to),
            "domain": hypothesis.question.domain,
            "population": hypothesis.question.population,
        },
        "nodes": sorted(
            [
                {
                    "variable_id": n.variable_id,
                    "role": n.role,
                    "label": n.label,
                    "entity_id": n.entity_id,
                }
                for n in hypothesis.nodes
            ],
            key=lambda d: d["variable_id"],
        ),
        "edges": sorted(
            [
                {
                    "from": e.from_variable,
                    "to": e.to_variable,
                    "edge_type": e.edge_type,
                    "sign": e.sign,
                    "mechanism": e.mechanism,
                    "time_lag": e.time_lag,
                    "evidence_ids": sorted(str(x) for x in e.evidence_ids),
                }
                for e in hypothesis.edges
            ],
            key=lambda d: (d["from"], d["to"], d["edge_type"]),
        ),
        "known_confounders": sorted(hypothesis.known_confounders),
        "possible_confounders": sorted(hypothesis.possible_confounders),
        "assumptions": sorted(
            [{"text": a.text, "resolved": a.resolved} for a in hypothesis.assumptions],
            key=lambda d: d["text"],
        ),
        "data_limitations": sorted(hypothesis.data_limitations),
        "identification_limitations": sorted(hypothesis.identification_limitations),
        "alternative_explanations": sorted(
            [
                {"text": a.text, "evidence_ids": sorted(str(x) for x in a.evidence_ids)}
                for a in hypothesis.alternative_explanations
            ],
            key=lambda d: d["text"],
        ),
        "falsification_conditions": sorted(
            [
                {
                    "text": f.text,
                    "observable": f.observable,
                    "evidence_ids": sorted(str(x) for x in f.evidence_ids),
                }
                for f in hypothesis.falsification_conditions
            ],
            key=lambda d: d["text"],
        ),
        "evidence": sorted(
            [
                {
                    "evidence_id": e.evidence_id,
                    "direction": e.direction,
                    "claim_id": e.claim_id,
                    "source_id": e.source_id,
                    "document_id": e.document_id,
                }
                for e in hypothesis.evidence
            ],
            key=lambda d: (str(d["evidence_id"]), d["direction"]),
        ),
        "time": {
            "valid_from": _iso(hypothesis.time.valid_from),
            "valid_to": _iso(hypothesis.time.valid_to),
            "transaction_time": _iso(hypothesis.time.transaction_time),
            "observation_time": _iso(hypothesis.time.observation_time),
            "publication_time": _iso(hypothesis.time.publication_time),
            "analysis_time": _iso(hypothesis.time.analysis_time),
        },
    }
    return payload


def hypothesis_digest(hypothesis: CausalHypothesis) -> str:
    return canonical_digest(canonical_payload(hypothesis))


def _iso(dt: datetime | None) -> str | None:
    if dt is None:
        return None
    aware = _to_aware(dt)
    return aware.isoformat() if aware is not None else None


def to_json(hypothesis: CausalHypothesis) -> str:
    """Canonical JSON string for storage/audit. No secret or fabricated data."""
    return json.dumps(canonical_payload(hypothesis), ensure_ascii=False, sort_keys=True)
