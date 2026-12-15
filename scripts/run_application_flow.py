#!/usr/bin/env python
"""Drive Calibrate's real application service layer from the CLI (no browser UI needed).

    backend/.venv/Scripts/python scripts/run_application_flow.py --email you@x.com --job-id <uuid> --phase inspect
    ... --phase answers --answers-json answers.json     # {"field_key": "value", ...}
    ... --phase review
    ... --phase submit
"""
from __future__ import annotations

import argparse
import asyncio
import json
import os
import sys
import uuid
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "backend"))
if sys.platform == "win32":
    asyncio.set_event_loop_policy(asyncio.WindowsSelectorEventLoopPolicy())

env_json = ROOT / ".runtime" / "native" / "env.json"
if not os.environ.get("DATABASE_URL") and env_json.is_file():
    for k, v in json.loads(env_json.read_text(encoding="utf-8-sig")).items():
        os.environ.setdefault(k, str(v))

from sqlalchemy import select  # noqa: E402

from app.api.v1.applications import get_adapter  # noqa: E402
from app.core.config import get_settings  # noqa: E402
from app.core.db import create_engine, create_session_factory  # noqa: E402
from app.core.storage import ObjectStorage  # noqa: E402
from app.models.user import User  # noqa: E402
from app.repositories import applications as repo  # noqa: E402
from app.schemas.application import AnswerInput, AnswersRequest, ApplicationCreate, ApprovalRequest  # noqa: E402
from app.services import applications as service  # noqa: E402


def show(data) -> None:
    print("STATUS:", data.status, "| revision:", data.revision, "| missing:", data.missing_fields)
    for f in data.fields:
        opts = [(o.get("value"), o.get("label")) for o in (f.options or [])][:8]
        print(f"  [{f.id}] {f.field_key} | {f.label!r} | {f.input_type} | req={f.required} | "
              f"val={str(f.value)[:60]!r} | src={f.value_source} | conf={f.user_confirmed} | opts={opts}")


async def main(args) -> int:
    settings = get_settings()
    engine = create_engine(settings.database_url)
    factory = create_session_factory(engine)
    storage = ObjectStorage(
        endpoint=settings.object_storage_endpoint, access_key=settings.object_storage_access_key,
        secret_key=settings.object_storage_secret_key, region=settings.object_storage_region,
        bucket=settings.object_storage_bucket, ensure_bucket=settings.object_storage_ensure_bucket)
    try:
        async with factory() as s:
            user_id = await s.scalar(select(User.id).where(User.email == args.email))
        if user_id is None:
            print("No such user")
            return 1

        app_id = args.application_id
        if args.phase == "inspect":
            async with factory() as s:
                created = await service.create(s, user_id, ApplicationCreate(job_id=uuid.UUID(args.job_id), reuse_existing=True), str(uuid.uuid4()))
            app_id = str(created["id"])
            print("APPLICATION_ID:", app_id)
        if not app_id:
            print("--application-id required")
            return 1
        aid = uuid.UUID(app_id)

        async with factory() as s:
            adapter = get_adapter(aid, user_id, s, storage)
            if args.phase == "inspect":
                show(await service.start(s, user_id, aid, adapter))
            elif args.phase == "show":
                show(await service.detail(s, user_id, aid))
            elif args.phase == "answers":
                detail = await service.detail(s, user_id, aid)
                wanted = json.loads(Path(args.answers_json).read_text(encoding="utf-8-sig"))
                by_key = {f.field_key: f for f in detail.fields}
                items = [AnswerInput(field_id=by_key[k].id, value=v, user_confirmed=True) for k, v in wanted.items()]
                await service.answers(s, user_id, aid, AnswersRequest(answers=items), str(uuid.uuid4()))
                show(await service.detail(s, user_id, aid))
            elif args.phase == "review":
                data = await service.review(s, user_id, aid, adapter)
                show(data)
                print("REVIEW_TOKEN:", data.review_token)
            elif args.phase == "submit":
                row = await repo.owned(s, user_id, aid)
                token = row.review_token
                result = await service.approve(s, user_id, aid, ApprovalRequest(approved=True, review_token=token), str(uuid.uuid4()), adapter)
                print("FINAL STATUS:", result["status"])
                for e in result["events"][-5:]:
                    print("  EVENT:", e["event_type"], json.dumps(e["event_data"])[:400])
    finally:
        await engine.dispose()
    return 0


if __name__ == "__main__":
    p = argparse.ArgumentParser()
    p.add_argument("--email", required=True)
    p.add_argument("--job-id")
    p.add_argument("--application-id")
    p.add_argument("--phase", required=True, choices=["inspect", "show", "answers", "review", "submit"])
    p.add_argument("--answers-json")
    raise SystemExit(asyncio.run(main(p.parse_args())))


