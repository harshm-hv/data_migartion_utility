"""Basic spreadsheet row validation for Product Master Data."""

from __future__ import annotations

import json
import math
from dataclasses import dataclass, field
from typing import Any, Literal

from backend.app.importer.parser import ParsedRow


@dataclass
class ValidationIssue:
    """Single row-level validation error or warning."""

    row_number: int
    field: str
    sku: str | None
    severity: Literal["error", "warning"]
    message: str
    raw_row_json: str | None = None


@dataclass
class ValidationResult:
    """Summary of spreadsheet validation across all parsed rows."""

    total_rows: int
    valid_rows: int
    error_rows: int
    warning_rows: int
    error_count: int
    warning_count: int
    issues: list[ValidationIssue] = field(default_factory=list)

    @property
    def is_valid(self) -> bool:
        """Return True when zero blocking errors were found."""
        return self.error_count == 0


def _parse_float(value: Any) -> tuple[float | None, str | None]:
    """Parse a cell value into a finite float, returning (number, error_reason)."""
    if value is None:
        return None, None
    if isinstance(value, bool):
        return None, "expected a numeric value, got boolean"
    if isinstance(value, (int, float)):
        num = float(value)
        if not math.isfinite(num):
            return None, "numeric value is not finite"
        return num, None
    if isinstance(value, str):
        cleaned = value.strip().replace(",", "")
        if not cleaned:
            return None, None
        try:
            num = float(cleaned)
        except ValueError:
            return None, f"invalid numeric value '{value}'"
        if not math.isfinite(num):
            return None, "numeric value is not finite"
        return num, None
    return None, f"invalid numeric value '{value}'"


def validate_rows(
    rows: list[ParsedRow],
    mapping: dict[str, str | None],
) -> ValidationResult:
    """Validate parsed rows for missing required fields, duplicate SKUs, and numeric/price rules."""
    field_to_col: dict[str, str] = {
        odoo_field: source_col
        for source_col, odoo_field in mapping.items()
        if odoo_field is not None
    }

    issues: list[ValidationIssue] = []
    seen_skus: dict[str, int] = {}
    error_row_numbers: set[int] = set()
    warning_row_numbers: set[int] = set()

    def add_issue(
        row: ParsedRow,
        field_name: str,
        sku_val: str | None,
        severity: Literal["error", "warning"],
        message: str,
    ) -> None:
        issues.append(
            ValidationIssue(
                row_number=row.row_number,
                field=field_name,
                sku=sku_val,
                severity=severity,
                message=message,
                raw_row_json=json.dumps(row.data, default=str),
            )
        )
        if severity == "error":
            error_row_numbers.add(row.row_number)
        else:
            warning_row_numbers.add(row.row_number)

    name_col = field_to_col.get("name")
    sku_col = field_to_col.get("default_code")
    price_col = field_to_col.get("list_price")
    cost_col = field_to_col.get("standard_price")
    weight_col = field_to_col.get("weight")

    for row in rows:
        raw_sku = row.data.get(sku_col) if sku_col else None
        sku_str = str(raw_sku).strip() if raw_sku is not None else None
        if sku_str == "":
            sku_str = None

        # 1. Required Product Name
        if name_col is None:
            add_issue(row, "name", sku_str, "error", "Product Name column is not mapped.")
        else:
            raw_name = row.data.get(name_col)
            if raw_name is None or str(raw_name).strip() == "":
                add_issue(row, "name", sku_str, "error", "Missing required Product Name ('name').")

        # 2. Required SKU & Duplicate SKU check
        if sku_col is None:
            add_issue(row, "default_code", None, "error", "SKU / Internal Reference column is not mapped.")
        elif sku_str is None:
            add_issue(row, "default_code", None, "error", "Missing required SKU ('default_code').")
        else:
            if sku_str in seen_skus:
                first_row = seen_skus[sku_str]
                add_issue(
                    row,
                    "default_code",
                    sku_str,
                    "error",
                    f"Duplicate SKU '{sku_str}' (first seen at row {first_row}).",
                )
            else:
                seen_skus[sku_str] = row.row_number

        # 3. Sales Price (`list_price`)
        parsed_price: float | None = None
        if price_col is not None:
            raw_price = row.data.get(price_col)
            parsed_price, price_err = _parse_float(raw_price)
            if price_err:
                add_issue(row, "list_price", sku_str, "error", f"Sales Price: {price_err}.")
            elif parsed_price is None:
                add_issue(row, "list_price", sku_str, "error", "Missing required Sales Price ('list_price').")
            elif parsed_price <= 0:
                add_issue(
                    row,
                    "list_price",
                    sku_str,
                    "error",
                    f"Sales Price must be greater than 0 (got {parsed_price}).",
                )

        # 4. Cost (`standard_price`)
        parsed_cost: float | None = None
        if cost_col is not None:
            raw_cost = row.data.get(cost_col)
            parsed_cost, cost_err = _parse_float(raw_cost)
            if cost_err:
                add_issue(row, "standard_price", sku_str, "error", f"Cost: {cost_err}.")
            elif parsed_cost is not None and parsed_cost < 0:
                add_issue(
                    row,
                    "standard_price",
                    sku_str,
                    "error",
                    f"Cost cannot be negative (got {parsed_cost}).",
                )

        # 5. Negative margin warning
        if (
            parsed_price is not None
            and parsed_price > 0
            and parsed_cost is not None
            and parsed_cost >= 0
            and parsed_cost > parsed_price
        ):
            add_issue(
                row,
                "standard_price",
                sku_str,
                "warning",
                f"Cost ({parsed_cost}) exceeds Sales Price ({parsed_price}); negative profit margin.",
            )

        # 6. Weight (`weight`)
        if weight_col is not None:
            raw_weight = row.data.get(weight_col)
            parsed_weight, weight_err = _parse_float(raw_weight)
            if weight_err:
                add_issue(row, "weight", sku_str, "error", f"Weight: {weight_err}.")
            elif parsed_weight is not None and parsed_weight < 0:
                add_issue(
                    row,
                    "weight",
                    sku_str,
                    "error",
                    f"Weight cannot be negative (got {parsed_weight}).",
                )

    error_count = sum(1 for issue in issues if issue.severity == "error")
    warning_count = sum(1 for issue in issues if issue.severity == "warning")
    valid_rows = len(rows) - len(error_row_numbers)

    return ValidationResult(
        total_rows=len(rows),
        valid_rows=valid_rows,
        error_rows=len(error_row_numbers),
        warning_rows=len(warning_row_numbers),
        error_count=error_count,
        warning_count=warning_count,
        issues=issues,
    )
