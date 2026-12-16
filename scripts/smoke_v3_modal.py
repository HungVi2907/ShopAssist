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
        print(json.dumps({
            "status":"PASS","turn_understanding":{"intent":turn.intent,"telemetry":turn_telemetry},
            "grounded_advice":{"outcome":advice.outcome,"telemetry":advice_telemetry},
        },ensure_ascii=False,indent=2))
        return 0
    finally:
        await gateway.aclose()


if __name__ == "__main__":
    raise SystemExit(asyncio.run(main()))
