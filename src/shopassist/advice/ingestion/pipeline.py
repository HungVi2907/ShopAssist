"""Idempotent V3 knowledge load into the Phase 0 PostgreSQL schema."""

from __future__ import annotations

from collections import Counter
from datetime import datetime, timezone
from decimal import Decimal
import hashlib
import json
from pathlib import Path
import re
from typing import Any

import psycopg
from psycopg.rows import dict_row
from psycopg.types.json import Jsonb

from .config import CATEGORY_FILES, DomainConfig, load_domain_configs
from .transforms import canonical_key, classify_product, extract_description_facts, normalize_value


EXPECTED_COUNTS = {"Computers": 573, "Mobiles & Accessories": 1097, "Watches": 528}
PIPELINE_REVISION = "phase2-v1"
TABLES = ("product_profiles", "evidence_sources", "product_facts", "domain_rubrics")


def digest(value: Any) -> str:
    serialized = json.dumps(value, sort_keys=True, ensure_ascii=False, separators=(",", ":"), default=str)
    return hashlib.sha256(serialized.encode("utf-8")).hexdigest()[:20]


def normalized_text(path: Path) -> str:
    return path.read_text(encoding="utf-8").replace("\r\n", "\n")


def _observed(value: str) -> datetime:
    return datetime.fromisoformat(value).replace(tzinfo=timezone.utc)


def _counts(cur: psycopg.Cursor) -> dict[str, int]:
    result = {}
    for table in TABLES:
        cur.execute(f"SELECT count(*) AS n FROM {table}")
        result[table] = cur.fetchone()["n"]
    return result


def _get_catalog(cur: psycopg.Cursor) -> list[dict]:
    cur.execute(
        """SELECT product_id, category, product_name, product_specifications,
                  description, discounted_price, retail_price, brand, rating
           FROM products WHERE category = ANY(%s) ORDER BY category, product_id""",
        (list(CATEGORY_FILES),),
    )
    rows = cur.fetchall()
    counts = Counter(row["category"] for row in rows)
    if dict(counts) != EXPECTED_COUNTS:
        raise ValueError(f"Live catalog differs from Phase 1 baseline: {dict(counts)}")
    if any(not isinstance(row["product_specifications"], list) for row in rows):
        raise ValueError("Product specifications must be JSON arrays")
    return rows


def _validate_sources(root: Path, catalog_ids: set[str]) -> tuple[dict, list[dict], str]:
    manifest = json.loads((root / "data/knowledge_sources/golden_subset.json").read_text(encoding="utf-8"))
    facts = json.loads((root / "data/knowledge_sources/manufacturer_facts.json").read_text(encoding="utf-8"))
    if manifest.get("human_approval_status") != "approved":
        raise ValueError("Phase 1 Golden Subset is not approved")
    entries = {item["product_id"]: item for item in manifest["products"]}
    curated_ids = set()
    for item in facts["products"]:
        product_id = item["product_id"]
        if product_id in curated_ids or product_id not in entries or product_id not in catalog_ids:
            raise ValueError(f"Unknown or duplicate curated product: {product_id}")
        curated_ids.add(product_id)
        source = entries[product_id]
        if source["source_status"] != "primary_verified" or source["source_doc"] not in item["source_locator"]:
            raise ValueError(f"Curated facts lack an approved exact source: {product_id}")
        doc = (root / source["source_doc"]).read_text(encoding="utf-8")
        section = [part for part in doc.split("## ")[1:] if product_id in part.splitlines()[0]]
        if len(section) != 1 or item["source_ref"] not in section[0]:
            raise ValueError(f"Manufacturer URL does not match the approved product section: {product_id}")
        keys = [fact["fact_key"] for fact in item["facts"]]
        if not keys or len(keys) != len(set(keys)):
            raise ValueError(f"Missing or duplicate curated fact keys: {product_id}")
    expected = {item["product_id"] for item in manifest["products"] if item["source_status"] == "primary_verified"}
    if curated_ids != expected:
        raise ValueError(f"Curated facts must cover exactly the verified sources: {expected ^ curated_ids}")
    return manifest, facts["products"], facts["observed_at"]


def approval_digest(root: Path) -> str:
    paths = [
        root / "config/domain_knowledge" / f"{filename}.yaml" for filename in CATEGORY_FILES.values()
    ] + [
        root / "data/knowledge_sources" / filename / "buying_guide.md" for filename in CATEGORY_FILES.values()
    ] + [root / "data/knowledge_sources/manufacturer_facts.json"]
    return digest({path.relative_to(root).as_posix(): hashlib.sha256(normalized_text(path).encode("utf-8")).hexdigest() for path in paths})


def _check_approval(root: Path) -> None:
    path = root / "data/knowledge_sources/phase2_approval.json"
    if not path.exists():
        raise ValueError("Phase 2 domain knowledge needs human approval before a committed load")
    approved = json.loads(path.read_text(encoding="utf-8"))
    if approved.get("status") != "approved" or approved.get("content_digest") != approval_digest(root):
        raise ValueError("Phase 2 approval is absent or stale for the current knowledge content")


def _insert_sources(cur: psycopg.Cursor, sources: list[tuple]) -> dict[tuple[str, str, str], str]:
    # Revisions are append-only. Deactivation keeps previously cited fact/rubric IDs intact.
    cur.executemany(
        """UPDATE evidence_sources SET is_active = FALSE
           WHERE source_kind = %s AND source_ref = %s AND revision <> %s AND is_active""",
        [(kind, ref, revision) for kind, ref, revision, _ in sources],
    )
    cur.executemany(
        """INSERT INTO evidence_sources (source_kind, source_ref, revision, observed_at, is_active)
           VALUES (%s, %s, %s, %s, TRUE)
           ON CONFLICT (source_kind, source_ref, revision) DO UPDATE
           SET is_active = TRUE""",
        sources,
    )
    cur.execute(
        """SELECT source_id, source_kind, source_ref, revision FROM evidence_sources
           WHERE is_active AND source_kind IN ('catalog_record', 'manufacturer_doc', 'domain_guide')"""
    )
    return {(row["source_kind"], row["source_ref"], row["revision"]): row["source_id"] for row in cur.fetchall()}


def _catalog_facts(row: dict, config: DomainConfig, source_id: str) -> list[tuple]:
    product_id = row["product_id"]
    facts = []
    for index, spec in enumerate(row["product_specifications"]):
        if not isinstance(spec, dict) or not str(spec.get("key", "")).strip():
            continue
        key = canonical_key(str(spec["key"]), config)
        raw = spec.get("value")
        if raw is None or raw == "":
            continue
        value, unit = normalize_value(raw, config.unit_targets.get(key))
        if key in config.numeric_keys and isinstance(value, str) and re.fullmatch(r"\d+", value.strip()):
            value = int(value.strip())
        if key in {"water_resistant", "waterproof"} and isinstance(value, str) and value.casefold().strip() in {"yes", "no"}:
            value = value.casefold().strip() == "yes"
        facts.append((product_id, source_id, key, Jsonb(value), unit, f"products.product_specifications[{index}]"))
    for key in ("discounted_price", "retail_price", "brand", "rating"):
        raw = row[key]
        if raw is None or raw == "":
            continue
        value = float(raw) if isinstance(raw, Decimal) else raw
        unit = "INR" if key.endswith("price") else None
        facts.append((product_id, source_id, key, Jsonb(value), unit, f"products.{key}"))
    for key, value, unit in extract_description_facts(row["description"]):
        facts.append((product_id, source_id, key, Jsonb(value), unit, "products.description"))
    return facts


def _insert_facts(cur: psycopg.Cursor, facts: list[tuple]) -> None:
    cur.executemany(
        """INSERT INTO product_facts (product_id, source_id, fact_key, value, unit, source_locator)
           VALUES (%s, %s, %s, %s, %s, %s)
           ON CONFLICT (product_id, source_id, fact_key, source_locator) DO UPDATE
           SET value = EXCLUDED.value, unit = EXCLUDED.unit
           WHERE product_facts.value IS DISTINCT FROM EXCLUDED.value
              OR product_facts.unit IS DISTINCT FROM EXCLUDED.unit""",
        facts,
    )


def verify_revision_history(cur: psycopg.Cursor) -> dict[str, bool]:
    """Exercise source/rubric replacement and historical citations in a rollback-only load."""
    cur.execute(
        """SELECT pf.fact_id, pf.product_id, es.source_id, es.source_ref, es.revision
           FROM product_facts pf JOIN evidence_sources es USING (source_id)
           WHERE es.source_kind = 'manufacturer_doc' AND es.is_active LIMIT 1"""
    )
    old_fact = cur.fetchone()
    cur.execute(
        """SELECT dr.rubric_id, dr.source_id, dr.category, dr.sub_domain,
                  dr.rubric_kind, dr.rubric_key, dr.definition, dr.revision,
                  es.source_ref, es.revision AS source_revision
           FROM domain_rubrics dr JOIN evidence_sources es USING (source_id)
           WHERE dr.is_active LIMIT 1"""
    )
    old_rubric = cur.fetchone()
    if not old_fact or not old_rubric:
        raise ValueError("Revision check requires an active manufacturer fact and rubric")
    cur.execute(
        "INSERT INTO advice_sessions (shopper_ref, expires_at) VALUES (%s, NOW() + INTERVAL '1 hour') RETURNING session_id",
        ("phase2-rollback-revision-check",),
    )
    session_id = cur.fetchone()["session_id"]
    cur.execute(
        "INSERT INTO advice_session_products (session_id, product_id, position) VALUES (%s, %s, 1)",
        (session_id, old_fact["product_id"]),
    )
    cur.execute(
        """INSERT INTO advice_turns (session_id, turn_index, request_key, input_text, reply_text, outcome)
           VALUES (%s, 1, 'phase2-revision', 'test', 'test', 'answered') RETURNING turn_id""",
        (session_id,),
    )
    turn_id = cur.fetchone()["turn_id"]
    cur.execute(
        "INSERT INTO advice_citations (turn_id, claim_ref, fact_id) VALUES (%s, 'fact', %s)",
        (turn_id, old_fact["fact_id"]),
    )
    cur.execute(
        "INSERT INTO advice_citations (turn_id, claim_ref, rubric_id) VALUES (%s, 'rubric', %s)",
        (turn_id, old_rubric["rubric_id"]),
    )
    cur.execute("UPDATE evidence_sources SET is_active = FALSE WHERE source_id = %s", (old_fact["source_id"],))
    cur.execute(
        """INSERT INTO evidence_sources (source_kind, source_ref, revision, is_active)
           VALUES ('manufacturer_doc', %s, %s, TRUE) RETURNING source_id""",
        (old_fact["source_ref"], old_fact["revision"] + "-revision-check"),
    )
    new_fact_source = cur.fetchone()["source_id"]
    cur.execute("UPDATE evidence_sources SET is_active = FALSE WHERE source_id = %s", (old_rubric["source_id"],))
    cur.execute(
        """INSERT INTO evidence_sources (source_kind, source_ref, revision, is_active)
           VALUES ('domain_guide', %s, %s, TRUE) RETURNING source_id""",
        (old_rubric["source_ref"], old_rubric["source_revision"] + "-revision-check"),
    )
    new_guide_source = cur.fetchone()["source_id"]
    cur.execute("UPDATE domain_rubrics SET is_active = FALSE WHERE rubric_id = %s", (old_rubric["rubric_id"],))
    cur.execute(
        """INSERT INTO domain_rubrics
           (source_id, category, sub_domain, rubric_kind, rubric_key, definition, revision, is_active)
           VALUES (%s, %s, %s, %s, %s, %s, %s, TRUE) RETURNING rubric_id""",
        (new_guide_source, old_rubric["category"], old_rubric["sub_domain"],
         old_rubric["rubric_kind"], old_rubric["rubric_key"], Jsonb(old_rubric["definition"]),
         old_rubric["revision"] + "-revision-check"),
    )
    new_rubric_id = cur.fetchone()["rubric_id"]
    cur.execute(
        """SELECT count(*) AS n FROM advice_citations WHERE turn_id = %s AND
           (fact_id = %s OR rubric_id = %s)""",
        (turn_id, old_fact["fact_id"], old_rubric["rubric_id"]),
    )
    citations_preserved = cur.fetchone()["n"] == 2
    cur.execute("SELECT is_active FROM evidence_sources WHERE source_id = %s", (old_fact["source_id"],))
    old_source_inactive = not cur.fetchone()["is_active"]
    cur.execute("SELECT is_active FROM domain_rubrics WHERE rubric_id = %s", (old_rubric["rubric_id"],))
    old_rubric_inactive = not cur.fetchone()["is_active"]
    cur.execute("SELECT is_active FROM evidence_sources WHERE source_id = %s", (new_fact_source,))
    new_source_active = cur.fetchone()["is_active"]
    cur.execute("SELECT is_active FROM evidence_sources WHERE source_id = %s", (old_rubric["source_id"],))
    old_guide_inactive = not cur.fetchone()["is_active"]
    cur.execute("SELECT is_active FROM evidence_sources WHERE source_id = %s", (new_guide_source,))
    new_guide_active = cur.fetchone()["is_active"]
    cur.execute("SELECT is_active FROM domain_rubrics WHERE rubric_id = %s", (new_rubric_id,))
    new_rubric_active = cur.fetchone()["is_active"]
    result = {
        "historical_citations_preserved": citations_preserved,
        "old_source_inactive": old_source_inactive,
        "old_rubric_inactive": old_rubric_inactive,
        "new_source_active": new_source_active,
        "old_guide_inactive": old_guide_inactive,
        "new_guide_active": new_guide_active,
        "new_rubric_active": new_rubric_active,
    }
    if not all(result.values()):
        raise AssertionError(f"Revision lifecycle check failed: {result}")
    return result


def run_ingestion(root: Path, database_url: str, *, dry_run: bool = False, verify_revision: bool = False) -> dict:
    root = root.resolve()
    if verify_revision and not dry_run:
        raise ValueError("Revision verification must use a rollback-only dry run")
    configs = load_domain_configs(root)
    if not dry_run:
        _check_approval(root)
    with psycopg.connect(database_url, row_factory=dict_row, connect_timeout=15) as conn:
        with conn.cursor() as cur:
            before = _counts(cur)
            rows = _get_catalog(cur)
            manifest, manufacturer, manufacturer_observed_at = _validate_sources(root, {row["product_id"] for row in rows})
            config_revisions = {}
            guide_revisions = {}
            sources = []
            catalog_revisions = {}
            transform_revision = digest(normalized_text(Path(__file__).with_name("transforms.py")))
            for category, filename in CATEGORY_FILES.items():
                yaml_path = root / "config/domain_knowledge" / f"{filename}.yaml"
                guide_path = root / "data/knowledge_sources" / filename / "buying_guide.md"
                guide = normalized_text(guide_path)
                yaml_text = normalized_text(yaml_path)
                if "## " not in guide or "https://" not in guide:
                    raise ValueError(f"Guide lacks sections or sources: {guide_path}")
                guide_observed = re.search(r"\bObserved:\s*(\d{4}-\d{2}-\d{2})\b", guide)
                if not guide_observed:
                    raise ValueError(f"Guide lacks an observation date: {guide_path}")
                config_revisions[category] = f"{configs[category].revision}:{digest(yaml_text)}"
                guide_revisions[category] = digest({"yaml": yaml_text, "guide": guide})
                sources.append(("domain_guide", str(guide_path.relative_to(root)).replace("\\", "/"), guide_revisions[category], _observed(guide_observed.group(1))))
            for row in rows:
                ref = f"public.products:{row['product_id']}"
                revision = digest({
                    "pipeline": PIPELINE_REVISION,
                    "transform": transform_revision,
                    "config": config_revisions[row["category"]],
                    "row": row,
                })
                catalog_revisions[row["product_id"]] = revision
                sources.append(("catalog_record", ref, revision, datetime.now(timezone.utc)))
            for item in manufacturer:
                item["revision"] = digest({"pipeline": PIPELINE_REVISION, "facts": item["facts"], "locator": item["source_locator"]})
                sources.append(("manufacturer_doc", item["source_ref"], item["revision"], _observed(manufacturer_observed_at)))

            # A maker may move a model page to a new URL. Retire the former
            # product-scoped source even when its source_ref changes.
            cur.execute(
                """UPDATE evidence_sources es SET is_active = FALSE
                   WHERE es.source_kind = 'manufacturer_doc' AND es.is_active
                   AND EXISTS (SELECT 1 FROM product_facts pf WHERE pf.source_id = es.source_id
                               AND pf.product_id = ANY(%s))""",
                ([item["product_id"] for item in manufacturer],),
            )
            source_ids = _insert_sources(cur, sources)
            cur.executemany(
                """INSERT INTO product_profiles (product_id, category, sub_domain, profile_revision)
                   VALUES (%s, %s, %s, %s)
                   ON CONFLICT (product_id) DO UPDATE
                   SET category = EXCLUDED.category, sub_domain = EXCLUDED.sub_domain,
                       profile_revision = EXCLUDED.profile_revision, updated_at = NOW()
                   WHERE product_profiles.category IS DISTINCT FROM EXCLUDED.category
                      OR product_profiles.sub_domain IS DISTINCT FROM EXCLUDED.sub_domain
                      OR product_profiles.profile_revision IS DISTINCT FROM EXCLUDED.profile_revision""",
                [
                    (row["product_id"], row["category"], classify_product(row["product_name"], row["product_specifications"], configs[row["category"]]), config_revisions[row["category"]])
                    for row in rows
                ],
            )
            facts = []
            for row in rows:
                ref = f"public.products:{row['product_id']}"
                source_id = source_ids[("catalog_record", ref, catalog_revisions[row["product_id"]])]
                facts.extend(_catalog_facts(row, configs[row["category"]], source_id))
            for item in manufacturer:
                source_id = source_ids[("manufacturer_doc", item["source_ref"], item["revision"])]
                for fact in item["facts"]:
                    facts.append((item["product_id"], source_id, fact["fact_key"], Jsonb(fact["value"]), fact.get("unit"), f"{item['source_locator']}::{fact['fact_key']}"))
            _insert_facts(cur, facts)

            # Active rubrics are exactly the approved configuration at this revision.
            cur.execute("UPDATE domain_rubrics SET is_active = FALSE WHERE category = ANY(%s) AND is_active", (list(CATEGORY_FILES),))
            rubrics = []
            for category, config in configs.items():
                filename = CATEGORY_FILES[category]
                ref = f"data/knowledge_sources/{filename}/buying_guide.md"
                source_id = source_ids[("domain_guide", ref, guide_revisions[category])]
                for kind, rules in (
                    ("clarification_slot", config.clarification_slots),
                    ("interpretation_rule", config.interpretation_rules),
                    ("tradeoff_pair", config.tradeoff_pairs),
                ):
                    for rule in rules:
                        definition = rule.model_dump(exclude_none=True)
                        definition["source_locator"] = f"config/domain_knowledge/{filename}.yaml#{kind}:{rule.key}"
                        rubrics.append((source_id, category, rule.sub_domain, kind, rule.key, Jsonb(definition), guide_revisions[category]))
            cur.executemany(
                """INSERT INTO domain_rubrics (source_id, category, sub_domain, rubric_kind, rubric_key, definition, revision, is_active)
                   VALUES (%s, %s, %s, %s, %s, %s, %s, TRUE)
                   ON CONFLICT (category, sub_domain, rubric_kind, rubric_key, revision) DO UPDATE
                   SET source_id = EXCLUDED.source_id, definition = EXCLUDED.definition, is_active = TRUE""",
                rubrics,
            )
            after = _counts(cur)
            cur.execute("SELECT source_kind, count(*) AS n FROM evidence_sources WHERE is_active GROUP BY source_kind")
            active_sources = {row["source_kind"]: row["n"] for row in cur.fetchall()}
            cur.execute("SELECT category, sub_domain, count(*) AS n FROM product_profiles GROUP BY category, sub_domain ORDER BY category, sub_domain")
            profile_distribution = [dict(row) for row in cur.fetchall()]
            cur.execute(
                """SELECT p.category, es.source_kind, count(*) AS n
                   FROM product_facts pf JOIN products p USING (product_id)
                   JOIN evidence_sources es USING (source_id)
                   WHERE es.is_active AND p.category = ANY(%s)
                   GROUP BY p.category, es.source_kind ORDER BY p.category, es.source_kind""",
                (list(CATEGORY_FILES),),
            )
            active_facts_by_category_and_source = [dict(row) for row in cur.fetchall()]
            cur.execute(
                """SELECT fact_key, count(*) AS n FROM product_facts pf
                   JOIN evidence_sources es USING (source_id)
                   WHERE es.is_active AND pf.source_locator = 'products.description'
                   GROUP BY fact_key ORDER BY fact_key"""
            )
            description_facts_by_key = {row["fact_key"]: row["n"] for row in cur.fetchall()}
            conflict_items = [item for item in manifest["products"] if item["scenario"] == "conflicting_evidence"]
            confirmed_same_key_conflicts = []
            for item in conflict_items:
                cur.execute(
                    """SELECT es.source_kind, pf.value FROM product_facts pf
                       JOIN evidence_sources es USING (source_id)
                       WHERE pf.product_id = %s AND pf.fact_key = %s AND es.is_active
                         AND es.source_kind IN ('catalog_record', 'manufacturer_doc')""",
                    (item["product_id"], item["conflict_field"]),
                )
                values_by_source: dict[str, set[str]] = {}
                for found in cur.fetchall():
                    values_by_source.setdefault(found["source_kind"], set()).add(digest(found["value"]))
                if (
                    "catalog_record" in values_by_source
                    and "manufacturer_doc" in values_by_source
                    and values_by_source["catalog_record"] != values_by_source["manufacturer_doc"]
                ):
                    confirmed_same_key_conflicts.append({"product_id": item["product_id"], "fact_key": item["conflict_field"]})
            report = {
                "dry_run": dry_run,
                "catalog_products": len(rows),
                "approved_manufacturer_products": len(manufacturer),
                "planned_fact_rows": len(facts),
                "planned_rubric_rows": len(rubrics),
                "before": before,
                "after": after,
                "active_sources_by_kind": active_sources,
                "profile_distribution": profile_distribution,
                "active_facts_by_category_and_source": active_facts_by_category_and_source,
                "description_facts_by_key": description_facts_by_key,
                "golden_products_without_manufacturer_facts": [
                    item["product_id"] for item in manifest["products"] if item["source_status"] != "primary_verified"
                ],
                "confirmed_same_key_conflicts": confirmed_same_key_conflicts,
                "dimension_label_discrepancy": [
                    item["product_id"] for item in conflict_items if item["conflict_field"] == "case_length"
                ],
            }
            if verify_revision:
                report["revision_check"] = verify_revision_history(cur)
            if dry_run:
                conn.rollback()
            else:
                conn.commit()
            return report
