"""FastAPI application entrypoint for the Odoo Inventory Import Utility."""

import logging
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware

from backend.app.config import Settings, get_settings
from backend.app.database import init_db
from backend.app.routes.health import router as health_router
from backend.app.routes.imports import router as imports_router

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s | %(levelname)s | %(name)s | %(message)s",
)


def create_app(settings: Settings | None = None) -> FastAPI:
    """Create and configure the FastAPI application instance."""
    resolved_settings = settings or get_settings()

    @asynccontextmanager
    async def lifespan(_app: FastAPI) -> AsyncIterator[None]:
        resolved_settings.UPLOAD_DIR.mkdir(parents=True, exist_ok=True)
        init_db(resolved_settings.DATABASE_URL)
        yield

    application = FastAPI(
        title="Odoo Inventory Spreadsheet Import Utility",
        version="0.1.0",
        description="Standalone backend API for importing Product Master Data into Odoo 19.",
        lifespan=lifespan,
    )

    application.add_middleware(
        CORSMiddleware,
        allow_origins=[
            "http://localhost:5173",
            "http://127.0.0.1:5173",
        ],
        allow_credentials=True,
        allow_methods=["*"],
        allow_headers=["*"],
    )

    if settings is not None:
        application.dependency_overrides[get_settings] = lambda: resolved_settings

    application.include_router(health_router)
    application.include_router(imports_router)
    return application


app = create_app()
