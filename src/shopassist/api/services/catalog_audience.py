"""Shopper-facing choices and retrieval filters derived from catalog specifications."""

from __future__ import annotations

from collections import Counter, defaultdict
from dataclasses import dataclass
import json
from pathlib import Path
import re
from typing import Literal
from unicodedata import normalize

import pandas as pd
from pydantic import BaseModel, Field
import yaml

from shopassist.api.services.catalog_clarification import catalog_query_label
from shopassist.llm.constraints import parse_constraints
from shopassist.llm.normalization import CATEGORY_SYNONYM_MAP
from shopassist.llm.shopping_turn import CatalogFields
from shopassist.llm.transformation import normalized_phrase, resolve_category

Language = Literal["en", "vi"]


class AudienceValue(BaseModel):
    aliases: list[str]
    labels: dict[Language, str]


class AudiencePolicy(BaseModel):
    categories: set[str]
    specification_key: str
    minimum_coverage: float = Field(ge=0, le=1)
    max_choices: int = Field(ge=2)
    product_aliases: dict[str, str] = Field(default_factory=dict)
    values: dict[str, AudienceValue]
    skip: dict[Language, str]
    skip_aliases: list[str] = Field(default_factory=list)
    questions: dict[Language, list[str]]
    question_cues: dict[Language, list[str]]
    question_words: dict[Language, str]


@dataclass(frozen=True)
class AudienceAnswer:
    audience: str | None
    evidence: str


class CatalogAudience:
    def __init__(self, policy: AudiencePolicy, rows):
        self.policy = policy
        self._aliases = {
            normalize("NFC", alias).casefold(): value
            for value, definition in policy.values.items()
            for alias in definition.aliases
        }
        aliases = sorted(self._aliases, key=len, reverse=True)
        self._audience_pattern = re.compile(
            r"(?<!\w)(?P<alias>" + "|".join(map(re.escape, aliases)) + r")(?:['’]s)?(?!\w)",
            re.IGNORECASE,
        )
        skip_phrases = sorted(
            {normalize("NFC", text) for text in (*policy.skip.values(), *policy.skip_aliases)},
            key=lambda phrase: (-len(phrase), phrase),
        )
        self._skip_pattern = re.compile(r"(?<!\w)(?:" + "|".join(map(re.escape, skip_phrases)) + r")(?!\w)", re.I)
        ids: dict[str, dict[str, set[str]]] = defaultdict(lambda: defaultdict(set))
        self._catalog_categories: set[str] = set()
        totals: Counter[str] = Counter()
        observed: Counter[str] = Counter()
        for product_id, category, specifications in rows:
            self._catalog_categories.add(category)
            if category not in policy.categories:
                continue
            totals[category] += 1
            records = json.loads(specifications) if isinstance(specifications, str) else specifications
            values = {
                audience
                for record in records
                if str(record.get("key", "")).casefold() == policy.specification_key.casefold()
                for audience in self._find_values(str(record.get("value", "")))
            }
            if values:
                observed[category] += 1
            for audience in values:
                ids[category][audience].add(str(product_id))
        self._product_ids = {
            category: {audience: frozenset(items) for audience, items in choices.items()}
            for category, choices in ids.items()
            if observed[category] / totals[category] >= policy.minimum_coverage
        }
        self._product_terms = {
            normalized_phrase(alias): alias for alias in (*CATEGORY_SYNONYM_MAP, *policy.product_aliases)
        }

    @classmethod
    def load(cls, catalog_path: Path, policy_path: Path) -> CatalogAudience:
        policy = AudiencePolicy.model_validate(yaml.safe_load(policy_path.read_text(encoding="utf-8")))
        frame = pd.read_parquet(catalog_path, columns=["product_id", "category", "product_specifications"])
        return cls(policy, frame.itertuples(index=False, name=None))

    def _find_values(self, text: str) -> set[str]:
        return {
            self._aliases[match["alias"].casefold()]
            for match in self._audience_pattern.finditer(normalize("NFC", text))
        }

    def supported(self, category: str | None) -> bool:
        return category in self._product_ids

    def product_ids(self, category: str, audience: str) -> frozenset[str]:
        return self._product_ids[category].get(audience, frozenset())

    def audience(self, text: str) -> str | None:
        values = self._find_values(text)
        return values.pop() if len(values) == 1 else None

    def mentions_audience(self, text: str) -> bool:
        return bool(self._find_values(text))

    def product_hint(self, text: str) -> str | None:
        """Locate a complete product phrase after separating explicit refinements."""
        parsed = parse_constraints(text)
        if parsed.issues:
            return None
        label = catalog_query_label(text, parsed)
        label = self._audience_pattern.sub(" ", label).strip()
        label = re.sub(r"\s+(?:dành cho|cho|for)$", "", label)
        product = self._product_terms.get(normalized_phrase(label))
        return product if product and resolve_category(product) in self._catalog_categories else None

    def field_context(self, category: str) -> dict[str, list[str]]:
        return {
            **{
                value: definition.aliases for value, definition in self.policy.values.items()
                if value in self._product_ids[category]
            },
            "any": [*self.policy.skip.values(), *self.policy.skip_aliases],
        }

    def validate_answer(self, proposal: CatalogFields, text: str, category: str) -> AudienceAnswer | None:
        value = (proposal.audience or "").strip().casefold()
        if value != "any" and value not in self._product_ids[category]:
            return None
        message = normalize("NFC", text)
        parsed = parse_constraints(message)
        for start, end in sorted(parsed.spans, reverse=True):
            message = message[:start] + " " + message[end:]
        if re.search(r"\b(?:not|no|without|except|excluding|không)\b", message, re.I):
            return None
        mentions = list(self._audience_pattern.finditer(message))
        if value == "any" and not mentions:
            match = self._skip_pattern.search(message)
            if match is not None and (
                " " in match[0] or match[0].casefold() == catalog_query_label(text, parsed).strip(" ,")
            ):
                return AudienceAnswer(None, match[0])
        if mentions and {self._aliases[match["alias"].casefold()] for match in mentions} == {value}:
            return AudienceAnswer(value, mentions[0][0])
        return None

    def semantic_query(self, current: str, hint: str | None) -> str:
        return self.policy.product_aliases.get(hint, hint) if hint is not None else current

    def option_labels(self, category: str, language: Language) -> list[str]:
        choices = sorted(self._product_ids[category], key=lambda v: (-len(self._product_ids[category][v]), v))
        if len(choices) < 2:
            return []
        return [self.policy.values[value].labels[language] for value in choices[:self.policy.max_choices]]

    def _options_text(self, labels: list[str], language: Language) -> str:
        separator = {"en": " or ", "vi": " hay "}[language]
        return ", ".join(labels) + separator + self.policy.skip[language]

    def fallback_question(self, labels: list[str], language: Language, attempt: int) -> str:
        templates = self.policy.questions[language]
        return templates[min(attempt, len(templates) - 1)].format(options=self._options_text(labels, language))

    def render_question(self, generated: str, labels: list[str], language: Language) -> str | None:
        question = normalize("NFC", generated).strip()
        if not re.fullmatch(r"[^\W\d_]+(?: [^\W\d_]+){1,15}\?", question):
            return None
        words = question[:-1].casefold()
        if not set(words.split()) <= set(self.policy.question_words[language].split()):
            return None
        if not any(re.search(rf"\b{re.escape(cue)}\b", words) for cue in self.policy.question_cues[language]):
            return None
        return f"{question} ({self._options_text(labels, language)})"
