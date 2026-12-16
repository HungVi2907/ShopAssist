"""HTTP contracts for V3 advisory session and turn endpoints."""

from __future__ import annotations

from typing import Literal
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, model_validator


class APIModel(BaseModel):
    model_config = ConfigDict(extra="forbid")


class Shopper(APIModel):
    chat_id: int
    user_id: int

    @property
    def ref(self) -> str:
        return f"{self.chat_id}:{self.user_id}"


class OpenSessionRequest(APIModel):
    shopper: Shopper
    product_ref: str | None = Field(default=None, min_length=1, max_length=2048)
    product_refs: list[str] | None = Field(default=None, min_length=2, max_length=5)

    @model_validator(mode="after")
    def require_one_reference_shape(self):
        if (self.product_ref is None) == (self.product_refs is None):
            raise ValueError("Provide either product_ref or product_refs")
        references = [self.product_ref] if self.product_ref is not None else self.product_refs
        normalized = [reference.strip().casefold() for reference in references or []]
        if any(not reference for reference in normalized):
            raise ValueError("Product references must not be blank")
        if len(normalized) != len(set(normalized)):
            raise ValueError("Product references must be distinct")
        return self

    @property
    def references(self) -> list[str]:
        if self.product_refs is not None:
            return [reference.strip() for reference in self.product_refs]
        return [self.product_ref.strip()]


class OpenAskRequest(OpenSessionRequest):
    message: str = Field(min_length=1, max_length=4000)
    request_key: str = Field(min_length=1, max_length=128)


class TurnRequest(APIModel):
    shopper: Shopper
    request_key: str = Field(min_length=1, max_length=128)
    message: str = Field(min_length=1, max_length=4000)


class AdvisoryResponse(APIModel):
    session_id: UUID
    product: dict
    products: list[dict] = Field(default_factory=list)
    turn: dict | None = None
    outcome: Literal["selected", "answered", "needs_clarification", "insufficient_evidence"]
