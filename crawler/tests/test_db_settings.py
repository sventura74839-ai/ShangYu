"""Database settings round trips against an isolated .env, without a real database."""

import asyncio
import importlib.util
import os
import sys
from contextlib import asynccontextmanager
from pathlib import Path
from types import ModuleType
from unittest.mock import AsyncMock, Mock

import pytest
from fastapi.testclient import TestClient
from dotenv import dotenv_values, set_key
from sqlalchemy.engine import make_url

from app.db import session
from app.web.main import app
from app.web.routers import crawl


SAVED = {
    "host": "127.0.0.1",
    "port": 3306,
    "user": "test_user",
    "password": "saved@password/#",
    "db_name": "test_media",
    "charset": "utf8mb4",
}


class FakeEngine:
    def __init__(self, fail=False, fail_table_check=False):
        self.fail = fail
        self.fail_table_check = fail_table_check
        self.dispose = AsyncMock()

    @asynccontextmanager
    async def begin(self):
        if self.fail:
            raise RuntimeError("test connection failed")
        connection = Mock()
        connection.run_sync = AsyncMock(side_effect=[None, RuntimeError("test table check failed")] if self.fail_table_check else None)
        yield connection


@pytest.fixture
def settings_client(tmp_path, monkeypatch):
    config_file = tmp_path / ".env"
    config_file.write_text("# keep this comment\nOTHER_SETTING='preserve-me'\n", encoding="utf-8")
    monkeypatch.setattr(session, "_ENV_FILE", config_file)
    for key in session._DB_ENV_KEYS.values():
        monkeypatch.setenv(key, os.environ.get(key, ""))
    session.save_db_config(**SAVED)
    engine = FakeEngine()
    create_engine = Mock(return_value=engine)
    reset_pool = AsyncMock()
    monkeypatch.setattr(crawl, "create_db_engine", create_engine)
    monkeypatch.setattr(crawl, "dispose_engine", reset_pool)
    with TestClient(app) as client:
        yield client, config_file, engine, create_engine, reset_pool


def connection_request(**updates):
    fields = {key: value for key, value in SAVED.items() if key != "password"}
    return {**fields, **updates}


def test_config_refills_all_env_fields_including_password(settings_client):
    client, _, _, _, _ = settings_client
    response = client.get("/api/db-config")
    assert response.status_code == 200
    assert response.headers["cache-control"] == "no-store"
    assert response.json() == {**SAVED, "password_configured": True}


@pytest.mark.parametrize("password_fields", [{}, {"password": None}])
def test_blank_form_reuses_password_after_page_is_reopened(settings_client, password_fields):
    client, config_file, _, create_engine, reset_pool = settings_client
    response = client.post("/api/init-db", json=connection_request(**password_fields))
    assert response.status_code == 200 and response.json()["success"]
    assert create_engine.call_args.kwargs["password"] == SAVED["password"]
    assert dotenv_values(config_file)["DB_PASSWORD"] == SAVED["password"]
    reset_pool.assert_awaited_once()
    assert client.get("/api/db-config").json()["password_configured"] is True


@pytest.mark.parametrize("password", ["new @password/#%", "quote'and\\slash${literal}#", ""])
def test_new_password_is_saved_and_refilled_after_refresh(settings_client, password):
    client, config_file, _, create_engine, _ = settings_client
    response = client.post("/api/init-db", json=connection_request(password=password))
    assert response.status_code == 200 and response.json()["success"]
    assert create_engine.call_args.kwargs["password"] == password
    assert dotenv_values(config_file, interpolate=False)["DB_PASSWORD"] == password
    restored = client.get("/api/db-config")
    assert restored.json()["password_configured"] is bool(password)
    assert restored.json()["password"] == password
    assert "# keep this comment" in config_file.read_text()
    assert dotenv_values(config_file)["OTHER_SETTING"] == "preserve-me"


@pytest.mark.parametrize("changed", [{"host": "other-host"}, {"port": 3307}, {"user": "other-user"}])
def test_changed_server_cannot_reuse_saved_credentials(settings_client, changed):
    client, config_file, _, create_engine, reset_pool = settings_client
    before = config_file.read_bytes()
    response = client.post("/api/init-db", json=connection_request(**changed))
    assert response.status_code == 400
    create_engine.assert_not_called()
    reset_pool.assert_not_awaited()
    assert config_file.read_bytes() == before


def test_changed_server_accepts_explicit_new_password(settings_client):
    client, config_file, _, create_engine, _ = settings_client
    request = connection_request(host="new-host", password="new-password")
    response = client.post("/api/init-db", json=request)
    assert response.status_code == 200 and response.json()["success"]
    assert create_engine.call_args.kwargs["host"] == "new-host"
    assert dotenv_values(config_file)["DB_PASSWORD"] == "new-password"
    assert client.get("/api/db-config").json()["host"] == "new-host"


@pytest.mark.parametrize("failure", ["connection", "table_check"])
def test_failed_initialization_keeps_saved_configuration(settings_client, failure):
    client, config_file, engine, _, reset_pool = settings_client
    engine.fail = failure == "connection"
    engine.fail_table_check = failure == "table_check"
    before = config_file.read_bytes()
    response = client.post("/api/init-db", json=connection_request(password="wrong-password"))
    assert response.status_code == 200 and response.json()["success"] is False
    assert config_file.read_bytes() == before
    reset_pool.assert_not_awaited()
    engine.dispose.assert_awaited_once()


def test_manual_env_edit_is_visible_on_next_page_load(settings_client):
    client, config_file, _, _, _ = settings_client
    set_key(config_file, "DB_USER", "edited-in-env")
    set_key(config_file, "DB_PASSWORD", "edited-password")
    response = client.get("/api/db-config").json()
    assert response["user"] == "edited-in-env"
    assert response["password"] == "edited-password"


def test_env_write_failure_preserves_original_file(settings_client, monkeypatch):
    client, config_file, _, _, _ = settings_client
    before = config_file.read_bytes()
    monkeypatch.setattr(session.os, "replace", Mock(side_effect=OSError("test write failed")))
    response = client.post("/api/init-db", json=connection_request(password="new-password"))
    assert response.json()["success"] is False
    assert config_file.read_bytes() == before
    assert not list(config_file.parent.glob(".env.*.tmp"))


@pytest.mark.parametrize("port", [0, 65536])
def test_invalid_port_does_not_change_configuration(settings_client, port):
    client, config_file, _, create_engine, _ = settings_client
    before = config_file.read_bytes()
    response = client.post("/api/init-db", json=connection_request(port=port, password=SAVED["password"]))
    assert response.status_code == 422
    create_engine.assert_not_called()
    assert config_file.read_bytes() == before


@pytest.mark.asyncio
async def test_manual_env_change_replaces_existing_connection_pool(tmp_path, monkeypatch):
    config_file = tmp_path / ".env"
    config_file.write_text("DB_USER=first-user\n", encoding="utf-8")
    monkeypatch.setattr(session, "_ENV_FILE", config_file)
    monkeypatch.setattr(session, "_async_session_factory", None)
    monkeypatch.setattr(session, "_active_db_config", None)
    monkeypatch.setattr(session, "_engine_lock", asyncio.Lock())
    first_engine, second_engine = FakeEngine(), FakeEngine()
    first_factory = Mock(kw={"bind": first_engine})
    second_factory = Mock(kw={"bind": second_engine})
    create_engine = Mock(side_effect=[first_engine, second_engine])
    monkeypatch.setattr(session, "create_db_engine", create_engine)
    monkeypatch.setattr(session, "async_sessionmaker", Mock(side_effect=[first_factory, second_factory]))
    assert await session._get_factory() is first_factory
    assert await session._get_factory() is first_factory
    set_key(config_file, "DB_USER", "second-user")
    assert await session._get_factory() is second_factory
    assert create_engine.call_args.kwargs["user"] == "second-user"
    first_engine.dispose.assert_awaited_once()
    await session.dispose_engine()
    second_engine.dispose.assert_awaited_once()


def test_empty_password_is_not_replaced_by_saved_password(settings_client, monkeypatch):
    create_engine = Mock()
    monkeypatch.setattr(session, "create_async_engine", create_engine)
    session.create_db_engine(password="")
    assert make_url(create_engine.call_args.args[0]).password == ""


def test_crawler_reads_saved_credentials_and_preserves_config_reference(tmp_path, monkeypatch):
    from app.deep_sentiment import platform_crawler

    config_module = ModuleType("config")
    db_module = ModuleType("config.db_config")
    original_config = {}
    db_module.mysql_db_config = original_config
    config_module.db_config = db_module
    monkeypatch.setitem(sys.modules, "config", config_module)
    monkeypatch.setitem(sys.modules, "config.db_config", db_module)
    monkeypatch.setattr(platform_crawler, "get_db_config", lambda: dict(SAVED))
    monkeypatch.setattr(platform_crawler, "MEDIACRAWLER_PATH", tmp_path)
    original_path = list(sys.path)
    try:
        platform_crawler.PlatformCrawler()._init_common_config(["keyword"], 1, "qrcode")
    finally:
        sys.path[:] = original_path
    assert db_module.mysql_db_config is original_config
    assert original_config["password"] == SAVED["password"]
    assert original_config["user"] == SAVED["user"]
    assert db_module.MYSQL_DB_PWD == SAVED["password"]


def test_collector_url_supports_special_characters_in_password(monkeypatch):
    source = Path(__file__).resolve().parents[1] / "MediaCrawler/database/db_session.py"
    spec = importlib.util.spec_from_file_location("database.db_session", source)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    monkeypatch.setattr(module, "mysql_db_config", dict(SAVED))
    assert module._mysql_url().password == SAVED["password"]
    assert module._mysql_url(SAVED["db_name"]).database == SAVED["db_name"]
    engine_factory = Mock()
    monkeypatch.setattr(module, "create_async_engine", engine_factory)
    module.get_async_engine("db")
    assert engine_factory.call_args.args[0].password == SAVED["password"]
