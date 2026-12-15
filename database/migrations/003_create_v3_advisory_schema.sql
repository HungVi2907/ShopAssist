-- =============================================================================
-- Migration: 003_create_v3_advisory_schema.sql
-- Description: Create ShopAssist V3 advisory, two-tier knowledge, and session
--              tables alongside normalized product_url / pid lookup indexes.
-- Target Database: PostgreSQL 15+ (Local / Supabase Cloud)
-- Project: ShopAssist V3
-- =============================================================================

CREATE EXTENSION IF NOT EXISTS pgcrypto;

-- -----------------------------------------------------------------------------
-- 1. Lookup indexes on existing public.products for Telegram ID/URL resolution
-- -----------------------------------------------------------------------------
CREATE INDEX IF NOT EXISTS idx_products_pid
ON products (pid)
WHERE pid IS NOT NULL;

CREATE INDEX IF NOT EXISTS idx_products_normalized_url
ON products (
    lower(rtrim(split_part(regexp_replace(product_url, '^https?://', '', 'i'), '?', 1), '/'))
)
WHERE product_url IS NOT NULL;

-- -----------------------------------------------------------------------------
-- 2. Tier 1 & Tier 2 Knowledge Tables
-- -----------------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS product_profiles (
    product_id        VARCHAR(64) PRIMARY KEY REFERENCES products (product_id) ON DELETE CASCADE,
    category          VARCHAR(128) NOT NULL CHECK (
                          category IN ('Computers', 'Mobiles & Accessories', 'Watches')
                      ),
    sub_domain        TEXT NOT NULL CHECK (length(trim(sub_domain)) > 0),
    profile_revision  TEXT NOT NULL CHECK (length(trim(profile_revision)) > 0),
    updated_at        TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

CREATE TABLE IF NOT EXISTS evidence_sources (
    source_id         UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    source_kind       TEXT NOT NULL CHECK (
                          source_kind IN ('catalog_record', 'manufacturer_doc', 'domain_guide')
                      ),
    source_ref        TEXT NOT NULL CHECK (length(trim(source_ref)) > 0),
    revision          TEXT NOT NULL CHECK (length(trim(revision)) > 0),
    is_active         BOOLEAN NOT NULL DEFAULT TRUE,
    observed_at       TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    CONSTRAINT uq_evidence_sources_identity UNIQUE (source_kind, source_ref, revision)
);

CREATE TABLE IF NOT EXISTS product_facts (
    fact_id           UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    product_id        VARCHAR(64) NOT NULL REFERENCES products (product_id) ON DELETE CASCADE,
    source_id         UUID NOT NULL REFERENCES evidence_sources (source_id) ON DELETE RESTRICT,
    fact_key          TEXT NOT NULL CHECK (length(trim(fact_key)) > 0),
    value             JSONB NOT NULL,
    unit              TEXT,
    source_locator    TEXT NOT NULL CHECK (length(trim(source_locator)) > 0),
    CONSTRAINT uq_product_facts_identity UNIQUE (product_id, source_id, fact_key, source_locator)
);

CREATE TABLE IF NOT EXISTS domain_rubrics (
    rubric_id         UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    source_id         UUID NOT NULL REFERENCES evidence_sources (source_id) ON DELETE RESTRICT,
    category          VARCHAR(128) NOT NULL CHECK (
                          category IN ('Computers', 'Mobiles & Accessories', 'Watches')
                      ),
    sub_domain        TEXT NOT NULL CHECK (length(trim(sub_domain)) > 0),
    rubric_kind       TEXT NOT NULL CHECK (
                          rubric_kind IN ('clarification_slot', 'interpretation_rule', 'tradeoff_pair')
                      ),
    rubric_key        TEXT NOT NULL CHECK (length(trim(rubric_key)) > 0),
    definition        JSONB NOT NULL,
    revision          TEXT NOT NULL CHECK (length(trim(revision)) > 0),
    is_active         BOOLEAN NOT NULL DEFAULT TRUE,
    CONSTRAINT uq_domain_rubrics_identity UNIQUE (
        category, sub_domain, rubric_kind, rubric_key, revision
    )
);

-- -----------------------------------------------------------------------------
-- 3. Advisory Session, Turn, Criteria & Citation Tables
-- -----------------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS advice_sessions (
    session_id        UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    shopper_ref       TEXT NOT NULL CHECK (length(trim(shopper_ref)) > 0),
    created_at        TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    expires_at        TIMESTAMPTZ NOT NULL
);

CREATE TABLE IF NOT EXISTS advice_session_products (
    session_id        UUID NOT NULL REFERENCES advice_sessions (session_id) ON DELETE CASCADE,
    product_id        VARCHAR(64) NOT NULL REFERENCES products (product_id) ON DELETE RESTRICT,
    position          SMALLINT NOT NULL CHECK (position BETWEEN 1 AND 5),
    PRIMARY KEY (session_id, product_id),
    CONSTRAINT uq_advice_session_products_position UNIQUE (session_id, position)
);

CREATE TABLE IF NOT EXISTS advice_turns (
    turn_id           UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    session_id        UUID NOT NULL REFERENCES advice_sessions (session_id) ON DELETE CASCADE,
    turn_index        INT NOT NULL CHECK (turn_index >= 1),
    request_key       TEXT NOT NULL CHECK (length(trim(request_key)) > 0),
    input_text        TEXT NOT NULL,
    reply_text        TEXT NOT NULL,
    outcome           TEXT NOT NULL CHECK (
                          outcome IN ('answered', 'needs_clarification', 'insufficient_evidence')
                      ),
    pending_field     TEXT,
    fallback_used     BOOLEAN NOT NULL DEFAULT FALSE,
    telemetry         JSONB NOT NULL DEFAULT '{}'::jsonb,
    created_at        TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    CONSTRAINT uq_advice_turns_request_key UNIQUE (session_id, request_key),
    CONSTRAINT uq_advice_turns_turn_index UNIQUE (session_id, turn_index),
    CONSTRAINT uq_advice_turns_session_turn UNIQUE (session_id, turn_id)
);

CREATE TABLE IF NOT EXISTS advice_session_criteria (
    criterion_id      UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    session_id        UUID NOT NULL REFERENCES advice_sessions (session_id) ON DELETE CASCADE,
    updated_in_turn_id UUID NOT NULL,
    criterion_key     TEXT NOT NULL CHECK (length(trim(criterion_key)) > 0),
    value             JSONB NOT NULL,
    CONSTRAINT uq_advice_session_criteria_key UNIQUE (session_id, criterion_key),
    CONSTRAINT fk_advice_session_criteria_turn FOREIGN KEY (session_id, updated_in_turn_id)
        REFERENCES advice_turns (session_id, turn_id) ON DELETE CASCADE
);

CREATE TABLE IF NOT EXISTS advice_citations (
    citation_id       UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    turn_id           UUID NOT NULL REFERENCES advice_turns (turn_id) ON DELETE CASCADE,
    claim_ref         TEXT NOT NULL CHECK (length(trim(claim_ref)) > 0),
    fact_id           UUID REFERENCES product_facts (fact_id) ON DELETE RESTRICT,
    rubric_id         UUID REFERENCES domain_rubrics (rubric_id) ON DELETE RESTRICT,
    CONSTRAINT chk_advice_citations_exclusive_arc CHECK (
        (fact_id IS NOT NULL) <> (rubric_id IS NOT NULL)
    )
);

-- Partial unique indexes because PostgreSQL UNIQUE treats NULLs as distinct by default
CREATE UNIQUE INDEX IF NOT EXISTS uq_advice_citations_fact
ON advice_citations (turn_id, claim_ref, fact_id)
WHERE fact_id IS NOT NULL;

CREATE UNIQUE INDEX IF NOT EXISTS uq_advice_citations_rubric
ON advice_citations (turn_id, claim_ref, rubric_id)
WHERE rubric_id IS NOT NULL;

-- -----------------------------------------------------------------------------
-- 4. Operational Lookup Indexes
-- -----------------------------------------------------------------------------
CREATE INDEX IF NOT EXISTS idx_product_facts_product_key
ON product_facts (product_id, fact_key);

CREATE INDEX IF NOT EXISTS idx_evidence_sources_active
ON evidence_sources (is_active)
WHERE is_active = TRUE;

CREATE INDEX IF NOT EXISTS idx_domain_rubrics_lookup
ON domain_rubrics (category, sub_domain, is_active)
WHERE is_active = TRUE;

CREATE INDEX IF NOT EXISTS idx_advice_sessions_shopper_expires
ON advice_sessions (shopper_ref, expires_at);
