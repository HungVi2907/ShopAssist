"""Phase 3 deterministic checks and structured-task retry contracts."""

from __future__ import annotations

import asyncio
from uuid import uuid4

import pytest

from shopassist.advice.fallback import deterministic_fallback
from shopassist.advice.llm_tasks import LLMTasks, TemporaryLLMFailure
from shopassist.advice.orchestrator import AdvisoryOrchestrator
from shopassist.advice.prechecks import run_prechecks
from shopassist.advice.resolver import normalize_product_url
from shopassist.advice.schemas import AdviceClaim, GroundedAdviceOutput, TurnUnderstandingOutput
from shopassist.advice.verifier import InvalidGrounding, verify_grounded_output


def test_url_normalization_drops_tracking_and_normalizes_scheme():
    assert normalize_product_url("HTTP://Example.com/p/123/?utm_source=x&color=blue") == "https://example.com/p/123?color=blue"
    assert normalize_product_url("https://example.com/p/123?color=blue") == "https://example.com/p/123?color=blue"


def test_prechecks_compatibility_budget_and_conflicts():
    pid, fact1, fact2 = "product-a", str(uuid4()), str(uuid4())
    product = {"product_id":pid,"category":"Mobiles & Accessories","sub_domain":"device_case"}
    facts = [
        {"product_id":pid,"fact_id":fact1,"fact_key":"compatible_models","value":["iphone 14"],"source_kind":"catalog_record","source_ref":"catalog"},
        {"product_id":pid,"fact_id":fact2,"fact_key":"compatible_models","value":["iphone 13"],"source_kind":"manufacturer_doc","source_ref":"maker"},
        {"product_id":pid,"fact_id":str(uuid4()),"fact_key":"discounted_price","value":900,"source_kind":"catalog_record","source_ref":"catalog"},
    ]
    checks = run_prechecks([product],facts,[],{"device_model":"iPhone 14","budget":1000})
    assert checks["findings"][0]["status"] == "supported"
    assert checks["findings"][1]["status"] == "within_budget"
    assert checks["conflicts"][0]["fact_key"] == "compatible_models"
    assert run_prechecks([product],facts,[],{"budget":"under 1,000 INR"})["findings"][0]["status"] == "within_budget"
    parsed_budget = run_prechecks([product],facts,[],{"budget":"INR 1,000"})
    assert parsed_budget["findings"][0]["budget"] == "1000"


def test_verifier_rejects_cross_product_fact_and_accepts_scoped_fact():
    selected, foreign = str(uuid4()), str(uuid4())
    product = {"product_id":"p1","category":"Computers","sub_domain":"router"}
    fact = {"fact_id":selected,"product_id":"p1"}
    output = GroundedAdviceOutput(outcome="answered",reply_text="Verified",claims=[AdviceClaim(claim_ref="c1",statement="fact",fact_id=selected)])
    assert verify_grounded_output(output,product,[fact],[],[]) == [{"claim":"c1","fact":selected,"rubric":None}]
    foreign_output = GroundedAdviceOutput(outcome="answered",reply_text="Wrong",claims=[AdviceClaim(claim_ref="c1",statement="fact",fact_id=foreign)])
    with pytest.raises(InvalidGrounding):
        verify_grounded_output(foreign_output,product,[fact],[],[])


def test_verifier_requires_conflict_note_and_exactly_one_citation_arc():
    fid, rid = str(uuid4()), str(uuid4())
    product = {"product_id":"p1","category":"Watches","sub_domain":"analog_watch"}
    fact = {"fact_id":fid,"product_id":"p1"}
    rubric = {"rubric_id":rid,"category":"Watches","sub_domain":"general"}
    output = GroundedAdviceOutput(outcome="answered",reply_text="Facts differ",claims=[AdviceClaim(claim_ref="c1",statement="fact",fact_id=fid)])
    with pytest.raises(InvalidGrounding):
        verify_grounded_output(output,product,[fact],[rubric],[{"product_id":"p1"}])


def test_fallback_returns_fact_citations_and_unverified_compatibility():
    fid = str(uuid4())
    reply, citations = deterministic_fallback({"product_id":"p1","product_name":"Case","category":"Mobiles"},
        [{"product_id":"p1","fact_id":fid,"fact_key":"color","value":"Blue","unit":None}],
        [{"check":"compatibility","status":"unverified","target_model":"Phone X"}],[])
    assert "Blue" in reply and "not verified" in reply
    assert citations[0]["fact"] == fid


def test_turn_understanding_retries_once_and_checks_quote_is_verbatim():
    calls = []

    async def stub(schema_id, system, user):
        calls.append(schema_id)
        if len(calls) == 1:
            raise RuntimeError("transient")
        return {"intent":"detail","extracted_criteria":[{"criterion_key":"budget","value":"1000","source_quote":"under 1000"}]}

    tasks = LLMTasks(None,stub=stub)
    result = asyncio.run(tasks.understand("Keep it under 1000",[],{},None,[],[]))
    assert result.extracted_criteria[0].value == "1000"
    assert len(calls) == 2


def test_turn_understanding_fails_after_two_invalid_responses():
    async def stub(schema_id, system, user):
        return {"intent":"detail","extracted_criteria":[{"criterion_key":"budget","value":"1000","source_quote":"invented quote"}]}

    with pytest.raises(TemporaryLLMFailure):
        asyncio.run(LLMTasks(None,stub=stub).understand("under 1000",[],{},None,[],[]))


def test_orchestrator_caps_repeated_clarification_turns(monkeypatch):
    import shopassist.advice.orchestrator as orchestration_module

    async def knowledge(_conn, _products, requested_keys=None):
        return [], [{"rubric_id":"r1","category":"Computers","sub_domain":"router","rubric_kind":"clarification_slot",
                     "rubric_key":"connection_type","definition":{"question":"Do you need a modem too?","fact_keys":[]}}]

    monkeypatch.setattr(orchestration_module,"load_product_knowledge",knowledge)
    class Connection:
        async def __aenter__(self): return self
        async def __aexit__(self,*args): return None

    class Engine:
        def connect(self): return Connection()

    class Store:
        def __init__(self): self.history=[];self.saved=[]
        async def replay_or_conflict(self,*args): return None
        async def load_context(self,*args):
            return ([{"product_id":"p1","product_name":"router","category":"Computers","sub_domain":"router"}],{},list(self.history))
        async def save_turn(self,sid,owner,key,message,reply,outcome,pending,fallback,telemetry,criteria,citations):
            row={"input_text":message,"reply_text":reply,"outcome":outcome,"pending_field":pending}
            self.saved.append(row);self.history.append(row);return row

    async def stub(schema_id,system,user):
        return {"intent":"detail","clarification_needed":True,"pending_field":"connection_type",
                "clarification_question":"Do you need a modem too?"}

    store=Store();orchestrator=AdvisoryOrchestrator(Engine(),store,LLMTasks(None,stub=stub))
    async def run():
        results=[]
        for i in range(3):
            results.append(await orchestrator.answer("session","owner",f"key-{i}",f"message-{i}"))
        return results
    results=asyncio.run(run())
    assert [x["outcome"] for x in results]==["needs_clarification","needs_clarification","insufficient_evidence"]
