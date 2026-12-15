"""Validated, data-driven domain knowledge configuration."""

from __future__ import annotations

from pathlib import Path
import re

from pydantic import BaseModel, ConfigDict, Field, model_validator
import yaml


CATEGORY_FILES = {
    "Computers": "computers",
    "Mobiles & Accessories": "mobiles_accessories",
    "Watches": "watches",
}


class StrictModel(BaseModel):
    model_config = ConfigDict(extra="forbid")


class SubDomain(StrictModel):
    key: str = Field(pattern=r"^[a-z][a-z0-9_]*$")
    name_keywords: list[str] = Field(default_factory=list)
    spec_keys: list[str] = Field(default_factory=list)


class Rubric(StrictModel):
    key: str = Field(pattern=r"^[a-z][a-z0-9_]*$")
    sub_domain: str
    fact_keys: list[str]
    question: str | None = None
    guidance: str | None = None


class DomainConfig(StrictModel):
    category: str
    revision: str
    sub_domains: list[SubDomain]
    spec_aliases: dict[str, list[str]]
    unit_targets: dict[str, str]
    numeric_keys: list[str] = Field(default_factory=list)
    clarification_slots: list[Rubric]
    interpretation_rules: list[Rubric]
    tradeoff_pairs: list[Rubric]

    @model_validator(mode="after")
    def check_integrity(self) -> "DomainConfig":
        if self.category not in CATEGORY_FILES:
            raise ValueError(f"Unsupported category: {self.category}")
        keys = {item.key for item in self.sub_domains}
        if len(keys) != len(self.sub_domains) or "general" in keys:
            raise ValueError("Sub-domain keys must be unique; general is the implicit fallback")
        seen_aliases: dict[str, str] = {}
        for canonical, aliases in self.spec_aliases.items():
            if not re.fullmatch(r"[a-z][a-z0-9_]*", canonical) or not aliases:
                raise ValueError(f"Invalid canonical key or empty aliases: {canonical}")
            for alias in aliases:
                normalized = alias.casefold().strip()
                if not normalized or (normalized in seen_aliases and seen_aliases[normalized] != canonical):
                    raise ValueError(f"Duplicate or empty alias: {alias}")
                seen_aliases[normalized] = canonical
        if not set(self.unit_targets).issubset(self.spec_aliases):
            raise ValueError("Every unit target must refer to a canonical spec key")
        if not set(self.numeric_keys).issubset(self.spec_aliases):
            raise ValueError("Every numeric key must refer to a canonical spec key")
        for kind, rules in (
            ("clarification_slot", self.clarification_slots),
            ("interpretation_rule", self.interpretation_rules),
            ("tradeoff_pair", self.tradeoff_pairs),
        ):
            identities = set()
            for rule in rules:
                if rule.sub_domain not in keys | {"general"}:
                    raise ValueError(f"Unknown sub-domain for {kind}: {rule.sub_domain}")
                if (rule.sub_domain, rule.key) in identities:
                    raise ValueError(f"Duplicate {kind}: {rule.key}")
                identities.add((rule.sub_domain, rule.key))
                if kind == "clarification_slot" and not rule.question:
                    raise ValueError(f"Missing question: {rule.key}")
                if kind != "clarification_slot" and not rule.guidance:
                    raise ValueError(f"Missing guidance: {rule.key}")
        return self


def load_domain_configs(root: Path) -> dict[str, DomainConfig]:
    configs = {}
    for category, filename in CATEGORY_FILES.items():
        path = root / "config" / "domain_knowledge" / f"{filename}.yaml"
        config = DomainConfig.model_validate(yaml.safe_load(path.read_text(encoding="utf-8")))
        if config.category != category:
            raise ValueError(f"Category/path mismatch in {path}")
        configs[category] = config
    return configs
