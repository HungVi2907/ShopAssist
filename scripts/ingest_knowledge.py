"""Load advisory knowledge into PostgreSQL. Use --dry-run before domain approval."""

from __future__ import annotations

import argparse
import json
import os
from pathlib import Path
import sys

from dotenv import load_dotenv


ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "src"))

from shopassist.advice.ingestion.pipeline import approval_digest, run_ingestion  # noqa: E402


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--dry-run", action="store_true", help="Run all writes in a transaction and roll back")
    parser.add_argument("--verify-revision", action="store_true", help="With --dry-run, verify old citations survive source/rubric replacement")
    parser.add_argument("--show-approval-digest", action="store_true", help="Print a content digest for human approval")
    parser.add_argument("--report", type=Path, default=ROOT / "docs/phase2-ingestion-report.json", help="Write the committed-run report to this path")
    args = parser.parse_args()
    if args.show_approval_digest:
        print(approval_digest(ROOT))
        return
    load_dotenv(ROOT / ".env")
    url = os.environ.get("SUPABASE_DB_URL")
    if not url:
        raise SystemExit("SUPABASE_DB_URL is required")
    report = run_ingestion(ROOT, url, dry_run=args.dry_run, verify_revision=args.verify_revision)
    if not args.dry_run:
        args.report.parent.mkdir(parents=True, exist_ok=True)
        args.report.write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(json.dumps(report, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
