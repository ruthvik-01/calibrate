"""FastAPI application factory."""

import asyncio
import logging
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager, suppress

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware

from app.api.v1.router import api_router
from app.core.config import get_settings
from app.core.db import create_engine, create_session_factory
from app.core.errors import register_error_handlers
from app.core.logging import configure_logging
from app.core.middleware import RequestIdMiddleware
from app.core.storage import ObjectStorage
from app.core.body_limit import BodyLimitMiddleware
from app.repositories import jobs as job_repo

logger = logging.getLogger(__name__)


@asynccontextmanager
async def lifespan(app: FastAPI) -> AsyncIterator[None]:
    settings = get_settings()

    engine = create_engine(settings.database_url)
    app.state.engine = engine
    app.state.session_factory = create_session_factory(engine)

    # Constructing the client does not connect, so object storage being down
    # cannot stop the API from booting.
    app.state.storage = ObjectStorage(
        endpoint=settings.object_storage_endpoint,
        access_key=settings.object_storage_access_key,
        secret_key=settings.object_storage_secret_key,
        region=settings.object_storage_region,
        bucket=settings.object_storage_bucket,
        ensure_bucket=settings.object_storage_ensure_bucket,
    )

    # The first inventory fingerprint costs seconds, and every recommendation
    # request needs it. Paying that on the first request instead pushes it past
    # the proxy's timeout, so warm it here where a slow start is tolerable.
    try:
        async with app.state.session_factory() as session:
            await job_repo.inventory_fingerprint(session)
    except Exception:
        # A cold cache is a slow request, not a failed boot.
        logger.warning("fingerprint_warmup_failed", exc_info=True)

    worker_engine = None
    worker_task = None
    if settings.embedded_worker_enabled:
        from app.workers import main as worker_main

        worker_engine = create_engine(settings.database_url, statement_timeout_ms=1_800_000)
        worker_factory = create_session_factory(worker_engine)
        worker_task = asyncio.create_task(worker_main.serve(worker_factory))
        logger.info("embedded_worker_started")

    logger.info("application_started")
    try:
        yield
    finally:
        if worker_task is not None:
            worker_task.cancel()
            with suppress(asyncio.CancelledError):
                await worker_task
        try:
            from app.adapters.browser_pool import close_all_browser_pools

            await close_all_browser_pools()
        except Exception:
            logger.warning("browser_pool_shutdown_failed", exc_info=True)
        if worker_engine is not None:
            await worker_engine.dispose()
        await engine.dispose()


def create_app() -> FastAPI:
    configure_logging()
    settings = get_settings()

    app = FastAPI(
        title="Calibrate API",
        version=settings.app_version,
        lifespan=lifespan,
        # Interactive docs are a development affordance only.
        docs_url="/docs" if settings.is_development else None,
        redoc_url=None,
        openapi_url="/openapi.json" if settings.is_development else None,
    )

    app.add_middleware(BodyLimitMiddleware, max_bytes=settings.max_request_bytes)
    app.add_middleware(RequestIdMiddleware)
    app.add_middleware(
        CORSMiddleware,
        allow_origins=settings.cors_origin_list,
        allow_credentials=True,
        allow_methods=["*"],
        allow_headers=["*"],
        expose_headers=["X-Request-ID", "Retry-After"],
    )

    register_error_handlers(app)
    app.include_router(api_router)
    return app


app = create_app()
