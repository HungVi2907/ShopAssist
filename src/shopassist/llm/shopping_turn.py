"""Structured proposals for updating an active shopping request."""

from __future__ import annotations

import json
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field


class ShoppingFieldProposal(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)

    field: Literal["use_case", "product_type", "audience", "max_price"]
    value: str = Field(min_length=1, max_length=120)
    evidence: str = Field(min_length=1, max_length=500)


class ShoppingTurnProposal(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)

    action: Literal["supplement", "revise", "new_request"]
    updates: list[ShoppingFieldProposal] = Field(max_length=3)


SHOPPING_TURN_PROMPT = """Classify only the latest message. Return JSON with action and updates.
Copy evidence verbatim from message. Use plain digits for a price value.
If pending.field is product_type and the message says giày (shoes), this answers the question: action supplement, product_type shoes. Add audience men for nam or women for nữ.
For a message changing an active budget, use revise. For a fresh request or explicit topic change, use new_request.
Examples (message => JSON):
Tìm đồ thể thao dưới 2.000 INR => {"action":"new_request","updates":[{"field":"use_case","value":"sports","evidence":"đồ thể thao"}]}
{"pending":{"field":"product_type"},"message":"giày nam"} => {"action":"supplement","updates":[{"field":"product_type","value":"shoes","evidence":"giày"},{"field":"audience","value":"men","evidence":"nam"}]}
tăng lên 3.000 INR (active budget) => {"action":"revise","updates":[{"field":"max_price","value":"3000","evidence":"3.000 INR"}]}
Thôi, tìm tai nghe => {"action":"new_request","updates":[{"field":"product_type","value":"tai nghe","evidence":"tai nghe"}]}
"""


def shopping_turn_input(message: str, active: dict, pending: dict | None) -> str:
    return json.dumps({"active": active, "pending": pending, "message": message}, ensure_ascii=False)
