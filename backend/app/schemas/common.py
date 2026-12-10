"""Pydantic schemas for foundation health and Odoo metadata endpoints."""

from pydantic import BaseModel, Field


class HealthResponse(BaseModel):
    """Backend service health response."""

    status: str = "ok"
    app_env: str
    odoo_configured: bool


class OdooHealthResponse(BaseModel):
    """Odoo connectivity and configuration status response."""

    configured: bool
    connected: bool
    status: str
    message: str
    url: str | None = None
    database: str | None = None
    missing_config: list[str] = Field(default_factory=list)


class CompanyItem(BaseModel):
    """Normalized Odoo company record (`res.company`)."""

    id: int
    name: str
    currency_name: str | None = None


class CompaniesResponse(BaseModel):
    """Response payload for available Odoo companies."""

    companies: list[CompanyItem]
    count: int


class OdooUomItem(BaseModel):
    """Normalized Odoo 19 `uom.uom` record."""

    id: int
    name: str
    uom_category: str | None = None
    relative_uom_id: int | None = None
    relative_uom_name: str | None = None
    relative_factor: float = 1.0


class OdooUomsResponse(BaseModel):
    """Response payload for existing Odoo 19 Units of Measure."""

    uoms: list[OdooUomItem]
    count: int


class OdooCategoryItem(BaseModel):
    """Normalized Odoo 19 `product.category` record."""

    id: int
    name: str
    complete_name: str
    parent_id: int | None = None
    parent_name: str | None = None


class OdooCategoriesResponse(BaseModel):
    """Response payload for existing Odoo 19 Product Categories."""

    categories: list[OdooCategoryItem]
    count: int
