"""Foundation health and Odoo metadata routes."""

from fastapi import APIRouter, Depends, HTTPException, status

from backend.app.config import Settings, get_settings
from backend.app.importer.category_mapper import normalize_odoo_categories
from backend.app.importer.uom_mapper import normalize_odoo_uoms
from backend.app.odoo.client import (
    OdooAPIError,
    OdooClient,
    OdooConfigurationError,
    OdooConnectionError,
)
from backend.app.schemas.common import (
    CompaniesResponse,
    CompanyItem,
    HealthResponse,
    OdooCategoriesResponse,
    OdooCategoryItem,
    OdooHealthResponse,
    OdooUomItem,
    OdooUomsResponse,
)

router = APIRouter()


def get_odoo_client(settings: Settings = Depends(get_settings)) -> OdooClient:
    """Provide an OdooClient configured from application settings."""
    return OdooClient.from_settings(settings)


@router.get("/health", response_model=HealthResponse, tags=["health"])
def health_check(settings: Settings = Depends(get_settings)) -> HealthResponse:
    """Return backend service health."""
    return HealthResponse(
        status="ok",
        app_env=settings.APP_ENV,
        odoo_configured=settings.is_odoo_configured,
    )


@router.get("/odoo/health", response_model=OdooHealthResponse, tags=["odoo"])
def odoo_health_check(
    settings: Settings = Depends(get_settings),
    odoo_client: OdooClient = Depends(get_odoo_client),
) -> OdooHealthResponse:
    """Check Odoo 19 connectivity when credentials are configured."""
    missing = odoo_client.missing_config
    if missing:
        return OdooHealthResponse(
            configured=False,
            connected=False,
            status="not_configured",
            message=f"Odoo credentials not configured: {', '.join(missing)}.",
            url=settings.ODOO_URL or None,
            database=settings.ODOO_DB or None,
            missing_config=missing,
        )

    try:
        info = odoo_client.check_connection()
        return OdooHealthResponse(
            configured=True,
            connected=True,
            status="connected",
            message="Connected to Odoo 19.",
            url=info["url"],
            database=info["database"],
        )
    except OdooConnectionError as exc:
        return OdooHealthResponse(
            configured=True,
            connected=False,
            status="connection_failed",
            message=str(exc),
            url=settings.ODOO_URL or None,
            database=settings.ODOO_DB or None,
        )
    except OdooAPIError as exc:
        return OdooHealthResponse(
            configured=True,
            connected=False,
            status="api_error",
            message=str(exc),
            url=settings.ODOO_URL or None,
            database=settings.ODOO_DB or None,
        )


@router.get("/odoo/companies", response_model=CompaniesResponse, tags=["odoo"])
def list_odoo_companies(
    odoo_client: OdooClient = Depends(get_odoo_client),
) -> CompaniesResponse:
    """Retrieve available Odoo companies for import selection."""
    try:
        raw_companies = odoo_client.get_companies()
    except OdooConfigurationError as exc:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail=str(exc),
        ) from exc
    except OdooConnectionError as exc:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail=str(exc),
        ) from exc
    except OdooAPIError as exc:
        raise HTTPException(
            status_code=status.HTTP_502_BAD_GATEWAY,
            detail=str(exc),
        ) from exc

    companies: list[CompanyItem] = []
    for row in raw_companies:
        currency_val = row.get("currency_id")
        currency_name = (
            currency_val[1]
            if isinstance(currency_val, (list, tuple)) and len(currency_val) >= 2
            else None
        )
        companies.append(
            CompanyItem(
                id=int(row["id"]),
                name=str(row["name"]),
                currency_name=currency_name,
            )
        )

    return CompaniesResponse(companies=companies, count=len(companies))


@router.get("/odoo/uoms", response_model=OdooUomsResponse, tags=["odoo"])
def list_odoo_uoms(
    odoo_client: OdooClient = Depends(get_odoo_client),
) -> OdooUomsResponse:
    """Retrieve active Units of Measure (`uom.uom`) from Odoo 19."""
    try:
        raw_uoms = odoo_client.get_uoms()
    except (OdooConfigurationError, OdooConnectionError) as exc:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail=str(exc),
        ) from exc
    except OdooAPIError as exc:
        raise HTTPException(
            status_code=status.HTTP_502_BAD_GATEWAY,
            detail=str(exc),
        ) from exc

    uoms = [OdooUomItem(**u) for u in normalize_odoo_uoms(raw_uoms)]
    return OdooUomsResponse(uoms=uoms, count=len(uoms))


@router.get("/odoo/categories", response_model=OdooCategoriesResponse, tags=["odoo"])
def list_odoo_categories(
    odoo_client: OdooClient = Depends(get_odoo_client),
) -> OdooCategoriesResponse:
    """Retrieve Product Categories (`product.category`) from Odoo 19."""
    try:
        raw_categories = odoo_client.get_categories()
    except (OdooConfigurationError, OdooConnectionError) as exc:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail=str(exc),
        ) from exc
    except OdooAPIError as exc:
        raise HTTPException(
            status_code=status.HTTP_502_BAD_GATEWAY,
            detail=str(exc),
        ) from exc

    categories = [OdooCategoryItem(**c) for c in normalize_odoo_categories(raw_categories)]
    return OdooCategoriesResponse(categories=categories, count=len(categories))
