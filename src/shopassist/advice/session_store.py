"""PostgreSQL persistence for advisory sessions, turns, criteria, and citations."""

from __future__ import annotations

import json
from typing import Any
from uuid import UUID

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncEngine

from shopassist.advice.resolver import enrich_product_row


class RequestKeyConflict(ValueError):
    pass


class SessionNotFound(LookupError):
    pass


class SessionStore:
    def __init__(self, engine: AsyncEngine, ttl_seconds: int = 86400):
        self.engine = engine
        self.ttl_seconds = ttl_seconds

    async def _session(self, conn, session_id: UUID, shopper_ref: str, *, lock: bool = False):
        suffix = " FOR UPDATE" if lock else ""
        row = (await conn.execute(text("""SELECT session_id, shopper_ref, expires_at FROM advice_sessions
            WHERE session_id=:id AND shopper_ref=:owner AND expires_at > NOW()""" + suffix),
            {"id": session_id, "owner": shopper_ref})).mappings().first()
        if not row:
            raise SessionNotFound("Session not found, expired, or not owned by caller")
        return row

    async def get_products(self, session_id: UUID, shopper_ref: str):
        async with self.engine.begin() as conn:
            await self._session(conn, session_id, shopper_ref)
            rows = (await conn.execute(text("""SELECT p.product_id,p.pid,p.product_name,p.category,p.brand,
                p.retail_price,p.discounted_price,p.rating,p.product_url,p.image,
                sp.position,pr.sub_domain FROM advice_session_products sp JOIN products p USING(product_id)
                LEFT JOIN product_profiles pr USING(product_id) WHERE sp.session_id=:id ORDER BY sp.position"""),
                {"id": session_id})).mappings().all()
            return [enrich_product_row(row) for row in rows]

    async def open_session(self, shopper_ref: str, products: dict | list[dict]) -> UUID:
        if isinstance(products, dict):
            products = [products]
        if not 1 <= len(products) <= 5:
            raise ValueError("A session must contain between 1 and 5 products")
        product_ids = [product["product_id"] for product in products]
        if len(product_ids) != len(set(product_ids)):
            raise ValueError("A session cannot contain duplicate products")
        if len({product["category"] for product in products}) != 1:
            raise ValueError("All products in a session must belong to the same category")
        async with self.engine.begin() as conn:
            result = await conn.execute(text("""INSERT INTO advice_sessions(shopper_ref,expires_at)
                VALUES(:owner,NOW()+(:ttl * INTERVAL '1 second')) RETURNING session_id"""),
                {"owner": shopper_ref, "ttl": self.ttl_seconds})
            session_id = result.scalar_one()
            for position, product in enumerate(products, 1):
                await conn.execute(text("""INSERT INTO advice_session_products(session_id,product_id,position)
                    VALUES(:session,:product,:position)"""),
                    {"session": session_id, "product": product["product_id"], "position": position})
            return session_id

    async def current_session(self, shopper_ref: str):
        async with self.engine.connect() as conn:
            row = (await conn.execute(text("""SELECT session_id FROM advice_sessions
                WHERE shopper_ref=:owner AND expires_at>NOW() ORDER BY created_at DESC LIMIT 1"""),
                {"owner": shopper_ref})).first()
            return row[0] if row else None

    async def current_session_with_product(self, shopper_ref: str):
        async with self.engine.connect() as conn:
            rows = (await conn.execute(text("""SELECT s.session_id,p.product_id,p.pid,p.product_name,p.category,p.brand,
                p.retail_price,p.discounted_price,p.rating,p.product_url,p.image,
                sp.position,pr.sub_domain FROM advice_sessions s
                JOIN advice_session_products sp USING(session_id) JOIN products p USING(product_id)
                LEFT JOIN product_profiles pr USING(product_id)
                WHERE s.shopper_ref=:owner AND s.expires_at>NOW()
                ORDER BY s.created_at DESC,sp.position ASC"""), {"owner":shopper_ref})).mappings().all()
            if not rows:
                return None
            session_id = rows[0]["session_id"]
            selected = [enrich_product_row(row) for row in rows if row["session_id"] == session_id]
            return {"session_id":session_id,"product":selected[0],"products":selected}

    async def discard_session(self, session_id: UUID, shopper_ref: str):
        async with self.engine.begin() as conn:
            await conn.execute(text("DELETE FROM advice_sessions WHERE session_id=:id AND shopper_ref=:owner"),
                {"id":session_id,"owner":shopper_ref})

    async def load_context(self, conn, session_id: UUID, shopper_ref: str):
        await self._session(conn, session_id, shopper_ref)
        products = (await conn.execute(text("""SELECT p.product_id,p.product_name,p.category,p.brand,
                p.retail_price,p.discounted_price,p.rating,p.product_url,p.image,
                pr.sub_domain,sp.position FROM advice_session_products sp JOIN products p USING(product_id)
                LEFT JOIN product_profiles pr USING(product_id) WHERE sp.session_id=:id ORDER BY sp.position"""),
                {"id": session_id})).mappings().all()
        criteria = (await conn.execute(text("SELECT criterion_key,value FROM advice_session_criteria WHERE session_id=:id"),
                {"id": session_id})).mappings().all()
        turns = (await conn.execute(text("""SELECT turn_index,input_text,reply_text,outcome,pending_field FROM advice_turns
                WHERE session_id=:id ORDER BY turn_index DESC LIMIT 6"""), {"id": session_id})).mappings().all()
        return [enrich_product_row(x) for x in products], {x["criterion_key"]: x["value"] for x in criteria}, [dict(x) for x in reversed(turns)]

    async def replay_or_conflict(self, session_id: UUID, shopper_ref: str, request_key: str, input_text: str):
        async with self.engine.connect() as conn:
            await self._session(conn, session_id, shopper_ref)
            row = (await conn.execute(text("""SELECT turn_id,input_text,reply_text,outcome,pending_field,fallback_used,telemetry
                FROM advice_turns WHERE session_id=:session AND request_key=:key"""),
                {"session": session_id, "key": request_key})).mappings().first()
            if not row:
                return None
            if row["input_text"] != input_text:
                raise RequestKeyConflict("request_key was already used with different content")
            result = dict(row)
            citations = (await conn.execute(text("""SELECT claim_ref,fact_id,rubric_id FROM advice_citations
                WHERE turn_id=:turn ORDER BY claim_ref,fact_id,rubric_id"""), {"turn": row["turn_id"]})).mappings().all()
            result["citations"] = [
                {"claim": citation["claim_ref"],
                 "fact": str(citation["fact_id"]) if citation["fact_id"] is not None else None,
                 "rubric": str(citation["rubric_id"]) if citation["rubric_id"] is not None else None}
                for citation in citations
            ]
            return result

    async def save_turn(self, session_id: UUID, shopper_ref: str, request_key: str, input_text: str,
                        reply_text: str, outcome: str, pending_field: str | None, fallback_used: bool,
                        telemetry: dict, criteria: dict[str, Any], citations: list[dict]):
        try:
            async with self.engine.begin() as conn:
                session = await self._session(conn, session_id, shopper_ref, lock=True)
                existing = (await conn.execute(text("SELECT turn_id,input_text,reply_text,outcome,pending_field,fallback_used,telemetry FROM advice_turns WHERE session_id=:s AND request_key=:k"),
                    {"s":session_id,"k":request_key})).mappings().first()
                if existing:
                    if existing["input_text"] != input_text:
                        raise RequestKeyConflict("request_key was already used with different content")
                    return dict(existing)
                index = (await conn.execute(text("SELECT COALESCE(MAX(turn_index),0)+1 FROM advice_turns WHERE session_id=:s"), {"s":session_id})).scalar_one()
                turn_id = (await conn.execute(text("""INSERT INTO advice_turns(session_id,turn_index,request_key,input_text,
                    reply_text,outcome,pending_field,fallback_used,telemetry) VALUES(:s,:i,:k,:input,:reply,:outcome,:pending,
                    :fallback,CAST(:telemetry AS jsonb)) RETURNING turn_id"""), {
                    "s":session_id,"i":index,"k":request_key,"input":input_text,"reply":reply_text,
                    "outcome":outcome,"pending":pending_field,"fallback":fallback_used,
                    "telemetry":json.dumps(telemetry)})).scalar_one()
                for key, value in criteria.items():
                    await conn.execute(text("""INSERT INTO advice_session_criteria(session_id,updated_in_turn_id,criterion_key,value)
                        VALUES(:s,:turn,:key,CAST(:value AS jsonb)) ON CONFLICT(session_id,criterion_key) DO UPDATE
                        SET updated_in_turn_id=EXCLUDED.updated_in_turn_id,value=EXCLUDED.value"""),
                        {"s":session_id,"turn":turn_id,"key":key,"value":json.dumps(value)})
                for citation in citations:
                    await conn.execute(text("""INSERT INTO advice_citations(turn_id,claim_ref,fact_id,rubric_id)
                        VALUES(:turn,:claim,:fact,:rubric) ON CONFLICT DO NOTHING"""),
                        {"turn":turn_id,**citation})
                await conn.execute(text("UPDATE advice_sessions SET expires_at=NOW()+(:ttl * INTERVAL '1 second') WHERE session_id=:s"),
                    {"ttl":self.ttl_seconds,"s":session_id})
                return {"turn_id":turn_id,"input_text":input_text,"reply_text":reply_text,"outcome":outcome,
                        "pending_field":pending_field,"fallback_used":fallback_used,"telemetry":telemetry}
        except RequestKeyConflict:
            raise
