"""Single-product V3 advisory orchestration."""

from __future__ import annotations

from sqlalchemy import text

from shopassist.advice.fallback import deterministic_fallback, direct_fact_answer, explicit_compatibility_answer
from shopassist.advice.knowledge_store import load_product_knowledge
from shopassist.advice.llm_tasks import TemporaryLLMFailure
from shopassist.advice.prechecks import run_prechecks
from shopassist.advice.schemas import GroundedAdviceOutput
from shopassist.advice.verifier import InvalidGrounding, verify_grounded_output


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
            if len(products) != 1:
                raise ValueError("Phase 3 advisory requires exactly one selected product")
            product = products[0]
            facts, rubrics = await load_product_knowledge(conn, products)
            slot_rubrics = [r for r in rubrics if r["rubric_kind"] == "clarification_slot"]
        telemetry = {"llm": []}
        proposed_criteria = dict(criteria)
        citations = []
        fallback = False
        pending_field = None
        compatibility = explicit_compatibility_answer(product, facts, message)
        if compatibility:
            reply, outcome, citations = compatibility
            telemetry["deterministic"] = {"used":True,"reason":"explicit_compatibility_check"}
            turn = await self.session_store.save_turn(session_id, shopper_ref, request_key, message, reply,
                outcome, None, False, telemetry, proposed_criteria, citations)
            turn.update({"replayed":False,"citations":citations})
            return turn
        fact_answer = direct_fact_answer(product, facts, message)
        if fact_answer:
            reply, outcome, citations = fact_answer
            telemetry["deterministic"] = {"used":True,"reason":"direct_catalog_fact"}
            turn = await self.session_store.save_turn(session_id, shopper_ref, request_key, message, reply,
                outcome, None, False, telemetry, proposed_criteria, citations)
            turn.update({"replayed":False,"citations":citations})
            return turn
        try:
            understanding = await self.llm.understand(message, products, criteria,
                history[-1].get("pending_field") if history else None, slot_rubrics, history)
            telemetry["llm"].extend(self.llm.telemetry); self.llm.telemetry.clear()
        except TemporaryLLMFailure:
            raise
        for item in understanding.extracted_criteria:
            proposed_criteria[item.criterion_key] = item.value
        slots_by_key = {r["rubric_key"]: r for r in slot_rubrics}
        if understanding.intent == "compare":
            reply = "This session has one selected product. I cannot verify a comparison without a second catalog product."
            turn = await self.session_store.save_turn(session_id, shopper_ref, request_key, message, reply,
                "insufficient_evidence", None, False, telemetry, {}, [])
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
        if understanding.clarification_needed:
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
        checks = run_prechecks(products, facts, rubrics, proposed_criteria)
        try:
            output: GroundedAdviceOutput = await self.llm.generate(product, facts, checks["findings"],
                checks["conflicts"], checks["rubrics"], proposed_criteria)
            telemetry["llm"].extend(self.llm.telemetry); self.llm.telemetry.clear()
            citations = verify_grounded_output(output, product, facts, checks["rubrics"], checks["conflicts"])
            reply, outcome = output.reply_text, output.outcome
        except TemporaryLLMFailure:
            fallback = True
            telemetry["fallback"] = {"used":True,"reason":"llm_task_failed"}
            reply, citations = deterministic_fallback(product, facts, checks["findings"], checks["conflicts"], message)
            outcome = "answered" if citations else "insufficient_evidence"
        except InvalidGrounding as exc:
            fallback = True
            telemetry["fallback"] = {
                "used":True,"reason":"citation_verification_failed","verification_error":str(exc),
            }
            reply, citations = deterministic_fallback(product, facts, checks["findings"], checks["conflicts"], message)
            outcome = "answered" if citations else "insufficient_evidence"
        except ValueError:
            fallback = True
            telemetry["fallback"] = {"used":True,"reason":"invalid_grounded_output"}
            reply, citations = deterministic_fallback(product, facts, checks["findings"], checks["conflicts"], message)
            outcome = "answered" if citations else "insufficient_evidence"
        turn = await self.session_store.save_turn(session_id, shopper_ref, request_key, message, reply,
            outcome, pending_field, fallback, telemetry, proposed_criteria, citations)
        turn.update({"replayed":False,"citations":citations})
        return turn
