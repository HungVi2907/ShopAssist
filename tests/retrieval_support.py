"""In-memory SQL, lexical search, and encoder substitutes used by retrieval tests."""

from contextlib import asynccontextmanager
from types import SimpleNamespace

import numpy as np


class FakeTFIDF:
    is_fitted = True

    def __init__(self, rows=None):
        self.rows = rows or []
        self.queries = []

    def search(self, query, top_k):
        self.queries.append((query, top_k))
        return self.rows


class FakeConnection:
    def __init__(self, rows):
        self.rows = rows
        self.query = None
        self.params = None

    async def execute(self, query, params):
        self.query = str(query)
        self.params = params
        if "COUNT(*)" in self.query:
            return SimpleNamespace(scalar=lambda: len(self.rows))
        return SimpleNamespace(fetchall=lambda: self.rows)


class FakeEngine:
    def __init__(self, rows):
        self.connection = FakeConnection(rows)

    @asynccontextmanager
    async def connect(self):
        yield self.connection


class FakeEncoder:
    async def encode_query_async(self, query):
        return np.asarray([1.0] + [0.0] * 383, dtype=np.float32)
