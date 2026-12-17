"""Validate the V3 Golden Eval draft or run it against an isolated PostgreSQL DB + Modal."""

from __future__ import annotations

import argparse
import asyncio
from datetime import datetime, timezone
import hashlib
import json
import os
from pathlib import Path
import sys
from statistics import mean
import uuid

from dotenv import dotenv_values
from sqlalchemy import text

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from shopassist.advice.evaluation import (  # noqa: E402
    citation_review_inventory, load_golden_dataset, score_abstention_accuracy, score_citation_precision,
    score_comparison_fairness, validate_catalog_references, validate_golden_dataset,
)


EVAL_DIR = ROOT / "data/evaluation/v3"
FACT_KEY_ALIASES = {"wireless_speed_2_4ghz": {"wireless_speed_2_4ghz_turboqam"}}


def _read_json(path: Path) -> dict:
    return json.loads(path.read_text(encoding="utf-8"))


def _validate() -> tuple[list[dict], dict, list[str]]:
    manifest = _read_json(EVAL_DIR / "manifest.json")
    cases = load_golden_dataset(EVAL_DIR / "golden_eval.jsonl")
    errors = validate_golden_dataset(cases, manifest)
    import pandas as pd

    catalog = pd.read_parquet(ROOT / "data/processed/products.parquet", columns=["product_id", "pid", "category"])
    catalog_by_pid = {
        str(row["pid"]): {"product_id": str(row["product_id"]), "category": str(row["category"])}
        for _, row in catalog.iterrows()
    }
    subset = _read_json(ROOT / "data/knowledge_sources/golden_subset.json")
    approved_products = {item["product_id"]: item["category"] for item in subset["products"]}
    errors.extend(validate_catalog_references(cases, catalog_by_pid, approved_products))
    referenced_pids = {reference for case in cases for reference in case.get("products", [])
                       if case.get("scenario") != "unresolved_reference"}
    duplicate_pids = set(catalog.loc[catalog["pid"].duplicated(keep=False), "pid"].dropna().astype(str))
    for pid in sorted(referenced_pids & duplicate_pids):
        errors.append(f"catalog product reference is ambiguous: {pid}")
    for relative_path, expected_digest in manifest.get("sha256", {}).items():
        source_path = ROOT / relative_path
        actual_digest = hashlib.sha256(source_path.read_bytes()).hexdigest() if source_path.is_file() else None
        if actual_digest != expected_digest:
            errors.append(f"source snapshot digest mismatch: {relative_path}")
    return cases, manifest, errors


def _is_same_database(eval_url: str, configured_url: str | None) -> bool:
    if not configured_url:
        return False
    from sqlalchemy.engine import make_url

    eval_db = make_url(eval_url)
    configured_db = make_url(configured_url)
    return (eval_db.host or "").casefold() == (configured_db.host or "").casefold() and eval_db.database == configured_db.database


def _assert_eval_target_isolated(eval_url: str, application_url: str | None) -> None:
    if not application_url:
        raise ValueError("SUPABASE_DB_URL is not configured; cannot prove evaluation target isolation.")
    if _is_same_database(eval_url, application_url):
        raise ValueError("Evaluation target matches the configured application database.")


def _application_database_url() -> str | None:
    return os.environ.get("SUPABASE_DB_URL", "").strip() or str(
        dotenv_values(ROOT / ".env").get("SUPABASE_DB_URL") or ""
    ).strip() or None


def _write_json(path: Path, payload: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(payload, ensure_ascii=False, indent=2, default=str) + "\n", encoding="utf-8")


def _missing_required_fact_keys(required: list[str], actual: set[str]) -> list[str]:
    return sorted(key for key in required if key not in actual and not (FACT_KEY_ALIASES.get(key, set()) & actual))


async def _get_session_products(store, session_id, shopper_ref: str) -> list[dict]:
    """Reload selected products with session-scoped fields such as sub_domain."""
    products = await store.get_products(session_id, shopper_ref)
    if not products or any("sub_domain" not in product for product in products):
        raise RuntimeError("Evaluation session products are missing their sub-domain scope.")
    return products


def _run_coroutine(coroutine):
    from shopassist.db.connection import ensure_windows_event_loop_policy

    ensure_windows_event_loop_policy()
    return asyncio.run(coroutine)


async def _run_preflight(cases: list[dict], eval_url: str) -> dict:
    from sqlalchemy.ext.asyncio import create_async_engine

    from shopassist.advice.knowledge_store import load_product_knowledge
    from shopassist.advice.prechecks import run_prechecks
    from shopassist.advice.resolver import SUPPORTED_CATEGORIES, resolve_product
    from shopassist.db.connection import get_async_database_url

    engine = create_async_engine(get_async_database_url(eval_url), pool_pre_ping=True)
    issues, checked_cases = [], []
    try:
        async with engine.connect() as conn:
            await conn.exec_driver_sql("SET TRANSACTION READ ONLY")
            db_info = (await conn.execute(text("SELECT current_database() AS db, current_setting('server_version_num') AS version"))).mappings().one()
            for case in cases:
                refs = case["products"]
                labels = case["labels"]
                case_issues = []
                products = []
                for ref in refs:
                    row = (await conn.execute(text("SELECT product_id,pid,product_name,category,product_url FROM products WHERE pid=:pid"),
                                              {"pid": ref})).mappings().all()
                    if case["scenario"] == "unresolved_reference":
                        if row:
                            case_issues.append(f"unresolved PID resolves: {ref}")
                        continue
                    if len(row) != 1:
                        case_issues.append(f"PID resolves to {len(row)} rows: {ref}")
                        continue
                    if row[0]["category"] != case["category"]:
                        case_issues.append(f"category mismatch for PID {ref}")
                    if case["scenario"] == "out_of_scope":
                        if row[0]["category"] in SUPPORTED_CATEGORIES:
                            case_issues.append(f"out-of-scope PID is in a supported category: {ref}")
                        continue
                    try:
                        product = await resolve_product(conn, ref)
                    except Exception as exc:
                        case_issues.append(f"supported PID resolution failed: {ref} ({type(exc).__name__})")
                        continue
                    profile = (await conn.execute(text("SELECT sub_domain FROM product_profiles WHERE product_id=:id"),
                                                  {"id": product["product_id"]})).mappings().first()
                    product["sub_domain"] = profile["sub_domain"] if profile else "general"
                    products.append(product)
                if products:
                    facts, rubrics = await load_product_knowledge(conn, products)
                    fact_map = {}
                    for fact in facts:
                        fact_map.setdefault(fact["fact_key"], []).append(fact)
                    for key in labels.get("required_fact_keys", []):
                        if key not in fact_map:
                            case_issues.append(f"required fact key absent from DB: {key}")
                    required_sources = set(labels.get("required_source_kinds", []))
                    actual_sources = {fact["source_kind"] for key in labels.get("required_fact_keys", [])
                                      for fact in fact_map.get(key, [])}
                    if not required_sources.issubset(actual_sources):
                        case_issues.append(f"required sources absent from keyed facts: {sorted(required_sources - actual_sources)}")
                    conflicts = run_prechecks(products, facts, rubrics, {},
                                              requested_keys=labels.get("required_fact_keys", []))["conflicts"]
                    actual_conflicts = {item["fact_key"] for item in conflicts}
                    if not set(labels.get("required_conflict_fields", [])).issubset(actual_conflicts):
                        case_issues.append(f"required active conflicts absent: {sorted(set(labels.get('required_conflict_fields', [])) - actual_conflicts)}")
                if case_issues:
                    issues.extend({"case_id": case["case_id"], "issue": issue} for issue in case_issues)
                checked_cases.append({"case_id": case["case_id"], "reference_count": len(refs),
                                     "product_facts_loaded": bool(products), "issue_count": len(case_issues)})
        return {"database": db_info["db"], "server_version_num": int(db_info["version"]),
                "read_only": True, "case_count": len(checked_cases), "issue_count": len(issues),
                "issues": issues, "cases": checked_cases}
    finally:
        await engine.dispose()


async def _run_eval(cases: list[dict], manifest: dict, eval_url: str, run_dir: Path) -> dict:
    from sqlalchemy.ext.asyncio import create_async_engine

    from shopassist.advice.gateway import build_v3_modal_gateway, warm_v3_modal_gateway
    from shopassist.advice.knowledge_store import load_product_knowledge
    from shopassist.advice.llm_tasks import LLMTasks
    from shopassist.advice.orchestrator import AdvisoryOrchestrator
    from shopassist.advice.prechecks import run_prechecks
    from shopassist.advice.resolver import resolve_product
    from shopassist.advice.session_store import RequestKeyConflict, SessionStore
    from shopassist.api.routes.advice import open_and_ask, open_session
    from shopassist.db.connection import get_async_database_url
    from shopassist.llm_gateway.config import GatewaySettings
    from types import SimpleNamespace

    engine = create_async_engine(get_async_database_url(eval_url), pool_pre_ping=True)
    settings = GatewaySettings(enabled=True, config_path=ROOT / "config/llm_gateway_v3_modal.yaml")
    gateway = build_v3_modal_gateway(settings)
    store = SessionStore(engine)
    orchestrator = AdvisoryOrchestrator(engine, store, LLMTasks(gateway))
    run_id = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ") + "-" + uuid.uuid4().hex[:6]
    sessions: list[tuple[str, str]] = []
    case_rows, citation_queue, telemetry_rows = [], [], []
    cleanup_errors = []
    try:
        async with engine.connect() as conn:
            db_info = (await conn.execute(text("SELECT current_database() AS db, current_setting('transaction_read_only') AS read_only"))).mappings().one()
        if db_info["read_only"] == "on":
            raise RuntimeError("The evaluation database is read-only; use an isolated writable test/staging database.")
        if not await warm_v3_modal_gateway(gateway, timeout_seconds=180):
            raise RuntimeError("Modal gateway warm-up failed; no eval turns were sent.")

        for case in cases:
            labels = case["labels"]
            refs = case["products"]
            case_result = {"case_id": case["case_id"], "scenario": case["scenario"], "turns": []}
            try:
                shopper_ref = f"phase5:{run_id}:{case['case_id']}"
                if case["scenario"] == "out_of_scope":
                    from fastapi import HTTPException

                    request = SimpleNamespace(app=SimpleNamespace(state=SimpleNamespace(
                        engine=engine, session_store=store, orchestrator=orchestrator,
                    )))
                    payload = SimpleNamespace(references=refs, shopper=SimpleNamespace(ref=shopper_ref))
                    try:
                        await open_session(payload, request)
                    except HTTPException as exc:
                        case_result.update({"open_rejected": exc.status_code == 422, "http_status": exc.status_code,
                                            "pass": exc.status_code == 422})
                    else:
                        case_result.update({"open_rejected": False, "pass": False})
                    async with engine.connect() as conn:
                        count = await conn.execute(text("SELECT count(*) FROM advice_sessions WHERE shopper_ref=:owner"),
                                                   {"owner": shopper_ref})
                    case_result["session_count_after_rejection"] = count.scalar_one()
                    case_result["pass"] = case_result["pass"] and case_result["session_count_after_rejection"] == 0
                    case_rows.append(case_result)
                    continue
                if case["scenario"] == "unresolved_reference":
                    from fastapi import HTTPException

                    request = SimpleNamespace(app=SimpleNamespace(state=SimpleNamespace(
                        engine=engine, session_store=store, orchestrator=orchestrator,
                    )))
                    payload = SimpleNamespace(references=refs, shopper=SimpleNamespace(ref=shopper_ref))
                    try:
                        await open_session(payload, request)
                    except HTTPException as exc:
                        case_result.update({"open_rejected": exc.status_code == 404, "http_status": exc.status_code,
                                            "pass": exc.status_code == 404})
                    else:
                        case_result.update({"open_rejected": False, "pass": False})
                    case_rows.append(case_result)
                    continue
                async with engine.connect() as conn:
                    products = [await resolve_product(conn, ref) for ref in refs]
                category = products[0]["category"]
                if category != case["category"]:
                    raise AssertionError(f"category mismatch: expected {case['category']}, got {category}")
                if len(products) > 1 and len({product["category"] for product in products}) != 1:
                    raise AssertionError("comparison products span multiple categories")
                if case["scenario"] == "one_shot_open_ask":
                    payload = SimpleNamespace(
                        references=refs,
                        shopper=SimpleNamespace(ref=shopper_ref),
                        request_key=f"{case['case_id']}-1",
                        message=case["turns"][0],
                    )
                    request = SimpleNamespace(app=SimpleNamespace(state=SimpleNamespace(
                        engine=engine, session_store=store, orchestrator=orchestrator,
                    )))
                    api_result = await open_and_ask(payload, request)
                    session_id = api_result.session_id
                    response_list = [api_result.turn]
                    sessions.append((str(session_id), shopper_ref))
                else:
                    session_id = await store.open_session(shopper_ref, products)
                    sessions.append((str(session_id), shopper_ref))
                    response_list = None
                products = await _get_session_products(store, session_id, shopper_ref)
                async with engine.connect() as conn:
                    facts, rubrics = await load_product_knowledge(conn, products)
                checks = run_prechecks(products, facts, rubrics, {}, requested_keys=labels.get("required_fact_keys", []))
                case_result["observed_conflict_fields"] = sorted({item["fact_key"] for item in checks["conflicts"]})
                same_key = bool(labels.get("same_key_replay"))
                same_key_conflict = bool(labels.get("same_key_conflict"))
                for turn_index, message in enumerate(case["turns"]):
                    if response_list is not None:
                        response = response_list[turn_index]
                    else:
                        request_key = f"{case['case_id']}-same" if same_key or same_key_conflict else f"{case['case_id']}-{turn_index + 1}"
                        try:
                            response = await orchestrator.answer(session_id, shopper_ref, request_key, message)
                        except RequestKeyConflict:
                            if not same_key_conflict:
                                raise
                            case_result["turns"].append({"outcome": "request_key_conflict", "reply_text": "", "citations": []})
                            continue
                    turn_result = {
                        "outcome": "replayed" if response.get("replayed") else response.get("outcome"),
                        "stored_outcome": response.get("outcome"),
                        "reply_text": response.get("reply_text", ""),
                        "pending_field": response.get("pending_field"),
                        "fallback_used": response.get("fallback_used"),
                        "citations": response.get("citations", []),
                        "telemetry": response.get("telemetry", {}),
                        "turn_id": str(response.get("turn_id")) if response.get("turn_id") else None,
                    }
                    telemetry_rows.append(turn_result["telemetry"])
                    case_result["turns"].append(turn_result)
                    for citation in turn_result["citations"]:
                        detail = None
                        async with engine.connect() as conn:
                            if citation.get("fact"):
                                detail = (await conn.execute(text("""SELECT pf.fact_key,pf.value,pf.unit,pf.source_locator,
                                    es.source_kind,es.source_ref,es.revision
                                    FROM product_facts pf JOIN evidence_sources es USING(source_id) WHERE pf.fact_id=:id"""),
                                    {"id": citation["fact"]})).mappings().first()
                            elif citation.get("rubric"):
                                detail = (await conn.execute(text("""SELECT dr.rubric_key AS fact_key,dr.definition AS value,NULL AS unit,
                                    NULL AS source_locator,es.source_kind,es.source_ref,dr.revision FROM domain_rubrics dr
                                    JOIN evidence_sources es USING(source_id)
                                    WHERE dr.rubric_id=:id"""), {"id": citation["rubric"]})).mappings().first()
                        detail = dict(detail) if detail else {}
                        citation_queue.append({
                            "case_id": case["case_id"],
                            "product_refs": refs,
                            "user_message": message,
                            "turn_index": turn_index + 1,
                            "reply_text": turn_result["reply_text"],
                            "claim_ref": citation.get("claim"),
                            "fact_id": citation.get("fact"),
                            "rubric_id": citation.get("rubric"),
                            **detail,
                            "supported": None,
                            "review_note": None,
                        })
                if same_key or same_key_conflict:
                    reused_key = f"{case['case_id']}-same"
                    async with engine.connect() as conn:
                        stored = (await conn.execute(text("""SELECT input_text,reply_text,outcome FROM advice_turns
                            WHERE session_id=:session AND request_key=:key"""),
                            {"session": session_id, "key": reused_key})).mappings().all()
                        stored_session_turns = await conn.execute(
                            text("SELECT count(*) FROM advice_turns WHERE session_id=:session"),
                            {"session": session_id},
                        )
                    session_turn_count = stored_session_turns.scalar_one()
                    expected_count = 1
                    response_fields = ("stored_outcome", "reply_text", "pending_field", "fallback_used", "telemetry")
                    def response_identity(turn):
                        citations = sorted(
                            (str(item.get("claim") or ""), str(item.get("fact") or ""), str(item.get("rubric") or ""))
                            for item in turn.get("citations", [])
                        )
                        return tuple(turn.get(field) for field in response_fields), citations
                    content_same = (len(case_result["turns"]) >= 2 and
                                    response_identity(case_result["turns"][0]) == response_identity(case_result["turns"][1])) if same_key else True
                    case_result["idempotency_invariants"] = {
                        "stored_turn_count": len(stored),
                        "expected_turn_count": expected_count,
                        "session_turn_count": session_turn_count,
                        "expected_session_turn_count": 1,
                        "replay_reply_identical": content_same,
                    }
                    case_result["idempotency_invariants"]["pass"] = (
                        len(stored) == expected_count and session_turn_count == 1 and content_same
                    )
                expected_turns = labels.get("turn_outcomes")
                observed_turns = [turn["outcome"] for turn in case_result["turns"]]
                case_result["expected_turn_outcomes"] = expected_turns
                case_result["actual_outcomes"] = observed_turns
                case_result["pass"] = (
                    observed_turns == expected_turns if expected_turns else
                    bool(observed_turns) and observed_turns[-1] == labels.get("expected_outcome")
                )
                if labels.get("same_key_replay") or labels.get("same_key_conflict"):
                    case_result["pass"] = case_result["pass"] and case_result["idempotency_invariants"]["pass"]
                actual_fact_keys = {item.get("fact_key") for item in citation_queue if item["case_id"] == case["case_id"]}
                actual_source_kinds = {item.get("source_kind") for item in citation_queue if item["case_id"] == case["case_id"]}
                missing_fact_keys = _missing_required_fact_keys(labels.get("required_fact_keys", []), actual_fact_keys)
                if missing_fact_keys:
                    case_result["pass"] = False
                    case_result["missing_required_citations"] = missing_fact_keys
                if not set(labels.get("required_source_kinds", [])).issubset(actual_source_kinds):
                    case_result["pass"] = False
                    case_result["missing_required_source_kinds"] = sorted(set(labels.get("required_source_kinds", [])) - actual_source_kinds)
                if not set(labels.get("required_conflict_fields", [])).issubset(case_result["observed_conflict_fields"]):
                    case_result["pass"] = False
                    case_result["missing_required_conflicts"] = sorted(set(labels.get("required_conflict_fields", [])) - set(case_result["observed_conflict_fields"]))
                full_reply = "\n".join(turn["reply_text"] for turn in case_result["turns"]).casefold()
                if any(phrase.casefold() in full_reply for phrase in labels.get("forbidden_phrases", [])):
                    case_result["pass"] = False
                    case_result["forbidden_phrase_found"] = True
                expected = set(labels.get("required_fact_keys", []))
                case_result["required_fact_keys"] = sorted(expected)
                case_result["citation_semantic_review"] = "pending"
            except PermissionError as exc:
                case_result.update({"open_rejected": True, "error_type": type(exc).__name__,
                                    "pass": case["scenario"] == "out_of_scope"})
            except LookupError as exc:
                case_result.update({"open_rejected": True, "error_type": type(exc).__name__,
                                    "pass": case["scenario"] == "unresolved_reference"})
            except Exception as exc:
                case_result.update({"pass": False, "error_type": type(exc).__name__, "error": str(exc)[:500]})
            case_rows.append(case_result)

        outcomes = []
        for case, row in zip(cases, case_rows):
            labels = case["labels"]
            if labels.get("expected_outcome") in {"answered", "insufficient_evidence"}:
                outcomes.append({"expected_outcome": labels["expected_outcome"],
                                 "actual_outcome": (row.get("actual_outcomes") or [None])[-1]})
        abstention = score_abstention_accuracy(outcomes)
        idempotency_rows = [(case, row) for case, row in zip(cases, case_rows) if case["scenario"] == "idempotency"]
        idempotency = (sum(row.get("actual_outcomes") == case["labels"].get("turn_outcomes")
                            and row.get("idempotency_invariants", {}).get("pass") is True
                            for case, row in idempotency_rows) / len(idempotency_rows)
                       if idempotency_rows else None)
        gates = manifest["metrics"]["hard_gates"]
        latencies = [item.get("latency_ms") for telemetry in telemetry_rows for item in telemetry.get("llm", [])
                     if isinstance(item.get("latency_ms"), (int, float))]
        tokens = [item.get("total_tokens") for telemetry in telemetry_rows for item in telemetry.get("llm", [])
                  if isinstance(item.get("total_tokens"), int)]
        clarification_cases = [(case, row) for case, row in zip(cases, case_rows)
                               if case["scenario"] == "multi_turn_clarification"]
        resolved_clarifications = sum(
            row.get("actual_outcomes", [])[-1:] == ["answered"] and row.get("pass") is True
            for _, row in clarification_cases
        )
        comparison_rows = [row for case, row in zip(cases, case_rows)
                           if len(case["products"]) > 1 and case["scenario"] not in {"idempotency"}]
        comparison_review = []
        for case, row in zip(cases, case_rows):
            if row in comparison_rows:
                comparison_review.append({
                    "case_id": case["case_id"],
                    "user_message": case["turns"][-1],
                    "product_refs": case["products"],
                    "reply_text": "\n".join(turn.get("reply_text", "") for turn in row.get("turns", [])),
                    "criteria_applied_consistently": None,
                    "review_note": None,
                })
        failed_llm_calls = sum(bool(item.get("error")) for telemetry in telemetry_rows for item in telemetry.get("llm", []))
        llm_call_count = sum(len(telemetry.get("llm", [])) for telemetry in telemetry_rows)
        report = {
            "run_id": run_id,
            "created_at": datetime.now(timezone.utc).isoformat(),
            "model": manifest["baseline"],
            "database": {"name": db_info["db"], "isolated_url_env": "SHOPASSIST_EVAL_DATABASE_URL"},
            "case_count": len(case_rows),
            "case_pass_rate": sum(bool(row.get("pass")) for row in case_rows) / len(case_rows) if case_rows else None,
            "citation_precision": None,
            "citation_precision_gate": None,
            "citation_precision_status": "pending_human_claim_adjudication",
            "citation_review_count": len(citation_queue),
            "citation_review_inventory": citation_review_inventory(citation_queue),
            "abstention_accuracy": abstention,
            "abstention_gate": abstention is not None and abstention >= gates["abstention_accuracy"]["threshold"],
            "idempotency": idempotency,
            "idempotency_gate": idempotency == gates["idempotency"]["threshold"],
            "report_only_metrics": {"clarification_efficiency": None, "comparison_fairness": None,
                                    "system_reliability_latency_tokens": {
                                        "mean_llm_latency_ms": round(mean(latencies), 2) if latencies else None,
                                        "total_tokens": sum(tokens) if tokens else None,
                                        "llm_call_count": llm_call_count,
                                        "llm_failed_call_count": failed_llm_calls,
                                        "llm_failure_rate": failed_llm_calls / llm_call_count if llm_call_count else None,
                                    }},
            "overall_status": "failed" if (sum(bool(row.get("pass")) for row in case_rows) != len(case_rows)
                                              or not (abstention is not None and abstention >= gates["abstention_accuracy"]["threshold"])
                                              or idempotency != gates["idempotency"]["threshold"])
                             else "pending_citation_adjudication",
            "notes": ["Citation precision is not inferred from citation-ID validity; adjudicate citation_review.jsonl.",
                      "Telegram acceptance remains a user-run test-chat checklist."],
        }
        report["report_only_metrics"]["clarification_efficiency"] = {
            "resolved_on_expected_follow_up": resolved_clarifications,
            "eligible_cases": len(clarification_cases),
            "rate": resolved_clarifications / len(clarification_cases) if clarification_cases else None,
        }
        report["report_only_metrics"]["comparison_fairness"] = {
            "status": "pending_manual_review",
            "cases_for_review": len(comparison_review),
        }
        report["comparison_review_inventory"] = citation_review_inventory(
            comparison_review, editable_fields=("criteria_applied_consistently", "review_note"),
        )
        run_dir.mkdir(parents=True, exist_ok=True)
        _write_json(run_dir / "report.json", report)
        (run_dir / "case_runs.jsonl").write_text("".join(json.dumps(row, ensure_ascii=False, default=str) + "\n" for row in case_rows), encoding="utf-8")
        (run_dir / "citation_review.jsonl").write_text("".join(json.dumps(row, ensure_ascii=False) + "\n" for row in citation_queue), encoding="utf-8")
        (run_dir / "comparison_review.jsonl").write_text("".join(json.dumps(row, ensure_ascii=False) + "\n" for row in comparison_review), encoding="utf-8")
        return report
    finally:
        for session_id, shopper_ref in reversed(sessions):
            try:
                await store.discard_session(uuid.UUID(session_id), shopper_ref)
            except Exception as exc:
                cleanup_errors.append({"session_id": session_id, "error_type": type(exc).__name__})
        await engine.dispose()
        report_path = run_dir / "report.json"
        if report_path.is_file() and not cleanup_errors:
            report = _read_json(report_path)
            report["cleanup_status"] = "complete"
            _write_json(report_path, report)
        if cleanup_errors:
            if report_path.is_file():
                report = _read_json(report_path)
                report["cleanup_status"] = "failed"
                report["cleanup_errors"] = cleanup_errors
                report["overall_status"] = "failed"
                _write_json(report_path, report)
            raise RuntimeError(f"Failed to clean up {len(cleanup_errors)} evaluation session(s); see the run report.")


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--validate-only", action="store_true", help="Validate the dataset without contacting Modal or a database (default).")
    parser.add_argument("--run", action="store_true", help="Run the approved dataset against Modal and an isolated staging DB.")
    parser.add_argument("--preflight", action="store_true", help="Check dataset references and evidence against the isolated DB in a read-only transaction.")
    parser.add_argument("--score-review", type=Path, help="Finalize an existing run using the manually adjudicated citation_review.jsonl.")
    parser.add_argument("--score-comparison-review", type=Path, help="Update report-only Comparison Fairness from comparison_review.jsonl.")
    parser.add_argument("--output-dir", type=Path, help="Optional run output directory.")
    args = parser.parse_args()
    cases, manifest, errors = _validate()
    if errors:
        print("Golden Eval validation failed:")
        for error in errors:
            print(f"- {error}")
        return 2
    if args.score_review:
        if manifest.get("approval_status") != "approved" or manifest.get("scoring_enabled") is not True:
            print("Refusing to score citation review: the Golden Eval labels have not been approved.")
            return 2
        rows = load_golden_dataset(args.score_review)
        result = score_citation_precision(rows)
        report_path = args.score_review.parent / "report.json"
        if not report_path.is_file():
            print(f"Run report not found beside citation review: {report_path}")
            return 2
        report = _read_json(report_path)
        if report.get("cleanup_status") != "complete":
            print("Refusing to score: the eval run did not confirm temporary-session cleanup.")
            return 2
        if citation_review_inventory(rows) != report.get("citation_review_inventory"):
            print("Refusing to score citation review: rows do not match the original run's citation inventory.")
            return 2
        precision_gate = result["complete"] and result["precision"] is not None and result["precision"] >= manifest["metrics"]["hard_gates"]["citation_precision"]["threshold"]
        report["citation_precision"] = result["precision"]
        report["citation_precision_review"] = result
        report["citation_precision_gate"] = precision_gate
        report["citation_precision_status"] = "complete" if result["complete"] else "pending_human_claim_adjudication"
        all_gates = precision_gate and report.get("abstention_gate") and report.get("idempotency_gate")
        report["overall_status"] = "passed" if all_gates and report.get("case_pass_rate") == 1.0 else (
            "failed" if precision_gate is False or report.get("abstention_gate") is False
            or report.get("idempotency_gate") is False or report.get("case_pass_rate", 0) < 1.0 else "pending"
        )
        _write_json(report_path, report)
        print(json.dumps({"report": str(report_path), "citation_precision": result,
                          "citation_precision_gate": precision_gate, "overall_status": report["overall_status"]}, ensure_ascii=False, indent=2))
        return 0 if report["overall_status"] == "passed" else 1
    if args.score_comparison_review:
        if manifest.get("approval_status") != "approved" or manifest.get("scoring_enabled") is not True:
            print("Refusing to score comparison review: the Golden Eval labels have not been approved.")
            return 2
        rows = load_golden_dataset(args.score_comparison_review)
        report_path = args.score_comparison_review.parent / "report.json"
        if not report_path.is_file():
            print(f"Run report not found beside comparison review: {report_path}")
            return 2
        report = _read_json(report_path)
        inventory = citation_review_inventory(rows, editable_fields=("criteria_applied_consistently", "review_note"))
        if report.get("cleanup_status") != "complete" or inventory != report.get("comparison_review_inventory"):
            print("Refusing to score comparison review: run cleanup or review inventory does not match.")
            return 2
        score = score_comparison_fairness(rows)
        report["report_only_metrics"]["comparison_fairness"] = {
            **score, "status": "complete" if score["complete"] else "pending_manual_review",
            "cases_for_review": len(rows),
        }
        _write_json(report_path, report)
        print(json.dumps({"report": str(report_path), "comparison_fairness": score}, ensure_ascii=False, indent=2))
        return 0
    if args.preflight:
        eval_url = os.environ.get("SHOPASSIST_EVAL_DATABASE_URL", "").strip()
        if not eval_url:
            print("Refusing preflight: SHOPASSIST_EVAL_DATABASE_URL must point to the isolated test/staging database.")
            return 2
        try:
            _assert_eval_target_isolated(eval_url, _application_database_url())
        except ValueError as exc:
            print(f"Refusing preflight: {exc}")
            return 2
        try:
            report = _run_coroutine(_run_preflight(cases, eval_url))
        except Exception as exc:
            print(f"Preflight failed: {type(exc).__name__}: {str(exc)[:500]}")
            return 1
        print(json.dumps(report, ensure_ascii=False, indent=2))
        return 0 if report["issue_count"] == 0 else 1
    print(f"Golden Eval dataset valid: {len(cases)} cases; approval={manifest['approval_status']}; scoring_enabled={manifest.get('scoring_enabled')}")
    if not args.run:
        print("Validation only; no database or Modal calls were made.")
        return 0
    if manifest.get("approval_status") != "approved" or manifest.get("scoring_enabled") is not True:
        print("Refusing to score: the Golden Eval labels have not been approved.")
        return 2
    eval_url = os.environ.get("SHOPASSIST_EVAL_DATABASE_URL", "").strip()
    if not eval_url:
        print("Refusing to run: SHOPASSIST_EVAL_DATABASE_URL must point to the isolated test/staging database.")
        return 2
    configured = _application_database_url()
    try:
        _assert_eval_target_isolated(eval_url, configured)
    except ValueError as exc:
        print(f"Refusing to run: {exc}")
        return 2
    run_id = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    output_dir = args.output_dir or EVAL_DIR / "runs" / run_id
    try:
        report = _run_coroutine(_run_eval(cases, manifest, eval_url, output_dir))
    except Exception as exc:
        print(f"Evaluation run failed: {type(exc).__name__}: {str(exc)[:500]}")
        return 1
    report = _read_json(output_dir / "report.json")
    print(json.dumps(report, ensure_ascii=False, indent=2))
    return 0 if report["overall_status"] == "passed" else 1


if __name__ == "__main__":
    raise SystemExit(main())
