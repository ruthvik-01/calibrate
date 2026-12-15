#!/usr/bin/env python
"""Purge expired or closed unreferenced jobs from Calibrate's database.

Usage, from the repository root:

    backend/.venv/Scripts/python scripts/purge_expired_jobs.py
"""

from __future__ import annotations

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

from app.core.config import get_settings  # noqa: E402
from app.core.db import create_engine, create_session_factory  # noqa: E402
from app.services.job_expiration import purge_expired_jobs  # noqa: E402


async def main() -> int:
    settings = get_settings()
    engine = create_engine(settings.database_url)
    session_factory = create_session_factory(engine)
    try:
        async with session_factory() as session:
            purged = await purge_expired_jobs(session)
            await session.commit()
    finally:
        await engine.dispose()
    print(f"purged={purged}")
    return 0


if __name__ == "__main__":
    raise SystemExit(asyncio.run(main()))
