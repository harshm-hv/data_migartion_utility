"""Odoo 19 External JSON-2 API client."""

from __future__ import annotations

import logging
from collections.abc import Sequence
from typing import Any

import httpx

from app.config import Settings

logger = logging.getLogger(__name__)


class OdooError(Exception):
    """Base exception for Odoo integration failures."""


class OdooConfigurationError(OdooError):
    """Raised when required Odoo connection settings are missing."""

    def __init__(self, missing_fields: list[str]) -> None:
        self.missing_fields = missing_fields
        fields_str = ", ".join(missing_fields)
        super().__init__(f"Missing Odoo configuration: {fields_str}")


class OdooConnectionError(OdooError):
    """Raised when the Odoo server cannot be reached or times out."""


class OdooAPIError(OdooError):
    """Raised when Odoo returns an HTTP or ORM error response."""

    def __init__(self, message: str, status_code: int | None = None) -> None:
        self.status_code = status_code
        super().__init__(message)


class OdooClient:
    """Thin client for Odoo 19's `/json/2/<model>/<method>` Bearer API."""

    def __init__(
        self,
        url: str,
        db: str,
        api_key: str,
        timeout_seconds: float = 30.0,
        transport: httpx.BaseTransport | None = None,
    ) -> None:
        self.url = url.strip().rstrip("/")
        self.db = db.strip()
        self.api_key = api_key.strip()
        self.timeout_seconds = timeout_seconds
        self._transport = transport

    @classmethod
    def from_settings(
        cls,
        settings: Settings,
        transport: httpx.BaseTransport | None = None,
    ) -> OdooClient:
        """Construct an OdooClient from application Settings."""
        return cls(
            url=settings.ODOO_URL,
            db=settings.ODOO_DB,
            api_key=settings.ODOO_API_KEY,
            timeout_seconds=settings.ODOO_TIMEOUT_SECONDS,
            transport=transport,
        )

    @property
    def missing_config(self) -> list[str]:
        """Return names of missing connection parameters."""
        missing: list[str] = []
        if not self.url:
            missing.append("ODOO_URL")
        if not self.db:
            missing.append("ODOO_DB")
        if not self.api_key:
            missing.append("ODOO_API_KEY")
        return missing

    def ensure_configured(self) -> None:
        """Raise OdooConfigurationError if any required parameter is empty."""
        missing = self.missing_config
        if missing:
            raise OdooConfigurationError(missing)

    def call(
        self,
        model: str,
        method: str,
        *,
        ids: Sequence[int] = (),
        context: dict[str, Any] | None = None,
        company_id: int | None = None,
        **kwargs: Any,
    ) -> Any:
        """Invoke an Odoo 19 ORM method via `POST /json/2/<model>/<method>`."""
        self.ensure_configured()

        endpoint = f"{self.url}/json/2/{model}/{method}"
        headers = {
            "Authorization": f"Bearer {self.api_key}",
            "X-Odoo-Database": self.db,
            "Content-Type": "application/json",
            "Accept": "application/json",
        }

        merged_context: dict[str, Any] = dict(context or {})
        if company_id is not None:
            merged_context["allowed_company_ids"] = [company_id]

        payload: dict[str, Any] = {**kwargs}
        if ids:
            payload["ids"] = list(ids)
        if merged_context:
            payload["context"] = merged_context

        try:
            with httpx.Client(timeout=self.timeout_seconds, transport=self._transport) as client:
                response = client.post(endpoint, headers=headers, json=payload)
        except httpx.TimeoutException as exc:
            logger.warning("Odoo request timed out: %s", endpoint)
            raise OdooConnectionError(f"Connection to Odoo timed out ({endpoint}).") from exc
        except httpx.RequestError as exc:
            logger.warning("Odoo connection failed: %s (%s)", endpoint, exc)
            raise OdooConnectionError(f"Failed to connect to Odoo at {self.url}: {exc}") from exc

        if response.status_code >= 400:
            detail = self._extract_error_detail(response)
            logger.warning("Odoo API error %s on %s: %s", response.status_code, endpoint, detail)
            raise OdooAPIError(
                f"Odoo API error ({response.status_code}): {detail}",
                status_code=response.status_code,
            )

        try:
            return response.json()
        except ValueError as exc:
            raise OdooAPIError(
                "Odoo returned a non-JSON response.",
                status_code=response.status_code,
            ) from exc

    @staticmethod
    def _extract_error_detail(response: httpx.Response) -> str:
        """Extract a human-readable error message from an Odoo error response."""
        try:
            data = response.json()
        except ValueError:
            return response.text.strip() or response.reason_phrase

        if isinstance(data, dict):
            return str(
                data.get("message")
                or data.get("error")
                or data.get("detail")
                or data
            )
        return str(data)

    def search_read(
        self,
        model: str,
        domain: list[Any],
        fields: list[str],
        *,
        limit: int | None = None,
        offset: int = 0,
        company_id: int | None = None,
    ) -> list[dict[str, Any]]:
        """Run `search_read` on an Odoo model with optional company scope."""
        kwargs: dict[str, Any] = {
            "domain": domain,
            "fields": fields,
            "offset": offset,
        }
        if limit is not None:
            kwargs["limit"] = limit

        result = self.call(model, "search_read", company_id=company_id, **kwargs)
        if not isinstance(result, list):
            raise OdooAPIError(f"Unexpected search_read response type for {model}: {type(result).__name__}")
        return result

    def check_connection(self) -> dict[str, Any]:
        """Verify Odoo connectivity and authentication by reading one company."""
        companies = self.search_read("res.company", [], ["id", "name"], limit=1)
        return {
            "connected": True,
            "url": self.url,
            "database": self.db,
            "sample_company_count": len(companies),
        }

    def get_companies(self) -> list[dict[str, Any]]:
        """Retrieve available Odoo companies (`res.company`)."""
        return self.search_read("res.company", [], ["id", "name", "currency_id"])

    def get_categories(self, company_id: int | None = None) -> list[dict[str, Any]]:
        """Retrieve product categories (`product.category`)."""
        return self.search_read(
            "product.category",
            [],
            ["id", "name", "complete_name", "parent_id"],
            company_id=company_id,
        )

    def get_uoms(self) -> list[dict[str, Any]]:
        """Retrieve active units of measure (`uom.uom`)."""
        return self.search_read(
            "uom.uom",
            [["active", "=", True]],
            ["id", "name", "relative_uom_id", "relative_factor"],
        )

    def get_products_by_skus(
        self,
        skus: list[str],
        company_id: int | None = None,
    ) -> list[dict[str, Any]]:
        """Retrieve `product.template` records matching the given SKUs (`default_code`)."""
        if not skus:
            return []
        return self.search_read(
            "product.template",
            [["default_code", "in", skus]],
            [
                "id",
                "name",
                "default_code",
                "barcode",
                "type",
                "is_storable",
                "list_price",
                "standard_price",
                "categ_id",
                "uom_id",
                "company_id",
                "product_variant_count",
            ],
            company_id=company_id,
        )

    def create_product(
        self,
        vals: dict[str, Any],
        company_id: int,
    ) -> int:
        """Create a single `product.template` record in Odoo 19 and return its ID."""
        result = self.call(
            "product.template",
            "create",
            company_id=company_id,
            vals_list=[vals],
        )
        if not isinstance(result, list) or not result:
            raise OdooAPIError(f"Unexpected create response from Odoo: {result!r}")
        return int(result[0])

    def write_product(
        self,
        product_id: int,
        vals: dict[str, Any],
        company_id: int,
    ) -> bool:
        """Update an existing `product.template` record in Odoo 19."""
        result = self.call(
            "product.template",
            "write",
            ids=[product_id],
            company_id=company_id,
            vals=vals,
        )
        return bool(result)

    def create_uom(
        self,
        name: str,
        relative_uom_id: int | None = None,
        relative_factor: float = 1.0,
    ) -> int:
        """Create an Odoo 19 `uom.uom` record using `relative_uom_id` and `relative_factor`."""
        vals: dict[str, Any] = {
            "name": name,
            "relative_factor": relative_factor,
        }
        if relative_uom_id is not None:
            vals["relative_uom_id"] = relative_uom_id
        result = self.call("uom.uom", "create", vals_list=[vals])
        if not isinstance(result, list) or not result:
            raise OdooAPIError(f"Unexpected create response from Odoo for uom.uom: {result!r}")
        return int(result[0])

    def get_model_fields(
        self,
        model: str,
        allfields: list[str] | None = None,
        attributes: list[str] | None = None,
    ) -> dict[str, dict[str, Any]]:
        """Inspect model field metadata via Odoo `fields_get`."""
        kwargs: dict[str, Any] = {
            "attributes": attributes or ["string", "type", "required", "readonly"],
        }
        if allfields is not None:
            kwargs["allfields"] = allfields
        result = self.call(model, "fields_get", **kwargs)
        if not isinstance(result, dict):
            raise OdooAPIError(
                f"Unexpected fields_get response type for {model}: {type(result).__name__}"
            )
        return result

    def get_partner_rank_field_status(self) -> dict[str, dict[str, Any]]:
        """Verify existence and writability of `customer_rank` and `supplier_rank` on `res.partner`."""
        fields_meta = self.get_model_fields(
            "res.partner",
            allfields=["customer_rank", "supplier_rank"],
            attributes=["string", "type", "required", "readonly"],
        )
        status_map: dict[str, dict[str, Any]] = {}
        for field_name in ("customer_rank", "supplier_rank"):
            meta = fields_meta.get(field_name)
            if meta is None:
                status_map[field_name] = {
                    "exists": False,
                    "readonly": True,
                    "writable": False,
                    "type": None,
                }
            else:
                readonly = bool(meta.get("readonly", False))
                status_map[field_name] = {
                    "exists": True,
                    "readonly": readonly,
                    "writable": not readonly,
                    "type": meta.get("type"),
                }
        return status_map

    def get_countries(self) -> list[dict[str, Any]]:
        """Retrieve countries (`res.country`)."""
        return self.search_read("res.country", [], ["id", "name", "code"])

    def get_states(self, country_id: int | None = None) -> list[dict[str, Any]]:
        """Retrieve country states (`res.country.state`), optionally filtered by country."""
        domain = [["country_id", "=", country_id]] if country_id is not None else []
        return self.search_read(
            "res.country.state",
            domain,
            ["id", "name", "code", "country_id"],
        )

    def get_partner_categories(self) -> list[dict[str, Any]]:
        """Retrieve partner tags/categories (`res.partner.category`)."""
        return self.search_read(
            "res.partner.category",
            [],
            ["id", "name", "parent_id", "active"],
        )

    def search_partners(
        self,
        domain: list[Any],
        fields: list[str] | None = None,
        *,
        limit: int | None = None,
        company_id: int | None = None,
    ) -> list[dict[str, Any]]:
        """Search existing `res.partner` records with optional company scope."""
        default_fields = [
            "id",
            "name",
            "is_company",
            "email",
            "phone",
            "vat",
            "ref",
            "street",
            "city",
            "state_id",
            "country_id",
            "parent_id",
            "category_id",
            "company_id",
        ]
        return self.search_read(
            "res.partner",
            domain,
            fields or default_fields,
            limit=limit,
            company_id=company_id,
        )

    def create_partner(
        self,
        vals: dict[str, Any],
        company_id: int,
    ) -> int:
        """Create a single `res.partner` record in Odoo 19 and return its ID."""
        result = self.call(
            "res.partner",
            "create",
            company_id=company_id,
            vals_list=[vals],
        )
        if not isinstance(result, list) or not result:
            raise OdooAPIError(f"Unexpected create response from Odoo for res.partner: {result!r}")
        return int(result[0])

    def write_partner(
        self,
        partner_id: int,
        vals: dict[str, Any],
        company_id: int,
    ) -> bool:
        """Update an existing `res.partner` record in Odoo 19."""
        result = self.call(
            "res.partner",
            "write",
            ids=[partner_id],
            company_id=company_id,
            vals=vals,
        )
        return bool(result)
