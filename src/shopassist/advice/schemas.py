"""Pydantic v2 contract schemas for ShopAssist advisory LLM Gateway tasks."""

from __future__ import annotations

from typing import Literal
from pydantic import BaseModel, ConfigDict, Field, model_validator


class StrictAdvisoryModel(BaseModel):
    """Base strict model for advisory structured JSON outputs."""

    model_config = ConfigDict(extra="forbid", frozen=True)


class ExtractedCriterion(StrictAdvisoryModel):
    """A customer criterion extracted from the current message with verbatim quote."""

    criterion_key: str = Field(min_length=1, max_length=64)
    value: str = Field(min_length=1, max_length=256)
    source_quote: str = Field(min_length=1, max_length=512)


class TurnUnderstandingOutput(StrictAdvisoryModel):
    """Structured output for LLM Task 1: Turn Understanding."""

    intent: Literal["detail", "compatibility", "compare", "update_criteria", "clarification_reply"]
    extracted_criteria: list[ExtractedCriterion] = Field(default_factory=list)
    requested_fact_keys: list[str] = Field(default_factory=list)
    clarification_needed: bool = False
    pending_field: str | None = None
    clarification_question: str | None = None
    user_unable_to_answer: bool = False


class AdviceClaim(StrictAdvisoryModel):
    """A single grounded claim citing either a product fact or an approved domain rubric."""

    claim_ref: str = Field(min_length=1, max_length=64)
    statement: str = Field(min_length=1, max_length=1024)
    fact_id: str | None = None
    rubric_id: str | None = None


class GroundedAdviceOutput(StrictAdvisoryModel):
    """Structured output for LLM Task 2: Grounded Advice Generation."""

    outcome: Literal["answered", "insufficient_evidence"]
    reply_text: str = Field(min_length=1, max_length=4000)
    claims: list[AdviceClaim] = Field(default_factory=list)
    missing_evidence_notes: list[str] = Field(default_factory=list)
    conflict_notes: list[str] = Field(default_factory=list)


class ComparisonClaim(StrictAdvisoryModel):
    """One comparison statement scoped to products and backed by one or more sources."""

    claim_ref: str = Field(min_length=1, max_length=64)
    statement: str = Field(min_length=1, max_length=1024)
    product_ids: list[str] = Field(min_length=1, max_length=5)
    fact_ids: list[str] = Field(default_factory=list, max_length=20)
    rubric_ids: list[str] = Field(default_factory=list, max_length=10)

    @model_validator(mode="after")
    def require_unique_scope_and_evidence(self):
        if len(self.product_ids) != len(set(self.product_ids)):
            raise ValueError("Comparison claim product IDs must be unique")
        if not self.fact_ids and not self.rubric_ids:
            raise ValueError("Comparison claims require at least one citation")
        if len(self.product_ids) > 1 and not self.fact_ids:
            raise ValueError("Cross-product comparison claims require product facts")
        if len(self.fact_ids) != len(set(self.fact_ids)) or len(self.rubric_ids) != len(set(self.rubric_ids)):
            raise ValueError("Comparison claim citation IDs must be unique")
        return self


class GroundedComparisonOutput(StrictAdvisoryModel):
    """Structured output for grounded comparison generation across selected products."""

    outcome: Literal["answered", "insufficient_evidence"]
    reply_text: str = Field(min_length=1, max_length=4000)
    claims: list[ComparisonClaim] = Field(default_factory=list, max_length=12)
    missing_evidence_notes: list[str] = Field(default_factory=list)
    conflict_notes: list[str] = Field(default_factory=list)


def advisory_schema_bindings() -> dict[str, type[BaseModel]]:
    """Return advisory schema ID bindings for LLM Gateway ProviderRegistry."""
    return {
        "advisory.turn-understanding.v1": TurnUnderstandingOutput,
        "advisory.grounded-advice.v1": GroundedAdviceOutput,
        "advisory.grounded-comparison.v1": GroundedComparisonOutput,
    }
