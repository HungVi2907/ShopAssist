"""Unit tests for PriceBoundaryAdapter (Phase 15)."""

from __future__ import annotations

import pytest

from shopassist.api.price_adapter import PriceBoundaryAdapter
from shopassist.llm.constraints import parse_constraints


def test_no_price_constraints():
    res = PriceBoundaryAdapter.resolve("Puma shoes", min_price=None, max_price=None)
    assert res.is_resolved is True
    assert res.semantics == {}


@pytest.mark.parametrize(
    "query,maximum,expected_max_inclusive",
    [
        ("shoes under 3000", 3000, False),
        ("shoes below 2000 INR", 2000, False),
        ("laptop less than 50000", 50000, False),
        ("running shoes cheaper than 1500", 1500, False),
        ("shoes < 3000", 3000, False),
        ("giày chạy bộ dưới 2000", 2000, False),
        ("tai nghe thấp hơn 1000", 1000, False),
        ("áo thun nhỏ hơn 500", 500, False),
        ("shoes up to 3000", 3000, True),
        ("laptop at most 40000", 40000, True),
        ("phone maximum 20000", 20000, True),
        ("shoes not exceeding 2500", 2500, True),
        ("shoes within 3000", 3000, True),
        ("shoes <= 3000", 3000, True),
        ("giày tối đa 2000", 2000, True),
        ("tai nghe không quá 1500", 1500, True),
        ("điện thoại nhiều nhất 10000", 10000, True),
        ("giày 2000 đổ lại", 2000, True),
        ("giày 2000 trở xuống", 2000, True),
        ("giày < 2.000", 2000, False),
        ("giày <= 1.000.000", 1000000, True),
        ("shoes < 2.000", 2, False),
    ],
)
def test_max_price_operator_resolution(query: str, maximum: float, expected_max_inclusive: bool):
    res = PriceBoundaryAdapter.resolve(query, min_price=None, max_price=maximum)
    assert res.is_resolved is True
    assert res.semantics.get("max_inclusive") == expected_max_inclusive


@pytest.mark.parametrize(
    "query,minimum,expected_min_inclusive",
    [
        ("shoes above 1000", 1000, False),
        ("laptop over 20000", 20000, False),
        ("shoes more than 1500", 1500, False),
        ("shoes higher than 2000", 2000, False),
        ("shoes > 1000", 1000, False),
        ("giày trên 1000", 1000, False),
        ("tai nghe cao hơn 500", 500, False),
        ("laptop lớn hơn 15000", 15000, False),
        ("shoes at least 1000", 1000, True),
        ("laptop minimum 20000", 20000, True),
        ("shoes from 1500", 1500, True),
        ("shoes >= 1000", 1000, True),
        ("giày tối thiểu 1000", 1000, True),
        ("tai nghe ít nhất 500", 500, True),
        ("giày từ 1000", 1000, True),
        ("giày 1000 đổ lên", 1000, True),
        ("giày 1000 trở lên", 1000, True),
    ],
)
def test_min_price_operator_resolution(query: str, minimum: float, expected_min_inclusive: bool):
    res = PriceBoundaryAdapter.resolve(query, min_price=minimum, max_price=None)
    assert res.is_resolved is True
    assert res.semantics.get("min_inclusive") == expected_min_inclusive


@pytest.mark.parametrize(
    "query,minimum,maximum",
    [
        ("shoes between 1000 and 3000", 1000, 3000),
        ("laptop from 20000 to 40000", 20000, 40000),
        ("giày từ 1000 đến 3000", 1000, 3000),
        ("giày từ 1000 tới 3000", 1000, 3000),
        ("shoes 1000 - 3000 inr", 1000, 3000),
        ("shoes 1000 to 3000", 1000, 3000),
        ("giày 1.000 - 2.000", 1000, 2000),
    ],
)
def test_explicit_inclusive_range(query: str, minimum: float, maximum: float):
    res = PriceBoundaryAdapter.resolve(query, min_price=minimum, max_price=maximum)
    assert res.is_resolved is True
    assert res.semantics.get("min_inclusive") is True
    assert res.semantics.get("max_inclusive") is True


@pytest.mark.parametrize(
    "query",
    [
        "shoes around 2000",
        "shoes about 1500",
        "shoes approx 2500",
        "shoes approximately 3000",
        "shoes with budget 2000",
        "giày khoảng 2000",
        "giày tầm 2000",
        "giày ngân sách 2000",
    ],
)
def test_ambiguous_price_expressions_rejected(query: str):
    res = PriceBoundaryAdapter.resolve(query, min_price=None, max_price=2000.0)
    assert res.is_resolved is False
    assert res.unresolved_reason is not None
    assert "ambiguous" in res.unresolved_reason.lower() or "approximate" in res.unresolved_reason.lower()


def test_missing_operator_fails_closed():
    # If the user says "Puma running shoes 3000 INR" without any operator ("under", "at least", etc.)
    res = PriceBoundaryAdapter.resolve("Puma running shoes 3000 INR", min_price=None, max_price=3000.0)
    assert res.is_resolved is False
    assert res.unresolved_reason is not None


def test_operator_requires_evidence_for_the_extracted_amount():
    result = PriceBoundaryAdapter.resolve("Shoes under 2500 INR", min_price=None, max_price=3000)
    assert not result.is_resolved


@pytest.mark.parametrize("query,maximum", [
    ("Shoes under 3000 or at most 3000", 3000),
    ("Shoes under 3000 or at most 2500", 2500),
])
def test_opposite_price_operators_require_clarification(query, maximum):
    result = PriceBoundaryAdapter.resolve(query, min_price=None, max_price=maximum)
    assert not result.is_resolved
    assert "conflicting" in result.unresolved_reason


@pytest.mark.parametrize("query,maximum", [
    ("laptops under 30000 - 16-inch display", 30000),
    ("running shoes under 3000 - 4 stars and up", 3000),
])
def test_dash_before_separate_attribute_keeps_price_bound(query, maximum):
    parsed = parse_constraints(query)
    assert not parsed.issues
    assert parsed.max_price == maximum
    assert PriceBoundaryAdapter.resolve(query, parsed.min_price, parsed.max_price).semantics == {
        "max_inclusive": False,
    }


@pytest.mark.parametrize(
    "query,minimum,maximum,expected",
    [
        ("shoes above 1000 INR and at least 4 stars", 1000, None, {"min_inclusive": False}),
        ("laptops up to 50000 INR with under 16 GB", None, 50000, {"max_inclusive": True}),
        ("laptops from 10000 INR to 30000 INR with 8-16 GB", 10000, 30000,
         {"min_inclusive": True, "max_inclusive": True}),
        ("laptops above 10000 INR and under 30000 INR with 8-16 GB", 10000, 30000,
         {"min_inclusive": False, "max_inclusive": False}),
        ("laptops above 10000 INR and under 30000 INR with 8-16-inch screens", 10000, 30000,
         {"min_inclusive": False, "max_inclusive": False}),
        ("laptops above 10000 INR and under 30000 INR with rating from 4 to 5", 10000, 30000,
         {"min_inclusive": False, "max_inclusive": False}),
        ("laptops from 8-16 GB above 10000 INR and under 30000 INR", 10000, 30000,
         {"min_inclusive": False, "max_inclusive": False}),
    ],
)
def test_non_price_numbers_do_not_change_price_operators(query, minimum, maximum, expected):
    result = PriceBoundaryAdapter.resolve(query, minimum, maximum)
    assert result.is_resolved
    assert result.semantics == expected
