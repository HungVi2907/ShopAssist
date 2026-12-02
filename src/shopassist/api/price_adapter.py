"""Resolve explicit price operators for the retrieval contract."""

from __future__ import annotations

from collections.abc import Iterator
from dataclasses import dataclass, field
import re

from shopassist.llm.constraints import NUMBER, RATING, VI_GROUPED_PRICE, amount, monetary_matches


@dataclass(frozen=True)
class PriceBoundaryResolution:
    """Result of checking the original query for price operator evidence."""

    is_resolved: bool
    semantics: dict[str, bool] = field(default_factory=dict)
    unresolved_reason: str | None = None


_EN_CURRENCY = r"(?:rs\.?|inr|₹)"
_VI_CURRENCY = r"(?:rs\.?|inr|₹|đ|vnd)"
_VI_NUMBER = rf"(?:{VI_GROUPED_PRICE}|{NUMBER})"
_NUMBER_END = r"(?!\d|[.,]\d)"
_RATING_RANGE = re.compile(
    rf"\b(?:rating|rated)\s+(?:from|between)\s+{NUMBER}\s+(?:to|and)\s+{NUMBER}",
    re.I,
)


def _patterns(*patterns: str) -> tuple[re.Pattern[str], ...]:
    return tuple(re.compile(pattern, re.I) for pattern in patterns)


def _matches_amount(match: re.Match[str], group: str, expected: float) -> bool:
    raw = match[group]
    groups = match.re.groupindex
    if "vi" in groups:
        return amount(raw, vietnamese=True) == expected
    # A symbol or bare range has no language-specific operator. The extracted
    # amount distinguishes a grouped price from a decimal spelling here.
    if "neutral" in groups and amount(raw, vietnamese=True) == expected:
        return True
    return raw.count(".") <= 1 and amount(raw) == expected


class PriceBoundaryAdapter:
    """Determine whether the query's lower and upper prices include equality."""

    _RANGE_PATTERNS = _patterns(
        rf"\b(?:between|from)\s+{_EN_CURRENCY}?\s*(?P<lo>{NUMBER})(?:\s*{_EN_CURRENCY})?"
        rf"\s+(?:and|to)\s+{_EN_CURRENCY}?\s*(?P<hi>{NUMBER}){_NUMBER_END}",
        rf"\b(?P<vi>từ)\s+{_VI_CURRENCY}?\s*(?P<lo>{_VI_NUMBER})(?:\s*{_VI_CURRENCY})?"
        rf"\s+(?:đến|tới)\s+{_VI_CURRENCY}?\s*(?P<hi>{_VI_NUMBER}){_NUMBER_END}",
        rf"\b(?P<lo>{_VI_NUMBER})\s*(?P<neutral>-|to)\s*(?P<hi>{_VI_NUMBER}){_NUMBER_END}\b",
    )
    _MAX_STRICT_PATTERNS = _patterns(
        rf"\b(?:under|below|strictly under|less than|cheaper than)\s+{_EN_CURRENCY}?\s*(?P<bound>{NUMBER}){_NUMBER_END}",
        rf"(?P<neutral><)\s*{_EN_CURRENCY}?\s*(?P<bound>{_VI_NUMBER}){_NUMBER_END}",
        rf"\b(?P<vi>dưới|thấp hơn|nhỏ hơn)\s+{_VI_CURRENCY}?\s*(?P<bound>{_VI_NUMBER}){_NUMBER_END}",
    )
    _MAX_INCLUSIVE_PATTERNS = _patterns(
        rf"\b(?:up to|at most|maximum|max|not exceeding|within)\s+{_EN_CURRENCY}?\s*(?P<bound>{NUMBER}){_NUMBER_END}",
        rf"(?P<neutral><=)\s*{_EN_CURRENCY}?\s*(?P<bound>{_VI_NUMBER}){_NUMBER_END}",
        rf"\b(?P<vi>tối đa|không quá|nhiều nhất)\s+{_VI_CURRENCY}?\s*(?P<bound>{_VI_NUMBER}){_NUMBER_END}",
        rf"\b(?P<bound>{_VI_NUMBER})\s*(?P<vi>đổ lại|trở xuống)\b",
    )
    _MIN_STRICT_PATTERNS = _patterns(
        rf"\b(?:above|over|strictly over|more than|greater than|higher than)\s+{_EN_CURRENCY}?\s*(?P<bound>{NUMBER}){_NUMBER_END}",
        rf"(?P<neutral>>)\s*{_EN_CURRENCY}?\s*(?P<bound>{_VI_NUMBER}){_NUMBER_END}",
        rf"\b(?P<vi>trên|cao hơn|lớn hơn)\s+{_VI_CURRENCY}?\s*(?P<bound>{_VI_NUMBER}){_NUMBER_END}",
    )
    _MIN_INCLUSIVE_PATTERNS = _patterns(
        rf"\b(?:at least|minimum|min|from)\s+{_EN_CURRENCY}?\s*(?P<bound>{NUMBER}){_NUMBER_END}",
        rf"(?P<neutral>>=)\s*{_EN_CURRENCY}?\s*(?P<bound>{_VI_NUMBER}){_NUMBER_END}",
        rf"\b(?P<vi>tối thiểu|ít nhất|từ)\s+{_VI_CURRENCY}?\s*(?P<bound>{_VI_NUMBER}){_NUMBER_END}",
        rf"\b(?P<bound>{_VI_NUMBER})\s*(?P<vi>đổ lên|trở lên)\b",
    )
    _AMBIGUOUS_PATTERNS = _patterns(
        rf"\b(?:around|about|approx|approximately)\s+{_EN_CURRENCY}?\s*{NUMBER}{_NUMBER_END}",
        rf"\b(?:khoảng|tầm)\s+{_VI_CURRENCY}?\s*{_VI_NUMBER}{_NUMBER_END}",
        rf"\bbudget\s*(?:of|is|:)?\s*{_EN_CURRENCY}?\s*{NUMBER}{_NUMBER_END}",
        rf"\bngân sách\s*(?:là|khoảng|:)?\s*{_VI_CURRENCY}?\s*{_VI_NUMBER}{_NUMBER_END}",
    )

    @classmethod
    def resolve(
        cls,
        query: str,
        min_price: float | None,
        max_price: float | None,
    ) -> PriceBoundaryResolution:
        if min_price is None and max_price is None:
            return PriceBoundaryResolution(is_resolved=True)

        text = query.strip()
        rating_spans = [match.span() for pattern in (RATING, _RATING_RANGE) for match in pattern.finditer(text)]

        def matches(patterns: tuple[re.Pattern[str], ...]) -> Iterator[re.Match[str]]:
            for pattern in patterns:
                yield from monetary_matches(pattern, text, excluded_spans=rating_spans)

        if next(matches(cls._AMBIGUOUS_PATTERNS), None) is not None:
            return PriceBoundaryResolution(
                is_resolved=False,
                unresolved_reason="Query expresses an approximate or ambiguous budget ('around' / 'khoảng'). Explicit boundary operator (<, <=, >, >=) is required.",
            )

        inclusive_range = min_price is not None and max_price is not None and any(
            _matches_amount(match, "lo", min_price) and _matches_amount(match, "hi", max_price)
            for match in matches(cls._RANGE_PATTERNS)
        )

        semantics: dict[str, bool] = {}
        for bound, key, label, strict, inclusive, examples in (
            (max_price, "max_inclusive", "upper", cls._MAX_STRICT_PATTERNS, cls._MAX_INCLUSIVE_PATTERNS, "'under' vs 'up to'"),
            (min_price, "min_inclusive", "lower", cls._MIN_STRICT_PATTERNS, cls._MIN_INCLUSIVE_PATTERNS, "'above' vs 'at least'"),
        ):
            if bound is None:
                continue
            strict_matches = tuple(matches(strict))
            inclusive_matches = tuple(matches(inclusive))
            if strict_matches and (inclusive_range or inclusive_matches):
                return PriceBoundaryResolution(
                    is_resolved=False,
                    unresolved_reason=f"Query contains conflicting {label} price boundary indicators.",
                )
            is_strict = any(_matches_amount(match, "bound", bound) for match in strict_matches)
            is_inclusive = inclusive_range or any(_matches_amount(match, "bound", bound) for match in inclusive_matches)
            if not is_strict and not is_inclusive:
                return PriceBoundaryResolution(
                    is_resolved=False,
                    unresolved_reason=f"{label.title()} price boundary {bound} lacks a verified explicit operator ({examples}).",
                )
            semantics[key] = is_inclusive

        return PriceBoundaryResolution(is_resolved=True, semantics=semantics)
