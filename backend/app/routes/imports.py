"""Import workflow routes: spreadsheet upload and job inspection."""

from __future__ import annotations

import csv
import io
import json
import re
import uuid
from datetime import datetime, timezone
from pathlib import Path

from fastapi import APIRouter, Depends, File, Form, HTTPException, Query, UploadFile, status
from fastapi.responses import Response

from app.config import Settings, get_settings
from app.database import get_db_connection
from app.importer.category_mapper import (
    CategoryMappingValidationError,
    build_category_suggestions,
    detect_excel_category_counts,
    normalize_odoo_categories,
    validate_category_mappings,
)
from app.importer.mapper import (
    MappingValidationError,
    suggest_column_mappings,
    validate_confirmed_mapping,
)
from app.importer.odoo_validator import run_dry_run, validate_with_odoo
from app.importer.parser import SUPPORTED_EXTENSIONS, SpreadsheetParseError, parse_spreadsheet
from app.importer.partners import (
    PartnerMappingValidationError,
    execute_partner_import,
    run_partner_dry_run,
    suggest_partner_column_mappings,
    validate_confirmed_partner_mapping,
    validate_partner_rows,
    validate_partners_with_odoo,
)
from app.importer.runner import execute_import, sanitize_csv_cell
from app.importer.uom_mapper import (
    UomMappingValidationError,
    build_uom_suggestions,
    detect_excel_uom_counts,
    normalize_odoo_uoms,
    validate_and_prepare_uom_mappings,
)
from app.importer.validator import validate_rows
from app.odoo.client import (
    OdooAPIError,
    OdooClient,
    OdooConfigurationError,
    OdooConnectionError,
)
from app.routes.health import get_odoo_client
from app.schemas.imports import (
    CategoryMappingConfirmItem,
    CategoryMappingEntry,
    CategoryMappingPreviewResponse,
    ConfirmCategoryMappingsRequest,
    ConfirmCategoryMappingsResponse,
    ConfirmUomMappingsRequest,
    ConfirmUomMappingsResponse,
    ContactRole,
    DryRunResponse,
    DryRunRowItem,
    ImportHistoryItem,
    ImportHistoryResponse,
    ImportJobDetailResponse,
    ImportRunFailureItem,
    ImportRunReportResponse,
    ImportUploadResponse,
    JobValidationResponse,
    MappingConfirmRequest,
    MappingConfirmResponse,
    MappingSuggestionResponse,
    RunImportRequest,
    UomMappingEntry,
    UomMappingPreviewResponse,
    ValidationIssueResponse,
    ValidationSummaryResponse,
)

router = APIRouter(prefix="/imports", tags=["imports"])


def _sanitize_filename(filename: str) -> str:
    """Return a safe basename for storing an uploaded file on disk."""
    base = Path(filename).name
    cleaned = re.sub(r"[^A-Za-z0-9._-]+", "_", base).strip("._")
    return cleaned or "upload"


@router.post(
    "/upload",
    response_model=ImportUploadResponse,
    status_code=status.HTTP_201_CREATED,
)
async def upload_import_file(
    file: UploadFile = File(...),
    company_id: int = Form(..., gt=0),
    data_type: str = Form("products"),
    contact_role: ContactRole | None = Form(None),
    sheet_name: str | None = Form(None),
    settings: Settings = Depends(get_settings),
) -> ImportUploadResponse:
    """Upload an Excel (.xlsx) or CSV (.csv) file, parse it, and suggest mappings."""
    normalized_type = data_type.strip().lower()
    if normalized_type not in ("products", "contacts"):
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Unsupported data_type. Allowed values: 'products', 'contacts'.",
        )

    original_name = file.filename or ""
    ext = Path(original_name).suffix.lower()
    if ext not in SUPPORTED_EXTENSIONS:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=f"Unsupported file type '{ext}'. Allowed extensions: .xlsx, .csv",
        )

    content = await file.read()
    if not content:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Uploaded file is empty.",
        )
    if len(content) > settings.MAX_UPLOAD_SIZE:
        raise HTTPException(
            status_code=status.HTTP_413_REQUEST_ENTITY_TOO_LARGE,
            detail=f"File exceeds maximum allowed size of {settings.MAX_UPLOAD_SIZE} bytes.",
        )

    job_id = str(uuid.uuid4())
    safe_name = _sanitize_filename(original_name)
    settings.UPLOAD_DIR.mkdir(parents=True, exist_ok=True)
    saved_path = settings.UPLOAD_DIR / f"{job_id}_{safe_name}"
    saved_path.write_bytes(content)

    try:
        parsed = parse_spreadsheet(saved_path, sheet_name=sheet_name)
    except SpreadsheetParseError as exc:
        saved_path.unlink(missing_ok=True)
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=str(exc),
        ) from exc

    if normalized_type == "contacts":
        mapping_result = suggest_partner_column_mappings(parsed.headers)
        validation_result = validate_partner_rows(parsed.rows, mapping_result.suggested_mapping)
    else:
        mapping_result = suggest_column_mappings(parsed.headers)
        validation_result = validate_rows(parsed.rows, mapping_result.suggested_mapping)

    mapping_payload = MappingSuggestionResponse(
        suggested_mapping=mapping_result.suggested_mapping,
        unknown_columns=mapping_result.unknown_columns,
        missing_required_fields=mapping_result.missing_required_fields,
        requires_confirmation=True,
        confirmed=False,
    )
    validation_issues = [
        ValidationIssueResponse(
            row_number=issue.row_number,
            field=issue.field,
            sku=issue.sku,
            severity=issue.severity,
            message=issue.message,
        )
        for issue in validation_result.issues
    ]
    validation_payload = ValidationSummaryResponse(
        is_valid=validation_result.is_valid,
        total_rows=validation_result.total_rows,
        valid_rows=validation_result.valid_rows,
        error_rows=validation_result.error_rows,
        warning_rows=validation_result.warning_rows,
        error_count=validation_result.error_count,
        warning_count=validation_result.warning_count,
        issues=validation_issues,
    )

    metadata = {
        "file_type": parsed.file_type,
        "sheet_names": parsed.sheet_names,
        "selected_sheet": parsed.selected_sheet,
        "headers": parsed.headers,
        "row_count": parsed.row_count,
        "sample_rows": parsed.sample_rows,
        "contact_role": contact_role if normalized_type == "contacts" else None,
    }
    now = datetime.now(timezone.utc).isoformat()
    job_status = "uploaded"

    with get_db_connection(settings.DATABASE_URL) as conn:
        conn.execute(
            """
            INSERT INTO import_jobs (
                id, company_id, data_type, filename, file_path, status,
                total_rows, metadata_json, mapping_json, validation_summary_json,
                created_at, updated_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                job_id,
                company_id,
                normalized_type,
                Path(original_name).name,
                str(saved_path),
                job_status,
                parsed.row_count,
                json.dumps(metadata),
                mapping_payload.model_dump_json(),
                validation_payload.model_dump_json(exclude={"issues"}),
                now,
                now,
            ),
        )
        if validation_result.issues:
            conn.executemany(
                """
                INSERT INTO import_job_errors (
                    job_id, row_number, field, sku, severity, message, raw_row_json
                ) VALUES (?, ?, ?, ?, ?, ?, ?)
                """,
                [
                    (
                        job_id,
                        issue.row_number,
                        issue.field,
                        issue.sku,
                        issue.severity,
                        issue.message,
                        issue.raw_row_json,
                    )
                    for issue in validation_result.issues
                ],
            )

    return ImportUploadResponse(
        id=job_id,
        company_id=company_id,
        data_type=normalized_type,
        contact_role=contact_role if normalized_type == "contacts" else None,
        filename=Path(original_name).name,
        file_type=parsed.file_type,
        status=job_status,
        sheet_names=parsed.sheet_names,
        selected_sheet=parsed.selected_sheet,
        headers=parsed.headers,
        row_count=parsed.row_count,
        sample_rows=parsed.sample_rows,
        mapping=mapping_payload,
        validation=validation_payload,
        created_at=now,
    )


@router.get("/{job_id}", response_model=ImportJobDetailResponse)
def get_import_job(
    job_id: str,
    settings: Settings = Depends(get_settings),
) -> ImportJobDetailResponse:
    """Retrieve stored metadata, mapping suggestions, and validation issues for an import job."""
    with get_db_connection(settings.DATABASE_URL) as conn:
        job_row = conn.execute(
            "SELECT * FROM import_jobs WHERE id = ?;",
            (job_id,),
        ).fetchone()
        if job_row is None:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail=f"Import job '{job_id}' not found.",
            )

        issue_rows = conn.execute(
            """
            SELECT row_number, field, sku, severity, message
            FROM import_job_errors
            WHERE job_id = ?
            ORDER BY row_number ASC, id ASC;
            """,
            (job_id,),
        ).fetchall()

    metadata = json.loads(job_row["metadata_json"] or "{}")
    mapping_data = json.loads(job_row["mapping_json"] or "{}")
    validation_summary = json.loads(job_row["validation_summary_json"] or "{}")

    issues = [
        ValidationIssueResponse(
            row_number=r["row_number"],
            field=r["field"] or "",
            sku=r["sku"],
            severity=r["severity"] if r["severity"] in ("error", "warning") else "error",
            message=r["message"],
        )
        for r in issue_rows
    ]

    return ImportJobDetailResponse(
        id=job_row["id"],
        company_id=job_row["company_id"],
        data_type=job_row["data_type"],
        contact_role=metadata.get("contact_role"),
        filename=job_row["filename"],
        file_type=metadata.get("file_type", ""),
        status=job_row["status"],
        sheet_names=metadata.get("sheet_names", []),
        selected_sheet=metadata.get("selected_sheet"),
        headers=metadata.get("headers", []),
        row_count=metadata.get("row_count", job_row["total_rows"]),
        sample_rows=metadata.get("sample_rows", []),
        mapping=MappingSuggestionResponse(**mapping_data),
        validation=ValidationSummaryResponse(
            is_valid=validation_summary.get("is_valid", False),
            total_rows=validation_summary.get("total_rows", job_row["total_rows"]),
            valid_rows=validation_summary.get("valid_rows", 0),
            error_rows=validation_summary.get("error_rows", 0),
            warning_rows=validation_summary.get("warning_rows", 0),
            error_count=validation_summary.get("error_count", 0),
            warning_count=validation_summary.get("warning_count", 0),
            issues=issues,
        ),
        created_count=job_row["created_count"],
        updated_count=job_row["updated_count"],
        skipped_count=job_row["skipped_count"],
        failed_count=job_row["failed_count"],
        error_message=job_row["error_message"],
        created_at=job_row["created_at"],
        updated_at=job_row["updated_at"],
    )


@router.put("/{job_id}/mapping", response_model=MappingConfirmResponse)
def confirm_mapping(
    job_id: str,
    body: MappingConfirmRequest,
    settings: Settings = Depends(get_settings),
) -> MappingConfirmResponse:
    """Validate and persist administrator-confirmed column mappings."""
    with get_db_connection(settings.DATABASE_URL) as conn:
        job_row = conn.execute(
            "SELECT id, data_type, metadata_json FROM import_jobs WHERE id = ?;",
            (job_id,),
        ).fetchone()
        if job_row is None:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail=f"Import job '{job_id}' not found.",
            )

        metadata = json.loads(job_row["metadata_json"] or "{}")
        headers: list[str] = metadata.get("headers", [])

        try:
            if job_row["data_type"] == "contacts":
                confirmed = validate_confirmed_partner_mapping(headers, body.mapping)
            else:
                confirmed = validate_confirmed_mapping(headers, body.mapping)
        except (MappingValidationError, PartnerMappingValidationError) as exc:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail=str(exc),
            ) from exc

        mapping_payload = MappingSuggestionResponse(
            suggested_mapping=confirmed.suggested_mapping,
            unknown_columns=confirmed.unknown_columns,
            missing_required_fields=confirmed.missing_required_fields,
            requires_confirmation=False,
            confirmed=True,
        )
        now = datetime.now(timezone.utc).isoformat()
        conn.execute(
            """
            UPDATE import_jobs
            SET mapping_json = ?, status = ?, updated_at = ?
            WHERE id = ?;
            """,
            (mapping_payload.model_dump_json(), "mapping_confirmed", now, job_id),
        )

    return MappingConfirmResponse(
        job_id=job_id,
        status="mapping_confirmed",
        mapping=mapping_payload,
    )


@router.get("/{job_id}/uom-mappings", response_model=UomMappingPreviewResponse)
def get_uom_mappings(
    job_id: str,
    settings: Settings = Depends(get_settings),
    odoo_client: OdooClient = Depends(get_odoo_client),
) -> UomMappingPreviewResponse:
    """Detect Excel UOM values and suggest matching Odoo 19 UOMs."""
    with get_db_connection(settings.DATABASE_URL) as conn:
        job_row = conn.execute(
            "SELECT * FROM import_jobs WHERE id = ?;",
            (job_id,),
        ).fetchone()
        if job_row is None:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail=f"Import job '{job_id}' not found.",
            )
        if job_row["data_type"] != "products":
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="UOM mappings are only supported for 'products' import jobs.",
            )

    mapping_data = json.loads(job_row["mapping_json"] or "{}")
    suggested_mapping = mapping_data.get("suggested_mapping") or {}
    uom_col = next(
        (col for col, target in suggested_mapping.items() if target == "uom_id"),
        None,
    )

    metadata = json.loads(job_row["metadata_json"] or "{}")
    try:
        parsed = parse_spreadsheet(
            Path(job_row["file_path"]),
            sheet_name=metadata.get("selected_sheet"),
        )
    except SpreadsheetParseError as exc:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=str(exc),
        ) from exc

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

    saved_uom_data = json.loads(job_row["uom_mapping_json"] or "{}")
    saved_entries = saved_uom_data.get("mappings")
    entries = build_uom_suggestions(
        rows=parsed.rows,
        uom_col=uom_col,
        raw_odoo_uoms=raw_uoms,
        saved_entries=saved_entries,
    )

    return UomMappingPreviewResponse(
        job_id=job_id,
        uom_column=uom_col,
        confirmed=bool(saved_uom_data.get("confirmed", False)),
        odoo_uoms=normalize_odoo_uoms(raw_uoms),
        mappings=entries,
    )


@router.put("/{job_id}/uom-mappings", response_model=ConfirmUomMappingsResponse)
def confirm_uom_mappings(
    job_id: str,
    body: ConfirmUomMappingsRequest,
    settings: Settings = Depends(get_settings),
    odoo_client: OdooClient = Depends(get_odoo_client),
) -> ConfirmUomMappingsResponse:
    """Validate and confirm dynamic UOM mappings and conversions."""
    with get_db_connection(settings.DATABASE_URL) as conn:
        job_row = conn.execute(
            "SELECT * FROM import_jobs WHERE id = ?;",
            (job_id,),
        ).fetchone()
        if job_row is None:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail=f"Import job '{job_id}' not found.",
            )
        if job_row["data_type"] != "products":
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="UOM mappings are only supported for 'products' import jobs.",
            )

    mapping_data = json.loads(job_row["mapping_json"] or "{}")
    if not mapping_data.get("confirmed"):
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Column mapping must be confirmed before configuring UOM mappings.",
        )

    suggested_mapping = mapping_data.get("suggested_mapping") or {}
    uom_col = next(
        (col for col, target in suggested_mapping.items() if target == "uom_id"),
        None,
    )

    metadata = json.loads(job_row["metadata_json"] or "{}")
    try:
        parsed = parse_spreadsheet(
            Path(job_row["file_path"]),
            sheet_name=metadata.get("selected_sheet"),
        )
    except SpreadsheetParseError as exc:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=str(exc),
        ) from exc

    detected_counts = detect_excel_uom_counts(parsed.rows, uom_col)

    try:
        raw_uoms = odoo_client.get_uoms()
        validated_entries, created_count = validate_and_prepare_uom_mappings(
            detected_counts=detected_counts,
            submitted_items=body.mappings,
            raw_odoo_uoms=raw_uoms,
            confirm=body.confirm,
            create_in_odoo=body.create_in_odoo,
            odoo_client=odoo_client,
        )
    except UomMappingValidationError as exc:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=str(exc),
        ) from exc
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

    uom_payload = {
        "confirmed": body.confirm,
        "mappings": [e.model_dump() for e in validated_entries],
    }
    now = datetime.now(timezone.utc).isoformat()
    with get_db_connection(settings.DATABASE_URL) as conn:
        conn.execute(
            """
            UPDATE import_jobs
            SET uom_mapping_json = ?, updated_at = ?
            WHERE id = ?;
            """,
            (json.dumps(uom_payload), now, job_id),
        )

    return ConfirmUomMappingsResponse(
        job_id=job_id,
        confirmed=body.confirm,
        created_uom_count=created_count,
        mappings=validated_entries,
    )


@router.get("/{job_id}/category-mappings", response_model=CategoryMappingPreviewResponse)
def get_category_mappings(
    job_id: str,
    settings: Settings = Depends(get_settings),
    odoo_client: OdooClient = Depends(get_odoo_client),
) -> CategoryMappingPreviewResponse:
    """Detect Excel category values and match them dynamically against Odoo `product.category`."""
    with get_db_connection(settings.DATABASE_URL) as conn:
        job_row = conn.execute(
            "SELECT * FROM import_jobs WHERE id = ?;",
            (job_id,),
        ).fetchone()
        if job_row is None:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail=f"Import job '{job_id}' not found.",
            )
        if job_row["data_type"] != "products":
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="Category mappings are only supported for 'products' import jobs.",
            )

    mapping_data = json.loads(job_row["mapping_json"] or "{}")
    suggested_mapping = mapping_data.get("suggested_mapping") or {}
    category_col = next(
        (col for col, target in suggested_mapping.items() if target == "categ_id"),
        None,
    )

    metadata = json.loads(job_row["metadata_json"] or "{}")
    try:
        parsed = parse_spreadsheet(
            Path(job_row["file_path"]),
            sheet_name=metadata.get("selected_sheet"),
        )
    except SpreadsheetParseError as exc:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=str(exc),
        ) from exc

    try:
        raw_categories = odoo_client.get_categories(company_id=int(job_row["company_id"]))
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

    saved_cat_data = json.loads(job_row["category_mapping_json"] or "{}")
    saved_entries = saved_cat_data.get("mappings")
    entries = build_category_suggestions(
        rows=parsed.rows,
        category_col=category_col,
        raw_odoo_categories=raw_categories,
        saved_entries=saved_entries,
    )

    return CategoryMappingPreviewResponse(
        job_id=job_id,
        category_column=category_col,
        confirmed=bool(saved_cat_data.get("confirmed", False)),
        odoo_categories=normalize_odoo_categories(raw_categories),
        mappings=entries,
    )


@router.put("/{job_id}/category-mappings", response_model=ConfirmCategoryMappingsResponse)
def confirm_category_mappings(
    job_id: str,
    body: ConfirmCategoryMappingsRequest,
    settings: Settings = Depends(get_settings),
    odoo_client: OdooClient = Depends(get_odoo_client),
) -> ConfirmCategoryMappingsResponse:
    """Validate and save admin-confirmed category mappings against the import job."""
    with get_db_connection(settings.DATABASE_URL) as conn:
        job_row = conn.execute(
            "SELECT * FROM import_jobs WHERE id = ?;",
            (job_id,),
        ).fetchone()
        if job_row is None:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail=f"Import job '{job_id}' not found.",
            )
        if job_row["data_type"] != "products":
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="Category mappings are only supported for 'products' import jobs.",
            )

    mapping_data = json.loads(job_row["mapping_json"] or "{}")
    if not mapping_data.get("confirmed"):
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Column mapping must be confirmed before configuring category mappings.",
        )

    suggested_mapping = mapping_data.get("suggested_mapping") or {}
    category_col = next(
        (col for col, target in suggested_mapping.items() if target == "categ_id"),
        None,
    )

    metadata = json.loads(job_row["metadata_json"] or "{}")
    try:
        parsed = parse_spreadsheet(
            Path(job_row["file_path"]),
            sheet_name=metadata.get("selected_sheet"),
        )
    except SpreadsheetParseError as exc:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=str(exc),
        ) from exc

    detected_counts = detect_excel_category_counts(parsed.rows, category_col)

    try:
        raw_categories = odoo_client.get_categories(company_id=int(job_row["company_id"]))
        validated = validate_category_mappings(
            detected_counts=detected_counts,
            submitted_items=body.mappings,
            raw_odoo_categories=raw_categories,
            confirm=body.confirm,
        )
    except CategoryMappingValidationError as exc:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=str(exc),
        ) from exc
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

    cat_payload = {
        "confirmed": body.confirm,
        "mappings": [e.model_dump() for e in validated],
    }
    now = datetime.now(timezone.utc).isoformat()
    with get_db_connection(settings.DATABASE_URL) as conn:
        conn.execute(
            """
            UPDATE import_jobs
            SET category_mapping_json = ?, updated_at = ?
            WHERE id = ?;
            """,
            (json.dumps(cat_payload), now, job_id),
        )

    return ConfirmCategoryMappingsResponse(
        job_id=job_id,
        confirmed=body.confirm,
        mappings=validated,
    )


@router.post("/{job_id}/validate", response_model=JobValidationResponse)
def validate_import_job(
    job_id: str,
    settings: Settings = Depends(get_settings),
    odoo_client: OdooClient = Depends(get_odoo_client),
) -> JobValidationResponse:
    """Validate spreadsheet rows against Odoo 19 categories, UOMs, and existing SKUs."""
    with get_db_connection(settings.DATABASE_URL) as conn:
        job_row = conn.execute(
            "SELECT * FROM import_jobs WHERE id = ?;",
            (job_id,),
        ).fetchone()
        if job_row is None:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail=f"Import job '{job_id}' not found.",
            )
    mapping_data = json.loads(job_row["mapping_json"] or "{}")
    if not mapping_data.get("confirmed"):
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Column mapping must be confirmed before running Odoo validation.",
        )

    metadata = json.loads(job_row["metadata_json"] or "{}")
    try:
        parsed = parse_spreadsheet(
            Path(job_row["file_path"]),
            sheet_name=metadata.get("selected_sheet"),
        )
    except SpreadsheetParseError as exc:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=str(exc),
        ) from exc

    uom_mapping_data = json.loads(job_row["uom_mapping_json"] or "{}") or None
    category_mapping_data = json.loads(job_row["category_mapping_json"] or "{}") or None

    try:
        if job_row["data_type"] == "contacts":
            result = validate_partners_with_odoo(
                rows=parsed.rows,
                mapping=mapping_data["suggested_mapping"],
                company_id=int(job_row["company_id"]),
                odoo_client=odoo_client,
                default_role=metadata.get("contact_role"),
            )
        else:
            result = validate_with_odoo(
                rows=parsed.rows,
                mapping=mapping_data["suggested_mapping"],
                company_id=int(job_row["company_id"]),
                odoo_client=odoo_client,
                uom_mapping_data=uom_mapping_data,
                category_mapping_data=category_mapping_data,
            )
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

    issues_response = [
        ValidationIssueResponse(
            row_number=issue.row_number,
            field=issue.field,
            sku=issue.sku,
            severity=issue.severity,
            message=issue.message,
        )
        for issue in result.issues
    ]
    validation_payload = ValidationSummaryResponse(
        is_valid=result.is_valid,
        total_rows=result.total_rows,
        valid_rows=result.valid_rows,
        error_rows=result.error_rows,
        warning_rows=result.warning_rows,
        error_count=result.error_count,
        warning_count=result.warning_count,
        issues=issues_response,
    )

    new_status = "validated" if result.is_valid else "validation_failed"
    now = datetime.now(timezone.utc).isoformat()

    with get_db_connection(settings.DATABASE_URL) as conn:
        conn.execute("DELETE FROM import_job_errors WHERE job_id = ?;", (job_id,))
        if result.issues:
            conn.executemany(
                """
                INSERT INTO import_job_errors (
                    job_id, row_number, field, sku, severity, message, raw_row_json
                ) VALUES (?, ?, ?, ?, ?, ?, ?)
                """,
                [
                    (
                        job_id,
                        issue.row_number,
                        issue.field,
                        issue.sku,
                        issue.severity,
                        issue.message,
                        issue.raw_row_json,
                    )
                    for issue in result.issues
                ],
            )
        conn.execute(
            """
            UPDATE import_jobs
            SET validation_summary_json = ?, status = ?, updated_at = ?
            WHERE id = ?;
            """,
            (
                validation_payload.model_dump_json(exclude={"issues"}),
                new_status,
                now,
                job_id,
            ),
        )

    return JobValidationResponse(
        job_id=job_id,
        status=new_status,
        company_id=int(job_row["company_id"]),
        validation=validation_payload,
    )


def _check_job_level_mapping_prerequisites(job_row: object) -> tuple[dict, dict | None, dict | None]:
    """Verify column, UOM, and category mapping prerequisites at the job level."""
    mapping_data = json.loads(job_row["mapping_json"] or "{}")
    if not mapping_data.get("confirmed"):
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Column mapping must be confirmed before continuing.",
        )

    uom_mapping_data = json.loads(job_row["uom_mapping_json"] or "{}") or None
    if uom_mapping_data is not None:
        if not uom_mapping_data.get("confirmed"):
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="UOM mappings are not confirmed.",
            )
        if any(
            m.get("status") == "needs_configuration"
            for m in (uom_mapping_data.get("mappings") or [])
        ):
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="Unresolved UOM mappings must be configured before continuing.",
            )

    category_mapping_data = json.loads(job_row["category_mapping_json"] or "{}") or None
    if category_mapping_data is not None:
        if not category_mapping_data.get("confirmed"):
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="Category mappings are not confirmed.",
            )
        if any(
            m.get("status") == "needs_configuration"
            for m in (category_mapping_data.get("mappings") or [])
        ):
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="Unresolved category mappings must be configured before continuing.",
            )

    return mapping_data, uom_mapping_data, category_mapping_data


@router.post("/{job_id}/dry-run", response_model=DryRunResponse)
def dry_run_import_job(
    job_id: str,
    settings: Settings = Depends(get_settings),
    odoo_client: OdooClient = Depends(get_odoo_client),
) -> DryRunResponse:
    """Perform a read-only dry run against Odoo 19 without creating or updating records."""
    with get_db_connection(settings.DATABASE_URL) as conn:
        job_row = conn.execute(
            "SELECT * FROM import_jobs WHERE id = ?;",
            (job_id,),
        ).fetchone()
        if job_row is None:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail=f"Import job '{job_id}' not found.",
            )

    mapping_data, uom_mapping_data, category_mapping_data = _check_job_level_mapping_prerequisites(job_row)

    if job_row["status"] not in ("validated", "validation_failed", "dry_run_completed"):
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Validation must be run before dry run.",
        )

    metadata = json.loads(job_row["metadata_json"] or "{}")
    try:
        parsed = parse_spreadsheet(
            Path(job_row["file_path"]),
            sheet_name=metadata.get("selected_sheet"),
        )
    except SpreadsheetParseError as exc:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=str(exc),
        ) from exc

    try:
        if job_row["data_type"] == "contacts":
            partner_summary = run_partner_dry_run(
                rows=parsed.rows,
                mapping=mapping_data["suggested_mapping"],
                company_id=int(job_row["company_id"]),
                odoo_client=odoo_client,
                default_role=metadata.get("contact_role"),
            )
            response = DryRunResponse(
                job_id=job_id,
                status="dry_run_completed",
                selected_company_id=partner_summary.selected_company_id,
                total_rows=partner_summary.total_rows,
                create_count=partner_summary.create_count,
                update_count=partner_summary.update_count,
                skip_count=partner_summary.skip_count,
                warning_count=partner_summary.warning_count,
                error_count=partner_summary.error_count,
                items=[
                    DryRunRowItem(
                        row_number=item.row_number,
                        action=item.action,
                        product_name=item.partner_name,
                        sku=item.matching_key,
                        matched_odoo_id=item.matched_odoo_id,
                        matched_odoo_name=item.matched_odoo_name,
                        selected_company_id=item.selected_company_id,
                        reason=item.reason,
                        warnings=item.warnings,
                        fields_to_apply=item.fields_to_apply,
                    )
                    for item in partner_summary.items
                ],
            )
        else:
            summary = run_dry_run(
                rows=parsed.rows,
                mapping=mapping_data["suggested_mapping"],
                company_id=int(job_row["company_id"]),
                odoo_client=odoo_client,
                uom_mapping_data=uom_mapping_data,
                category_mapping_data=category_mapping_data,
            )
            response = DryRunResponse(
                job_id=job_id,
                status="dry_run_completed",
                selected_company_id=summary.selected_company_id,
                total_rows=summary.total_rows,
                create_count=summary.create_count,
                update_count=summary.update_count,
                skip_count=summary.skip_count,
                warning_count=summary.warning_count,
                error_count=summary.error_count,
                items=[
                    DryRunRowItem(
                        row_number=item.row_number,
                        action=item.action,
                        product_name=item.product_name,
                        sku=item.sku,
                        matched_odoo_id=item.matched_odoo_id,
                        matched_odoo_name=item.matched_odoo_name,
                        selected_company_id=item.selected_company_id,
                        reason=item.reason,
                        warnings=item.warnings,
                        fields_to_apply=item.fields_to_apply,
                    )
                    for item in summary.items
                ],
            )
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

    now = datetime.now(timezone.utc).isoformat()
    with get_db_connection(settings.DATABASE_URL) as conn:
        conn.execute(
            """
            UPDATE import_jobs
            SET dry_run_summary_json = ?, status = ?, updated_at = ?
            WHERE id = ?;
            """,
            (response.model_dump_json(), "dry_run_completed", now, job_id),
        )

    return response


@router.get("", response_model=ImportHistoryResponse)
def list_import_jobs(
    limit: int = Query(20, ge=1, le=100),
    offset: int = Query(0, ge=0),
    settings: Settings = Depends(get_settings),
) -> ImportHistoryResponse:
    """List previous import jobs ordered newest-first with pagination."""
    with get_db_connection(settings.DATABASE_URL) as conn:
        total = int(conn.execute("SELECT COUNT(*) FROM import_jobs;").fetchone()[0])
        rows = conn.execute(
            """
            SELECT id, filename, company_id, data_type, status, total_rows,
                   created_count, updated_count, skipped_count, failed_count,
                   created_at, updated_at
            FROM import_jobs
            ORDER BY created_at DESC, rowid DESC
            LIMIT ? OFFSET ?;
            """,
            (limit, offset),
        ).fetchall()

    items = [
        ImportHistoryItem(
            id=r["id"],
            filename=r["filename"],
            company_id=r["company_id"],
            data_type=r["data_type"],
            status=r["status"],
            total_rows=r["total_rows"],
            created_count=r["created_count"],
            updated_count=r["updated_count"],
            skipped_count=r["skipped_count"],
            failed_count=r["failed_count"],
            created_at=r["created_at"],
            updated_at=r["updated_at"],
        )
        for r in rows
    ]
    return ImportHistoryResponse(items=items, total=total, limit=limit, offset=offset)


@router.post("/{job_id}/run", response_model=ImportRunReportResponse)
def run_import_job(
    job_id: str,
    body: RunImportRequest,
    settings: Settings = Depends(get_settings),
    odoo_client: OdooClient = Depends(get_odoo_client),
) -> ImportRunReportResponse:
    """Execute actual Product Master Data import in batches after explicit confirmation."""
    if not body.confirm:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Explicit administrator confirmation (confirm=true) is required before running import.",
        )

    started_at = datetime.now(timezone.utc).isoformat()
    with get_db_connection(settings.DATABASE_URL) as conn:
        job_row = conn.execute(
            "SELECT * FROM import_jobs WHERE id = ?;",
            (job_id,),
        ).fetchone()
        if job_row is None:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail=f"Import job '{job_id}' not found.",
            )

        current_status = job_row["status"]
        if current_status == "running":
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail="Import job is already running.",
            )
        if current_status in ("completed", "partially_completed", "completed_with_errors", "failed"):
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail=f"Import job has already finished with status '{current_status}'.",
            )

        mapping_data, uom_mapping_data, category_mapping_data = _check_job_level_mapping_prerequisites(job_row)
        if current_status != "dry_run_completed":
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="A completed dry run is required before running import.",
            )

        cursor = conn.execute(
            """
            UPDATE import_jobs
            SET status = 'running', started_at = ?, updated_at = ?
            WHERE id = ? AND status = 'dry_run_completed';
            """,
            (started_at, started_at, job_id),
        )
        if cursor.rowcount != 1:
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail="Import job state changed concurrently; cannot start run.",
            )

    metadata = json.loads(job_row["metadata_json"] or "{}")
    company_id = int(job_row["company_id"])

    def _mark_failed(err_msg: str) -> None:
        now = datetime.now(timezone.utc).isoformat()
        with get_db_connection(settings.DATABASE_URL) as conn:
            conn.execute(
                """
                UPDATE import_jobs
                SET status = 'failed', error_message = ?, completed_at = ?, updated_at = ?
                WHERE id = ?;
                """,
                (err_msg, now, now, job_id),
            )

    try:
        parsed = parse_spreadsheet(
            Path(job_row["file_path"]),
            sheet_name=metadata.get("selected_sheet"),
        )
    except SpreadsheetParseError as exc:
        _mark_failed(str(exc))
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=str(exc),
        ) from exc

    def _persist_batch_progress(created: int, updated: int, skipped: int, failed: int) -> None:
        now = datetime.now(timezone.utc).isoformat()
        with get_db_connection(settings.DATABASE_URL) as conn:
            conn.execute(
                """
                UPDATE import_jobs
                SET created_count = ?, updated_count = ?, skipped_count = ?,
                    failed_count = ?, updated_at = ?
                WHERE id = ?;
                """,
                (created, updated, skipped, failed, now, job_id),
            )

    uom_mapping_data = json.loads(job_row["uom_mapping_json"] or "{}") or None
    category_mapping_data = json.loads(job_row["category_mapping_json"] or "{}") or None

    try:
        if job_row["data_type"] == "contacts":
            result = execute_partner_import(
                rows=parsed.rows,
                mapping=mapping_data["suggested_mapping"],
                company_id=company_id,
                odoo_client=odoo_client,
                batch_size=settings.IMPORT_BATCH_SIZE,
                default_role=metadata.get("contact_role"),
                on_batch_progress=_persist_batch_progress,
            )
        else:
            result = execute_import(
                rows=parsed.rows,
                mapping=mapping_data["suggested_mapping"],
                company_id=company_id,
                odoo_client=odoo_client,
                batch_size=settings.IMPORT_BATCH_SIZE,
                uom_mapping_data=uom_mapping_data,
                category_mapping_data=category_mapping_data,
                on_batch_progress=_persist_batch_progress,
            )
    except (OdooConfigurationError, OdooConnectionError) as exc:
        _mark_failed(str(exc))
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail=str(exc),
        ) from exc
    except OdooAPIError as exc:
        _mark_failed(str(exc))
        http_status = (
            status.HTTP_403_FORBIDDEN
            if exc.status_code == 403
            else status.HTTP_502_BAD_GATEWAY
        )
        raise HTTPException(status_code=http_status, detail=str(exc)) from exc

    completed_at = datetime.now(timezone.utc).isoformat()
    report = ImportRunReportResponse(
        job_id=job_id,
        status=result.status,
        company_id=company_id,
        total_rows=result.total_rows,
        created_count=result.created_count,
        updated_count=result.updated_count,
        skipped_count=result.skipped_count,
        failed_count=result.failed_count,
        warning_count=result.warning_count,
        started_at=started_at,
        completed_at=completed_at,
        skipped_rows=[
            ImportRunFailureItem(
                row_number=s.row_number,
                sku=s.sku,
                product_name=s.product_name,
                field=s.field,
                message=s.message,
            )
            for s in result.skipped_rows
        ],
        failures=[
            ImportRunFailureItem(
                row_number=f.row_number,
                sku=f.sku,
                product_name=f.product_name,
                field=f.field,
                message=f.message,
            )
            for f in result.failures
        ],
        warnings=[
            ImportRunFailureItem(
                row_number=w.row_number,
                sku=w.sku,
                product_name=w.product_name,
                field=w.field,
                message=w.message,
            )
            for w in result.warnings
        ],
    )

    with get_db_connection(settings.DATABASE_URL) as conn:
        conn.execute(
            "DELETE FROM import_job_errors WHERE job_id = ?;",
            (job_id,),
        )
        rows_to_insert = [
            (job_id, s.row_number, s.field, s.sku, "skip", s.message, s.raw_row_json)
            for s in result.skipped_rows
        ] + [
            (job_id, f.row_number, f.field, f.sku, "error", f.message, f.raw_row_json)
            for f in result.failures
        ] + [
            (job_id, w.row_number, w.field, w.sku, "warning", w.message, w.raw_row_json)
            for w in result.warnings
        ]
        if rows_to_insert:
            conn.executemany(
                """
                INSERT INTO import_job_errors (
                    job_id, row_number, field, sku, severity, message, raw_row_json
                ) VALUES (?, ?, ?, ?, ?, ?, ?)
                """,
                rows_to_insert,
            )
        conn.execute(
            """
            UPDATE import_jobs
            SET status = ?, created_count = ?, updated_count = ?,
                skipped_count = ?, failed_count = ?, run_report_json = ?,
                uom_mapping_json = COALESCE(?, uom_mapping_json),
                completed_at = ?, updated_at = ?
            WHERE id = ?;
            """,
            (
                result.status,
                result.created_count,
                result.updated_count,
                result.skipped_count,
                result.failed_count,
                report.model_dump_json(),
                json.dumps(uom_mapping_data) if uom_mapping_data is not None else None,
                completed_at,
                completed_at,
                job_id,
            ),
        )

    return report


@router.get("/{job_id}/errors.csv")
def download_import_errors_csv(
    job_id: str,
    settings: Settings = Depends(get_settings),
) -> Response:
    """Download failed rows for an import job as a formula-safe CSV file."""
    with get_db_connection(settings.DATABASE_URL) as conn:
        job_row = conn.execute(
            "SELECT id, mapping_json FROM import_jobs WHERE id = ?;",
            (job_id,),
        ).fetchone()
        if job_row is None:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail=f"Import job '{job_id}' not found.",
            )

        error_rows = conn.execute(
            """
            SELECT row_number, field, sku, severity, message, raw_row_json
            FROM import_job_errors
            WHERE job_id = ? AND severity IN ('error', 'skip')
            ORDER BY row_number ASC, id ASC;
            """,
            (job_id,),
        ).fetchall()

    mapping_data = json.loads(job_row["mapping_json"] or "{}")
    suggested = mapping_data.get("suggested_mapping") or {}
    name_col = next(
        (col for col, target in suggested.items() if target == "name"),
        None,
    )

    buffer = io.StringIO()
    writer = csv.writer(buffer)
    writer.writerow(["row_number", "sku", "product_name", "field", "status", "error_message"])

    for err in error_rows:
        product_name = ""
        if err["raw_row_json"]:
            try:
                raw_data = json.loads(err["raw_row_json"])
                if name_col and name_col in raw_data and raw_data[name_col] is not None:
                    product_name = str(raw_data[name_col])
            except ValueError:
                product_name = ""

        row_status = "skipped" if err["severity"] == "skip" else "failed"
        writer.writerow(
            [
                err["row_number"],
                sanitize_csv_cell(err["sku"]),
                sanitize_csv_cell(product_name),
                sanitize_csv_cell(err["field"]),
                row_status,
                sanitize_csv_cell(err["message"]),
            ]
        )

    return Response(
        content=buffer.getvalue(),
        media_type="text/csv; charset=utf-8",
        headers={
            "Content-Disposition": f'attachment; filename="import_{job_id}_errors.csv"'
        },
    )
