"""Create the isolated V3 evaluation database from the frozen local catalog and approved knowledge assets."""

from __future__ import annotations

import json
import os
from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
sys.path.insert(0, str(ROOT / "scripts"))

import pandas as pd
import psycopg
from psycopg.rows import dict_row
from psycopg.types.json import Jsonb
from sqlalchemy.engine import make_url

from shopassist.advice.ingestion.pipeline import run_ingestion
from v3_run_eval import _application_database_url, _assert_eval_target_isolated


SUPPORTED = ("Computers", "Mobiles & Accessories", "Watches")
ROOT_PRODUCTS = ROOT / "data/processed/products.parquet"
EVAL_PID = "CRTE8389HNP2UHPT"


def _catalog_rows() -> list[dict]:
    selected = pd.read_parquet(ROOT_PRODUCTS)
    selected = selected[selected["category"].isin([*SUPPORTED, "Automotive"])]
    rows = selected.to_dict(orient="records")
    if not any(str(row.get("pid")) == EVAL_PID and row["category"] == "Automotive" for row in rows):
        raise ValueError("The out-of-scope control product is missing from the frozen catalog snapshot.")
    for row in rows:
        specs = row["product_specifications"]
        row["product_specifications"] = json.loads(specs) if isinstance(specs, str) else specs
        if not isinstance(row["product_specifications"], list):
            raise ValueError(f"Invalid product specifications for {row['product_id']}")
        row["retrieval_text"] = str(row.get("retrieval_text") or row["product_name"])
        for field in ("brand", "retail_price", "rating", "description", "product_url", "image", "pid"):
            if pd.isna(row.get(field)):
                row[field] = None
    return rows


def prepare(database_url: str) -> dict:
    _assert_eval_target_isolated(database_url, _application_database_url())
    url = make_url(database_url)
    if (url.host or "").casefold() not in {"127.0.0.1", "localhost", "::1"}:
        raise ValueError("This bootstrap script only initializes a loopback test database.")
    rows = _catalog_rows()
    with psycopg.connect(database_url, row_factory=dict_row, connect_timeout=10) as conn:
        with conn.cursor() as cur:
            cur.execute("SHOW server_version_num")
            version = int(cur.fetchone()["server_version_num"])
            if version < 150000:
                raise ValueError("V3 migration 003 requires PostgreSQL 15 or newer.")
            cur.execute("""SELECT count(*) AS n FROM information_schema.tables
                WHERE table_schema='public' AND table_type='BASE TABLE'""")
            if cur.fetchone()["n"]:
                raise ValueError("Evaluation database is not empty; refusing to alter or reset existing tables.")
            cur.execute("""CREATE TABLE products (
                product_id VARCHAR(64) PRIMARY KEY,
                product_name TEXT NOT NULL,
                category VARCHAR(128) NOT NULL,
                brand VARCHAR(128),
                retail_price NUMERIC(10,2),
                discounted_price NUMERIC(10,2) NOT NULL CHECK (discounted_price > 0),
                rating NUMERIC(3,2),
                description TEXT,
                product_specifications JSONB NOT NULL DEFAULT '[]'::jsonb,
                product_url TEXT,
                image TEXT,
                pid VARCHAR(64),
                retrieval_text TEXT NOT NULL
            )""")
            cur.executemany("""INSERT INTO products
                (product_id,product_name,category,brand,retail_price,discounted_price,rating,description,
                 product_specifications,product_url,image,pid,retrieval_text)
                VALUES (%(product_id)s,%(product_name)s,%(category)s,%(brand)s,%(retail_price)s,
                 %(discounted_price)s,%(rating)s,%(description)s,%(product_specifications)s,
                 %(product_url)s,%(image)s,%(pid)s,%(retrieval_text)s)""",
                [{**row, "product_specifications": Jsonb(row["product_specifications"])} for row in rows])
            conn.execute((ROOT / "database/migrations/003_create_v3_advisory_schema.sql").read_text(encoding="utf-8"))
    ingestion = run_ingestion(ROOT, database_url)
    with psycopg.connect(database_url, row_factory=dict_row, connect_timeout=10) as conn:
        with conn.cursor() as cur:
            cur.execute("SELECT category,count(*) AS n FROM products GROUP BY category ORDER BY category")
            product_counts = {row["category"]: row["n"] for row in cur.fetchall()}
            cur.execute("SELECT count(*) AS n FROM advice_sessions")
            empty_sessions = cur.fetchone()["n"] == 0
    return {"database_name": url.database, "host": url.host, "server_version_num": version,
            "product_counts": product_counts, "ingestion": ingestion,
            "session_store_empty": empty_sessions, "source": "data/processed/products.parquet"}


def main() -> int:
    database_url = os.environ.get("SHOPASSIST_EVAL_DATABASE_URL", "").strip()
    if not database_url:
        print("SHOPASSIST_EVAL_DATABASE_URL is required; no fallback database is used.")
        return 2
    try:
        report = prepare(database_url)
    except Exception as exc:
        print(f"Evaluation DB preparation failed: {type(exc).__name__}: {str(exc)[:500]}")
        return 1
    output_path = ROOT / "data/evaluation/v3/database_setup.json"
    output_path.write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(json.dumps(report, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
