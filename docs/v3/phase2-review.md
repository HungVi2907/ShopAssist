# Phase 2 knowledge review and verification

The project owner approved the Phase 2 knowledge files on 2026-12-15. The approval is recorded with a content digest in `data/knowledge_sources/phase2_approval.json`. The CLI refuses a committed load if those files change without renewed approval. `--dry-run` performs the same writes in a transaction and rolls them back.

## Review scope

- Category configs: `config/domain_knowledge/{computers,mobiles_accessories,watches}.yaml`. They define classification, exact spec aliases, conservative unit conversions, and versioned clarification/interpretation/trade-off rubrics. Unmatched products use the `general` sub-domain.
- Buying guides: `data/knowledge_sources/<category>/buying_guide.md`. Each section records the factual basis or ShopAssist policy behind its rubric. External links and observation dates are included.
- Manufacturer transcription: `data/knowledge_sources/manufacturer_facts.json`. It contains 12 exactly identified Golden products (48 facts) from the approved Phase 1 manufacturer sections. The five Golden mobile-accessory products with unverified or retailer-only sources are deliberately absent.
- Description extractors: `src/shopassist/advice/ingestion/transforms.py`. A fact is extracted only when a product description contains a constrained pattern with a value and context. Phase 1 candidate-hit counts were not treated as verified facts.

## Database behavior

- Read `public.products` for exactly 573 Computers, 1,097 Mobiles & Accessories, and 528 Watches. Fail if live counts differ.
- Upsert one `product_profiles` row and one revisioned `catalog_record` source per in-scope product. Insert normalized specs, catalog price/brand/rating, and conservatively extracted description facts.
- Upsert `manufacturer_doc` facts for the 12 exact approved products and `domain_guide` sources/rubrics from the three configs. Retain older fact and rubric rows and deactivate their old source/rubric revisions.
- Use stable business keys and content revisions so a second run with unchanged inputs adds no rows and preserves citation IDs.

## Verification and committed load

- `python -m pytest tests/v3 -q` checks Phase 0 and Phase 2 contracts, including aliases, units, `general` fallback, source gating, and description-extraction precision.
- `python scripts/v3_ingest_knowledge.py --dry-run --verify-revision` exercises the full SQL path and a temporary advice citation to an old manufacturer fact and rubric. The whole transaction is rolled back. The report includes counts by category/source, description facts, and revision/citation checks.
- The latest dry run planned 2,198 profiles, 2,213 evidence sources (2,198 catalog, 12 manufacturer, 3 guides), 33,961 facts, and 27 rubrics. All seven source/rubric revision checks passed. PostgreSQL still had zero Phase 2 rows after rollback.
- After approval, `python scripts/v3_ingest_knowledge.py` ran twice on the configured PostgreSQL database. The second run's [ingestion report](phase2-ingestion-report.json) records identical before/after counts: 2,198 profiles, 2,213 sources, 33,961 facts, and 27 rubrics. Direct read-only queries confirmed all 2,198 in-scope products have active catalog facts, exactly 12 active manufacturer sources exist, all 27 rubrics are active, and no manufacturer facts were loaded for the five unverified Golden products.
- Two Golden watch dial-color discrepancies were observed directly as different active values under the same `fact_key` and product. The Titan dimension-label discrepancy remains separate.

## Deliberate limits

- An exact `Compatible Devices` value in this catalog is usually a device *type* (such as `Mobile`), so it maps to `compatible_device_types`; it does not establish a specific compatible model.
- `3 ATM` is retained in that unit. It is not silently converted to a usable underwater depth.
- Two Golden watch dial-color cases disagree on the same normalized fact key. The Titan 1641YM01 `Height` versus `Case Length` difference is kept as a separately labeled potential dimension discrepancy; the pipeline does not merge those two measurements.
- Unclear warranty text and unsupported numeric formats remain raw catalog values with no inferred unit.
- General buying rules do not turn catalog claims into manufacturer claims.
