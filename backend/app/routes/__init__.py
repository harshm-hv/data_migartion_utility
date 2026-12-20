"""FastAPI route package."""

from app.routes.health import get_odoo_client, router as health_router
from app.routes.imports import router as imports_router

__all__ = ["get_odoo_client", "health_router", "imports_router"]
