"""Foundation tests for app startup, config, SQLite DB, and Odoo client."""

import json
import sqlite3
from pathlib import Path

import httpx
import pytest
from fastapi.testclient import TestClient
from pydantic import ValidationError

from backend.app.config import Settings
from backend.app.database import get_db_connection, init_db
from backend.app.main import create_app
from backend.app.odoo.client import (
    OdooAPIError,
    OdooClient,
    OdooConfigurationError,
    OdooConnectionError,
)
from backend.app.routes.health import get_odoo_client


def _make_settings(tmp_path: Path, **overrides: object) -> Settings:
    defaults: dict[str, object] = {
        "APP_ENV": "test",
        "UPLOAD_DIR": tmp_path / "uploads",
        "DATABASE_URL": f"sqlite:///{(tmp_path / 'test_import.db').as_posix()}",
        "ODOO_URL": "",
        "ODOO_DB": "",
        "ODOO_API_KEY": "",
    }
    defaults.update(overrides)
    return Settings(**defaults)


def test_configuration_validation(tmp_path: Path) -> None:
    settings = _make_settings(tmp_path)
    assert settings.is_odoo_configured is False
    assert settings.missing_odoo_config == ["ODOO_URL", "ODOO_DB", "ODOO_API_KEY"]

    configured = _make_settings(
        tmp_path,
        ODOO_URL="http://localhost:8069",
        ODOO_DB="odoo19",
        ODOO_API_KEY="secret-key",
    )
    assert configured.is_odoo_configured is True
    assert configured.missing_odoo_config == []

    with pytest.raises(ValidationError):
        _make_settings(tmp_path, MAX_UPLOAD_SIZE=0)


def test_sqlite_database_initialization(tmp_path: Path) -> None:
    db_url = f"sqlite:///{(tmp_path / 'nested' / 'app.db').as_posix()}"
    db_path = init_db(db_url)
    assert db_path.exists()

    with get_db_connection(db_url) as conn:
        tables = {
            row["name"]
            for row in conn.execute(
                "SELECT name FROM sqlite_master WHERE type='table';"
            ).fetchall()
        }
        assert {"import_jobs", "import_job_errors"}.issubset(tables)

        fk_enabled = conn.execute("PRAGMA foreign_keys;").fetchone()[0]
        assert fk_enabled == 1

    # Verify invalid scheme is rejected
    with pytest.raises(ValueError):
        init_db("postgresql://localhost/test")


def test_app_startup_and_health_endpoint(tmp_path: Path) -> None:
    settings = _make_settings(tmp_path)
    app = create_app(settings)

    with TestClient(app) as client:
        response = client.get("/health")
        assert response.status_code == 200
        assert response.json() == {
            "status": "ok",
            "app_env": "test",
            "odoo_configured": False,
        }
        assert (tmp_path / "uploads").is_dir()
        assert (tmp_path / "test_import.db").is_file()


def test_odoo_client_missing_credentials() -> None:
    client = OdooClient(url="", db="", api_key="")
    assert client.missing_config == ["ODOO_URL", "ODOO_DB", "ODOO_API_KEY"]

    with pytest.raises(OdooConfigurationError) as exc_info:
        client.get_companies()
    assert exc_info.value.missing_fields == ["ODOO_URL", "ODOO_DB", "ODOO_API_KEY"]


def test_odoo_health_and_companies_when_unconfigured(tmp_path: Path) -> None:
    settings = _make_settings(tmp_path)
    app = create_app(settings)

    with TestClient(app) as client:
        health_resp = client.get("/odoo/health")
        assert health_resp.status_code == 200
        body = health_resp.json()
        assert body["configured"] is False
        assert body["connected"] is False
        assert body["status"] == "not_configured"
        assert body["missing_config"] == ["ODOO_URL", "ODOO_DB", "ODOO_API_KEY"]

        companies_resp = client.get("/odoo/companies")
        assert companies_resp.status_code == 503
        assert "Missing Odoo configuration" in companies_resp.json()["detail"]


def test_odoo_client_mocked_json2_calls() -> None:
    captured: dict[str, object] = {}

    def handler(request: httpx.Request) -> httpx.Response:
        captured["url"] = str(request.url)
        captured["auth"] = request.headers.get("Authorization")
        captured["db"] = request.headers.get("X-Odoo-Database")
        captured["body"] = json.loads(request.content.decode("utf-8"))
        return httpx.Response(
            200,
            json=[
                {"id": 1, "name": "My Company", "currency_id": [1, "USD"]},
                {"id": 2, "name": "Branch Co", "currency_id": False},
            ],
        )

    transport = httpx.MockTransport(handler)
    odoo = OdooClient(
        url="http://localhost:8069/",
        db="odoo19_test",
        api_key="test-token",
        transport=transport,
    )

    companies = odoo.get_companies()
    assert len(companies) == 2
    assert captured["url"] == "http://localhost:8069/json/2/res.company/search_read"
    assert captured["auth"] == "Bearer test-token"
    assert captured["db"] == "odoo19_test"

    # Verify company context injection
    odoo.get_categories(company_id=2)
    assert captured["body"]["context"] == {"allowed_company_ids": [2]}


def test_odoo_client_error_handling() -> None:
    def api_error_handler(_request: httpx.Request) -> httpx.Response:
        return httpx.Response(401, json={"message": "Invalid API key"})

    error_client = OdooClient(
        url="http://localhost:8069",
        db="odoo19_test",
        api_key="bad-key",
        transport=httpx.MockTransport(api_error_handler),
    )
    with pytest.raises(OdooAPIError) as exc_info:
        error_client.check_connection()
    assert exc_info.value.status_code == 401
    assert "Invalid API key" in str(exc_info.value)

    def conn_error_handler(request: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError("Connection refused", request=request)

    offline_client = OdooClient(
        url="http://localhost:8069",
        db="odoo19_test",
        api_key="key",
        transport=httpx.MockTransport(conn_error_handler),
    )
    with pytest.raises(OdooConnectionError):
        offline_client.check_connection()


def test_odoo_endpoints_with_mocked_client(tmp_path: Path) -> None:
    def handler(_request: httpx.Request) -> httpx.Response:
        return httpx.Response(
            200,
            json=[
                {"id": 1, "name": "Acme Corp", "currency_id": [1, "USD"]},
            ],
        )

    settings = _make_settings(
        tmp_path,
        ODOO_URL="http://localhost:8069",
        ODOO_DB="odoo19_test",
        ODOO_API_KEY="test-key",
    )
    app = create_app(settings)
    mock_odoo = OdooClient.from_settings(settings, transport=httpx.MockTransport(handler))
    app.dependency_overrides[get_odoo_client] = lambda: mock_odoo

    with TestClient(app) as client:
        health_resp = client.get("/odoo/health")
        assert health_resp.status_code == 200
        assert health_resp.json()["connected"] is True
        assert health_resp.json()["status"] == "connected"

        companies_resp = client.get("/odoo/companies")
        assert companies_resp.status_code == 200
        assert companies_resp.json() == {
            "companies": [{"id": 1, "name": "Acme Corp", "currency_name": "USD"}],
            "count": 1,
        }
