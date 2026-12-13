"""Persistence preflight for the Causal Specification contract (WP-30.15 / Track B).

Pure module. It imports no engine, opens no connection and executes no DDL.
It only *describes* the persistence options, the recommended contract, the
migration preflight and the owner authorization matrix, so a decision can be
reviewed before anything touches a schema.

Hard rules encoded here:

- The recommendation is not an authorization. ``EXECUTION_AUTHORIZED`` is False.
- Every option is additive. No option drops, renames or rewrites a column.
- No option requires a backfill. A missing specification stays missing.
- A stored specification is immutable and versioned; correction means a new
  version that points at the version it supersedes.
- Free text (``title`` / ``statement``) is never a specification source.
"""

from __future__ import annotations

import re
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from datetime import datetime
from typing import Any

PREFLIGHT_VERSION = "1.0"

# --- Decision state. A recommendation is never an execution. ------------------
RECOMMENDED_ONLY = "RECOMMENDED_ONLY"
EXECUTION_AUTHORIZED = False

# --- Option identifiers ------------------------------------------------------
OPTION_A_COLUMNS_ON_HYPOTHESES = "OPTION_A_COLUMNS_ON_HYPOTHESES"
OPTION_B_VERSIONED_TABLE = "OPTION_B_VERSIONED_TABLE"
OPTION_C_JSON_DOCUMENT = "OPTION_C_JSON_DOCUMENT"

# --- Contract statuses -------------------------------------------------------
SPEC_STATUS_PROPOSED = "PROPOSED"
SPEC_STATUS_ACCEPTED = "ACCEPTED"
SPEC_STATUS_SUPERSEDED = "SUPERSEDED"
SPEC_STATUS_RETIRED = "RETIRED"

SPEC_STATUSES = (
    SPEC_STATUS_PROPOSED,
    SPEC_STATUS_ACCEPTED,
    SPEC_STATUS_SUPERSEDED,
    SPEC_STATUS_RETIRED,
)

# --- Validation problem codes ------------------------------------------------
PROBLEM_MISSING_FIELD = "MISSING_FIELD"
PROBLEM_BAD_ID = "BAD_ID"
PROBLEM_BAD_TIME_SCOPE = "BAD_TIME_SCOPE"
PROBLEM_EXPOSURE_EQUALS_OUTCOME = "EXPOSURE_EQUALS_OUTCOME"
PROBLEM_BAD_STATUS = "BAD_STATUS"
PROBLEM_BAD_VERSION = "BAD_VERSION"
PROBLEM_SELF_SUPERSEDES = "SELF_SUPERSEDES"
PROBLEM_FORBIDDEN_SOURCE = "FORBIDDEN_SOURCE"
PROBLEM_UNKNOWN_FIELD = "UNKNOWN_FIELD"

UUID_RE = re.compile(
    r"^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$",
    re.IGNORECASE,
)

# Fields that must be present (non-empty) in a stored specification.
REQUIRED_FIELDS = (
    "specification_id",
    "hypothesis_id",
    "exposure",
    "outcome",
    "time_scope_from",
    "time_scope_to",
    "domain",
    "variables",
    "spec_version",
    "status",
)

# A specification must never be derived from these free-text columns.
FORBIDDEN_SOURCE_FIELDS = ("title", "statement", "claim_snapshot")

CONTRACT_FIELDS = (
    "specification_id",
    "hypothesis_id",
    "exposure",
    "outcome",
    "time_scope_from",
    "time_scope_to",
    "population",
    "domain",
    "variables",
    "edges",
    "assumptions",
    "possible_confounders",
    "observation_time",
    "analysis_time",
    "spec_version",
    "supersedes_id",
    "status",
    "source_kind",
    "author_id",
    "created_at",
    "content_digest",
)


# ---------------------------------------------------------------------------
# Options
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class PersistenceOption:
    """One candidate way to persist a causal specification."""

    option_id: str
    name: str
    summary: str
    schema_change: str
    versioned: bool
    immutable: bool
    columns_typed: bool
    backfill_required: bool
    strengths: tuple[str, ...] = ()
    weaknesses: tuple[str, ...] = ()


PERSISTENCE_OPTIONS: tuple[PersistenceOption, ...] = (
    PersistenceOption(
        option_id=OPTION_A_COLUMNS_ON_HYPOTHESES,
        name="Add specification columns to hypotheses",
        summary=(
            "Add exposure, outcome, time_scope_from, time_scope_to, spec_version "
            "to the existing hypotheses table."
        ),
        schema_change="ALTER TABLE hypotheses ADD COLUMN ... (nullable, additive)",
        versioned=False,
        immutable=False,
        columns_typed=True,
        backfill_required=False,
        strengths=(
            "no new table",
            "one join to reach the hypothesis",
        ),
        weaknesses=(
            "one row can hold only the current specification",
            "an update rewrites the previous specification in place",
            "no history and no supersedes chain",
            "widens a mature, heavily used table",
        ),
    ),
    PersistenceOption(
        option_id=OPTION_B_VERSIONED_TABLE,
        name="New append-only versioned specification table",
        summary=(
            "Create causal_specifications, one immutable row per specification "
            "version, with supersedes_id and content_digest."
        ),
        schema_change="CREATE TABLE causal_specifications (...), additive only",
        versioned=True,
        immutable=True,
        columns_typed=True,
        backfill_required=False,
        strengths=(
            "full version history",
            "immutable rows; a correction is a new version",
            "typed columns and foreign key to hypotheses",
            "no change to existing tables",
            "safe rollback: drop the new table only",
        ),
        weaknesses=(
            "one more table and one more read path",
            "the supersedes chain must be validated by the writer",
        ),
    ),
    PersistenceOption(
        option_id=OPTION_C_JSON_DOCUMENT,
        name="Single JSON document table",
        summary=(
            "Create one table with hypothesis_id, version and a JSON specification "
            "document."
        ),
        schema_change="CREATE TABLE causal_spec_documents (...), additive only",
        versioned=True,
        immutable=True,
        columns_typed=False,
        backfill_required=False,
        strengths=(
            "flexible document shape",
            "one table",
        ),
        weaknesses=(
            "no column-level integrity for exposure / outcome",
            "time scope types are not enforced by the database",
            "validation depends on caller code",
            "query and index options are weaker",
        ),
    ),
)

# Criteria used for the comparison table. Weights sum to 1.0.
COMPARISON_CRITERIA: tuple[tuple[str, float], ...] = (
    ("additive_only", 0.15),
    ("version_history", 0.25),
    ("immutability", 0.20),
    ("typed_columns", 0.15),
    ("no_backfill", 0.10),
    ("rollback_safety", 0.15),
)

# Scores are review inputs, not measurements: each is 0.0 / 0.5 / 1.0.
OPTION_SCORES: Mapping[str, Mapping[str, float]] = {
    OPTION_A_COLUMNS_ON_HYPOTHESES: {
        "additive_only": 0.5,
        "version_history": 0.0,
        "immutability": 0.0,
        "typed_columns": 1.0,
        "no_backfill": 1.0,
        "rollback_safety": 0.5,
    },
    OPTION_B_VERSIONED_TABLE: {
        "additive_only": 1.0,
        "version_history": 1.0,
        "immutability": 1.0,
        "typed_columns": 1.0,
        "no_backfill": 1.0,
        "rollback_safety": 1.0,
    },
    OPTION_C_JSON_DOCUMENT: {
        "additive_only": 1.0,
        "version_history": 1.0,
        "immutability": 1.0,
        "typed_columns": 0.0,
        "no_backfill": 1.0,
        "rollback_safety": 1.0,
    },
}

RECOMMENDED_OPTION = OPTION_B_VERSIONED_TABLE


def option_by_id(option_id: str) -> PersistenceOption:
    for option in PERSISTENCE_OPTIONS:
        if option.option_id == option_id:
            return option
    raise KeyError(f"unknown persistence option: {option_id}")


def score_option(option_id: str) -> float:
    """Weighted score in 0..1. A review input, not a benchmark."""
    scores = OPTION_SCORES[option_id]
    total = sum(weight for _, weight in COMPARISON_CRITERIA)
    return round(sum(scores[name] * weight for name, weight in COMPARISON_CRITERIA) / total, 4)


def rank_options() -> list[tuple[str, float]]:
    """Highest score first; ties keep declaration order (stable sort)."""
    ranked = [(option.option_id, score_option(option.option_id)) for option in PERSISTENCE_OPTIONS]
    return sorted(ranked, key=lambda item: item[1], reverse=True)


@dataclass(frozen=True)
class OptionDecision:
    recommended: str
    ranking: tuple[tuple[str, float], ...]
    rationale: tuple[str, ...]
    state: str = RECOMMENDED_ONLY
    execution_authorized: bool = EXECUTION_AUTHORIZED


def recommend() -> OptionDecision:
    """Return the recommendation. It never authorizes a schema change."""
    ranking = tuple(rank_options())
    if ranking[0][0] != RECOMMENDED_OPTION:
        raise AssertionError("scores and the declared recommendation disagree")
    return OptionDecision(
        recommended=RECOMMENDED_OPTION,
        ranking=ranking,
        rationale=(
            "it keeps every existing table untouched (additive only)",
            "each specification version is immutable and addressable",
            "a correction adds a version instead of rewriting history",
            "exposure, outcome and time scope stay typed columns",
            "no backfill is needed; a missing specification stays missing",
            "rollback is a single drop of the new table",
        ),
    )


# ---------------------------------------------------------------------------
# Contract
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class CausalSpecificationRecord:
    """Logical record of one stored specification version (no database here)."""

    specification_id: str
    hypothesis_id: str
    exposure: str
    outcome: str
    time_scope_from: str
    time_scope_to: str
    domain: str
    variables: tuple[str, ...]
    spec_version: int
    status: str = SPEC_STATUS_PROPOSED
    population: str | None = None
    edges: tuple[tuple[str, str], ...] = ()
    assumptions: tuple[str, ...] = ()
    possible_confounders: tuple[str, ...] = ()
    observation_time: str | None = None
    analysis_time: str | None = None
    supersedes_id: str | None = None
    source_kind: str = "explicit_caller"
    author_id: str | None = None
    created_at: str | None = None
    content_digest: str | None = None

    def to_row(self) -> dict[str, Any]:
        """Plain dict in contract field order (columns of the future table)."""
        row = {name: getattr(self, name) for name in CONTRACT_FIELDS}
        row["variables"] = list(self.variables)
        row["edges"] = [list(edge) for edge in self.edges]
        row["assumptions"] = list(self.assumptions)
        row["possible_confounders"] = list(self.possible_confounders)
        return row


def _blank(value: Any) -> bool:
    if value is None:
        return True
    if isinstance(value, str):
        return not value.strip()
    if isinstance(value, Sequence):
        return len(value) == 0
    return False


def validate_specification_record(record: Any) -> list[str]:
    """Fail-closed validation. Returns sorted problem codes; empty means valid."""
    problems: set[str] = set()

    if not isinstance(record, CausalSpecificationRecord):
        return [PROBLEM_MISSING_FIELD]

    for name in REQUIRED_FIELDS:
        if _blank(getattr(record, name)):
            problems.add(f"{PROBLEM_MISSING_FIELD}:{name}")

    for name in ("specification_id", "hypothesis_id", "supersedes_id"):
        value = getattr(record, name)
        if value is not None and not UUID_RE.match(str(value)):
            problems.add(f"{PROBLEM_BAD_ID}:{name}")

    if record.status not in SPEC_STATUSES:
        problems.add(PROBLEM_BAD_STATUS)
    if not isinstance(record.spec_version, int) or record.spec_version < 1:
        problems.add(PROBLEM_BAD_VERSION)
    if record.supersedes_id is not None and record.supersedes_id == record.specification_id:
        problems.add(PROBLEM_SELF_SUPERSEDES)
    if record.exposure.strip().lower() == record.outcome.strip().lower():
        problems.add(PROBLEM_EXPOSURE_EQUALS_OUTCOME)

    if not problems:
        started = _parse(record.time_scope_from)
        ended = _parse(record.time_scope_to)
        if started is None or ended is None or ended <= started:
            problems.add(PROBLEM_BAD_TIME_SCOPE)

    if (record.source_kind or "").strip().lower() in FORBIDDEN_SOURCE_FIELDS:
        problems.add(PROBLEM_FORBIDDEN_SOURCE)

    return sorted(problems)


def _parse(value: Any) -> datetime | None:
    if not isinstance(value, str) or not value.strip():
        return None
    text = value.strip()
    if text.endswith("Z"):
        text = text[:-1] + "+00:00"
    try:
        return datetime.fromisoformat(text)
    except ValueError:
        return None


def row_to_record(row: Mapping[str, Any]) -> CausalSpecificationRecord:
    """Build a record from a mapping. Unknown keys are refused, never dropped."""
    unknown = sorted(set(row) - set(CONTRACT_FIELDS))
    if unknown:
        raise ValueError(f"{PROBLEM_UNKNOWN_FIELD}: {', '.join(unknown)}")
    data = dict(row)
    data["variables"] = tuple(data.get("variables") or ())
    data["edges"] = tuple(tuple(edge) for edge in (data.get("edges") or ()))
    data["assumptions"] = tuple(data.get("assumptions") or ())
    data["possible_confounders"] = tuple(data.get("possible_confounders") or ())
    return CausalSpecificationRecord(**data)


# ---------------------------------------------------------------------------
# Schema and migration preflight (design only)
# ---------------------------------------------------------------------------

TABLE_NAME = "causal_specifications"

SCHEMA_DESIGN: tuple[tuple[str, str], ...] = (
    ("specification_id", "UUID PRIMARY KEY"),
    ("hypothesis_id", "UUID NOT NULL REFERENCES hypotheses(id) ON DELETE CASCADE"),
    ("spec_version", "INTEGER NOT NULL CHECK (spec_version >= 1)"),
    ("supersedes_id", "UUID NULL REFERENCES causal_specifications(specification_id)"),
    ("status", "VARCHAR(16) NOT NULL"),
    ("exposure", "VARCHAR(255) NOT NULL"),
    ("outcome", "VARCHAR(255) NOT NULL"),
    ("time_scope_from", "TIMESTAMPTZ NOT NULL"),
    ("time_scope_to", "TIMESTAMPTZ NOT NULL"),
    ("population", "VARCHAR(255) NULL"),
    ("domain", "VARCHAR(64) NOT NULL"),
    ("variables", "JSONB NOT NULL"),
    ("edges", "JSONB NOT NULL"),
    ("assumptions", "JSONB NOT NULL"),
    ("possible_confounders", "JSONB NOT NULL"),
    ("observation_time", "TIMESTAMPTZ NULL"),
    ("analysis_time", "TIMESTAMPTZ NULL"),
    ("source_kind", "VARCHAR(32) NOT NULL"),
    ("author_id", "VARCHAR(64) NULL"),
    ("created_at", "TIMESTAMPTZ NOT NULL DEFAULT now()"),
    ("content_digest", "CHAR(64) NOT NULL"),
)

CONSTRAINTS_DESIGN: tuple[str, ...] = (
    "UNIQUE (hypothesis_id, spec_version)",
    "CHECK (time_scope_to > time_scope_from)",
    "CHECK (supersedes_id IS NULL OR supersedes_id <> specification_id)",
    "CHECK (status IN ('PROPOSED', 'ACCEPTED', 'SUPERSEDED', 'RETIRED'))",
    "INDEX (hypothesis_id, status)",
)


@dataclass(frozen=True)
class MigrationPreflight:
    """A plan, not an action. Nothing here has run or may run unapproved."""

    option_id: str
    table_name: str
    ddl_statements: tuple[str, ...]
    constraints: tuple[str, ...]
    requires_backfill: bool = False
    mutates_existing_table: bool = False
    destructive: bool = False
    reversible: bool = True
    rollback_statement: str = ""
    owner_authorized: bool = False
    ddl_executed: bool = False
    blocking_reasons: tuple[str, ...] = ()
    state: str = RECOMMENDED_ONLY

    @property
    def ready_to_execute(self) -> bool:
        """False by design until an owner authorizes and a reviewer signs off."""
        return bool(self.owner_authorized) and not self.blocking_reasons and not self.ddl_executed

    def to_audit_dict(self) -> dict[str, Any]:
        return {
            "preflight_version": PREFLIGHT_VERSION,
            "option_id": self.option_id,
            "table_name": self.table_name,
            "statement_count": len(self.ddl_statements),
            "requires_backfill": self.requires_backfill,
            "mutates_existing_table": self.mutates_existing_table,
            "destructive": self.destructive,
            "reversible": self.reversible,
            "owner_authorized": self.owner_authorized,
            "ddl_executed": self.ddl_executed,
            "blocking_reasons": sorted(self.blocking_reasons),
            "ready_to_execute": self.ready_to_execute,
            "state": self.state,
        }


def build_migration_preflight(
    option_id: str = RECOMMENDED_OPTION,
    *,
    owner_authorized: bool = False,
) -> MigrationPreflight:
    """Design-only preflight for one option. Executes nothing."""
    option = option_by_id(option_id)
    create = (
        f"CREATE TABLE {TABLE_NAME} (\n  "
        + ",\n  ".join(f"{name} {kind}" for name, kind in SCHEMA_DESIGN)
        + "\n)"
    ) if option_id == RECOMMENDED_OPTION else (
        f"-- design sketch only for {option.name}: {option.schema_change}"
    )
    blocking: list[str] = ["owner_authorization_pending", "review_signoff_pending"]
    if option_id != RECOMMENDED_OPTION:
        blocking.append("option_not_recommended")
    return MigrationPreflight(
        option_id=option_id,
        table_name=TABLE_NAME if option_id == RECOMMENDED_OPTION else "",
        ddl_statements=(create,),
        constraints=CONSTRAINTS_DESIGN if option_id == RECOMMENDED_OPTION else (),
        requires_backfill=option.backfill_required,
        mutates_existing_table=option_id == OPTION_A_COLUMNS_ON_HYPOTHESES,
        destructive=False,
        reversible=True,
        rollback_statement=(
            f"DROP TABLE {TABLE_NAME}" if option_id == RECOMMENDED_OPTION else ""
        ),
        owner_authorized=owner_authorized,
        blocking_reasons=tuple(blocking),
    )


# ---------------------------------------------------------------------------
# Owner authorization matrix (independent of the recommendation)
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class AuthorizationRow:
    decision: str
    owner_role: str
    must_approve: str
    required_evidence: str
    status: str = "PENDING"

    @property
    def is_granted(self) -> bool:
        return self.status == "GRANTED"


AUTHORIZATION_MATRIX: tuple[AuthorizationRow, ...] = (
    AuthorizationRow(
        decision="accept the persistence option",
        owner_role="Data Platform Owner",
        must_approve="one owner",
        required_evidence="WP-30.15 report section 9 and this preflight",
    ),
    AuthorizationRow(
        decision="approve the schema change",
        owner_role="Database Owner",
        must_approve="one owner plus one reviewer",
        required_evidence="schema design, constraint list, rollback statement",
    ),
    AuthorizationRow(
        decision="execute the migration",
        owner_role="Release Manager",
        must_approve="one owner, on a staging database first",
        required_evidence="staging run log and before/after schema diff",
    ),
    AuthorizationRow(
        decision="backfill specifications",
        owner_role="Domain Owner (causal)",
        must_approve="not applicable",
        required_evidence="no backfill is planned; a missing spec stays missing",
        status="NOT_REQUIRED",
    ),
    AuthorizationRow(
        decision="write path for specifications",
        owner_role="Application Owner",
        must_approve="one owner",
        required_evidence="immutability test and digest test",
    ),
    AuthorizationRow(
        decision="use production read-only credentials",
        owner_role="Security Owner",
        must_approve="one owner",
        required_evidence="read-only proof from WP-30.15 Track A",
    ),
    AuthorizationRow(
        decision="publish the report",
        owner_role="Program Owner",
        must_approve="one owner",
        required_evidence="complete report with verdict and open findings",
    ),
)

PENDING_DECISIONS = tuple(row.decision for row in AUTHORIZATION_MATRIX if not row.is_granted)
GRANTED_DECISIONS = tuple(row.decision for row in AUTHORIZATION_MATRIX if row.is_granted)


def authorization_gaps() -> list[str]:
    """Decisions still pending that block a schema change (informational)."""
    blocking = {
        "approve the schema change",
        "execute the migration",
        "accept the persistence option",
    }
    return [row.decision for row in AUTHORIZATION_MATRIX if row.decision in blocking and not row.is_granted]


# ---------------------------------------------------------------------------
# Verdict
# ---------------------------------------------------------------------------

SPEC_PERSISTENCE_PREFLIGHT_READY = "SPEC_PERSISTENCE_PREFLIGHT_READY"
SPEC_PERSISTENCE_BLOCKED = "SPEC_PERSISTENCE_BLOCKED"


@dataclass(frozen=True)
class PreflightVerdict:
    verdict: str
    recommended_option: str
    reasons: list[str] = field(default_factory=list)
    execution_authorized: bool = EXECUTION_AUTHORIZED

    @property
    def blocked(self) -> bool:
        return self.verdict == SPEC_PERSISTENCE_BLOCKED


def preflight_verdict(
    option_id: str = RECOMMENDED_OPTION, *, owner_authorized: bool = False
) -> PreflightVerdict:
    plan = build_migration_preflight(option_id, owner_authorized=owner_authorized)
    reasons = sorted(set(plan.blocking_reasons))
    return PreflightVerdict(
        verdict=SPEC_PERSISTENCE_PREFLIGHT_READY,
        recommended_option=option_id,
        reasons=reasons,
        execution_authorized=EXECUTION_AUTHORIZED,
    )


__all__ = [
    "AUTHORIZATION_MATRIX",
    "AuthorizationRow",
    "CONSTRAINTS_DESIGN",
    "CONTRACT_FIELDS",
    "CausalSpecificationRecord",
    "EXECUTION_AUTHORIZED",
    "MigrationPreflight",
    "OPTION_A_COLUMNS_ON_HYPOTHESES",
    "OPTION_B_VERSIONED_TABLE",
    "OPTION_C_JSON_DOCUMENT",
    "OPTION_SCORES",
    "PERSISTENCE_OPTIONS",
    "PREFLIGHT_VERSION",
    "PersistenceOption",
    "PreflightVerdict",
    "RECOMMENDED_ONLY",
    "RECOMMENDED_OPTION",
    "REQUIRED_FIELDS",
    "SCHEMA_DESIGN",
    "SPEC_PERSISTENCE_BLOCKED",
    "SPEC_PERSISTENCE_PREFLIGHT_READY",
    "SPEC_STATUSES",
    "TABLE_NAME",
    "authorization_gaps",
    "build_migration_preflight",
    "option_by_id",
    "preflight_verdict",
    "rank_options",
    "recommend",
    "row_to_record",
    "score_option",
    "validate_specification_record",
]
