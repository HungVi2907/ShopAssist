"""Checkpoint schema for the active shopping request of a session."""

from __future__ import annotations

from math import isfinite
import uuid
from typing import Literal
from unicodedata import normalize

from pydantic import BaseModel, Field, model_validator

from shopassist.llm.constraints import parse_constraints
from shopassist.llm.schemas import HardConstraints, QueryUnderstandingOutput
from shopassist.llm.transformation import (
    grounded_phrase,
    grounded_preferences,
    normalize_product_input,
    resolve_category,
)

ShoppingField = Literal[
    "semantic_query", "product_type", "category", "use_case", "audience", "brand",
    "min_price", "max_price", "min_rating", "soft_preferences",
]
RequestLifecycle = Literal["clarifying", "ready_to_search", "waiting_for_input"]
MAX_CLARIFICATION_QUESTIONS = 2

class PriceBound(BaseModel):
    amount: float = Field(ge=0, allow_inf_nan=False)
    currency: Literal["INR"] = "INR"
    operator: Literal["<", "<=", ">", ">="]


class ShoppingFields(BaseModel):
    semantic_query: str | None = None
    product_type: str | None = None
    category: str | None = None
    use_case: str | None = None
    audience: str | None = None
    brand: str | None = None
    min_price: PriceBound | None = None
    max_price: PriceBound | None = None
    min_rating: float | None = Field(default=None, ge=1, le=5)
    soft_preferences: list[str] = Field(default_factory=list)


class TurnEvidence(BaseModel):
    turn_id: str = Field(min_length=1)
    text: str = Field(min_length=1)

    @property
    def normalized_text(self) -> str:
        return normalize("NFC", self.text)


class FieldEvidence(TurnEvidence):
    amount_source: TurnEvidence | None = None
    operator_source: TurnEvidence | None = None


class PendingQuestion(BaseModel):
    field: ShoppingField
    text: str = Field(min_length=1)


class ShoppingRequest(BaseModel):
    request_id: str = Field(default_factory=lambda: uuid.uuid4().hex)
    lifecycle: RequestLifecycle = "clarifying"
    fields: ShoppingFields = Field(default_factory=ShoppingFields)
    evidence: dict[ShoppingField, FieldEvidence] = Field(default_factory=dict)
    clarification_field: ShoppingField | None = None
    clarification_group: str | None = None
    clarification_source: TurnEvidence | None = None
    pending_question: PendingQuestion | None = None
    skipped_fields: list[ShoppingField] = Field(default_factory=list)
    questions_asked: int = Field(default=0, ge=0, le=MAX_CLARIFICATION_QUESTIONS)

    @model_validator(mode="after")
    def validate_checkpoint(self) -> ShoppingRequest:
        if set(self.fields.model_dump(exclude_defaults=True)) != self.evidence.keys():
            raise ValueError("Each confirmed field must have evidence")
        if self.pending_question and (self.lifecycle != "clarifying" or self.questions_asked == 0):
            raise ValueError("A pending question requires a clarification turn")
        if self.pending_question and self.clarification_field not in (None, self.pending_question.field):
            raise ValueError("The pending question must match the clarification field")
        if self.lifecycle == "ready_to_search" and self.clarification_field is not None:
            raise ValueError("A ready request cannot have an unresolved clarification field")
        if self.lifecycle == "waiting_for_input" and self.questions_asked != MAX_CLARIFICATION_QUESTIONS:
            raise ValueError("Waiting for user input requires two questions already asked")
        return self

    @property
    def unresolved_field(self) -> ShoppingField | None:
        return self.pending_question.field if self.pending_question else self.clarification_field

    def search_constraints(self) -> tuple[HardConstraints, dict[str, bool]]:
        """Convert confirmed fields to the existing retrieval contract."""
        fields = self.fields
        semantics = {}
        if fields.min_price is not None:
            semantics["min_inclusive"] = fields.min_price.operator == ">="
        if fields.max_price is not None:
            semantics["max_inclusive"] = fields.max_price.operator == "<="
        return HardConstraints(
            category=fields.category,
            brand=fields.brand,
            min_rating=fields.min_rating,
            min_price=fields.min_price.amount if fields.min_price else None,
            max_price=fields.max_price.amount if fields.max_price else None,
        ), semantics


def merge_numeric_filters(active: ShoppingRequest, draft: ShoppingRequest) -> ShoppingRequest | None:
    changes = {
        field: getattr(draft.fields, field)
        for field in ("min_price", "max_price", "min_rating")
        if getattr(draft.fields, field) is not None and getattr(draft.fields, field) != getattr(active.fields, field)
    }
    fields = active.fields.model_copy(update=changes)
    if fields.min_price and fields.max_price and fields.min_price.amount > fields.max_price.amount:
        return None
    return active.model_copy(update={
        "fields": fields,
        "evidence": {**active.evidence, **{field: draft.evidence[field] for field in changes}},
    })


def confirmed_request(
    output: QueryUnderstandingOutput,
    price_semantics: dict[str, bool],
    source: FieldEvidence,
    *,
    lifecycle: RequestLifecycle,
) -> ShoppingRequest:
    """Capture the source-grounded subset of an accepted one-turn interpretation."""
    text = normalize_product_input(source.text)
    constraints = output.hard_constraints
    fields = ShoppingFields(
        semantic_query=output.semantic_query if grounded_phrase(output.semantic_query, text) else None,
        category=constraints.category if resolve_category(text) == constraints.category else None,
        brand=constraints.brand if grounded_phrase(constraints.brand, text) else None,
        soft_preferences=grounded_preferences(output.soft_preferences, text),
    )
    parsed = parse_constraints(source.normalized_text)
    if not parsed.issues and parsed.currency == "INR":
        if parsed.min_rating == constraints.min_rating:
            fields.min_rating = parsed.min_rating
        if (
            "min_inclusive" in price_semantics
            and parsed.min_price is not None
            and isfinite(parsed.min_price)
            and parsed.min_price == constraints.min_price
        ):
            fields.min_price = PriceBound(
                amount=parsed.min_price, operator=">=" if price_semantics["min_inclusive"] else ">",
            )
        if (
            "max_inclusive" in price_semantics
            and parsed.max_price is not None
            and isfinite(parsed.max_price)
            and parsed.max_price == constraints.max_price
        ):
            fields.max_price = PriceBound(
                amount=parsed.max_price, operator="<=" if price_semantics["max_inclusive"] else "<",
            )

    return ShoppingRequest(
        lifecycle=lifecycle,
        fields=fields,
        evidence={name: source for name in fields.model_dump(exclude_defaults=True)},
    )
