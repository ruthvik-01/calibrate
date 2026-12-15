#!/usr/bin/env python
"""Extract and ingest jobs from the 6 Indian city job hubs.

Usage, from the repository root:

    backend/.venv/Scripts/python scripts/import_city_jobs.py
    backend/.venv/Scripts/python scripts/import_city_jobs.py --cities bangalore,hyderabad --max-pages 3
    backend/.venv/Scripts/python scripts/import_city_jobs.py --max-pages 1 --fetch-details --export-csv data/city-jobs.csv
"""

from __future__ import annotations

import argparse
import asyncio
import csv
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

from app.adapters.job_sources.indian_city_hubs import CITY_HUB_BY_KEY, IndianCityHubsAdapter  # noqa: E402
from app.core.config import get_settings  # noqa: E402
from app.core.db import create_engine, create_session_factory  # noqa: E402
from app.services.job_ingestion import ingest_records  # noqa: E402

_CSV_COLUMNS = [
    "ats_id",
    "title",
    "company",
    "location",
    "url",
    "apply_url",
    "posted_at",
    "is_remote",
    "employment_type",
    "salary_min",
    "salary_max",
    "experience_requirement",
    "skills",
    "description",
]


def _write_csv(path: Path, records: list[dict]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", encoding="utf-8", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=_CSV_COLUMNS)
        writer.writeheader()
        for rec in records:
            row = {col: rec.get(col) for col in _CSV_COLUMNS}
            if isinstance(row["skills"], list):
                row["skills"] = ", ".join(str(s) for s in row["skills"])
            if isinstance(row["experience_requirement"], dict):
                row["experience_requirement"] = json.dumps(row["experience_requirement"])
            writer.writerow(row)


def parse_args(argv: list[str]) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Import jobs from Indian city job hubs into Calibrate.")
    parser.add_argument(
        "--cities",
        default=",".join(CITY_HUB_BY_KEY.keys()),
        help="Comma-separated city keys (default: all 6).",
    )
    parser.add_argument(
        "--max-pages",
        type=int,
        default=5,
        help="Max pages per city hub (default: 5; 0 = all pages).",
    )
    parser.add_argument(
        "--page-size",
        type=int,
        default=100,
        help="Jobs per page, 1..100 (default: 100).",
    )
    parser.add_argument(
        "--fetch-details",
        action="store_true",
        help="Also fetch /api/v1/jobs/{id}/public for full descriptions and direct apply links.",
    )
    parser.add_argument(
        "--dry-run",
        action="store_true",
        help="Fetch and summarize without writing to PostgreSQL.",
    )
    parser.add_argument(
        "--export-csv",
        default=None,
        help="Optional CSV path to save extracted records.",
    )
    return parser.parse_args(argv)


async def main(argv: list[str]) -> int:
    args = parse_args(argv)
    cities = [c.strip() for c in args.cities.split(",") if c.strip()]
    adapter = IndianCityHubsAdapter(
        cities=cities,
        max_pages_per_hub=args.max_pages,
        page_size=args.page_size,
        fetch_details=args.fetch_details,
    )
    records = await adapter.fetch()

    if args.export_csv:
        out_path = Path(args.export_csv)
        _write_csv(out_path, records)
        print(f"exported_csv={out_path} rows={len(records)}")

    if args.dry_run:
        print(f"fetched={len(records)} dry_run=true")
        for sample in records[:3]:
            print(f"  sample: {sample.get('ats_id')} | {sample.get('company')} | {sample.get('title')} | {sample.get('location')}")
        return 0

    settings = get_settings()
    engine = create_engine(settings.database_url)
    session_factory = create_session_factory(engine)
    try:
        async with session_factory() as session:
            summary = await ingest_records(
                session,
                source_name=adapter.name,
                source_type=adapter.source_type,
                base_url=adapter.base_url,
                records=records,
                purge_expired=True,
            )
    finally:
        await engine.dispose()

    print(
        f"fetched={len(records)} read={summary.rows_read} inserted={summary.inserted} "
        f"updated={summary.updated} unchanged={summary.unchanged} rejected={summary.rejected}"
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(asyncio.run(main(sys.argv[1:])))
