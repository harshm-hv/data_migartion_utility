"""SQLite database connectivity and schema initialization for import jobs."""

import sqlite3
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path

from backend.app.config import get_settings


def resolve_sqlite_path(database_url: str) -> Path:
    """Extract a filesystem Path from a sqlite:/// URL."""
    prefix = "sqlite:///"
    if not database_url.startswith(prefix):
        raise ValueError(f"Unsupported DATABASE_URL scheme: {database_url}")
    raw_path = database_url[len(prefix):]
    if not raw_path or raw_path == ":memory:":
        raise ValueError("In-memory SQLite URLs are not supported for file-backed storage.")
    return Path(raw_path)


@contextmanager
def get_db_connection(database_url: str | None = None) -> Iterator[sqlite3.Connection]:
    """Yield a configured SQLite connection and close it on exit."""
    url = database_url or get_settings().DATABASE_URL
    db_path = resolve_sqlite_path(url)
    db_path.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(db_path)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON;")
    try:
        yield conn
        conn.commit()
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


def init_db(database_url: str | None = None) -> Path:
    """Initialize SQLite tables for import job tracking and return the DB path."""
    url = database_url or get_settings().DATABASE_URL
    db_path = resolve_sqlite_path(url)
    with get_db_connection(url) as conn:
        conn.executescript(
            """
            CREATE TABLE IF NOT EXISTS import_jobs (
                id TEXT PRIMARY KEY,
                company_id INTEGER NOT NULL,
                data_type TEXT NOT NULL DEFAULT 'products',
                filename TEXT NOT NULL,
                file_path TEXT NOT NULL,
                status TEXT NOT NULL DEFAULT 'uploaded',
                total_rows INTEGER NOT NULL DEFAULT 0,
                created_count INTEGER NOT NULL DEFAULT 0,
                updated_count INTEGER NOT NULL DEFAULT 0,
                skipped_count INTEGER NOT NULL DEFAULT 0,
                failed_count INTEGER NOT NULL DEFAULT 0,
                metadata_json TEXT,
                mapping_json TEXT,
                uom_mapping_json TEXT,
                category_mapping_json TEXT,
                validation_summary_json TEXT,
                dry_run_summary_json TEXT,
                run_report_json TEXT,
                error_message TEXT,
                started_at TEXT,
                completed_at TEXT,
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL
            );

            CREATE TABLE IF NOT EXISTS import_job_errors (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                job_id TEXT NOT NULL,
                row_number INTEGER NOT NULL,
                field TEXT,
                sku TEXT,
                severity TEXT NOT NULL,
                message TEXT NOT NULL,
                raw_row_json TEXT,
                FOREIGN KEY (job_id) REFERENCES import_jobs(id) ON DELETE CASCADE
            );

            CREATE INDEX IF NOT EXISTS idx_import_job_errors_job_id
                ON import_job_errors(job_id);
            """
        )
        _ensure_column(conn, "import_jobs", "metadata_json", "TEXT")
        _ensure_column(conn, "import_jobs", "uom_mapping_json", "TEXT")
        _ensure_column(conn, "import_jobs", "category_mapping_json", "TEXT")
        _ensure_column(conn, "import_jobs", "run_report_json", "TEXT")
        _ensure_column(conn, "import_jobs", "started_at", "TEXT")
        _ensure_column(conn, "import_jobs", "completed_at", "TEXT")
        _ensure_column(conn, "import_job_errors", "field", "TEXT")
    return db_path


def _ensure_column(
    conn: sqlite3.Connection,
    table_name: str,
    column_name: str,
    column_def: str,
) -> None:
    """Add a column to an existing SQLite table if it does not already exist."""
    existing = {
        row["name"]
        for row in conn.execute(f"PRAGMA table_info({table_name});").fetchall()
    }
    if column_name not in existing:
        conn.execute(f"ALTER TABLE {table_name} ADD COLUMN {column_name} {column_def};")
