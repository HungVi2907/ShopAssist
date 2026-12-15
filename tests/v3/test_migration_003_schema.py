"""Static schema verification tests for Migration 003 (ShopAssist V3)."""

from __future__ import annotations

from pathlib import Path

MIGRATION_PATH = (
    Path(__file__).resolve().parents[2]
    / "database"
    / "migrations"
    / "003_create_v3_advisory_schema.sql"
)


def test_migration_003_exists_and_has_all_v3_tables() -> None:
    sql = MIGRATION_PATH.read_text(encoding="utf-8")
    expected_tables = [
        "product_profiles",
        "evidence_sources",
        "product_facts",
        "domain_rubrics",
        "advice_sessions",
        "advice_session_products",
        "advice_turns",
        "advice_session_criteria",
        "advice_citations",
    ]
    for table in expected_tables:
        assert f"CREATE TABLE IF NOT EXISTS {table}" in sql


def test_migration_003_enforces_key_constraints() -> None:
    sql = MIGRATION_PATH.read_text(encoding="utf-8")
    assert "idx_products_pid" in sql
    assert "idx_products_normalized_url" in sql
    assert "is_active" in sql
    assert "CHECK (position BETWEEN 1 AND 5)" in sql
    assert "FOREIGN KEY (session_id, updated_in_turn_id)" in sql
    assert "CHECK (\n        (fact_id IS NOT NULL) <> (rubric_id IS NOT NULL)\n    )" in sql
    assert "uq_advice_citations_fact" in sql
    assert "WHERE fact_id IS NOT NULL" in sql
    assert "uq_advice_citations_rubric" in sql
    assert "WHERE rubric_id IS NOT NULL" in sql
