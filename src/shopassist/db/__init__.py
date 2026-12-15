"""ShopAssist database connectivity, schema provisioning, and indexing module."""

from shopassist.db.connection import (
    check_connection,
    get_async_database_url,
    get_async_engine,
)
from shopassist.db.indexing import (
    audit_indexes,
    benchmark_query_plans,
    execute_index_migration,
    export_index_report,
    EXPECTED_INDEXES,
    IndexAuditItem,
    IndexAuditResult,
    IndexDefinition,
    IndexState,
    run_phase5_7_pipeline,
    validate_all_indexes,
    validate_database_integrity_post_indexing,
)
from shopassist.db.validation import (
    enable_pgvector,
    provision_base_schema,
    run_transactional_smoke_test,
    validate_constraints,
    validate_deferred_indexes,
    validate_products_table_schema,
    validate_updated_at_trigger,
    validate_vector_dimension,
)

__all__ = [
    "get_async_database_url",
    "get_async_engine",
    "check_connection",
    "enable_pgvector",
    "provision_base_schema",
    "validate_products_table_schema",
    "validate_vector_dimension",
    "validate_constraints",
    "validate_updated_at_trigger",
    "validate_deferred_indexes",
    "run_transactional_smoke_test",
    "audit_indexes",
    "benchmark_query_plans",
    "execute_index_migration",
    "export_index_report",
    "EXPECTED_INDEXES",
    "IndexAuditItem",
    "IndexAuditResult",
    "IndexDefinition",
    "IndexState",
    "run_phase5_7_pipeline",
    "validate_all_indexes",
    "validate_database_integrity_post_indexing",
]
