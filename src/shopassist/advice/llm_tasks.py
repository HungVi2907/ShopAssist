"""Structured calls to V3 Turn Understanding and Grounded Advice tasks."""

from __future__ import annotations

import asyncio
import json
import time
import uuid

from shopassist.advice.schemas import GroundedAdviceOutput, TurnUnderstandingOutput
from shopassist.llm_gateway.errors import GatewayError
from shopassist.llm_gateway.schemas import GatewayRequest, TaskType


TURN_SCHEMA = "v3.turn-understanding.v1"
ADVICE_SCHEMA = "v3.grounded-advice.v1"


class TemporaryLLMFailure(RuntimeError):
    pass


class LLMTasks:
    def __init__(self, gateway, *, timeout_seconds: float = 180, stub=None):
        self.gateway = gateway
        self.timeout_seconds = timeout_seconds
        self.stub = stub
        self.telemetry: list[dict] = []

    async def _call(self, task, schema_id, schema, system, user, task_id):
        started = time.perf_counter()
        if self.stub:
            try:
                result = await self.stub(schema_id, system, user)
                if isinstance(result, schema):
                    payload = result
                else:
                    payload = schema.model_validate(result)
                self.telemetry.append({"task":task_id,"latency_ms":round((time.perf_counter()-started)*1000,2),"provider":"stub"})
                return payload
            except Exception as exc:
                self.telemetry.append({"task":task_id,"latency_ms":round((time.perf_counter()-started)*1000,2),"provider":"stub","error":type(exc).__name__})
                raise
        request = GatewayRequest(task=task, profile="default", request_id=str(uuid.uuid4()), task_id=task_id,
            system_prompt=system, user_prompt=user, schema_id=schema_id, response_schema=schema)
        try:
            response = await asyncio.wait_for(self.gateway.complete(request), timeout=self.timeout_seconds)
        except Exception as exc:
            self.telemetry.append({"task":task_id,"latency_ms":round((time.perf_counter()-started)*1000,2),"error":type(exc).__name__})
            raise TemporaryLLMFailure(type(exc).__name__) from None
        self.telemetry.append({"task": task_id, "latency_ms": round((time.perf_counter()-started)*1000,2),
            "model": response.model, "provider": response.provider, "attempts": len(response.attempts),
            "input_tokens": response.usage.input_tokens, "output_tokens": response.usage.output_tokens,
            "total_tokens": response.usage.total_tokens})
        return response.payload

    async def understand(self, message: str, products: list[dict], criteria: dict, pending_field: str | None,
                         slots: list[dict], history: list[dict]):
        system = (
            "Classify the user's intent and extract only criteria the user explicitly states in the latest message. "
            "Do not infer criteria from product details, product names, rubrics, or prior context. "
            "Each source_quote must be an exact substring of the latest message. "
            "If the user asks for a product fact without stating a preference or constraint, return extracted_criteria as an empty list. "
            "For example, 'What is the system memory and hard drive capacity?' is intent detail, with no criteria and no clarification. "
            "Use clarification_reply only when the conversation has a pending clarification question."
        )
        selected_products = [
            {key: product.get(key) for key in ("category", "position") if product.get(key) is not None}
            for product in products
        ]
        user = json.dumps({"message":message,"selected_products":selected_products,"criteria":criteria,"pending_field":pending_field,
                           "clarification_slots":slots,"recent_history":history},ensure_ascii=False,default=str)
        retry_instruction = ""
        for attempt in range(2):
            try:
                result = await self._call(TaskType.QUERY_UNDERSTANDING, TURN_SCHEMA, TurnUnderstandingOutput,
                    system + retry_instruction, user, "turn_understanding")
                if any(item.source_quote not in message for item in result.extracted_criteria):
                    if attempt:
                        raise TemporaryLLMFailure("turn_understanding_failed")
                    retry_instruction = (
                        " Retry correction: the previous output used source_quote text absent from the latest user message. "
                        "Return no extracted criteria unless the user explicitly stated them, and copy each quote verbatim."
                    )
                    continue
                placeholder_values = {"unknown", "not specified", "unspecified", "not stated", "n/a", "none"}
                extracted = [
                    item for item in result.extracted_criteria
                    if item.value.strip().casefold() not in placeholder_values
                ]
                updates = {}
                if len(extracted) != len(result.extracted_criteria):
                    updates["extracted_criteria"] = extracted
                if result.intent == "clarification_reply" and pending_field is None:
                    updates.update({
                        "intent":"detail",
                        "extracted_criteria":[],
                        "clarification_needed":False,
                        "pending_field":None,
                        "clarification_question":None,
                        "user_unable_to_answer":False,
                    })
                if updates:
                    result = result.model_copy(update=updates)
                return result
            except Exception:
                if attempt:
                    raise TemporaryLLMFailure("turn_understanding_failed") from None
                retry_instruction = (
                    " Retry correction: the previous structured response was unusable. "
                    "Use only the latest user message and return an empty extracted_criteria list when no explicit criterion appears."
                )
        raise TemporaryLLMFailure("turn_understanding_failed")

    async def generate(self, product, facts, findings, conflicts, rubrics, criteria):
        system = (
            "Answer using only supplied facts and approved rubrics. Every factual claim must have exactly one citation: "
            "copy a supplied fact_id or rubric_id exactly, set the other citation field to null, and never invent an ID. "
            "Do not include an unsupported claim in reply_text. If evidence is missing, say what cannot be verified. "
            "Keep the answer concise, with at most three claims. Never assert unverified compatibility or hide conflicts."
        )
        user = json.dumps({"product":product,"facts":facts,"verified_findings":findings,
            "conflicts":conflicts,"rubrics":rubrics,"criteria":criteria},ensure_ascii=False,default=str)
        return await self._call(TaskType.RECOMMENDATION_GENERATION, ADVICE_SCHEMA, GroundedAdviceOutput,
            system, user, "grounded_advice")
