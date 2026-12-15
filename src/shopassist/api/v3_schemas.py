"""HTTP contracts for V3 advisory session and turn endpoints."""

from __future__ import annotations

from typing import Literal
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field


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
    product_ref: str = Field(min_length=1, max_length=2048)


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
    turn: dict | None = None
    outcome: Literal["selected", "answered", "needs_clarification", "insufficient_evidence"]
