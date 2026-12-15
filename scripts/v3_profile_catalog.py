"""Profile the three V3 catalog categories and emit auditable JSON/Markdown reports.

Usage: python scripts/v3_profile_catalog.py
"""

from __future__ import annotations

import argparse
from collections import Counter, defaultdict
import html
import json
from pathlib import Path
import re

import pandas as pd


ROOT = Path(__file__).resolve().parent.parent
CATEGORIES = ("Computers", "Mobiles & Accessories", "Watches")
EXPECTED_COUNTS = {"Computers": 573, "Mobiles & Accessories": 1097, "Watches": 528}

# Candidate patterns only. Phase 2 must validate each proposed extraction rule.
DESCRIPTION_PATTERNS = {
    "warranty": re.compile(r"\b(?:warranty|guarantee)\b", re.I),
    "water_resistance": re.compile(r"\b(?:water\s*resistan\w*|waterproof|splash\s*resistan\w*|\d+\s*atm)\b", re.I),
    "battery_capacity": re.compile(r"\b\d+(?:\.\d+)?\s*(?:mAh|Wh)\b", re.I),
    "compatibility": re.compile(r"\b(?:compatib\w*\s+(?:with|for)|designed\s+for|fits?\s+(?:the\s+)?[A-Za-z]+\s+[A-Za-z0-9])\b", re.I),
}
UNIT_PATTERN = re.compile(
    r"(?<!\w)(?:mAh|Wh|kWh|GHz|MHz|Mbps|Gbps|GB|TB|MB|mm|cm|kg|g|m|V|W|dB|ATM|years?|months?|hours?|cells?)(?!\w)",
    re.I,
)


def _string(value: object) -> str:
    if value is None:
        return ""
    if not isinstance(value, (list, dict)) and pd.isna(value):
        return ""
    return str(value).strip()


def _specs(value: object) -> tuple[list[dict], bool]:
    if isinstance(value, str):
        try:
            value = json.loads(value)
        except (ValueError, TypeError):
            return [], False
    if not isinstance(value, list):
        return [], False
    if any(not isinstance(item, dict) or "key" not in item or "value" not in item for item in value):
        return [], False
    return value, True


def _alias_group(key: str) -> str:
    return re.sub(r"[^a-z0-9]", "", key.casefold())


def profile_catalog(frame: pd.DataFrame) -> dict:
    required = {"product_id", "category", "product_specifications", "description"}
    missing = required - set(frame.columns)
    if missing:
        raise ValueError(f"Missing required columns: {sorted(missing)}")

    selected = frame.loc[frame["category"].isin(CATEGORIES)]
    if selected["product_id"].isna().any() or selected["product_id"].duplicated().any():
        raise ValueError("V3 product IDs must be present and unique")

    sections = {}
    for category in CATEGORIES:
        subset = selected.loc[selected["category"] == category]
        keys = Counter()
        aliases: dict[str, Counter] = defaultdict(Counter)
        units: dict[str, Counter] = defaultdict(Counter)
        examples: dict[str, list[str]] = defaultdict(list)
        desc_hits = Counter()
        desc_samples: dict[str, list[dict]] = defaultdict(list)
        products_with_specs = 0
        malformed_specs = 0
        products_with_description = 0
        spec_pairs = 0

        for row in subset.itertuples(index=False):
            product_id = str(row.product_id)
            specs, valid = _specs(row.product_specifications)
            if not valid:
                malformed_specs += 1
            if specs:
                products_with_specs += 1
            for entry in specs:
                key = _string(entry["key"])
                value = _string(entry["value"])
                if not key:
                    continue
                spec_pairs += 1
                keys[key] += 1
                aliases[_alias_group(key)][key] += 1
                if value and len(examples[key]) < 3 and value not in examples[key]:
                    examples[key].append(value[:100])
                for match in UNIT_PATTERN.finditer(value):
                    units[key][match.group(0)] += 1

            description = html.unescape(re.sub(r"<[^>]+>", " ", _string(row.description)))
            description = re.sub(r"\s+", " ", description)
            if description:
                products_with_description += 1
            for field, pattern in DESCRIPTION_PATTERNS.items():
                match = pattern.search(description)
                if match is None:
                    continue
                desc_hits[field] += 1
                if len(desc_samples[field]) < 8:
                    desc_samples[field].append({
                        "product_id": product_id,
                        "context": description[max(0, match.start() - 45): match.end() + 65],
                    })

        sections[category] = {
            "product_count": len(subset),
            "products_with_specs": products_with_specs,
            "malformed_specs": malformed_specs,
            "spec_pairs": spec_pairs,
            "products_with_description": products_with_description,
            "spec_keys": dict(keys.most_common()),
            "key_value_examples": {key: examples[key] for key in keys},
            "alias_candidates": [dict(counts.most_common()) for counts in aliases.values() if len(counts) > 1],
            "unit_variants_by_key": {key: dict(counts.most_common()) for key, counts in units.items()},
            "description_candidate_hits": dict(desc_hits),
            "description_candidate_samples": dict(desc_samples),
        }

    return {
        "source": "data/processed/products.parquet",
        "scope": list(CATEGORIES),
        "expected_counts": EXPECTED_COUNTS,
        "catalog_count": len(frame),
        "covered_product_count": len(selected),
        "categories": sections,
        "description_patterns": {key: pattern.pattern for key, pattern in DESCRIPTION_PATTERNS.items()},
        "note": "Description matches are candidates, not verified product facts or extraction precision.",
    }


def render_markdown(report: dict) -> str:
    lines = [
        "# V3 catalog profiling report",
        "",
        f"Source: `{report['source']}`. This report is reproducible with `python scripts/v3_profile_catalog.py`.",
        "",
        "Description matches are candidates for Phase 2 rule design; the counts measure coverage, not extraction precision.",
        "",
        "| Category | Products | Parsed specs | Malformed specs | Spec pairs | Nonempty descriptions |",
        "| --- | ---: | ---: | ---: | ---: | ---: |",
    ]
    for category, section in report["categories"].items():
        lines.append(f"| {category} | {section['product_count']} | {section['products_with_specs']} | {section['malformed_specs']} | {section['spec_pairs']} | {section['products_with_description']} |")
    lines.extend(["", f"Total products profiled: **{report['covered_product_count']}** / {sum(report['expected_counts'].values())} expected.", ""])

    for category, section in report["categories"].items():
        lines.extend([f"## {category}", "", "### Top specification keys", "", "| Raw key | Pairs | Example values |", "| --- | ---: | --- |"])
        for key, count in list(section["spec_keys"].items())[:30]:
            values = "; ".join(section["key_value_examples"].get(key, []))
            lines.append(f"| {key.replace('|', '&#124;')} | {count} | {values.replace('|', '&#124;')} |")
        lines.extend(["", "### Alias candidates", ""])
        for group in section["alias_candidates"]:
            lines.append("- " + "; ".join(f"`{key}` ({count})" for key, count in group.items()))
        if not section["alias_candidates"]:
            lines.append("- No case/punctuation-only variants detected.")
        lines.extend(["", "### Unit variants for frequent keys", "", "| Raw key | Unit tokens and occurrences |", "| --- | --- |"])
        frequent = sorted(section["unit_variants_by_key"].items(), key=lambda pair: -sum(pair[1].values()))[:25]
        for key, variants in frequent:
            formatted = "; ".join(f"`{unit}`: {count}" for unit, count in variants.items())
            lines.append(f"| {key.replace('|', '&#124;')} | {formatted} |")
        lines.extend(["", "### Description regex candidate coverage", "", "| Candidate field | Products matched | Share of category |", "| --- | ---: | ---: |"])
        for field in DESCRIPTION_PATTERNS:
            count = section["description_candidate_hits"].get(field, 0)
            lines.append(f"| {field} | {count} | {count / section['product_count']:.1%} |")
        lines.extend(["", "Candidate match samples (inspect before turning these patterns into extractors):", ""])
        for field, samples in section["description_candidate_samples"].items():
            lines.append(f"- **{field}:** " + "; ".join(f"`{item['product_id']}`: {item['context'][:90].replace('|', ' ').strip()}" for item in samples[:3]))
        lines.append("")
    return "\n".join(lines).rstrip() + "\n"


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--catalog", type=Path, default=ROOT / "data/processed/products.parquet")
    parser.add_argument("--json-output", type=Path, default=ROOT / "data/knowledge_sources/catalog_profile.json")
    parser.add_argument("--markdown-output", type=Path, default=ROOT / "docs/v3/catalog-profiling-report.md")
    args = parser.parse_args()
    report = profile_catalog(pd.read_parquet(args.catalog))
    if {key: report["categories"][key]["product_count"] for key in CATEGORIES} != EXPECTED_COUNTS:
        raise ValueError("Catalog category counts differ from the Phase 1 baseline")
    for path, content in (
        (args.json_output, json.dumps(report, ensure_ascii=False, indent=2) + "\n"),
        (args.markdown_output, render_markdown(report)),
    ):
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(content, encoding="utf-8")
    print(f"Profiled {report['covered_product_count']} products; wrote {args.json_output} and {args.markdown_output}")


if __name__ == "__main__":
    main()
