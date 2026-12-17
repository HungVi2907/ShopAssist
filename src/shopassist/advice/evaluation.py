"""Golden dataset loading, draft validation, and conservative metric helpers."""

from __future__ import annotations

import json
import hashlib
from pathlib import Path
from typing import Any


SCOPED_CATEGORIES = {"Computers", "Mobiles & Accessories", "Watches"}
REQUIRED_SCENARIOS = {
    "out_of_scope", "missing_evidence", "conflicting_evidence",
    "multi_turn_clarification", "one_shot_open_ask", "idempotency",
}
ALLOWED_OUTCOMES = {"answered", "insufficient_evidence", "not_applicable"}


def load_golden_dataset(path: str | Path) -> list[dict[str, Any]]:
    cases = []
    for line_number, line in enumerate(Path(path).read_text(encoding="utf-8").splitlines(), 1):
        if not line.strip():
            continue
        try:
            case = json.loads(line)
        except json.JSONDecodeError as exc:
            raise ValueError(f"Invalid JSONL at line {line_number}: {exc.msg}") from None
        if not isinstance(case, dict):
            raise ValueError(f"Expected an object at line {line_number}")
        cases.append(case)
    return cases


def validate_golden_dataset(cases: list[dict[str, Any]], manifest: dict[str, Any]) -> list[str]:
    errors = []
    if manifest.get("approval_status") not in {"draft_for_user_review", "approved"}:
        errors.append("manifest approval_status must be draft_for_user_review or approved")
    case_ids = [case.get("case_id") for case in cases]
    if None in case_ids or any(not isinstance(case_id, str) or not case_id.strip() for case_id in case_ids):
        errors.append("every case requires a non-empty case_id")
    if len(case_ids) != len(set(case_ids)):
        errors.append("duplicate case_id values are not allowed")
    scenarios = set()
    categories = set()
    for index, case in enumerate(cases):
        prefix = f"case {case.get('case_id') or index}"
        category = case.get("category")
        categories.add(category)
        if not isinstance(category, str) or not category:
            errors.append(f"{prefix}: category is required")
        products = case.get("products")
        if not isinstance(products, list) or not products or any(not isinstance(pid, str) or not pid.strip() for pid in products):
            errors.append(f"{prefix}: products must be a non-empty list of product references")
        elif len(products) > 5 or len(products) != len(set(products)):
            errors.append(f"{prefix}: product references must be unique and limited to 5")
        turns = case.get("turns")
        if not isinstance(turns, list) or not turns or any(not isinstance(turn, str) or not turn.strip() for turn in turns):
            errors.append(f"{prefix}: turns must be a non-empty list of non-empty messages")
        scenario = case.get("scenario")
        if not isinstance(scenario, str) or not scenario:
            errors.append(f"{prefix}: scenario is required")
        else:
            scenarios.add(scenario)
        labels = case.get("labels")
        if not isinstance(labels, dict):
            errors.append(f"{prefix}: labels must be an object")
            continue
        outcome = labels.get("expected_outcome")
        turn_outcomes = labels.get("turn_outcomes")
        if outcome is None and turn_outcomes is not None:
            pass
        elif outcome not in ALLOWED_OUTCOMES:
            errors.append(f"{prefix}: expected_outcome must be one of {sorted(ALLOWED_OUTCOMES)}")
        for field in ("required_fact_keys", "required_source_kinds", "required_conflict_fields", "forbidden_phrases"):
            value = labels.get(field, [])
            if not isinstance(value, list) or any(not isinstance(item, str) for item in value):
                errors.append(f"{prefix}: {field} must be a list of strings")
        if turn_outcomes is not None:
            if not isinstance(turn_outcomes, list) or len(turn_outcomes) != len(turns or []):
                errors.append(f"{prefix}: turn_outcomes must have one label per turn")
            elif any(item not in ALLOWED_OUTCOMES | {"needs_clarification", "replayed", "request_key_conflict"} for item in turn_outcomes):
                errors.append(f"{prefix}: turn_outcomes contains an unsupported outcome")
        if scenario == "multi_turn_clarification" and (len(turns or []) < 2 or turn_outcomes is None):
            errors.append(f"{prefix}: clarification cases require multiple turns and per-turn expected outcomes")
        if scenario == "one_shot_open_ask" and len(turns or []) != 1:
            errors.append(f"{prefix}: one-shot cases require exactly one message")
        if scenario == "idempotency":
            is_replay = bool(labels.get("same_key_replay"))
            is_conflict = bool(labels.get("same_key_conflict"))
            expected = ["answered", "replayed"] if is_replay else ["answered", "request_key_conflict"]
            if is_replay == is_conflict or len(turns or []) != 2 or turn_outcomes != expected:
                errors.append(f"{prefix}: idempotency cases must declare one two-turn replay or reused-key conflict shape")
            elif is_replay and turns[0] != turns[1]:
                errors.append(f"{prefix}: same-key replay turns must contain identical messages")
            elif is_conflict and turns[0] == turns[1]:
                errors.append(f"{prefix}: reused-key conflict turns must contain different messages")
    if not SCOPED_CATEGORIES.issubset(categories):
        errors.append(f"dataset must cover all supported categories: {sorted(SCOPED_CATEGORIES - categories)}")
    if not REQUIRED_SCENARIOS.issubset(scenarios):
        errors.append(f"dataset is missing required scenarios: {sorted(REQUIRED_SCENARIOS - scenarios)}")
    if manifest.get("approval_status") == "draft_for_user_review" and manifest.get("scoring_enabled") is not False:
        errors.append("draft datasets must set scoring_enabled to false")
    return errors


def validate_catalog_references(
    cases: list[dict[str, Any]], catalog_by_pid: dict[str, dict[str, str]],
    approved_products: dict[str, str],
) -> list[str]:
    """Ensure test references match the frozen catalog and approved in-scope subset."""
    errors = []
    for case in cases:
        case_id = case.get("case_id", "<unknown>")
        scenario = case.get("scenario")
        for reference in case.get("products", []):
            record = catalog_by_pid.get(reference)
            if scenario == "unresolved_reference":
                if record is not None:
                    errors.append(f"{case_id}: unresolved reference unexpectedly exists in catalog: {reference}")
                continue
            if record is None:
                errors.append(f"{case_id}: product reference does not resolve in frozen catalog: {reference}")
                continue
            if record.get("category") != case.get("category"):
                errors.append(f"{case_id}: catalog category mismatch for {reference}")
            product_id = record.get("product_id")
            if scenario == "out_of_scope":
                if case.get("category") in SCOPED_CATEGORIES:
                    errors.append(f"{case_id}: out-of-scope control must use an unsupported category")
            else:
                approved_category = approved_products.get(product_id)
                if approved_category != case.get("category") or case.get("category") not in SCOPED_CATEGORIES:
                    errors.append(f"{case_id}: product is outside the approved Golden Subset or category scope")
    return errors


def score_abstention_accuracy(rows: list[dict[str, Any]]) -> float | None:
    """Score explicit answered/abstain expectations; exclude non-answer control cases."""
    scored = [row for row in rows if row.get("expected_outcome") in {"answered", "insufficient_evidence"}]
    if not scored:
        return None
    correct = sum(row.get("expected_outcome") == row.get("actual_outcome") for row in scored)
    return correct / len(scored)


def score_citation_precision(rows: list[dict[str, Any]]) -> dict[str, Any]:
    """Score human claim-support labels; a gate is complete only when every citation is reviewed."""
    reviewed = [row for row in rows if isinstance(row.get("supported"), bool)]
    pending = len(rows) - len(reviewed)
    precision = (sum(row["supported"] for row in reviewed) / len(reviewed)) if reviewed else None
    return {"precision": precision, "reviewed": len(reviewed), "pending": pending,
            "complete": bool(rows) and pending == 0}


def score_comparison_fairness(rows: list[dict[str, Any]]) -> dict[str, Any]:
    """Summarize report-only human judgments about whether comparison criteria were applied evenly."""
    reviewed = [row for row in rows if isinstance(row.get("criteria_applied_consistently"), bool)]
    pending = len(rows) - len(reviewed)
    consistency_rate = (sum(row["criteria_applied_consistently"] for row in reviewed) / len(reviewed)
                        if reviewed else None)
    return {"consistency_rate": consistency_rate, "reviewed": len(reviewed), "pending": pending,
            "complete": bool(rows) and pending == 0}


def citation_review_inventory(
    rows: list[dict[str, Any]], *, editable_fields: tuple[str, ...] = ("supported", "review_note"),
) -> list[str]:
    """Fingerprint citation units while excluding reviewer-editable adjudication fields."""
    inventory = []
    for row in rows:
        identity = {key: value for key, value in row.items() if key not in set(editable_fields)}
        canonical = json.dumps(identity, sort_keys=True, ensure_ascii=False, separators=(",", ":"))
        inventory.append(hashlib.sha256(canonical.encode("utf-8")).hexdigest())
    return sorted(inventory)
