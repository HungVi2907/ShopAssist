"""Live structured-JSON smoke test for both V3 Modal Gateway tasks."""

from __future__ import annotations

import asyncio
import json
import logging
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "src"))

from shopassist.advice.gateway import build_v3_modal_gateway, warm_v3_modal_gateway  # noqa: E402
from shopassist.advice.llm_tasks import LLMTasks  # noqa: E402
from shopassist.advice.prechecks import run_prechecks  # noqa: E402
from shopassist.advice.verifier import (  # noqa: E402
    InvalidGrounding, effective_comparison_outcome, verify_comparison_output,
)
from shopassist.llm_gateway.config import GatewaySettings  # noqa: E402


async def main() -> int:
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s %(message)s")
    settings = GatewaySettings()
    if not settings.enabled:
        raise SystemExit("LLM Gateway is disabled")
    gateway = build_v3_modal_gateway(settings)
    tasks = LLMTasks(gateway, timeout_seconds=180)
    try:
        if not await warm_v3_modal_gateway(gateway, timeout_seconds=180):
            raise SystemExit("Modal vLLM did not become ready within 180 seconds")
        turn = await tasks.understand("Do you have enough verified information to advise me?", [], {}, None, [], [])
        turn_telemetry = tasks.telemetry[:]
        tasks.telemetry.clear()
        advice = await tasks.generate(
            {"product_id":"smoke-product","product_name":"Smoke test product","category":"Computers","sub_domain":"general"},
            [], [], [], [], {},
        )
        advice_telemetry = tasks.telemetry[:]
        if advice.outcome != "insufficient_evidence":
            raise AssertionError("Empty-evidence smoke prompt must abstain")
        products = [
            {"product_id":"smoke-keyboard-a","product_name":"Smoke Keyboard A","category":"Computers",
             "sub_domain":"keyboard","position":1},
            {"product_id":"smoke-keyboard-b","product_name":"Smoke Keyboard B","category":"Computers",
             "sub_domain":"keyboard","position":2},
        ]
        facts = [
            {"product_id":"smoke-keyboard-a","fact_id":"smoke-noise-a","fact_key":"noise_level",
             "value":35,"unit":"dB","source_kind":"catalog_record","source_ref":"smoke"},
            {"product_id":"smoke-keyboard-b","fact_id":"smoke-noise-b","fact_key":"noise_level",
             "value":40,"unit":"dB","source_kind":"catalog_record","source_ref":"smoke"},
            {"product_id":"smoke-keyboard-a","fact_id":"smoke-price-a","fact_key":"discounted_price",
             "value":1200,"unit":"INR","source_kind":"catalog_record","source_ref":"smoke"},
            {"product_id":"smoke-keyboard-b","fact_id":"smoke-price-b","fact_key":"discounted_price",
             "value":1800,"unit":"INR","source_kind":"catalog_record","source_ref":"smoke"},
        ]
        checks = run_prechecks(products, facts, [], {"budget":"under 1,500 INR"}, ["noise_level"])
        question = "Compare the two keyboards' listed noise levels, stating each value and product. Then separately state which products fit the 1,500 INR budget."
        comparison = await tasks.generate_comparison(
            question, products, checks["comparison_matrix"], checks["findings"], checks["conflicts"],
            checks["rubrics"], {"budget":"under 1,500 INR"},
        )
        try:
            comparison_citations = verify_comparison_output(
                comparison, products, facts, checks["rubrics"], checks["conflicts"]
            )
        except InvalidGrounding as exc:
            raise AssertionError(
                f"Comparison smoke output failed grounding ({exc}): {comparison.model_dump(mode='json')}"
            ) from exc
        comparison_outcome = effective_comparison_outcome(comparison, products, checks["conflicts"])
        if comparison_outcome != "answered" or {"smoke-noise-a", "smoke-noise-b"} - {
            citation["fact"] for citation in comparison_citations
        }:
            raise AssertionError(
                "Comparison smoke must answer from evidence for both selected products; "
                f"output={comparison.model_dump(mode='json')}, citations={comparison_citations}"
            )
        comparison_telemetry = tasks.telemetry[:]
        print(json.dumps({
            "status":"PASS","turn_understanding":{"intent":turn.intent,"telemetry":turn_telemetry},
            "grounded_advice":{"outcome":advice.outcome,"telemetry":advice_telemetry},
            "grounded_comparison":{"outcome":comparison_outcome,"model_outcome":comparison.outcome,
                                   "claims":[claim.model_dump() for claim in comparison.claims],
                                   "citation_count":len(comparison_citations),"telemetry":comparison_telemetry},
        },ensure_ascii=False,indent=2))
        return 0
    finally:
        await gateway.aclose()


if __name__ == "__main__":
    raise SystemExit(asyncio.run(main()))
