"""Artifact readers and schema evidence keep their historical formats."""

import hashlib
import json
import os

import pytest
from pydantic import BaseModel, Field

from shopassist.evaluation import artifacts, silver
from shopassist.llm_gateway.schemas import GatewayRequest, TaskType


def test_required_reports_and_resumable_silver_inputs_keep_distinct_missing_file_rules(tmp_path):
    missing = tmp_path / "missing.jsonl"
    with pytest.raises(FileNotFoundError):
        artifacts.read_jsonl(missing)
    assert silver.read_jsonl(missing) == []
    (tmp_path / "invalid.jsonl").write_text('{"ok": true}\n[]\n', encoding="utf-8")
    with pytest.raises(ValueError, match=r"invalid\.jsonl:2: JSONL rows must be objects"):
        artifacts.read_jsonl(tmp_path / "invalid.jsonl")


def test_report_writer_preserves_utf8_and_does_not_overwrite_evidence(tmp_path):
    path = tmp_path / "reports" / "report.json"
    artifacts.write_json_report(path, {"query": "giày"})
    content = ('{\n  "query": "giày"\n}'.replace("\n", os.linesep)).encode("utf-8")
    assert path.read_bytes() == content
    assert artifacts.file_sha256(path) == hashlib.sha256(content).hexdigest()
    with pytest.raises(FileExistsError):
        artifacts.write_json_report(path, {"query": "tai nghe"})
    assert path.read_bytes() == content


def test_invalid_report_payload_leaves_the_path_reusable(tmp_path):
    path = tmp_path / "report.json"
    with pytest.raises(TypeError):
        artifacts.write_json_report(path, {"query": object()})
    assert not path.exists()
    artifacts.write_json_report(path, {"query": "giày"})
    assert json.loads(path.read_text(encoding="utf-8")) == {"query": "giày"}


def test_validation_clis_share_the_gateway_schema_fingerprint():
    from scripts.validate_phase18_5 import fp
    from scripts.validate_v2_shopping_turn import fingerprint

    class QuerySchema(BaseModel):
        name: str = Field(description="Loại sản phẩm")

    schema = QuerySchema.model_json_schema()
    historical = hashlib.sha256(json.dumps(schema, sort_keys=True).encode("utf-8")).hexdigest()
    request = GatewayRequest(
        task=TaskType.QUERY_UNDERSTANDING,
        request_id="fixture",
        task_id="schema",
        schema_id="phase8.intent.flat.v1",
        system_prompt="system",
        user_prompt="fixture",
        response_schema=QuerySchema,
    )
    assert request.schema_fingerprint == fp(QuerySchema) == fingerprint(schema) == historical
