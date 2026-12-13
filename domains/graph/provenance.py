"""Graph Provenance & Lineage helpers (WP-30.6).

Pure domain functions. No database mutation. No new ledger.
Reuses existing models/references. Unknown stays unknown (never fabricated).
"""

from __future__ import annotations

import hashlib
import json
from collections.abc import Iterable
from dataclasses import dataclass, field
from typing import Any

COMPLETENESS_STATUSES = ("COMPLETE", "PARTIAL", "UNKNOWN", "INVALID", "CONFLICTING")

INDEPENDENCE = ("INDEPENDENT", "SHARED_SOURCE", "DERIVED", "UNKNOWN")


@dataclass
class NodeProvenance:
    entity_id: str | None
    resolution_method: str | None = None  # exact/alias/fuzzy/none/unknown
    source_ids: list[str] = field(default_factory=list)
    observation_ids: list[str] = field(default_factory=list)
    event_ids: list[str] = field(default_factory=list)
    evidence_ids: list[str] = field(default_factory=list)
    completeness: str = "UNKNOWN"
    unknown_reasons: list[str] = field(default_factory=list)


@dataclass
class RelationProvenance:
    relation_id: str | None
    from_entity_id: str | None = None
    to_entity_id: str | None = None
    relation_type: str | None = None
    source_ids: list[str] = field(default_factory=list)
    claim_ids: list[str] = field(default_factory=list)
    evidence_ids: list[str] = field(default_factory=list)
    event_ids: list[str] = field(default_factory=list)
    extraction_method: str | None = None
    completeness: str = "UNKNOWN"
    unknown_reasons: list[str] = field(default_factory=list)


def _ids(objs: Iterable[Any], attr: str = "id") -> list[str]:
    out = []
    for o in objs or []:
        v = getattr(o, attr, None) if not isinstance(o, dict) else o.get(attr)
        if v is not None:
            out.append(str(v))
    return out


def classify_independence(source_ids: list[str], shared_origin_ids: list[str] | None = None) -> str:
    """Classify source independence. Unknown stays unknown."""
    if not source_ids:
        return "UNKNOWN"
    if shared_origin_ids and len(set(shared_origin_ids)) < len(source_ids):
        return "SHARED_SOURCE"
    if len(set(source_ids)) == 1 and len(source_ids) > 1:
        # same source repeated -> not independent
        return "SHARED_SOURCE"
    if len(set(source_ids)) >= 2:
        return "INDEPENDENT"
    return "UNKNOWN"


def node_provenance(
    entity: Any,
    *,
    resolution_method: str | None = None,
    sources: Iterable[Any] = (),
    observations: Iterable[Any] = (),
    events: Iterable[Any] = (),
    evidence: Iterable[Any] = (),
) -> NodeProvenance:
    np_ = NodeProvenance(
        entity_id=str(getattr(entity, "id", None)) if entity is not None else None,
        resolution_method=resolution_method,
        source_ids=_ids(sources),
        observation_ids=_ids(observations),
        event_ids=_ids(events),
        evidence_ids=_ids(evidence),
    )
    # completeness
    reasons = []
    if not np_.source_ids and not np_.observation_ids and not np_.event_ids and not np_.evidence_ids:
        np_.completeness = "UNKNOWN"
        reasons.append("no_provenance_refs")
    elif np_.resolution_method in (None, "fuzzy", "ambiguous"):
        np_.completeness = "PARTIAL"
        reasons.append("resolution_not_definitive")
    else:
        # has at least one ref
        if np_.source_ids or np_.observation_ids or np_.event_ids or np_.evidence_ids:
            np_.completeness = "PARTIAL" if not (np_.source_ids and (np_.observation_ids or np_.event_ids)) else "COMPLETE"
        else:
            np_.completeness = "UNKNOWN"
    np_.unknown_reasons = reasons
    # fuzzy never gets definitive completeness
    if resolution_method == "fuzzy":
        np_.completeness = "PARTIAL"
        if "fuzzy_not_definitive" not in np_.unknown_reasons:
            np_.unknown_reasons.append("fuzzy_not_definitive")
    return np_


def relation_provenance(
    relation: Any,
    *,
    sources: Iterable[Any] = (),
    claims: Iterable[Any] = (),
    evidence: Iterable[Any] = (),
    events: Iterable[Any] = (),
    extraction_method: str | None = None,
) -> RelationProvenance:
    rp = RelationProvenance(
        relation_id=str(getattr(relation, "id", None)) if relation is not None else None,
        from_entity_id=str(getattr(relation, "from_entity_id", None)) if relation is not None else None,
        to_entity_id=str(getattr(relation, "to_entity_id", None)) if relation is not None else None,
        relation_type=getattr(relation, "relation", None) if relation is not None else None,
        source_ids=_ids(sources),
        claim_ids=_ids(claims),
        evidence_ids=_ids(evidence),
        event_ids=_ids(events),
        extraction_method=extraction_method,
    )
    reasons = []
    if not rp.source_ids and not rp.claim_ids and not rp.evidence_ids and not rp.event_ids:
        rp.completeness = "UNKNOWN"
        reasons.append("no_provenance_refs")
    elif rp.evidence_ids and rp.source_ids:
        rp.completeness = "COMPLETE"
    else:
        rp.completeness = "PARTIAL"
        if not rp.evidence_ids:
            reasons.append("no_evidence")
        if not rp.source_ids:
            reasons.append("no_source")
    rp.unknown_reasons = reasons
    return rp


def canonical_digest(obj: Any) -> str:
    """Deterministic SHA-256 of canonical JSON. For tamper evidence."""
    canonical = json.dumps(obj, ensure_ascii=False, sort_keys=True, default=str)
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()


def provenance_status_from_refs(refs: dict[str, Any]) -> str:
    """Return a completeness status based on presence of refs."""
    if refs.get("invalid"):
        return "INVALID"
    if refs.get("conflicting"):
        return "CONFLICTING"
    present = [k for k, v in refs.items() if v]
    if not present:
        return "UNKNOWN"
    if len(present) >= 2:
        return "COMPLETE"
    return "PARTIAL"