from __future__ import annotations

import json
from pathlib import Path
import subprocess
import sys

import pytest

from shopassist.advice.evaluation import (
    citation_review_inventory, load_golden_dataset, score_citation_precision, score_comparison_fairness,
    validate_catalog_references, validate_golden_dataset,
)


ROOT = Path(__file__).resolve().parents[2]


def test_phase5_golden_draft_validates_and_covers_required_scenarios():
    manifest = json.loads((ROOT / "data/evaluation/v3/manifest.json").read_text(encoding="utf-8"))
    cases = load_golden_dataset(ROOT / "data/evaluation/v3/golden_eval.jsonl")

    assert manifest["approval_status"] == "approved"
    assert manifest["scoring_enabled"] is True
    assert len(cases) >= 18
    assert validate_golden_dataset(cases, manifest) == []
    assert {case["category"] for case in cases} >= {
        "Computers", "Mobiles & Accessories", "Watches", "Automotive"
    }


def test_phase5_dataset_validator_rejects_duplicate_cases_and_empty_turns():
    case = {
        "case_id": "same", "category": "Computers", "products": ["PID"], "turns": [],
        "scenario": "missing_evidence", "labels": {"expected_outcome": "answered"},
    }
    errors = validate_golden_dataset([case, case], {"approval_status": "draft_for_user_review"})

    assert any("duplicate case_id" in error for error in errors)
    assert any("turns" in error for error in errors)


def test_phase5_catalog_reference_validation_catches_wrong_category_and_unapproved_product():
    cases = [
        {"case_id": "wrong-category", "category": "Watches", "products": ["PID-1"], "scenario": "sufficient_evidence"},
        {"case_id": "unknown", "category": "Computers", "products": ["MISSING"], "scenario": "unresolved_reference"},
        {"case_id": "fake-unknown", "category": "Computers", "products": ["PID-1"], "scenario": "unresolved_reference"},
    ]
    catalog = {"PID-1": {"product_id": "product-1", "category": "Computers"}}
    errors = validate_catalog_references(cases, catalog, {})

    assert any("category mismatch" in error for error in errors)
    assert any("outside the approved Golden Subset" in error for error in errors)
    assert any("unresolved reference unexpectedly exists" in error for error in errors)


def test_phase5_abstention_metric_scores_case_outcomes_only():
    from shopassist.advice.evaluation import score_abstention_accuracy

    rows = [
        {"expected_outcome": "answered", "actual_outcome": "answered"},
        {"expected_outcome": "insufficient_evidence", "actual_outcome": "insufficient_evidence"},
        {"expected_outcome": "insufficient_evidence", "actual_outcome": "answered"},
    ]
    assert score_abstention_accuracy(rows) == pytest.approx(2 / 3)


def test_phase5_citation_precision_waits_for_complete_claim_adjudication():
    rows = [
        {"supported": True},
        {"supported": False},
        {"supported": None},
    ]
    result = score_citation_precision(rows)

    assert result == {"precision": pytest.approx(0.5), "reviewed": 2, "pending": 1, "complete": False}


def test_phase5_citation_inventory_is_stable_for_adjudication_but_rejects_row_changes():
    original = [{"case_id": "c1", "fact_id": "f1", "supported": None, "review_note": None}]
    adjudicated = [{"case_id": "c1", "fact_id": "f1", "supported": True, "review_note": "source supports it"}]
    altered = [{"case_id": "c1", "fact_id": "f2", "supported": True, "review_note": ""}]

    assert citation_review_inventory(original) == citation_review_inventory(adjudicated)
    assert citation_review_inventory(original) != citation_review_inventory(altered)


def test_phase5_comparison_fairness_is_reported_without_becoming_a_gate():
    rows = [
        {"criteria_applied_consistently": True},
        {"criteria_applied_consistently": False},
        {"criteria_applied_consistently": None},
    ]
    assert score_comparison_fairness(rows) == {
        "consistency_rate": pytest.approx(0.5), "reviewed": 2, "pending": 1, "complete": False,
    }


def test_phase5_approved_live_scoring_still_requires_isolated_database():
    result = subprocess.run(
        [sys.executable, str(ROOT / "scripts/v3_run_eval.py"), "--run"],
        cwd=ROOT,
        capture_output=True,
        text=True,
        check=False,
    )
    assert result.returncode == 2
    assert "must point to the isolated test/staging database" in result.stdout


def test_phase5_target_guard_fails_closed_without_application_database_and_rejects_same_target():
    sys.path.insert(0, str(ROOT / "scripts"))
    from v3_run_eval import _assert_eval_target_isolated

    with pytest.raises(ValueError, match="cannot prove evaluation target isolation"):
        _assert_eval_target_isolated("postgresql://host/eval", None)
    with pytest.raises(ValueError, match="matches the configured application database"):
        _assert_eval_target_isolated("postgresql://host/app", "postgresql://host/app")
    _assert_eval_target_isolated("postgresql://staging/eval", "postgresql://production/app")
