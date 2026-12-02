"""Read evaluation records and write immutable JSON reports."""

from collections.abc import Sequence
import csv
import hashlib
import json
from pathlib import Path
from typing import Any


def file_sha256(path: Path | str) -> str:
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


def read_jsonl(path: Path, *, missing_ok: bool = False) -> list[dict[str, Any]]:
    try:
        stream = path.open(encoding="utf-8")
    except FileNotFoundError:
        if missing_ok:
            return []
        raise
    rows = []
    with stream:
        for number, line in enumerate(stream, 1):
            if not line.strip():
                continue
            try:
                row = json.loads(line)
            except json.JSONDecodeError as error:
                raise ValueError(f"{path}:{number}: invalid JSON") from error
            if not isinstance(row, dict):
                raise ValueError(f"{path}:{number}: JSONL rows must be objects")
            rows.append(row)
    return rows


def read_csv_rows(path: Path, *, missing_ok: bool = False) -> list[dict[str, str]]:
    try:
        stream = path.open(encoding="utf-8-sig", newline="")
    except FileNotFoundError:
        if missing_ok:
            return []
        raise
    with stream:
        return list(csv.DictReader(stream))


def write_json_report(path: Path, value: Any) -> None:
    """Create a UTF-8 report and reject attempts to overwrite existing evidence."""
    content = json.dumps(value, ensure_ascii=False, indent=2)
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("x", encoding="utf-8") as stream:
        stream.write(content)


def latency_summary(values: Sequence[float]) -> dict[str, float | int | None]:
    if not values:
        return {"n": 0, "p50_ms": None, "p95_ms": None}
    import numpy as np

    p50, p95 = np.percentile(values, (50, 95))
    return {"n": len(values), "p50_ms": float(p50), "p95_ms": float(p95)}
