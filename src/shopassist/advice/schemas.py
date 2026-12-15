"""Pydantic v2 contract schemas for ShopAssist V3 LLM Gateway tasks."""

from __future__ import annotations

from typing import Literal
from pydantic import BaseModel, ConfigDict, Field


class StrictV3Model(BaseModel):
    """Base strict model for V3 structured JSON outputs."""

    model_config = ConfigDict(extra="forbid", frozen=True)


class ExtractedCriterion(StrictV3Model):
    """A customer criterion extracted from the current message with verbatim quote."""

    criterion_key: str = Field(min_length=1, max_length=64)
    value: str = Field(min_length=1, max_length=256)
    source_quote: str = Field(min_length=1, max_length=512)


class TurnUnderstandingOutput(StrictV3Model):
    """Structured output for LLM Task 1: Turn Understanding."""

    intent: Literal["detail", "compatibility", "compare", "update_criteria", "clarification_reply"]
    extracted_criteria: list[ExtractedCriterion] = Field(default_factory=list)
    requested_fact_keys: list[str] = Field(default_factory=list)
    clarification_needed: bool = False
    pending_field: str | None = None
    clarification_question: str | None = None
    user_unable_to_answer: bool = False


class AdviceClaim(StrictV3Model):
    """A single grounded claim citing either a product fact or an approved domain rubric."""

    claim_ref: str = Field(min_length=1, max_length=64)
    statement: str = Field(min_length=1, max_length=1024)
    fact_id: str | None = None
    rubric_id: str | None = None


class GroundedAdviceOutput(StrictV3Model):
    """Structured output for LLM Task 2: Grounded Advice Generation."""

    outcome: Literal["answered", "insufficient_evidence"]
    reply_text: str = Field(min_length=1, max_length=4000)
    claims: list[AdviceClaim] = Field(default_factory=list)
    missing_evidence_notes: list[str] = Field(default_factory=list)
    conflict_notes: list[str] = Field(default_factory=list)


def v3_schema_bindings() -> dict[str, type[BaseModel]]:
    """Return V3 schema ID bindings for LLM Gateway ProviderRegistry."""
    return {
        "v3.turn-understanding.v1": TurnUnderstandingOutput,
        "v3.grounded-advice.v1": GroundedAdviceOutput,
    }
