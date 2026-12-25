"""Versioned task schema identifiers shared by config and runtime contracts."""
from __future__ import annotations

from types import MappingProxyType

ADVISORY_TURN_UNDERSTANDING_SCHEMA_ID = "advisory.turn-understanding.v1"
ADVISORY_GROUNDED_ADVICE_SCHEMA_ID = "advisory.grounded-advice.v1"
ADVISORY_GROUNDED_COMPARISON_SCHEMA_ID = "advisory.grounded-comparison.v1"
SHOPPING_TURN_SCHEMA_ID = "v2.shopping-turn.v1"
SHOPPING_TURN_PROFILE = "shopping_turn"
CATALOG_QUESTION_SCHEMA_ID = "v2.catalog-question.v1"
CATALOG_QUESTION_PROFILE = "catalog_question"
CATALOG_FIELDS_SCHEMA_ID = "v2.catalog-fields.v1"
CATALOG_FIELDS_PROFILE = "catalog_fields"
NATIVE_OUTPUT_LIMITS = MappingProxyType({
    ADVISORY_TURN_UNDERSTANDING_SCHEMA_ID: 512,
    ADVISORY_GROUNDED_ADVICE_SCHEMA_ID: 1024,
    ADVISORY_GROUNDED_COMPARISON_SCHEMA_ID: 2048,
    "phase8.intent.flat.v1": 512,
    SHOPPING_TURN_SCHEMA_ID: 512,
    CATALOG_QUESTION_SCHEMA_ID: 256,
    CATALOG_FIELDS_SCHEMA_ID: 256,
    "phase12.catalog-selection.v2": 256,
})

PRODUCTION_SCHEMA_IDS = MappingProxyType({
    "query_understanding": "phase8.query.v1",
    "recommendation_generation": "phase12.recommendation.v1",
    "llm_judge": "phase14.judge.v1",
})

EXPERIMENTAL_SCHEMA_IDS = MappingProxyType({
    "query_understanding": MappingProxyType({
        "advisory_turn_understanding_v1": ADVISORY_TURN_UNDERSTANDING_SCHEMA_ID,
        "intent_flat_v1": "phase8.intent.flat.v1",
        "shopping_turn_v1": SHOPPING_TURN_SCHEMA_ID,
        "catalog_question_v1": CATALOG_QUESTION_SCHEMA_ID,
        "catalog_fields_v1": CATALOG_FIELDS_SCHEMA_ID,
        "query_v1": "phase8.query.experiment.v1",
        "query_refined_v1": "phase8.query.refined.experiment.v1",
        "query_required_v2_v1": "phase8.query.required-v2.experiment.v1",
    }),
    "recommendation_generation": MappingProxyType({
        "advisory_grounded_advice_v1": ADVISORY_GROUNDED_ADVICE_SCHEMA_ID,
        "advisory_grounded_comparison_v1": ADVISORY_GROUNDED_COMPARISON_SCHEMA_ID,
        "catalog_selection_v2": "phase12.catalog-selection.v2",
    }),
})

TASK_SCHEMA_IDS = MappingProxyType({
    task: frozenset((schema_id, *EXPERIMENTAL_SCHEMA_IDS.get(task, {}).values()))
    for task, schema_id in PRODUCTION_SCHEMA_IDS.items()
})
ALL_SCHEMA_IDS = frozenset(
    schema_id for values in TASK_SCHEMA_IDS.values() for schema_id in values
)
