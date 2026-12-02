"""Run Stage 10 through FastAPI with native Ollama and the configured real catalog."""

from __future__ import annotations

import argparse
import asyncio
from collections import defaultdict
from dataclasses import dataclass
import json
import logging
import os
from pathlib import Path
import time
from uuid import uuid4

import httpx


SPORTS = "Tìm đồ thể thao dưới 2.000 INR"
ANSWER = "giày nam"
FOUND = {"SUCCESS", "DETERMINISTIC_FALLBACK"}


@dataclass(frozen=True)
class Turn:
    label: str
    query: str
    statuses: frozenset[str]
    budget: int | None = None
    category: str | None = None
    questions: int | None = None
    mode: str | None = None
    replay_of: str | None = None


CASES = (
    ("sports", (
        Turn("start", SPORTS, frozenset({"CLARIFICATION_REQUIRED"}), questions=1, mode="ask"),
        Turn("answer", ANSWER, frozenset(FOUND), budget=2000, category="Footwear"),
        Turn("retry", SPORTS, frozenset({"CLARIFICATION_REQUIRED"}), questions=1, mode="ask", replay_of="start"),
        Turn("revise", "tăng lên 3.000 INR", frozenset(FOUND), budget=3000, category="Footwear"),
    )),
    ("topic", (
        Turn("start", SPORTS, frozenset({"CLARIFICATION_REQUIRED"}), questions=1, mode="ask"),
        Turn("change", "Thôi, tìm tai nghe", frozenset(FOUND | {"NO_RESULTS"})),
    )),
    ("limit", (
        Turn("start", SPORTS, frozenset({"CLARIFICATION_REQUIRED"}), questions=1, mode="ask"),
        Turn("repeat_with_new_id", "đồ để tập", frozenset({"CLARIFICATION_REQUIRED"}), questions=2, mode="ask"),
        Turn("wait", "đồ để tập", frozenset({"CLARIFICATION_REQUIRED"}), questions=2, mode="waiting_for_input"),
        Turn("resume", ANSWER, frozenset(FOUND), budget=2000, category="Footwear"),
    )),
    ("sports_after_search", (
        Turn("previous", "running shoes under 2000 INR", frozenset(FOUND), budget=2000, category="Footwear"),
        Turn("start", "tôi muốn tìm đồ thể thao", frozenset({"CLARIFICATION_REQUIRED"}), questions=1, mode="ask"),
        Turn("answer", ANSWER, frozenset(FOUND), category="Footwear"),
    )),
    ("catalog_inquiries", (
        Turn("previous", "running shoes under 2000 INR", frozenset(FOUND), budget=2000, category="Footwear"),
        Turn("greeting", "chào bạn", frozenset({"GREETING"})),
        Turn("electronics", "shop có đồ điện tử không", frozenset({"CLARIFICATION_REQUIRED"}), questions=1, mode="ask"),
        Turn("clothing", "shop có quần áo không", frozenset({"UNSUPPORTED_INTENT"})),
        Turn("answer", "tai nghe", frozenset(FOUND | {"NO_RESULTS"})),
    )),
    ("without_brand", (Turn("search", "running shoes under 2000 INR", frozenset(FOUND), budget=2000, category="Footwear"),)),
    ("empty_catalog", (Turn("search", "running shoes under 1 INR", frozenset({"NO_RESULTS"}), budget=1),)),
    ("viet_typo", (Turn("search", "già thể thao nam", frozenset(FOUND), category="Footwear"),)),
    ("laptop_sleeve", (Turn("search", "laptop sleeve", frozenset(FOUND | {"NO_RESULTS"})),)),
)


class BranchLog(logging.Handler):
    def __init__(self):
        super().__init__(logging.DEBUG)
        self.branches = defaultdict(list)
        self.replays = set()

    def emit(self, record):
        if record.msg == "[%s] LangGraph node=%s next=%s reason=%s":
            request_id, node, destination, reason = record.args
            self.branches[request_id].append({"node": node, "next": destination, "reason": reason})
        elif record.msg == "[%s] Replayed completed recommendation turn.":
            self.replays.add(record.args[0])


def observe_graph(app, traces, branch_log):
    """Read Python's validated state from the actual run without substituting any stage."""
    from shopassist.api.services.shopping_request import ShoppingRequest

    graph = app.state.orchestrator._graph
    run = graph.run

    async def observed(context):
        started = time.perf_counter()
        try:
            await run(context)
        finally:
            elapsed_ms = (time.perf_counter() - started) * 1000
            state = context.turn_state
            response = state.get("response")
            verified = bool(state.get("constraints_validated"))
            reranked = state.get("reranking_result")
            recommendation = state.get("recommendation_result")
            shopping = None
            if context.request.session_id:
                checkpoint = await graph._session_graph.aget_state(
                    {"configurable": {"thread_id": context.request.session_id}},
                )
                if saved := checkpoint.values.get("shopping_request"):
                    shopping = ShoppingRequest.model_validate(saved)
            if reranked and reranked.products:
                search = "found"
            elif response and response.status == "NO_RESULTS":
                search = "no_results"
            elif "phase10_hybrid_retrieval" in context.stage_latencies:
                search = "error"
            else:
                search = "not_run"
            explanation = "not_run"
            if recommendation:
                explanation = {
                    "SUCCESS": "grounded_generation",
                    "DETERMINISTIC_FALLBACK": "deterministic_fallback",
                }.get(recommendation.status.value, "error")
            constraints = state["query_result"].output.hard_constraints if verified else None
            traces[context.request_id] = {
                "gateway_request_id": context.gateway_request_id,
                "understanding": "verified" if verified else "not_verified",
                "search": search,
                "explanation": explanation,
                "replayed": context.request_id in branch_log.replays,
                "constraints": constraints.model_dump(exclude_none=True) if constraints else {},
                "price_semantics": state.get("price_boundary_semantics", {}),
                "shopping_request_id": shopping.request_id if shopping else None,
                "audience": shopping.fields.audience if shopping else None,
                "product_type": shopping.fields.product_type if shopping else None,
                "questions_asked": shopping.questions_asked if shopping else None,
                "graph_wall_ms": round(elapsed_ms, 2),
                "stage_ms": {key: round(value, 2) for key, value in context.stage_latencies.items()},
            }

    graph.run = observed


def check_turn(case, turn, body, trace, earlier):
    issues = []
    if body.get("status") not in turn.statuses:
        issues.append(f"Expected one of {sorted(turn.statuses)}")
    clarification = body.get("clarification") or {}
    if turn.questions is not None and (
        clarification.get("mode") != turn.mode or clarification.get("questions_asked") != turn.questions
    ):
        issues.append("Unexpected clarification mode or question count")
    if case in {"sports", "topic", "limit", "sports_after_search"} and turn.label == "start" and clarification.get("field") != "product_type":
        issues.append("Initial question must ask for the product type")
    products = body.get("products", [])
    constraints = trace.get("constraints", {})
    if turn.budget is not None and (
        constraints.get("max_price") != turn.budget
        or trace.get("price_semantics", {}).get("max_inclusive") is not False
        or any(product["discounted_price"] >= turn.budget for product in products)
    ):
        issues.append("Strict price boundary was not verified")
    if turn.category and (
        body.get("metadata", {}).get("applied_constraints", {}).get("category") != turn.category
        or any(product["category"] != turn.category for product in products)
    ):
        issues.append("Expected catalog category was not applied")
    if body.get("status") in FOUND and not products:
        issues.append("Expected verified products")
    if case in {"sports", "limit", "sports_after_search"} and turn.label in {"answer", "revise", "resume"}:
        if trace.get("audience") != "men" or trace.get("shopping_request_id") != earlier["start"]["trace"].get("shopping_request_id"):
            issues.append("The original request and men's footwear context should be preserved")
    if case == "sports_after_search" and turn.label == "answer" and constraints.get("max_price") is not None:
        issues.append("The budget from the completed search leaked into the new request")
    if case == "catalog_inquiries":
        unchanged_from = {"greeting": "previous", "clothing": "electronics"}.get(turn.label)
        if unchanged_from and (
            trace.get("shopping_request_id") != earlier[unchanged_from]["trace"].get("shopping_request_id")
            or trace.get("questions_asked") != earlier[unchanged_from]["trace"].get("questions_asked")
            or trace.get("stage_ms")
        ):
            issues.append("The informational turn should preserve the request and skip model inference")
        if turn.label == "electronics" and clarification.get("field") != "product_type":
            issues.append("The catalog question must ask for a specific product type")
        if turn.label == "answer" and (
            constraints.get("category") != "Mobiles & Accessories" or constraints.get("max_price") is not None
        ):
            issues.append("The electronics reply should search without the previous budget")
    if case == "topic" and turn.label == "change" and (
        constraints.get("max_price") is not None
        or trace.get("shopping_request_id") == earlier["start"]["trace"].get("shopping_request_id")
    ):
        issues.append("Topic change should start a request without the previous budget")
    if case == "laptop_sleeve" and any(
        "sleeve" not in product["product_name"].casefold() or "backpack" in product["product_name"].casefold()
        for product in products
    ):
        issues.append("A product is not a laptop sleeve")
    if turn.replay_of and (
        {k: v for k, v in body.items() if k != "request_id"}
        != {k: v for k, v in earlier[turn.replay_of]["body"].items() if k != "request_id"}
        or body.get("request_id") == earlier[turn.replay_of]["body"].get("request_id")
        or not trace.get("replayed")
    ):
        issues.append("Retry should reuse the business response with a new request ID")
    return issues


async def run(args):
    from shopassist.api.main import create_app
    from shopassist.api.schemas import RecommendationResponse

    app = create_app()
    branches = BranchLog()
    logger = logging.getLogger("shopassist.api.services.recommendation_graph")
    logger.setLevel(logging.DEBUG)
    logger.addHandler(branches)
    traces = {}
    records = []
    with (args.out / "api.jsonl").open("x", encoding="utf-8") as output:
        async with app.router.lifespan_context(app):
            settings = app.state.settings
            observe_graph(app, traces, branches)
            async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test") as client:
                ready = await client.get("/api/v1/health")
                print(f"Readiness HTTP {ready.status_code}: {ready.json()['components']}", flush=True)
                output.write(json.dumps({"kind": "health", "status": ready.status_code, "body": ready.json()}) + "\n")
                output.flush()
                if ready.status_code != 200:
                    return 1
                output.write(json.dumps({
                    "kind": "configuration", "orchestration": settings.api_orchestration,
                    "checkpoint": settings.api_checkpoint_backend, "reranking": settings.api_reranking_method,
                    "retrieval_top_n": settings.api_retrieval_top_n,
                    "tfidf_documents": len(app.state.tfidf_index.product_ids),
                    "catalog_texts": len(app.state.product_text_provider.texts),
                    "gateway_config": str(args.gateway_config), "catalog": "configured Supabase with pgvector",
                }) + "\n")
                print(f"Mode {settings.api_orchestration}; checkpoint {settings.api_checkpoint_backend}", flush=True)
                for case, turns in CASES:
                    if args.case and case not in args.case:
                        continue
                    session_id = f"stage10-{uuid4().hex}"
                    earlier = {}
                    for turn in turns:
                        request_id = f"stage10-{uuid4().hex}"
                        response = await client.post(
                            "/api/v1/recommend",
                            headers={"X-Request-ID": request_id},
                            json={"query": turn.query, "session_id": session_id, "turn_id": turn.replay_of or turn.label, "top_k": 3},
                        )
                        body = response.json()
                        if response.status_code == 200:
                            RecommendationResponse.model_validate(body)
                        trace = traces.get(response.headers.get("X-Request-ID"), {})
                        row = {
                            "case": case, "turn": turn.label, "query": turn.query, "http_status": response.status_code,
                            "body": body, "trace": trace, "branches": branches.branches[response.headers.get("X-Request-ID")],
                            "issues": check_turn(case, turn, body, trace, earlier),
                        }
                        earlier[turn.label] = row
                        records.append(row)
                        output.write(json.dumps(row, ensure_ascii=False) + "\n")
                        output.flush()
                        print(f"{case}/{turn.label} {response.status_code} {body.get('status')} "
                              f"{trace.get('graph_wall_ms')} ms {row['issues']}", flush=True)
    return int(any(record["issues"] for record in records))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--gateway-config", required=True, type=Path)
    parser.add_argument("--out", required=True, type=Path)
    parser.add_argument("--case", action="append", choices=[name for name, _ in CASES])
    args = parser.parse_args()
    args.out.mkdir(parents=True, exist_ok=False)
    os.environ.update(
        API_ORCHESTRATION="langgraph", API_CHECKPOINT_BACKEND="memory",
        HF_HUB_OFFLINE="1", TRANSFORMERS_OFFLINE="1", PGCONNECT_TIMEOUT="5",
        PGOPTIONS="-c default_transaction_read_only=on",
        LLM_GATEWAY_ENABLED="true", LLM_GATEWAY_RUNTIME="ollama_experimental",
        LLM_GATEWAY_CONFIG_PATH=str(args.gateway_config.resolve()), LLM_GATEWAY_AUTO_FAILOVER="false",
        LLM_GATEWAY_MAX_ATTEMPTS_PER_TASK="1",
        LLM_GATEWAY_TELEMETRY_DIR=str(args.out.resolve() / "telemetry"),
    )
    from shopassist.db.connection import ensure_windows_event_loop_policy

    ensure_windows_event_loop_policy()
    raise SystemExit(asyncio.run(run(args)))


if __name__ == "__main__":
    main()
