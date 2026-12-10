"""Excel (.xlsx) and CSV (.csv) spreadsheet parser using Pandas and OpenPyXL."""

from __future__ import annotations

import math
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import openpyxl
import pandas as pd

SUPPORTED_EXTENSIONS = {".xlsx", ".csv"}


class SpreadsheetParseError(Exception):
    """Raised when an uploaded spreadsheet cannot be parsed or is invalid."""


@dataclass
class ParsedRow:
    """A single parsed spreadsheet row with its 1-based sheet row number."""

    row_number: int
    data: dict[str, Any]


@dataclass
class ParsedSpreadsheet:
    """Normalized representation of a parsed Excel or CSV file."""

    file_type: str
    sheet_names: list[str]
    selected_sheet: str | None
    headers: list[str]
    row_count: int
    sample_rows: list[dict[str, Any]]
    rows: list[ParsedRow]


def _clean_cell_value(value: Any) -> Any:
    """Convert Pandas/NumPy NaN/NA values to None and trim strings."""
    if value is None:
        return None
    if isinstance(value, float) and math.isnan(value):
        return None
    if pd.isna(value):
        return None
    if isinstance(value, str):
        stripped = value.strip()
        return stripped if stripped != "" else None
    if hasattr(value, "item"):
        # Convert numpy scalar types to native Python primitives
        return value.item()
    return value


def _normalize_dataframe(df: pd.DataFrame) -> tuple[list[str], list[ParsedRow]]:
    """Clean column headers, drop completely empty rows, and extract ParsedRow items."""
    if df.empty and len(df.columns) == 0:
        raise SpreadsheetParseError("The uploaded file has no columns or headers.")

    raw_columns = list(df.columns)
    headers: list[str] = []
    seen: dict[str, int] = {}
    for idx, col in enumerate(raw_columns):
        col_str = "" if col is None else str(col).strip()
        if not col_str or col_str.startswith("Unnamed:"):
            col_str = f"Column_{idx + 1}"
        if col_str in seen:
            seen[col_str] += 1
            col_str = f"{col_str}_{seen[col_str]}"
        else:
            seen[col_str] = 1
        headers.append(col_str)

    df.columns = headers

    parsed_rows: list[ParsedRow] = []
    for row_idx, record in enumerate(df.to_dict(orient="records")):
        cleaned = {header: _clean_cell_value(record.get(header)) for header in headers}
        if all(val is None for val in cleaned.values()):
            continue
        # Row 1 is the header row in spreadsheets; data starts at row 2
        parsed_rows.append(ParsedRow(row_number=row_idx + 2, data=cleaned))

    return headers, parsed_rows


def _parse_excel(file_path: Path, sheet_name: str | None = None) -> ParsedSpreadsheet:
    """Parse an .xlsx file using OpenPyXL for sheet discovery and Pandas for rows."""
    try:
        workbook = openpyxl.load_workbook(file_path, read_only=True, data_only=True)
    except Exception as exc:
        raise SpreadsheetParseError(f"Invalid or corrupted Excel file: {exc}") from exc

    try:
        sheet_names = list(workbook.sheetnames)
    finally:
        workbook.close()

    if not sheet_names:
        raise SpreadsheetParseError("Excel workbook contains no sheets.")

    selected_sheet = sheet_name or sheet_names[0]
    if selected_sheet not in sheet_names:
        raise SpreadsheetParseError(
            f"Sheet '{selected_sheet}' not found. Available sheets: {', '.join(sheet_names)}"
        )

    try:
        df = pd.read_excel(
            file_path,
            sheet_name=selected_sheet,
            engine="openpyxl",
            dtype=object,
        )
    except Exception as exc:
        raise SpreadsheetParseError(f"Failed to read Excel sheet '{selected_sheet}': {exc}") from exc

    headers, rows = _normalize_dataframe(df)
    sample_rows = [r.data for r in rows[:5]]
    return ParsedSpreadsheet(
        file_type="xlsx",
        sheet_names=sheet_names,
        selected_sheet=selected_sheet,
        headers=headers,
        row_count=len(rows),
        sample_rows=sample_rows,
        rows=rows,
    )


def _parse_csv(file_path: Path) -> ParsedSpreadsheet:
    """Parse a .csv file using Pandas with encoding fallback."""
    last_error: Exception | None = None
    df: pd.DataFrame | None = None
    for encoding in ("utf-8-sig", "utf-8", "cp1252", "latin-1"):
        try:
            df = pd.read_csv(file_path, encoding=encoding, dtype=object)
            break
        except UnicodeDecodeError as exc:
            last_error = exc
        except pd.errors.EmptyDataError as exc:
            raise SpreadsheetParseError("The uploaded CSV file is empty.") from exc
        except Exception as exc:
            raise SpreadsheetParseError(f"Invalid or malformed CSV file: {exc}") from exc

    if df is None:
        raise SpreadsheetParseError(f"Could not decode CSV file: {last_error}")

    headers, rows = _normalize_dataframe(df)
    sample_rows = [r.data for r in rows[:5]]
    return ParsedSpreadsheet(
        file_type="csv",
        sheet_names=[],
        selected_sheet=None,
        headers=headers,
        row_count=len(rows),
        sample_rows=sample_rows,
        rows=rows,
    )


def parse_spreadsheet(
    file_path: Path,
    sheet_name: str | None = None,
) -> ParsedSpreadsheet:
    """Parse an uploaded .xlsx or .csv file into headers, rows, and sample rows."""
    if not file_path.exists():
        raise SpreadsheetParseError(f"File not found: {file_path}")

    ext = file_path.suffix.lower()
    if ext not in SUPPORTED_EXTENSIONS:
        raise SpreadsheetParseError(
            f"Unsupported file extension '{ext}'. Allowed types: .xlsx, .csv"
        )

    if ext == ".xlsx":
        return _parse_excel(file_path, sheet_name=sheet_name)
    return _parse_csv(file_path)
