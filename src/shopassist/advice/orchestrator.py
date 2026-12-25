"""Single-product and multi-product advisory orchestration."""

from __future__ import annotations

from sqlalchemy import text

from shopassist.advice.fallback import (
    _requested_fact_keys, deterministic_comparison_fallback, deterministic_fallback, direct_fact_answer,
    explicit_compatibility_answer, requested_comparison_fact_keys,
)
from shopassist.advice.knowledge_store import load_product_knowledge
from shopassist.advice.llm_tasks import TemporaryLLMFailure
from shopassist.advice.prechecks import run_prechecks
from shopassist.advice.schemas import GroundedAdviceOutput
from shopassist.advice.verifier import (
    InvalidGrounding, effective_comparison_outcome, verify_comparison_output, verify_grounded_output,
)


class AdvisoryOrchestrator:
    def __init__(self, engine, session_store, llm_tasks):
        self.engine, self.session_store, self.llm = engine, session_store, llm_tasks

    async def answer(self, session_id, shopper_ref, request_key: str, message: str):
        replay = await self.session_store.replay_or_conflict(session_id, shopper_ref, request_key, message)
        if replay:
            replay["replayed"] = True
            return replay
        async with self.engine.connect() as conn:
            products, criteria, history = await self.session_store.load_context(conn, session_id, shopper_ref)
            if not 1 <= len(products) <= 5:
                raise ValueError("An advisory session must contain between 1 and 5 selected products")
            if len({product["product_id"] for product in products}) != len(products):
                raise ValueError("An advisory session cannot contain duplicate products")
            if len({product["category"] for product in products}) != 1:
                raise ValueError("All products in a comparison must belong to the same category")
            comparison = len(products) > 1
            product = products[0]
            facts, rubrics = await load_product_knowledge(conn, products)
            slot_rubrics = [r for r in rubrics if r["rubric_kind"] == "clarification_slot"]
        telemetry = {"llm": []}
        proposed_criteria = dict(criteria)
        citations = []
        fallback = False
        pending_field = None
        compatibility = explicit_compatibility_answer(product, facts, message) if not comparison else None
        if compatibility:
            reply, outcome, citations = compatibility
            telemetry["deterministic"] = {"used":True,"reason":"explicit_compatibility_check"}
            turn = await self.session_store.save_turn(session_id, shopper_ref, request_key, message, reply,
                outcome, None, False, telemetry, proposed_criteria, citations)
            turn.update({"replayed":False,"citations":citations})
            return turn
        fact_answer = direct_fact_answer(product, facts, message) if not comparison else None
        if fact_answer:
            reply, outcome, citations = fact_answer
            telemetry["deterministic"] = {"used":True,"reason":"direct_catalog_fact"}
            turn = await self.session_store.save_turn(session_id, shopper_ref, request_key, message, reply,
                outcome, None, False, telemetry, proposed_criteria, citations)
            turn.update({"replayed":False,"citations":citations})
            return turn
        if history and history[-1].get("pending_field") == "device_model":
            unable_replies = {"i don't know", "i do not know", "not sure", "i'm not sure", "unknown", "n/a"}
            if message.strip().casefold() not in unable_replies:
                compatibility = explicit_compatibility_answer(
                    product, facts, f"Can this product be used with {message.strip()}?",
                )
                if compatibility:
                    reply, outcome, citations = compatibility
                    telemetry["deterministic"] = {"used":True,"reason":"device_model_clarification"}
                    turn = await self.session_store.save_turn(
                        session_id, shopper_ref, request_key, message, reply, outcome, None, False,
                        telemetry, proposed_criteria, citations,
                    )
                    turn.update({"replayed":False,"citations":citations})
                    return turn
        try:
            understanding = await self.llm.understand(message, products, criteria,
                history[-1].get("pending_field") if history else None, slot_rubrics, history)
            telemetry["llm"].extend(self.llm.telemetry); self.llm.telemetry.clear()
        except TemporaryLLMFailure:
            telemetry["llm"].extend(self.llm.telemetry); self.llm.telemetry.clear()
            telemetry["fallback"] = {"used":True,"reason":"turn_understanding_failed"}
            requested_keys = requested_comparison_fact_keys(message) if comparison else _requested_fact_keys(message)
            checks = run_prechecks(products, facts, rubrics, criteria, requested_keys=requested_keys)
            if comparison:
                reply, outcome, citations = deterministic_comparison_fallback(
                    products, checks["comparison_matrix"], checks["findings"], checks["conflicts"], message,
                )
            else:
                reply, citations = deterministic_fallback(
                    product, facts, checks["findings"], checks["conflicts"], message,
                )
                conflicted = any(conflict["fact_key"] in requested_keys for conflict in checks["conflicts"])
                outcome = "insufficient_evidence" if conflicted or not citations else "answered"
            turn = await self.session_store.save_turn(
                session_id, shopper_ref, request_key, message, reply, outcome, None, True,
                telemetry, proposed_criteria, citations,
            )
            turn.update({"replayed":False,"citations":citations})
            return turn
        for item in understanding.extracted_criteria:
            proposed_criteria[item.criterion_key] = item.value
        slots_by_key = {r["rubric_key"]: r for r in slot_rubrics}
        if understanding.intent == "compare" and not comparison:
            reply = "This session has one selected product. I cannot verify a comparison without another catalog product."
            turn = await self.session_store.save_turn(session_id, shopper_ref, request_key, message, reply,
                "insufficient_evidence", None, False, telemetry, proposed_criteria, [])
            turn["replayed"] = False; turn["citations"] = []
            return turn
        if understanding.user_unable_to_answer and history and history[-1].get("pending_field"):
            pending_field = history[-1]["pending_field"]
            counts = sum(1 for turn in history if turn.get("pending_field") == pending_field)
            if counts >= 1:
                reply = "I cannot verify this product detail from the available sources, so I will not guess."
                outcome = "insufficient_evidence"
                turn = await self.session_store.save_turn(session_id, shopper_ref, request_key, message, reply,
                    outcome, pending_field, False, telemetry, {}, [])
                turn["replayed"] = False; turn["citations"] = []
                return turn
        requested_comparison_fields = requested_comparison_fact_keys(message) if comparison else set()
        has_explicit_budget = "discounted_price" in requested_comparison_fields and any(char.isdigit() for char in message)
        can_compare_explicit_facts = bool(requested_comparison_fields - {"discounted_price"}) or has_explicit_budget
        if understanding.clarification_needed and not can_compare_explicit_facts:
            pending_field = understanding.pending_field
            slot = slots_by_key.get(pending_field)
            prior_questions = sum(1 for turn in history if turn.get("pending_field") == pending_field)
            if prior_questions >= 2:
                reply = "I could not verify the requested detail after two clarification turns, so I will not guess."
                turn = await self.session_store.save_turn(session_id, shopper_ref, request_key, message, reply,
                    "insufficient_evidence", pending_field, False, telemetry, proposed_criteria, [])
                turn["replayed"] = False; turn["citations"] = []
                return turn
            question = understanding.clarification_question or (slot["definition"].get("question") if slot else None)
            if not question or pending_field not in slots_by_key:
                raise TemporaryLLMFailure("invalid_clarification_slot")
            reply, outcome, fallback = question, "needs_clarification", False
            turn = await self.session_store.save_turn(session_id, shopper_ref, request_key, message, reply,
                outcome, pending_field, fallback, telemetry, proposed_criteria, [])
            turn["replayed"] = False; turn["citations"] = []
            return turn
        requested_keys = set(understanding.requested_fact_keys)
        if comparison:
            requested_keys |= requested_comparison_fact_keys(message)
            for criterion_value in proposed_criteria.values():
                requested_keys |= requested_comparison_fact_keys(str(criterion_value))
        checks = run_prechecks(products, facts, rubrics, proposed_criteria, requested_keys=requested_keys)
        requested_conflicts = [conflict for conflict in checks["conflicts"]
                               if conflict["fact_key"] in requested_keys]
        if requested_conflicts and not comparison:
            reply, citations = deterministic_fallback(
                product, facts, checks["findings"], requested_conflicts, message,
            )
            telemetry["fallback"] = {"used": True, "reason": "requested_fact_conflict"}
            turn = await self.session_store.save_turn(
                session_id, shopper_ref, request_key, message, reply, "insufficient_evidence", None,
                True, telemetry, proposed_criteria, citations,
            )
            turn.update({"replayed": False, "citations": citations})
            return turn
        try:
            if comparison:
                output = await self.llm.generate_comparison(message, products, checks["comparison_matrix"],
                    checks["findings"], checks["conflicts"], checks["rubrics"], proposed_criteria)
                telemetry["llm"].extend(self.llm.telemetry); self.llm.telemetry.clear()
                citations = verify_comparison_output(output, products, facts, checks["rubrics"], checks["conflicts"])
                outcome = effective_comparison_outcome(output, products, checks["conflicts"])
            else:
                output: GroundedAdviceOutput = await self.llm.generate(product, facts, checks["findings"],
                    checks["conflicts"], checks["rubrics"], proposed_criteria)
                telemetry["llm"].extend(self.llm.telemetry); self.llm.telemetry.clear()
                citations = verify_grounded_output(output, product, facts, checks["rubrics"], checks["conflicts"])
            if comparison:
                if outcome == "insufficient_evidence":
                    fallback = True
                    telemetry["fallback"] = {
                        "used":True,"reason":"comparison_abstained_with_partial_evidence",
                    }
                    reply, outcome, citations = deterministic_comparison_fallback(
                        products, checks["comparison_matrix"], checks["findings"], checks["conflicts"], message)
                else:
                    reply = output.reply_text
            else:
                reply = output.reply_text
                outcome = output.outcome
        except TemporaryLLMFailure:
            telemetry["llm"].extend(self.llm.telemetry); self.llm.telemetry.clear()
            fallback = True
            telemetry["fallback"] = {"used":True,"reason":"llm_task_failed"}
            if comparison:
                reply, outcome, citations = deterministic_comparison_fallback(
                    products, checks["comparison_matrix"], checks["findings"], checks["conflicts"], message)
            else:
                reply, citations = deterministic_fallback(product, facts, checks["findings"], checks["conflicts"], message)
                outcome = "answered" if citations else "insufficient_evidence"
        except InvalidGrounding as exc:
            fallback = True
            telemetry["fallback"] = {
                "used":True,"reason":"citation_verification_failed","verification_error":str(exc),
            }
            if comparison:
                reply, outcome, citations = deterministic_comparison_fallback(
                    products, checks["comparison_matrix"], checks["findings"], checks["conflicts"], message)
            else:
                reply, citations = deterministic_fallback(product, facts, checks["findings"], checks["conflicts"], message)
                outcome = "answered" if citations else "insufficient_evidence"
        except ValueError:
            fallback = True
            telemetry["fallback"] = {"used":True,"reason":"invalid_grounded_output"}
            if comparison:
                reply, outcome, citations = deterministic_comparison_fallback(
                    products, checks["comparison_matrix"], checks["findings"], checks["conflicts"], message)
            else:
                reply, citations = deterministic_fallback(product, facts, checks["findings"], checks["conflicts"], message)
                outcome = "answered" if citations else "insufficient_evidence"
        turn = await self.session_store.save_turn(session_id, shopper_ref, request_key, message, reply,
            outcome, pending_field, fallback, telemetry, proposed_criteria, citations)
        turn.update({"replayed":False,"citations":citations})
        return turn
