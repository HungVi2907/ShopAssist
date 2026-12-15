"""Checks for normalization, source gating and conservative extraction."""

from pathlib import Path

import pytest

from shopassist.advice.ingestion.config import DomainConfig, load_domain_configs
from shopassist.advice.ingestion.pipeline import _catalog_facts, _validate_sources, approval_digest
from shopassist.advice.ingestion.transforms import (
    canonical_key,
    classify_product,
    extract_description_facts,
    normalize_value,
)


ROOT = Path(__file__).resolve().parents[2]


def test_domain_configs_and_aliases() -> None:
    configs = load_domain_configs(ROOT)
    assert set(configs) == {"Computers", "Mobiles & Accessories", "Watches"}
    assert canonical_key("Designed for", configs["Mobiles & Accessories"]) == "compatible_models"
    assert canonical_key("Designed For", configs["Mobiles & Accessories"]) == "compatible_models"
    assert canonical_key("Compatible Devices", configs["Mobiles & Accessories"]) == "compatible_device_types"
    assert canonical_key("Model Id", configs["Computers"]) == "model_id"
    assert canonical_key("Water Resistance Depth", configs["Watches"]) == "water_resistance_depth"


def test_config_rejects_conflicting_alias() -> None:
    raw = load_domain_configs(ROOT)["Computers"].model_dump()
    raw["spec_aliases"]["different_key"] = ["Designed for"]
    with pytest.raises(ValueError, match="Duplicate"):
        DomainConfig.model_validate(raw)


def test_unit_normalization_keeps_ambiguous_values() -> None:
    assert normalize_value("2.5 cm", "mm") == (25, "mm")
    assert normalize_value("1.2 Gbps", "Mbps") == (1200, "Mbps")
    assert normalize_value("1.5 years", "month") == (18, "month")
    assert normalize_value("1 Year Manufacturer Warranty", "month") == (12, "month")
    assert normalize_value("6 Month India Warranty", "month") == (6, "month")
    assert normalize_value("0.5 kg", "g") == (500, "g")
    assert normalize_value("3 ATM", "m") == ("3 ATM", None)
    assert normalize_value("up to 300 Mbps", "Mbps") == ("up to 300 Mbps", None)


def test_sub_domain_fallback_and_specificity() -> None:
    config = load_domain_configs(ROOT)["Computers"]
    assert classify_product("Asus Wireless Router", [], config) == "router"
    assert classify_product("Replacement laptop battery", [], config) == "laptop_battery"
    assert classify_product("Generic cable", [], config) == "general"
    assert classify_product("Wi-Fi adapter", [{"key": "Wireless Speed", "value": "300 Mbps"}], config) == "general"


def test_description_extraction_precision() -> None:
    text = "<p>Battery Capacity: 10000 mAh. Designed for: Apple iPad Air 2, Warranty: 1 year. Water Resistance Depth 30 m.</p>"
    facts = extract_description_facts(text)
    assert ("battery_capacity", 10000, "mAh") in facts
    assert ("compatible_models", ["Apple iPad Air 2"], None) in facts
    assert ("warranty", 12, "month") in facts
    assert ("water_resistance_depth", 30, "m") in facts
    assert extract_description_facts("No warranty. Waterproof bag. Compatible with the above mentioned model number.") == []
    assert not any(k == "compatible_models" for k, _, _ in extract_description_facts("Compatible with: for Samsung HTC for Android mobile phones."))


def test_curated_facts_cover_only_approved_primary_sources() -> None:
    import json

    manifest = json.loads((ROOT / "data/knowledge_sources/golden_subset.json").read_text(encoding="utf-8"))
    approved_ids = {p["product_id"] for p in manifest["products"]}
    _, curated, observed_at = _validate_sources(ROOT, approved_ids)
    assert len(curated) == 12
    assert observed_at == "2026-12-15"
    assert {p["product_id"] for p in curated}.isdisjoint(
        {p["product_id"] for p in manifest["products"] if p["source_status"] != "primary_verified"}
    )
    assert len(approval_digest(ROOT)) == 20


def test_catalog_facts_keep_locators_and_core_values() -> None:
    config = load_domain_configs(ROOT)["Computers"]
    row = {
        "product_id": "sample",
        "product_specifications": [
            {"key": "Number of LAN ports", "value": "4"},
            {"key": "Width", "value": "2.5 cm"},
        ],
        "description": "Warranty: 1 year.",
        "discounted_price": 1500,
        "retail_price": 2000,
        "brand": "Example",
        "rating": 4.5,
    }
    facts = _catalog_facts(row, config, "source")
    by_locator = {fact[5]: (fact[2], fact[3].obj, fact[4]) for fact in facts}
    assert by_locator["products.product_specifications[0]"] == ("lan_ports", 4, None)
    assert by_locator["products.product_specifications[1]"] == ("width", 25, "mm")
    assert by_locator["products.discounted_price"] == ("discounted_price", 1500, "INR")
    assert by_locator["products.description"] == ("warranty", 12, "month")
