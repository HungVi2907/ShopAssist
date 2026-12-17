from __future__ import annotations

import asyncio

from shopassist.advice.session_store import SessionStore


class Result:
    def __init__(self, row=None, rows=None):
        self.row = row
        self.rows = rows or []

    def mappings(self):
        return self

    def first(self):
        return self.row

    def all(self):
        return self.rows


class Connection:
    async def execute(self, statement, params):
        query = str(statement)
        if "FROM advice_sessions" in query:
            return Result({"session_id": "session", "shopper_ref": "owner", "expires_at": "future"})
        if "FROM advice_turns" in query:
            return Result({"turn_id": "turn", "input_text": "question", "reply_text": "grounded answer",
                           "outcome": "answered", "pending_field": None, "fallback_used": False,
                           "telemetry": {"llm": []}})
        if "FROM advice_citations" in query:
            return Result(rows=[
                {"claim_ref": "claim-1", "fact_id": "fact-1", "rubric_id": None},
                {"claim_ref": "claim-2", "fact_id": None, "rubric_id": "rubric-2"},
            ])
        raise AssertionError(f"Unexpected SQL: {query}")

    async def __aenter__(self):
        return self

    async def __aexit__(self, *_args):
        return None


class Engine:
    def connect(self):
        return Connection()


def test_replayed_turn_includes_the_original_citations():
    result = asyncio.run(SessionStore(Engine()).replay_or_conflict("session", "owner", "key", "question"))

    assert result["reply_text"] == "grounded answer"
    assert result["citations"] == [
        {"claim": "claim-1", "fact": "fact-1", "rubric": None},
        {"claim": "claim-2", "fact": None, "rubric": "rubric-2"},
    ]
