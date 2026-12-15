"""In-memory non-PII live stage tracking for running browser application operations."""

from __future__ import annotations

import threading
import time
from uuid import UUID

_LOCK = threading.Lock()
_TTL_SECONDS = 1800.0
_STAGES: dict[str, dict] = {}


def set_stage(application_id: UUID | str | None, stage: str, message: str, *, host: str | None = None) -> None:
    if application_id is None:
        return
    now = time.monotonic()
    key = str(application_id)
    entry = {"stage": stage, "message": message, "host": host, "updated_at": now}
    with _LOCK:
        if len(_STAGES) > 512:
            cutoff = now - _TTL_SECONDS
            stale = [k for k, v in _STAGES.items() if v["updated_at"] < cutoff]
            for k in stale:
                del _STAGES[k]
        _STAGES[key] = entry


def get_stage(application_id: UUID | str) -> dict | None:
    now = time.monotonic()
    key = str(application_id)
    with _LOCK:
        entry = _STAGES.get(key)
        if entry is None:
            return None
        if now - entry["updated_at"] > _TTL_SECONDS:
            del _STAGES[key]
            return None
        return {"stage": entry["stage"], "message": entry["message"], "host": entry["host"]}


def clear_stage(application_id: UUID | str | None) -> None:
    if application_id is None:
        return
    with _LOCK:
        _STAGES.pop(str(application_id), None)
