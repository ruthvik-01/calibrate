#!/usr/bin/env python
"""Sync live hosted Ashby jobs and purge dead or non-working ATS jobs.

Usage, from the repository root:

    backend/.venv/Scripts/python scripts/sync_ashby_jobs.py
    backend/.venv/Scripts/python scripts/sync_ashby_jobs.py --refresh-email ruthvikp186@gmail.com
"""

from __future__ import annotations

import argparse
import asyncio
import json
import os
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "backend"))

if sys.platform == "win32":
    asyncio.set_event_loop_policy(asyncio.WindowsSelectorEventLoopPolicy())


def _load_native_env_if_needed() -> None:
    if os.environ.get("DATABASE_URL"):
        return
    env_json = ROOT / ".runtime" / "native" / "env.json"
    if env_json.is_file():
        data = json.loads(env_json.read_text(encoding="utf-8-sig"))
        for key, value in data.items():
            os.environ.setdefault(key, str(value))


_load_native_env_if_needed()

from sqlalchemy import select  # noqa: E402

from app.adapters.job_sources.ashby_api import AshbyAPIAdapter  # noqa: E402
from app.core.config import get_settings  # noqa: E402
from app.core.db import create_engine, create_session_factory  # noqa: E402
from app.models.user import User  # noqa: E402
from app.services import ashby_sync, matching  # noqa: E402


def parse_args(argv: list[str]) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Sync live Ashby jobs and purge non-working ATS postings.")
    parser.add_argument(
        "--companies-csv",
        default=str(ROOT / "data" / "stapply-ashby-companies-2026-09-15.csv"),
        help="CSV path with columns name,slug,url.",
    )
    parser.add_argument(
        "--refresh-email",
        default=None,
        help="Optional user email to recompute SBERT matches after syncing.",
    )
    return parser.parse_args(argv)


async def main(argv: list[str]) -> int:
    args = parse_args(argv)
    settings = get_settings()
    engine = create_engine(settings.database_url, statement_timeout_ms=1_800_000)
    factory = create_session_factory(engine)
    try:
        adapter = AshbyAPIAdapter(companies_path=args.companies_csv)
        async with factory() as session:
            result = await ashby_sync.sync_live_ashby_jobs(session, adapter=adapter)
        print(
            json.dumps(
                {
                    "orgs_stats": result.orgs_stats,
                    "rows_read": result.ingest.rows_read,
                    "inserted": result.ingest.inserted,
                    "updated": result.ingest.updated,
                    "unchanged": result.ingest.unchanged,
                    "rejected": result.ingest.rejected,
                    "deleted_non_working": result.deleted_non_working,
                    "closed_referenced_non_working": result.closed_referenced,
                    "deleted_dead_ashby": result.deleted_dead_ashby,
                    "closed_referenced_dead_ashby": result.closed_dead_ashby,
                },
                indent=2,
            )
        )
        if args.refresh_email:
            async with factory() as session:
                user_id = await session.scalar(select(User.id).where(User.email == args.refresh_email))
                if user_id is not None:
                    match_res = await matching.generate(session, user_id, "sbert")
                    print(f"SBERT matches regenerated for {args.refresh_email}: total={match_res.total} method={match_res.method}")
                else:
                    print(f"No user found for {args.refresh_email}")
    finally:
        await engine.dispose()
    return 0


if __name__ == "__main__":
    raise SystemExit(asyncio.run(main(sys.argv[1:])))
