"""FastAPI application factory for Railwatch Control Plane."""

from __future__ import annotations

import asyncio
from contextlib import asynccontextmanager

from fastapi import Depends, FastAPI, Response
from fastapi.middleware.cors import CORSMiddleware
from sqlalchemy.orm import Session

from app.config import get_settings
from app.database import build_engine, build_session_factory, db_dependency, init_db
from app.events import EventBus
from app.metrics import RailwatchMetrics
from app.routers.api import get_db as api_get_db
from app.routers.api import router as api_router
from app.seed import seed_initial_data


def create_app(
    database_url: str | None = None,
    seed_on_startup: bool | None = None,
) -> FastAPI:
    """Create and configure a Railwatch FastAPI instance with isolated DB & Prometheus registry."""
    settings = get_settings()
    resolved_db_url = database_url or settings.database_url
    should_seed = settings.seed_on_startup if seed_on_startup is None else seed_on_startup

    engine = build_engine(resolved_db_url)
    session_factory = build_session_factory(engine)
    get_db_dep = db_dependency(session_factory)
    metrics = RailwatchMetrics()
    bus = EventBus()

    init_db(engine)

    session = session_factory()
    try:
        if should_seed:
            seed_initial_data(session)
        metrics.sync_initial_counters(session)
        metrics.sync_gauges(session)
    finally:
        session.close()

    @asynccontextmanager
    async def lifespan(_app_instance: FastAPI):
        bus.bind_loop(asyncio.get_running_loop())
        yield
        engine.dispose()

    app = FastAPI(
        title=settings.app_name,
        version=settings.app_version,
        description="Progressive Canary Deployment, SLO Burn-Rate Gate & DORA Observability Control Plane",
        lifespan=lifespan,
    )

    app.state.engine = engine
    app.state.session_factory = session_factory
    app.state.metrics = metrics
    app.state.bus = bus

    app.add_middleware(
        CORSMiddleware,
        allow_origins=list(settings.cors_origins) or ["*"],
        allow_credentials=True,
        allow_methods=["*"],
        allow_headers=["*"],
    )

    app.dependency_overrides[api_get_db] = get_db_dep
    app.include_router(api_router)

    @app.get("/health", tags=["system"])
    def healthcheck() -> dict[str, str]:
        return {"status": "ok", "service": "railwatch-control-plane", "version": settings.app_version}

    @app.get("/metrics", tags=["observability"])
    def prometheus_metrics(db: Session = Depends(get_db_dep)) -> Response:
        payload, content_type = metrics.render_latest(db)
        return Response(content=payload, media_type=content_type)

    return app
