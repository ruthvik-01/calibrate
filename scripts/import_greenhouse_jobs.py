#!/usr/bin/env python
"""Import live jobs from public Greenhouse job boards into Calibrate.

Usage, from the repository root:

    backend/.venv/Scripts/python scripts/import_greenhouse_jobs.py
    backend/.venv/Scripts/python scripts/import_greenhouse_jobs.py --boards discord,figma,gitlab --max-per-board 30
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

from app.adapters.job_sources.greenhouse_boards import DEFAULT_GREENHOUSE_BOARDS, GreenhouseBoardsAdapter  # noqa: E402
from app.core.config import get_settings  # noqa: E402
from app.core.db import create_engine, create_session_factory  # noqa: E402
from app.services.job_ingestion import ingest_records  # noqa: E402


def parse_args(argv: list[str]) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Import live Greenhouse jobs into Calibrate.")
    parser.add_argument(
        "--boards",
        default=",".join(token for token, _ in DEFAULT_GREENHOUSE_BOARDS),
        help="Comma-separated Greenhouse board tokens.",
    )
    parser.add_argument(
        "--max-per-board",
        type=int,
        default=30,
        help="Max jobs to import per board (default: 30).",
    )
    return parser.parse_args(argv)


async def _run(args: argparse.Namespace) -> int:
    name_map = dict(DEFAULT_GREENHOUSE_BOARDS)
    boards = []
    for raw in args.boards.split(","):
        token = raw.strip().lower()
        if token:
            boards.append((token, name_map.get(token, token.title())))

    adapter = GreenhouseBoardsAdapter(boards=boards, max_per_board=args.max_per_board)
    records = await adapter.fetch_all()
    print(f"Fetched {len(records)} Greenhouse jobs from {len(boards)} boards.")
    if not records:
        return 0

    settings = get_settings()
    engine = create_engine(settings.database_url)
    session_factory = create_session_factory(engine)
    try:
        async with session_factory() as session:
            summary = await ingest_records(
                session,
                source_name="greenhouse-boards",
                source_type="greenhouse",
                base_url="https://boards-api.greenhouse.io",
                records=records,
                purge_expired=True,
            )
            print(
                f"read={summary.rows_read} inserted={summary.inserted} "
                f"updated={summary.updated} unchanged={summary.unchanged} rejected={summary.rejected}"
            )
    finally:
        await engine.dispose()
    return 0


if __name__ == "__main__":
    raise SystemExit(asyncio.run(_run(parse_args(sys.argv[1:]))))
