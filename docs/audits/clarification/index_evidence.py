"""Create a compact index into the scenario traces."""

import csv
import json
from pathlib import Path


ROOT = Path(__file__).resolve().parent
FIELDS = (
    "trace", "line", "case", "step", "http", "status", "question_mode", "unresolved_field",
    "lifecycle_before", "lifecycle_after", "questions_asked", "max_price", "search_operator",
    "same_request", "gateway_calls", "model_dispatches", "embedding_calls", "retrieval",
    "reranking", "generation", "elapsed_ms",
)


def rows():
    for file in ("controlled.jsonl", "live.jsonl"):
        with (ROOT / file).open(encoding="utf-8") as trace:
            for number, line in enumerate(trace, 1):
                data = json.loads(line)
                api = data.get("api_response")
                item = {"trace": file, "line": number, "case": data["case"], "step": data["step"]}
                if api is None:
                    yield {**item, "status": "TELEGRAM_RENDER"}
                    continue
                before = data["previous_shopping_request"] or {}
                after = (data["checkpoint_after"] or {}).get("shopping_request", {})
                detail = api.get("clarification") or {}
                pending = after.get("pending_question") or {}
                price = after.get("fields", {}).get("max_price") or {}
                stages = {event["node"] for event in data["nodes"]}
                search = data["dense"][0] if data["dense"] else {}
                inclusive = search.get("price_semantics", [None, None])[1]
                yield {
                    **item, "http": data["http_status"], "status": api.get("status", api.get("error")),
                    "question_mode": detail.get("mode"), "unresolved_field": pending.get("field", after.get("clarification_field")),
                    "lifecycle_before": before.get("lifecycle"), "lifecycle_after": after.get("lifecycle"),
                    "questions_asked": after.get("questions_asked"), "max_price": price.get("amount"),
                    "search_operator": "<=" if inclusive is True else "<" if inclusive is False else None,
                    "same_request": before["request_id"] == after.get("request_id") if before else None,
                    "gateway_calls": data["gateway_calls"], "model_dispatches": data["model_dispatches"],
                    "embedding_calls": len(data["embedding"]), "retrieval": "retrieve_catalog" in stages,
                    "reranking": "rerank_products" in stages, "generation": "generate_recommendations" in stages,
                    "elapsed_ms": data["total_latency_ms"],
                }


if __name__ == "__main__":
    with (ROOT / "trace_index.tsv").open("w", encoding="utf-8", newline="") as output:
        writer = csv.DictWriter(output, fieldnames=FIELDS, delimiter="\t", lineterminator="\n")
        writer.writeheader()
        writer.writerows(rows())
