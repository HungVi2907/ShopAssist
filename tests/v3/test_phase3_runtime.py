"""Phase 3 deterministic checks and structured-task retry contracts."""

from __future__ import annotations

import asyncio
from types import SimpleNamespace
from uuid import uuid4
from unittest.mock import AsyncMock

import pytest

from shopassist.advice.fallback import deterministic_fallback, direct_fact_answer, explicit_compatibility_answer
from shopassist.advice.gateway import warm_v3_modal_gateway
from shopassist.advice.llm_tasks import LLMTasks, TemporaryLLMFailure
from shopassist.advice.orchestrator import AdvisoryOrchestrator
from shopassist.advice.prechecks import run_prechecks
from shopassist.advice.resolver import normalize_product_url
from shopassist.advice.schemas import AdviceClaim, GroundedAdviceOutput, TurnUnderstandingOutput
from shopassist.advice.verifier import InvalidGrounding, verify_grounded_output


def test_modal_gateway_warmup_uses_turn_understanding_route():
    route = SimpleNamespace(provider="modal_vllm", endpoint="https://modal.example/v1")
    adapter = SimpleNamespace(warm_up=AsyncMock(return_value=True))
    gateway = SimpleNamespace(
        registry=SimpleNamespace(primary_route=lambda task: route),
        adapters={"modal_vllm":adapter},
    )
    assert asyncio.run(warm_v3_modal_gateway(gateway)) is True
    adapter.warm_up.assert_awaited_once_with(route.endpoint, timeout_s=180.0)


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


def test_fallback_answers_only_the_fact_keys_asked_for():
    product = {"product_id":"p1","product_name":"Laptop","category":"Computers"}
    facts = [
        {"product_id":"p1","fact_id":"memory-id","fact_key":"system_memory","value":"4 GB DDR3"},
        {"product_id":"p1","fact_id":"storage-id","fact_key":"hdd_capacity","value":"1 TB"},
        {"product_id":"p1","fact_id":"bluetooth-id","fact_key":"bluetooth","value":"v4.0"},
        {"product_id":"p1","fact_id":"brand-id","fact_key":"brand","value":"HP"},
    ]
    first, first_citations = deterministic_fallback(product,facts,[],[],"What is the system memory and hard drive capacity?")
    second, second_citations = deterministic_fallback(product,facts,[],[],"What is the Bluetooth version?")
    assert "4 GB DDR3" in first and "1 TB" in first and "v4.0" not in first
    assert "v4.0" in second and "4 GB DDR3" not in second and "1 TB" not in second
    assert {c["fact"] for c in first_citations} == {"memory-id","storage-id"}
    assert {c["fact"] for c in second_citations} == {"bluetooth-id"}


def test_fallback_abstains_for_unknown_specific_question_instead_of_listing_unrelated_facts():
    product = {"product_id":"p1","product_name":"Laptop","category":"Computers"}
    facts = [{"product_id":"p1","fact_id":"brand-id","fact_key":"brand","value":"HP"}]
    reply,citations = deterministic_fallback(product,facts,[],[],"Can it be upgraded to Windows 11")
    assert "does not include the detail" in reply
    assert "HP" not in reply
    assert citations == []


def test_fallback_answers_product_type_compatibility_and_features_in_english_and_vietnamese():
    product = {"product_id":"p1","product_name":"Tempered Glass","category":"Mobiles & Accessories"}
    facts = [
        {"product_id":"p1","fact_id":"type-id","fact_key":"type","value":"Tempered Glass"},
        {"product_id":"p1","fact_id":"model-id","fact_key":"compatible_models","value":"Huawei Honor 6"},
        {"product_id":"p1","fact_id":"feature-id","fact_key":"features","value":"Scratch Resistant"},
        {"product_id":"p1","fact_id":"brand-id","fact_key":"brand","value":"ACM"},
    ]
    cases = [
        ("What kind of product is this?", "Tempered Glass", {"type-id"}),
        ("Which phone is this product for?", "Huawei Honor 6", {"model-id"}),
        ("Đây là loại sản phẩm gì?", "Tempered Glass", {"type-id"}),
        ("Sản phẩm có tính năng gì?", "Scratch Resistant", {"feature-id"}),
    ]
    for question, expected, expected_citations in cases:
        reply, citations = deterministic_fallback(product, facts, [], [], question)
        assert expected in reply
        assert {item["fact"] for item in citations} == expected_citations
        assert "ACM" not in reply


def test_fallback_reports_protection_facts_and_abstains_only_on_commute_suitability():
    product = {"product_id":"p1","product_name":"Airplus Book Cover","category":"Mobiles & Accessories"}
    facts = [
        {"product_id":"p1","fact_id":"cover-id","fact_key":"case_or_cover","value":"Smart Hardback Protection Case"},
        {"product_id":"p1","fact_id":"features-id","fact_key":"additional_features","value":"Fused Back, Stand, Typing and Watching Video"},
        {"product_id":"p1","fact_id":"color-id","fact_key":"color","value":"Red"},
    ]
    result = direct_fact_answer(product, facts,
        "Is this cover suitable for daily commuting, and what protection does it provide?")
    assert result is not None
    reply, outcome, citations = result
    assert outcome == "answered"
    assert "Smart Hardback Protection Case" in reply
    assert "Fused Back, Stand, Typing and Watching Video" in reply
    assert "does not state whether this product is suitable for daily commuting" in reply
    assert "Red" not in reply
    assert {citation["fact"] for citation in citations} == {"cover-id","features-id"}


def test_fallback_overview_uses_relevant_catalog_facts_instead_of_generic_abstention():
    product = {"product_id":"p1","product_name":"Airplus Book Cover","category":"Mobiles & Accessories"}
    facts = [
        {"product_id":"p1","fact_id":"cover-id","fact_key":"case_or_cover","value":"Smart Hardback Protection Case"},
        {"product_id":"p1","fact_id":"features-id","fact_key":"additional_features","value":"Fused Back, Stand"},
        {"product_id":"p1","fact_id":"color-id","fact_key":"color","value":"Red"},
    ]
    result = direct_fact_answer(product, facts, "What should I know about this product before buying it?")
    assert result is not None
    reply, outcome, citations = result
    assert outcome == "answered"
    assert "Smart Hardback Protection Case" in reply and "Fused Back, Stand" in reply
    assert "Red" not in reply
    assert {citation["fact"] for citation in citations} == {"cover-id","features-id"}


def test_explicit_compatibility_question_does_not_confirm_unlisted_device():
    product = {"product_id":"p1","product_name":"Tempered Glass","category":"Mobiles & Accessories"}
    facts = [{"product_id":"p1","fact_id":"model-id","fact_key":"compatible_models","value":"Huawei Honor 6"}]
    reply = explicit_compatibility_answer(product, facts, "Can this product be used with the Huawei Honor 7?")
    assert reply is not None
    text, outcome, citations = reply
    assert outcome == "insufficient_evidence"
    assert "Huawei Honor 6" in text and "Huawei Honor 7" in text
    assert "cannot confirm" in text
    assert citations == [{"claim":"fact_1","fact":"model-id","rubric":None}]


def test_explicit_compatibility_question_confirms_only_exact_catalog_model():
    product = {"product_id":"p1","product_name":"Tempered Glass","category":"Mobiles & Accessories"}
    facts = [{"product_id":"p1","fact_id":"model-id","fact_key":"compatible_models","value":"Huawei Honor 6"}]
    reply = explicit_compatibility_answer(product, facts, "Is this compatible with Huawei Honor 6?")
    assert reply is not None
    text, outcome, citations = reply
    assert outcome == "answered" and "Huawei Honor 6" in text
    assert citations[0]["fact"] == "model-id"


def test_orchestrator_resolves_explicit_compatibility_before_llm_clarification(monkeypatch):
    import shopassist.advice.orchestrator as orchestration_module

    async def knowledge(_conn, products, requested_keys=None):
        return ([{"product_id":"p1","fact_id":"model-id","fact_key":"compatible_models",
                  "value":"Huawei Honor 6"}], [])

    monkeypatch.setattr(orchestration_module,"load_product_knowledge",knowledge)

    class Connection:
        async def __aenter__(self): return self
        async def __aexit__(self,*args): return None

    class Engine:
        def connect(self): return Connection()

    class Store:
        async def replay_or_conflict(self,*args): return None
        async def load_context(self,*args):
            return ([{"product_id":"p1","product_name":"Tempered Glass","category":"Mobiles & Accessories"}],{},[])
        async def save_turn(self,sid,owner,key,message,reply,outcome,pending,fallback,telemetry,criteria,citations):
            return {"reply_text":reply,"outcome":outcome,"pending_field":pending,"citations":citations}

    async def unused_llm(_schema_id, _system, _user):
        raise AssertionError("explicit compatibility should not call LLM")

    store=Store()
    orchestrator=AdvisoryOrchestrator(Engine(),store,LLMTasks(None,stub=unused_llm))
    result=asyncio.run(orchestrator.answer(
        "session","owner","key","Can this product be used with the Huawei Honor 7?"))
    assert result["outcome"] == "insufficient_evidence"
    assert "Huawei Honor 6" in result["reply_text"] and "Huawei Honor 7" in result["reply_text"]
    assert result["pending_field"] is None
    assert result["citations"][0]["fact"] == "model-id"


def test_orchestrator_answers_direct_catalog_fact_without_llm_clarification(monkeypatch):
    import shopassist.advice.orchestrator as orchestration_module

    async def knowledge(_conn, products, requested_keys=None):
        return ([{"product_id":"p1","fact_id":"type-id","fact_key":"type","value":"Tempered Glass"}], [])

    monkeypatch.setattr(orchestration_module,"load_product_knowledge",knowledge)

    class Connection:
        async def __aenter__(self): return self
        async def __aexit__(self,*args): return None

    class Engine:
        def connect(self): return Connection()

    class Store:
        async def replay_or_conflict(self,*args): return None
        async def load_context(self,*args):
            return ([{"product_id":"p1","product_name":"Tempered Glass","category":"Mobiles & Accessories"}],{},[])
        async def save_turn(self,sid,owner,key,message,reply,outcome,pending,fallback,telemetry,criteria,citations):
            return {"reply_text":reply,"outcome":outcome,"pending_field":pending,"citations":citations}

    async def unused_llm(_schema_id, _system, _user):
        raise AssertionError("direct catalog facts should not call LLM")

    orchestrator=AdvisoryOrchestrator(Engine(),Store(),LLMTasks(None,stub=unused_llm))
    result=asyncio.run(orchestrator.answer("session","owner","key","What kind of product is this?"))
    assert result["outcome"] == "answered"
    assert "Tempered Glass" in result["reply_text"]
    assert result["citations"][0]["fact"] == "type-id"


def test_turn_understanding_retries_once_and_checks_quote_is_verbatim():
    calls = []
    systems = []
    users = []

    async def stub(schema_id, system, user):
        calls.append(schema_id)
        systems.append(system)
        users.append(user)
        if len(calls) == 1:
            raise RuntimeError("transient")
        return {"intent":"detail","extracted_criteria":[{"criterion_key":"budget","value":"1000","source_quote":"under 1000"}]}

    tasks = LLMTasks(None,stub=stub)
    result = asyncio.run(tasks.understand("Keep it under 1000",[{
        "product_id":"p1","product_name":"Laptop 4GB 1TB","category":"Computers","position":1,
    }],{},None,[],[]))
    assert result.extracted_criteria[0].value == "1000"
    assert len(calls) == 2
    assert "Retry correction" in systems[1]
    assert "Laptop 4GB 1TB" not in users[0]


def test_turn_understanding_corrects_invented_quote_on_retry():
    systems = []

    async def stub(schema_id, system, user):
        systems.append(system)
        if len(systems) == 1:
            return {"intent":"detail","extracted_criteria":[
                {"criterion_key":"system_memory","value":"4GB","source_quote":"4GB"}]}
        return {"intent":"detail","extracted_criteria":[]}

    result = asyncio.run(LLMTasks(None,stub=stub).understand(
        "What is the system memory?",[
            {"product_id":"p1","product_name":"Laptop 4GB 1TB","category":"Computers","position":1}
        ],{},None,[],[]))
    assert result.extracted_criteria == []
    assert len(systems) == 2 and "previous output used source_quote text" in systems[1]


def test_turn_understanding_normalizes_unprompted_clarification_reply():
    async def stub(schema_id, system, user):
        return {
            "intent":"clarification_reply",
            "extracted_criteria":[{"criterion_key":"system_memory","value":"not specified",
                                   "source_quote":"What is the system memory?"}],
            "clarification_needed":True,
            "pending_field":"system_memory",
            "clarification_question":"What memory do you mean?",
        }

    result = asyncio.run(LLMTasks(None,stub=stub).understand(
        "What is the system memory?",[{"category":"Computers","position":1}],{},None,[],[]))
    assert result.intent == "detail"
    assert result.extracted_criteria == []
    assert result.clarification_needed is False
    assert result.pending_field is None


def test_turn_understanding_fails_after_two_invalid_responses():
    async def stub(schema_id, system, user):
        return {"intent":"detail","extracted_criteria":[{"criterion_key":"budget","value":"1000","source_quote":"invented quote"}]}

    with pytest.raises(TemporaryLLMFailure):
        asyncio.run(LLMTasks(None,stub=stub).understand("under 1000",[],{},None,[],[]))


def test_grounded_advice_prompt_requires_exact_single_citation_and_concise_claims():
    captured = {}

    async def stub(schema_id, system, user):
        captured["schema_id"] = schema_id
        captured["system"] = system
        return {"outcome":"insufficient_evidence","reply_text":"I cannot verify that detail.","claims":[]}

    asyncio.run(LLMTasks(None,stub=stub).generate(
        {"product_id":"p1"},[],[],[],[],{}))
    assert captured["schema_id"] == "v3.grounded-advice.v1"
    assert "copy a supplied fact_id or rubric_id exactly" in captured["system"]
    assert "set the other citation field to null" in captured["system"]
    assert "at most three claims" in captured["system"]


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
