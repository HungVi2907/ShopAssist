"""Shared pytest fixtures and explicit opt-in for live Supabase checks."""

import os

import pytest

pytest.register_assert_rewrite("v2_support")

from v2_support import (
    baseline_app as baseline_app,
    catalog as catalog,
    postgres_settings as postgres_settings,
    worker_factory as worker_factory,
)


def pytest_collection_modifyitems(items: list[pytest.Item]) -> None:
    if os.getenv("SHOPASSIST_LIVE_SUPABASE") == "1":
        return

    for item in items:
        marker = item.get_closest_marker("live_supabase")
        if marker is None:
            continue
        legacy_opt_in = marker.kwargs.get("legacy_opt_in")
        if legacy_opt_in and os.getenv(legacy_opt_in) == "1":
            continue
        item.add_marker(pytest.mark.skip(reason="Set SHOPASSIST_LIVE_SUPABASE=1 to run live Supabase checks"))
