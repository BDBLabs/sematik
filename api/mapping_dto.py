"""Shared mapping/step request DTOs and conversion helpers.

Caller-supplied approval-like Mapping fields are structural inputs only; they
never establish Control-plane authority (ADR-0008 §5, ADR-0022 §5).
"""

from __future__ import annotations

from typing import Any

from pydantic import BaseModel, ConfigDict, Field

from sematik.compiler import PlanStep
from sematik.mapping import Mapping
from sematik.model import Confidence


class LevelIn(BaseModel):
    model_config = ConfigDict(extra="forbid")

    level: int
    kind: str
    statement: str
    context: dict[str, Any] = Field(default_factory=dict)


class MappingIn(BaseModel):
    """JSON representation of a Mapping (spec §13 seven levels)."""

    model_config = ConfigDict(extra="forbid")

    source_artifact: str
    canonical_concept: str
    target_artifact: str = ""
    levels: list[LevelIn] = Field(default_factory=list)
    confidence: dict[str, Any] = Field(default_factory=lambda: {"overall": 1.0})
    rule_refs: list[str] = Field(default_factory=list)
    domain_pack: str = ""
    approved_by: str = ""
    approval_ref: str = ""
    version: str = ""
    evidence_refs: list[str] = Field(default_factory=list)
    blocking_question_ids: list[str] = Field(default_factory=list)
    golden_plan_digest: str = ""
    id: str | None = None  # override the UUID-generated id (for testing)


class StepIn(BaseModel):
    model_config = ConfigDict(extra="forbid")

    op: str
    args: dict[str, Any] = Field(default_factory=dict)


def to_mapping(m: MappingIn) -> Mapping:
    """Build a Mapping object from the API DTO."""
    conf = m.confidence
    confidence = Confidence(
        overall=conf.get("overall", 1.0),
        drivers=tuple(conf.get("drivers", ())),
        calibrated=conf.get("calibrated", True),
    )
    mapping = Mapping(
        source_artifact=m.source_artifact,
        canonical_concept=m.canonical_concept,
        target_artifact=m.target_artifact,
        confidence=confidence,
        rule_refs=list(m.rule_refs),
        domain_pack=m.domain_pack,
        approved_by=m.approved_by,
        approval_ref=m.approval_ref,
        version=m.version,
        evidence_refs=list(m.evidence_refs),
        blocking_question_ids=list(m.blocking_question_ids),
        golden_plan_digest=m.golden_plan_digest,
    )
    for lv in m.levels:
        mapping.add_level(lv.level, lv.kind, lv.statement, **lv.context)
    if m.id is not None:
        mapping.id = m.id
    return mapping


def to_step(s: StepIn) -> PlanStep:
    return PlanStep(s.op, s.args)
