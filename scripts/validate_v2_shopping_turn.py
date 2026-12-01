"""Probe local Ollama and prepare isolated Stage 05 route evidence for the API fixture."""

from __future__ import annotations

import argparse
import asyncio
from datetime import datetime, timedelta, timezone
from hashlib import sha256
import json
from pathlib import Path
from shutil import copy2

import httpx
import yaml

from shopassist.api.services.clarification import clarify_request
from shopassist.api.services.shopping_followup import start_sporting_goods_request, validate_shopping_proposal
from shopassist.api.services.shopping_request import FieldEvidence
from shopassist.llm.schemas import QueryUnderstandingOutput, QueryUnderstandingResult
from shopassist.llm.shopping_turn import SHOPPING_TURN_PROMPT, ShoppingTurnProposal, shopping_turn_input
from shopassist.llm_gateway.config import GatewaySettings, Options, load_gateway_config
from shopassist.llm_gateway.schema_ids import SHOPPING_TURN_PROFILE, SHOPPING_TURN_SCHEMA_ID
from shopassist.recommendation.local import LocalRecommendationGenerator
from shopassist.recommendation.schemas import RecommendationStatus
from shopassist.reranking.core import RerankedProduct


def fingerprint(schema: dict) -> str:
    return sha256(json.dumps(schema, sort_keys=True).encode()).hexdigest()


def settings(path: Path) -> GatewaySettings:
    return GatewaySettings(
        _env_file=None, enabled=True, runtime="ollama_experimental", config_path=path.resolve(),
        auto_failover=False, max_attempts_per_task=1,
    )


async def qualify_proposal(client: httpx.AsyncClient, model: str, options: Options):
    schema = ShoppingTurnProposal.model_json_schema()
    active = None
    records = []
    for index, (message, action) in enumerate((
        ("Tìm đồ thể thao dưới 2.000 INR", "new_request"),
        ("giày nam", "supplement"),
        ("tăng lên 3.000 INR", "revise"),
        ("Thôi, tìm tai nghe", "new_request"),
    ), 1):
        source = FieldEvidence(turn_id=f"stage05-probe-{index}", text=message)
        pending = active.pending_question.model_dump() if active and active.pending_question else None
        fields = active.fields.model_dump(exclude_defaults=True) if active else {}
        response = await client.post("/api/chat", json={
            "model": model, "format": schema, "stream": False,
            "options": {
                "temperature": options.temperature, "seed": options.seed,
                "num_ctx": options.context_limit_tokens, "num_predict": options.max_output_tokens,
            },
            "messages": [
                {"role": "system", "content": SHOPPING_TURN_PROMPT},
                {"role": "user", "content": shopping_turn_input(message, fields, pending)},
            ],
        })
        response.raise_for_status()
        envelope = response.json()
        if envelope.get("model") != model or not envelope.get("done") or envelope.get("done_reason") != "stop":
            raise RuntimeError("Ollama did not finish the Stage 05 proposal")
        proposal = ShoppingTurnProposal.model_validate_json(envelope["message"]["content"])
        draft = start_sporting_goods_request(source)
        decision = validate_shopping_proposal(proposal, active, source, draft)
        if decision is None or proposal.action != action:
            raise RuntimeError(f"Stage 05 probe {index} failed validation: {proposal.model_dump_json()}")
        active = decision.request
        if active is not None and active is draft:
            active, _, _ = clarify_request(active, "auto")
        records.append({"message": message, "proposal": proposal.model_dump(), "semantic_query": decision.semantic_query})
        if index == 2 and (active.fields.max_price.amount, active.fields.max_price.operator) != (2000, "<"):
            raise RuntimeError("Supplement changed the price ceiling")
        if index == 3 and (active.fields.max_price.amount, active.fields.max_price.operator) != (3000, "<"):
            raise RuntimeError("Revision did not preserve the price operator")
    return schema, records


async def qualify_fixture_generation(client: httpx.AsyncClient):
    source = FieldEvidence(turn_id="fixture", text="Tìm đồ thể thao dưới 2.000 INR")
    draft = start_sporting_goods_request(source)
    constraints, _ = draft.search_constraints()
    constraints.category = "Footwear"
    query = QueryUnderstandingResult(query="giày nam", output=QueryUnderstandingOutput(
        semantic_query="men's sports shoes", hard_constraints=constraints,
    ))
    shoe = RerankedProduct(
        product_id="puma-z", original_rank=1, reranked_rank=1, product_name="Puma Track Running Shoes",
        retrieval_text="Product: Puma Track Running Shoes | Specifications: Ideal For: Men", category="Footwear",
        brand="Puma", discounted_price=1999, rating=None, rrf_score=0.03, sources={}, metadata={}, final_score=0.03,
    )
    result, diagnostic = await LocalRecommendationGenerator(client=client).evaluate(query, [shoe], language="auto")
    if result.status != RecommendationStatus.SUCCESS:
        raise RuntimeError(f"Ollama did not generate grounded evidence for the fixture: {result.status.value}")
    return diagnostic["request_schema"], diagnostic["parsed"]


async def validate(base: Path, out: Path) -> None:
    original = load_gateway_config(settings(base))
    raw = original.model_dump(by_alias=True, exclude_none=True)
    query_route = original.routes["native_query"]
    provider = original.providers[query_route.provider]
    if provider.endpoint != "http://127.0.0.1:11434" or provider.credential_env:
        raise ValueError("Stage 05 validation requires the local, credential-free Ollama endpoint")
    route_template = yaml.safe_load(Path("config/llm_gateway_ollama_experimental.yaml").read_text(encoding="utf-8"))
    stage_route = route_template["routes"]["native_shopping_turn"]
    stage_route.update(provider=query_route.provider, model=query_route.model)
    options = Options.model_validate(stage_route["options"])

    async with httpx.AsyncClient(base_url=provider.endpoint, trust_env=False, timeout=45) as client:
        tags = await client.get("/api/tags")
        tags.raise_for_status()
        identity = next(model for model in tags.json()["models"] if model["name"] == query_route.model)
        if identity["digest"] != provider.model_digest:
            raise RuntimeError("Ollama digest differs from the base evidence")
        proposal_schema, proposals = await qualify_proposal(client, query_route.model, options)
        r3_schema, selection = await qualify_fixture_generation(client)

    now = datetime.now(timezone.utc)
    if not original._native_evidence or min(e.valid_until for e in original._native_evidence.values()) <= now:
        raise RuntimeError("Provide a base configuration with fresh, verified Q1S and R3 evidence")
    out.mkdir(parents=True, exist_ok=False)
    for evidence in original._native_evidence.values():
        artifact = out / evidence.artifact_ref
        artifact.parent.mkdir(parents=True, exist_ok=True)
        copy2(base.parent / evidence.artifact_ref, artifact)
    for route in original.routes.values():
        for ref in {route.approval.evidence_ref, route.cost.evidence_ref} - {None}:
            (out / ref).parent.mkdir(parents=True, exist_ok=True)
            copy2(base.parent / ref, out / ref)

    artifact_name = "stage05-live-evidence.json"
    artifact = {
        "scope": "Stage 05 local experimental validation", "verified_at": now.isoformat(),
        "model": identity["name"], "digest": identity["digest"], "proposals": proposals,
        "proposal_schema": proposal_schema, "fixture_selection_schema": r3_schema, "fixture_selection": selection,
        "base_recommendation_artifact_sha256": original._native_evidence["native_recommendation"].artifact_sha256,
    }
    blob = json.dumps(artifact, ensure_ascii=False, indent=2).encode("utf-8")
    (out / artifact_name).write_bytes(blob)
    ref = "native_shopping_turn.yaml"
    stage_route.update(enabled=True, approval={"status": "approved", "evidence_ref": ref},
                       cost={"class": "free", "evidence_ref": ref})
    (out / ref).write_text(yaml.safe_dump({
        "route_id": "native_shopping_turn", "task": "query_understanding", "provider": query_route.provider,
        "endpoint": provider.endpoint, "model": query_route.model, "schema_id": SHOPPING_TURN_SCHEMA_ID,
        "structured_mode": "ollama_schema", "status": "valid", "approval": "approved", "scope": "experimental",
        "cost_class": "free", "model_digest": provider.model_digest, "inference_options": options.model_dump(),
        "schema_fingerprints": [fingerprint(proposal_schema)], "artifact_ref": artifact_name,
        "artifact_sha256": sha256(blob).hexdigest(), "valid_until": (now + timedelta(hours=24)).isoformat(),
    }), encoding="utf-8")

    r3 = original._native_evidence["native_recommendation"].model_dump(mode="json")
    r3.update(artifact_ref=artifact_name, artifact_sha256=sha256(blob).hexdigest(),
              schema_fingerprints=sorted({*r3["schema_fingerprints"], fingerprint(r3_schema)}))
    for r3_ref in {original.routes["native_recommendation"].approval.evidence_ref,
                   original.routes["native_recommendation"].cost.evidence_ref}:
        (out / r3_ref).write_text(yaml.safe_dump(r3), encoding="utf-8")
    raw["routes"]["native_shopping_turn"] = stage_route
    raw["tasks"]["query_understanding"]["profiles"][SHOPPING_TURN_PROFILE] = {
        "schema_id": SHOPPING_TURN_SCHEMA_ID, "route_ids": ["native_shopping_turn"],
    }
    config = out / "gateway.yaml"
    config.write_text(yaml.safe_dump(raw, sort_keys=False), encoding="utf-8")
    load_gateway_config(settings(config))
    print(config.resolve())


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--base-config", type=Path, required=True)
    parser.add_argument("--out", type=Path, required=True)
    args = parser.parse_args()
    asyncio.run(validate(args.base_config, args.out))
