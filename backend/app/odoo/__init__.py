"""Odoo 19 API integration package."""

from app.odoo.client import (
    OdooAPIError,
    OdooClient,
    OdooConfigurationError,
    OdooConnectionError,
    OdooError,
)

__all__ = [
    "OdooAPIError",
    "OdooClient",
    "OdooConfigurationError",
    "OdooConnectionError",
    "OdooError",
]
