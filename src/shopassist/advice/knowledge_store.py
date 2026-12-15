"""Read product-scoped facts and approved active rubrics from PostgreSQL."""

from __future__ import annotations

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncConnection


async def load_product_knowledge(conn: AsyncConnection, products: list[dict], requested_keys: list[str] | None = None):
    ids = [p["product_id"] for p in products]
    rows = (await conn.execute(text("""SELECT pf.fact_id,pf.product_id,pf.fact_key,pf.value,pf.unit,
        pf.source_locator,es.source_kind,es.source_ref,es.revision
        FROM product_facts pf JOIN evidence_sources es USING(source_id)
        WHERE pf.product_id=ANY(:ids) AND es.is_active ORDER BY pf.product_id,pf.fact_key,es.source_kind"""),
        {"ids": ids})).mappings().all()
    facts = [dict(row) for row in rows]
    if requested_keys:
        requested = set(requested_keys)
        facts = [fact for fact in facts if fact["fact_key"] in requested or fact["fact_key"] in {
            "discounted_price", "retail_price", "brand", "rating", "compatible_models", "compatible_device_types"
        }]
    rubrics = []
    for product in products:
        rows = (await conn.execute(text("""SELECT dr.rubric_id,dr.category,dr.sub_domain,dr.rubric_kind,
            dr.rubric_key,dr.definition,dr.revision,es.source_ref FROM domain_rubrics dr
            JOIN evidence_sources es USING(source_id) WHERE dr.category=:category
            AND dr.sub_domain IN (:sub_domain,'general') AND dr.is_active AND es.is_active"""),
            {"category": product["category"], "sub_domain": product["sub_domain"] or "general"})).mappings().all()
        rubrics.extend(dict(row) for row in rows)
    return facts, list({r["rubric_id"]: r for r in rubrics}.values())
